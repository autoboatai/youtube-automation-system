from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request
from fastapi.responses import JSONResponse
from google.cloud import storage
from pydantic import BaseModel, Field, field_validator
from fastapi.staticfiles import StaticFiles
from starlette.responses import RedirectResponse

from app.auth import require_firebase_user, require_scheduler_identity
from app.automation import publish_scheduled_video, run_daily_automation
from app.market import analyze_market
from app.render import render_videos
from app.youtube import (
    YouTubeApiError,
    delete_channel_video,
    finish_channel_oauth,
    get_channel_analytics,
    get_channel_overview,
    list_channel_videos,
    list_video_comments,
    moderate_video_comment,
    reply_to_video_comment,
    start_channel_oauth,
    update_channel_video,
    upload_private_video,
)

app = FastAPI(title="YouTube Market Video Automation", version="0.1.0")


@app.exception_handler(YouTubeApiError)
async def youtube_api_error_handler(
    _request: Request,
    exc: YouTubeApiError,
) -> JSONResponse:
    status_code = exc.status_code if 400 <= exc.status_code < 500 else 502
    return JSONResponse(status_code=status_code, content={"detail": str(exc)})


class RunRequest(BaseModel):
    manifest_uri: str


class TrendingRunRequest(BaseModel):
    language: str = Field(default="en", pattern="^(en|hi)$")
    region_code: str = Field(default="IN", min_length=2, max_length=2)
    category_id: str | None = Field(default=None, pattern="^[0-9]+$")


class PublishVideoRequest(BaseModel):
    video_id: str = Field(min_length=6, max_length=20, pattern="^[A-Za-z0-9_-]+$")


class ChannelVideoUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=5000)
    tags: list[str] = Field(max_length=15)
    privacy_status: str = Field(pattern="^(private|unlisted|public)$")

    @field_validator("title")
    @classmethod
    def normalize_title(cls, title: str) -> str:
        title = title.strip()
        if not title:
            raise ValueError("Title must contain 1-100 characters")
        return title

    @field_validator("tags")
    @classmethod
    def validate_youtube_tags(cls, tags: list[str]) -> list[str]:
        normalized = [tag.strip() for tag in tags]
        if any(not tag for tag in normalized):
            raise ValueError("tags must not contain empty values")
        total_length = sum(map(len, normalized)) + max(0, len(normalized) - 1)
        if total_length > 500:
            raise ValueError("YouTube tags must total no more than 500 characters")
        return normalized


class CommentReplyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


class CommentModerationRequest(BaseModel):
    action: str = Field(pattern="^(published|heldForReview|rejected)$")


class Candle(BaseModel):
    timestamp: str
    open: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)
    low: float = Field(gt=0, allow_inf_nan=False)
    close: float = Field(gt=0, allow_inf_nan=False)


class VideoManifest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    symbol: str = Field(min_length=1, max_length=30)
    candles: list[Candle] = Field(min_length=5, max_length=500)
    description: str = ""
    tags: list[str] = Field(default_factory=list, max_length=15)
    upload_to_youtube: bool = False

    @field_validator("tags")
    @classmethod
    def validate_youtube_tags(cls, tags: list[str]) -> list[str]:
        normalized = [tag.strip() for tag in tags]
        if any(not tag for tag in normalized):
            raise ValueError("tags must not contain empty values")
        total_length = sum(map(len, normalized)) + max(0, len(normalized) - 1)
        if total_length > 500:
            raise ValueError("YouTube tags must total no more than 500 characters")
        return normalized


def _read_manifest(uri: str) -> dict[str, Any]:
    parsed = urlparse(uri)
    if parsed.scheme != "gs" or not parsed.netloc or not parsed.path.strip("/"):
        raise ValueError("manifest_uri must be gs://<bucket>/<object>")
    blob = storage.Client().bucket(parsed.netloc).blob(parsed.path.lstrip("/"))
    return json.loads(blob.download_as_bytes())


def _slug(value: str) -> str:
    result = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
    return result[:60] or "video"


def _process(manifest_data: dict[str, Any]) -> dict[str, Any]:
    manifest = VideoManifest.model_validate(manifest_data)
    for index, candle in enumerate(manifest.candles):
        if candle.high < max(candle.open, candle.close, candle.low):
            raise ValueError(f"candle {index} has inconsistent high value")
        if candle.low > min(candle.open, candle.close, candle.high):
            raise ValueError(f"candle {index} has inconsistent low value")

    market_data = manifest.model_dump()
    summary = analyze_market(market_data)
    bucket_name = os.environ["VIDEO_BUCKET"]
    bucket = storage.Client().bucket(bucket_name)
    description = (
        f"{manifest.description}\n\n"
        f"{summary.narration}\n\n"
        "Educational historical-data review only. This is not financial advice."
    ).strip()
    results: dict[str, Any] = {"symbol": summary.symbol, "videos": {}}
    with tempfile.TemporaryDirectory(prefix="youtube-video-") as temporary_directory:
        videos = render_videos(summary, manifest.title, Path(temporary_directory))
        for aspect, path in videos.items():
            object_name = (
                f"videos/{_slug(summary.symbol)}-{_slug(aspect)}-"
                f"{os.urandom(5).hex()}.mp4"
            )
            bucket.blob(object_name).upload_from_filename(path, content_type="video/mp4")
            video_result: dict[str, Any] = {
                "storage_uri": f"gs://{bucket_name}/{object_name}",
                "youtube_video_id": None,
            }
            if manifest.upload_to_youtube:
                video_id = upload_private_video(
                    path,
                    f"{manifest.title} ({'Short' if aspect == 'short' else '16:9'})",
                    description,
                    manifest.tags,
                )
                video_result["youtube_video_id"] = video_id
                video_result["youtube_url"] = f"https://youtu.be/{video_id}"
                video_result["privacy_status"] = "private"
            results["videos"][aspect] = video_result
    return results


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def web_config() -> dict[str, Any]:
    config = {
        "apiKey": os.getenv("FIREBASE_API_KEY"),
        "authDomain": os.getenv("FIREBASE_AUTH_DOMAIN"),
        "projectId": os.getenv("FIREBASE_PROJECT_ID"),
        "appId": os.getenv("FIREBASE_APP_ID"),
    }
    if not all(config.values()):
        raise HTTPException(status_code=503, detail="Mobile sign-in is not configured")
    return {
        "firebase": config,
        "automation": {
            "automation_enabled": os.getenv("AUTO_PUBLISH_ENABLED", "").lower() == "true",
            "public_auto_publish_enabled": (
                os.getenv("AUTO_PUBLISH_ENABLED", "").lower() == "true"
                and os.getenv("PUBLIC_PUBLISH_ENABLED", "").lower() == "true"
            ),
            "default_region": os.getenv("TREND_REGION", "IN").upper(),
            "default_language": os.getenv("TREND_LANGUAGE", "en"),
        },
    }


@app.get("/api/me")
def current_user(user: dict[str, Any] = Depends(require_firebase_user)) -> dict[str, str]:
    return {"email": str(user["email"])}


@app.get("/api/channel")
def channel_overview(
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return get_channel_overview()
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/channel/connect")
def connect_channel(
    user: dict[str, Any] = Depends(require_firebase_user),
) -> JSONResponse:
    try:
        return JSONResponse(
            content={"authorization_url": start_channel_oauth(str(user["uid"]))},
            headers={"Cache-Control": "no-store"},
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=503,
            detail="YouTube channel connection is not configured",
        ) from exc


def _channel_oauth_redirect(result: str) -> RedirectResponse:
    response = RedirectResponse(
        url=f"/?channel_connected={result}",
        status_code=303,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/api/channel/oauth/callback")
def youtube_oauth_callback(
    state: str = Query(min_length=1, max_length=3000),
    code: str | None = Query(default=None, max_length=4096),
    error: str | None = Query(default=None, max_length=200),
) -> RedirectResponse:
    if error or not code:
        return _channel_oauth_redirect("denied")
    try:
        finish_channel_oauth(state, code)
    except ValueError:
        return _channel_oauth_redirect("failed")
    return _channel_oauth_redirect("success")


@app.get("/api/channel/videos")
def channel_videos(
    max_results: int = Query(default=25, ge=1, le=50),
    page_token: str | None = Query(default=None, max_length=500),
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return list_channel_videos(max_results, page_token)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/channel/videos/{video_id}")
def edit_channel_video(
    video_id: Annotated[
        str,
        ApiPath(min_length=6, max_length=20, pattern="^[A-Za-z0-9_-]+$"),
    ],
    request: ChannelVideoUpdateRequest,
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return update_channel_video(
            video_id=video_id,
            title=request.title,
            description=request.description,
            tags=request.tags,
            privacy_status=request.privacy_status,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/channel/videos/{video_id}")
def remove_channel_video(
    video_id: Annotated[
        str,
        ApiPath(min_length=6, max_length=20, pattern="^[A-Za-z0-9_-]+$"),
    ],
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, bool]:
    delete_channel_video(video_id)
    return {"deleted": True}


@app.get("/api/channel/videos/{video_id}/comments")
def channel_video_comments(
    video_id: Annotated[
        str,
        ApiPath(min_length=6, max_length=20, pattern="^[A-Za-z0-9_-]+$"),
    ],
    page_token: str | None = Query(default=None, max_length=500),
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    return list_video_comments(video_id, page_token)


@app.post("/api/channel/comments/{comment_id}/reply")
def add_channel_comment_reply(
    comment_id: Annotated[
        str,
        ApiPath(min_length=6, max_length=200, pattern="^[A-Za-z0-9_-]+$"),
    ],
    request: CommentReplyRequest,
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return reply_to_video_comment(comment_id, request.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/channel/comments/{comment_id}/moderation")
def moderate_channel_comment(
    comment_id: Annotated[
        str,
        ApiPath(min_length=6, max_length=200, pattern="^[A-Za-z0-9_-]+$"),
    ],
    request: CommentModerationRequest,
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, bool]:
    moderate_video_comment(comment_id, request.action)
    return {"updated": True}


@app.get("/api/channel/analytics")
def channel_analytics(
    days: int = Query(default=28),
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return get_channel_analytics(days)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/jobs/run")
def run_job(
    request: RunRequest,
    _scheduler: dict[str, Any] = Depends(require_scheduler_identity),
) -> dict[str, Any]:
    try:
        manifest = _read_manifest(request.manifest_uri)
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return _process(manifest)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/trending/run")
def run_trending_from_mobile(
    request: TrendingRunRequest,
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return run_daily_automation(
            language=request.language,
            region_code=request.region_code,
            category_id=request.category_id,
        )
    except ValueError as exc:
        status_code = 409 if "already claimed" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/trending/latest")
def latest_trending_run(
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    run_date = datetime.now(timezone.utc).date().isoformat()
    bucket = storage.Client().bucket(os.environ["VIDEO_BUCKET"])
    blob = bucket.blob(f"automation/results/{run_date}.json")
    if not blob.exists():
        raise HTTPException(status_code=404, detail="No completed trend run today")
    result = json.loads(blob.download_as_bytes())
    for video in result.get("videos", {}).values():
        video_id = video.get("youtube_video_id")
        if not video_id:
            continue
        marker = bucket.blob(
            f"automation/scheduled-public/published/{video_id}.json"
        )
        if marker.exists():
            published_record = json.loads(marker.download_as_bytes())
            video["privacy_status"] = "public"
            video["published_at"] = published_record.get("published_at")
    if result.get("videos") and all(
        video.get("privacy_status") == "public"
        for video in result["videos"].values()
    ):
        result["privacy_status"] = "public"
    return result


@app.post("/jobs/trending")
def run_scheduled_trending_job(
    request: TrendingRunRequest,
    _scheduler: dict[str, Any] = Depends(require_scheduler_identity),
) -> dict[str, Any]:
    try:
        return run_daily_automation(
            language=request.language,
            region_code=request.region_code,
            category_id=request.category_id,
        )
    except ValueError as exc:
        status_code = 409 if "already claimed" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/jobs/publish-video")
def publish_scheduled_video_job(
    request: PublishVideoRequest,
    _scheduler: dict[str, Any] = Depends(require_scheduler_identity),
) -> dict[str, Any]:
    return publish_scheduled_video(request.video_id)


@app.post("/jobs/render")
def render_job(
    manifest: VideoManifest,
    _user: dict[str, Any] = Depends(require_firebase_user),
) -> dict[str, Any]:
    try:
        return _process(manifest.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


app.mount(
    "/",
    StaticFiles(directory=Path(__file__).resolve().parent.parent / "web", html=True),
    name="web",
)
