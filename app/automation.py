from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any

from google.api_core.exceptions import PreconditionFailed
from google.cloud import storage

from app.content_render import render_trending_videos
from app.trending import discover_trends, generate_video_script
from app.youtube import upload_private_video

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


def _upload_privacy_status() -> str:
    return (
        "public"
        if os.getenv("PUBLIC_PUBLISH_ENABLED", "").lower() == "true"
        else "private"
    )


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
        "privacy_status": _upload_privacy_status(),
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
                result["videos"][format_name] = {
                    "storage_uri": f"gs://{bucket_name}/{object_name}",
                    "youtube_video_id": video_id,
                    "youtube_url": f"https://youtu.be/{video_id}",
                    "privacy_status": result["privacy_status"],
                }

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
