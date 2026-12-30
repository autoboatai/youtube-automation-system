from __future__ import annotations

import base64
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.api_core.exceptions import PreconditionFailed
from google.cloud import storage

from app.content_render import render_trending_videos
from app.trending import discover_trends, generate_video_script
from app.youtube import publish_unlisted_video, upload_private_video

logger = logging.getLogger(__name__)


def _claim_daily_run(bucket: Any, run_date: str, language: str, region_code: str) -> None:
    blob = bucket.blob(f"automation/runs/{run_date}.json")
    record = {
        "status": "started",
        "date": run_date,
        "language": language,
        "region_code": region_code,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        blob.upload_from_string(
            json.dumps(record),
            content_type="application/json",
            if_generation_match=0,
        )
    except PreconditionFailed as exc:
        raise ValueError(
            f"A daily automation run is already claimed for {run_date}; "
            "at most one long video and one Short can be published per UTC day"
        ) from exc


def _write_status(bucket: Any, run_date: str, status: str, result: dict[str, Any]) -> None:
    blob = bucket.blob(f"automation/status/{run_date}-{status}.json")
    blob.upload_from_string(
        json.dumps(
            {
                "status": status,
                **result,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
        ),
        content_type="application/json",
        if_generation_match=0,
    )


def _auto_public_enabled() -> bool:
    return os.getenv("PUBLIC_PUBLISH_ENABLED", "").lower() == "true"


def run_daily_automation(
    language: str = "en",
    region_code: str = "IN",
    category_id: str | None = None,
) -> dict[str, Any]:
    if os.getenv("AUTO_PUBLISH_ENABLED", "").lower() != "true":
        raise RuntimeError(
            "Daily automation is disabled; set AUTO_PUBLISH_ENABLED=true "
            "after configuring and testing the channel"
        )
    if language not in {"en", "hi"}:
        raise ValueError("language must be en or hi")
    if not re.fullmatch(r"[A-Za-z]{2}", region_code):
        raise ValueError("region_code must be a two-letter country code")
    if category_id and category_id != "0" and not category_id.isdigit():
        raise ValueError("category_id must be a YouTube numeric category ID")

    run_date = datetime.now(timezone.utc).date().isoformat()
    bucket_name = os.environ["VIDEO_BUCKET"]
    bucket = storage.Client().bucket(bucket_name)
    _claim_daily_run(bucket, run_date, language, region_code.upper())
    result: dict[str, Any] = {
        "date": run_date,
        "language": language,
        "region_code": region_code.upper(),
        "privacy_status": "unlisted",
        "videos": {},
    }
    try:
        trends = discover_trends(region_code, category_id)
        script = generate_video_script(trends, language, region_code.upper())
        result["topic"] = script["topic"]
        result["trend_explanation"] = script.get("trend_explanation", "")
        result["source_trends"] = [
            {"title": trend["title"], "url": trend["url"], "views": trend["views"]}
            for trend in trends[:5]
        ]
        result["generated_script"] = script
        with tempfile.TemporaryDirectory(prefix="youtube-trending-") as directory:
            outputs = render_trending_videos(script, language, Path(directory))
            trend_sources = "\n".join(
                f"- {trend['title'][:120]}: {trend['url']}" for trend in trends[:5]
            )
            video_description = (
                f"{script['description'][:2500]}\n\n"
                f"Trend signals used for topic selection (not source content):\n{trend_sources}\n\n"
                "This is original AI-assisted educational content. "
                "Important claims and sources should be checked independently."
            )[:5000]
            for format_name in ("long", "short"):
                path = outputs[format_name]
                title_key = f"{format_name}_title"
                video_title = script[title_key]
                object_name = str(
                    PurePosixPath("automation", "videos", run_date, f"{format_name}.mp4")
                )
                bucket.blob(object_name).upload_from_filename(
                    path,
                    content_type="video/mp4",
                    if_generation_match=0,
                )
                video_id = upload_private_video(
                    path,
                    video_title,
                    video_description,
                    script["tags"],
                    privacy_status=result["privacy_status"],
                    language_code="hi-IN" if language == "hi" else "en-US",
                )
                video_result = {
                    "storage_uri": f"gs://{bucket_name}/{object_name}",
                    "youtube_video_id": video_id,
                    "youtube_url": f"https://youtu.be/{video_id}",
                    "privacy_status": "unlisted",
                }
                result["videos"][format_name] = video_result
                if _auto_public_enabled():
                    publish_at = datetime.now(timezone.utc) + timedelta(hours=24)
                    publish_at_text = publish_at.isoformat()
                    schedule_publication(video_id, publish_at)
                    video_result["publish_at"] = publish_at_text

        _write_status(bucket, run_date, "completed", result)
        bucket.blob(f"automation/results/{run_date}.json").upload_from_string(
            json.dumps(result, ensure_ascii=False),
            content_type="application/json",
            if_generation_match=0,
        )
        return result
    except Exception as exc:
        try:
            _write_status(
                bucket,
                run_date,
                "failed",
                {**result, "error": str(exc)[:500]},
            )
        except Exception:
            logger.exception("Failed to persist automation failure status")
        raise


def schedule_publication(video_id: str, publish_at: datetime) -> None:
    if (
        os.getenv("AUTO_PUBLISH_ENABLED", "").lower() != "true"
        or not _auto_public_enabled()
    ):
        raise RuntimeError("Scheduled public conversion is disabled")
    project_id = os.environ["GOOGLE_CLOUD_PROJECT"]
    location = os.getenv(
        "CLOUD_TASKS_QUEUE_LOCATION", os.getenv("REGION", "us-central1")
    )
    queue = os.getenv("CLOUD_TASKS_QUEUE_NAME", "youtube-publications")
    service_url = os.environ["SERVICE_URL"].rstrip("/")
    service_account = os.environ["SCHEDULER_SERVICE_ACCOUNT_EMAIL"]
    queue_path = (
        f"projects/{quote(project_id, safe='')}/locations/{quote(location, safe='')}/"
        f"queues/{quote(queue, safe='')}"
    )
    task_id = uuid5(NAMESPACE_URL, f"{queue_path}/{video_id}").hex
    task_name = f"{queue_path}/tasks/publish-{task_id}"
    credentials, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    session = AuthorizedSession(credentials)
    body = base64.b64encode(
        json.dumps({"video_id": video_id}).encode("utf-8")
    ).decode("ascii")
    response = session.post(
        f"https://cloudtasks.googleapis.com/v2/{queue_path}:createTask",
        json={
            "task": {
                "name": task_name,
                "scheduleTime": publish_at.astimezone(timezone.utc).isoformat(),
                "httpRequest": {
                    "httpMethod": "POST",
                    "url": f"{service_url}/jobs/publish-video",
                    "headers": {"Content-Type": "application/json"},
                    "body": body,
                    "oidcToken": {
                        "serviceAccountEmail": service_account,
                        "audience": service_url,
                    },
                },
            }
        },
        timeout=30,
    )
    if response.status_code == 409:
        return
    response.raise_for_status()


def publish_scheduled_video(video_id: str) -> dict[str, Any]:
    if (
        os.getenv("AUTO_PUBLISH_ENABLED", "").lower() != "true"
        or not _auto_public_enabled()
    ):
        return {"video_id": video_id, "published": False, "reason": "disabled"}

    publish_unlisted_video(video_id)
    now = datetime.now(timezone.utc)
    bucket = storage.Client().bucket(os.environ["VIDEO_BUCKET"])
    marker = bucket.blob(f"automation/scheduled-public/published/{video_id}.json")
    try:
        marker.upload_from_string(
            json.dumps(
                {
                    "youtube_video_id": video_id,
                    "published_at": now.isoformat(),
                }
            ),
            content_type="application/json",
            if_generation_match=0,
        )
    except PreconditionFailed:
        logger.info("Video %s was already marked public", video_id)
    return {
        "video_id": video_id,
        "published": True,
        "published_at": now.isoformat(),
    }
