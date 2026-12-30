from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException
from google.cloud import storage
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles

from app.auth import require_firebase_user, require_scheduler_identity
from app.market import analyze_market
from app.render import render_videos
from app.youtube import upload_private_video

app = FastAPI(title="YouTube Market Video Automation", version="0.1.0")


class RunRequest(BaseModel):
    manifest_uri: str


class Candle(BaseModel):
    timestamp: str
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)


class VideoManifest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    symbol: str = Field(min_length=1, max_length=30)
    candles: list[Candle] = Field(min_length=5, max_length=500)
    description: str = ""
    tags: list[str] = Field(default_factory=list, max_length=20)
    upload_to_youtube: bool = False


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
    return {"firebase": config}


@app.get("/api/me")
def current_user(user: dict[str, Any] = Depends(require_firebase_user)) -> dict[str, str]:
    return {"email": str(user["email"])}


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
