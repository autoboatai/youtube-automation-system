from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from googleapiclient.errors import HttpError
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import secretmanager
from google.cloud import storage
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from oauthlib.oauth2 import OAuth2Error

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
YOUTUBE_MANAGE_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
YOUTUBE_ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
YOUTUBE_SCOPES = [
    YOUTUBE_UPLOAD_SCOPE,
    YOUTUBE_READ_SCOPE,
    YOUTUBE_MANAGE_SCOPE,
    YOUTUBE_ANALYTICS_SCOPE,
]


def _secret_payload(secret_name: str) -> bytes:
    project_id = os.environ["GOOGLE_CLOUD_PROJECT"]
    secret_path = f"projects/{project_id}/secrets/{secret_name}/versions/latest"
    secret_client = secretmanager.SecretManagerServiceClient()
    return secret_client.access_secret_version(
        request={"name": secret_path}
    ).payload.data


def _youtube_state_signature(encoded_payload: str) -> str:
    state_secret = _secret_payload(
        os.environ["YOUTUBE_OAUTH_STATE_SECRET_NAME"]
    )
    if len(state_secret) < 32:
        raise RuntimeError(
            "YOUTUBE_OAUTH_STATE_SECRET_NAME must reference a secret "
            "with at least 32 bytes"
        )
    return hmac.new(
        state_secret,
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def _youtube_flow(client_config: dict[str, Any], state: str | None = None) -> Flow:
    if "web" not in client_config:
        raise ValueError("YouTube OAuth client must be a Web application client")
    redirect_uri = os.environ["YOUTUBE_OAUTH_REDIRECT_URI"]
    flow = Flow.from_client_config(
        client_config,
        scopes=YOUTUBE_SCOPES,
        state=state,
        redirect_uri=redirect_uri,
    )
    return flow


def start_channel_oauth(user_id: str) -> str:
    if not user_id:
        raise ValueError("Sign in before connecting a YouTube channel")
    client_secret_name = os.environ["YOUTUBE_OAUTH_CLIENT_SECRET_NAME"]
    client_config = json.loads(_secret_payload(client_secret_name))
    payload = {
        "uid": user_id,
        "exp": int(datetime.now(timezone.utc).timestamp()) + 600,
        "nonce": secrets.token_urlsafe(24),
    }
    encoded_payload = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    state = f"{encoded_payload}.{_youtube_state_signature(encoded_payload)}"
    authorization_url, _ = _youtube_flow(client_config, state).authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="select_account consent",
    )
    return authorization_url


def finish_channel_oauth(state: str, code: str) -> None:
    try:
        encoded_payload, signature = state.split(".", 1)
        expected_signature = _youtube_state_signature(encoded_payload)
        if not hmac.compare_digest(signature, expected_signature):
            raise ValueError("Invalid YouTube authorization state")
        padding = "=" * (-len(encoded_payload) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(encoded_payload + padding)
        )
        expiration = int(payload["exp"])
        nonce = str(payload["nonce"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid YouTube authorization state") from exc
    if expiration < int(datetime.now(timezone.utc).timestamp()):
        raise ValueError("YouTube authorization expired; start the connection again")
    if len(nonce) < 16:
        raise ValueError("Invalid YouTube authorization state")

    bucket = storage.Client().bucket(os.environ["VIDEO_BUCKET"])
    state_blob = bucket.blob(f"automation/oauth-states/{nonce}.json")
    try:
        state_blob.upload_from_string(
            json.dumps(
                {
                    "uid": str(payload["uid"]),
                    "used_at": datetime.now(timezone.utc).isoformat(),
                }
            ),
            content_type="application/json",
            if_generation_match=0,
        )
    except PreconditionFailed as exc:
        raise ValueError("YouTube authorization has already been used") from exc

    client_secret_name = os.environ["YOUTUBE_OAUTH_CLIENT_SECRET_NAME"]
    client_config = json.loads(_secret_payload(client_secret_name))
    flow = _youtube_flow(client_config, state)
    try:
        flow.fetch_token(code=code)
    except OAuth2Error as exc:
        raise ValueError(
            "Google rejected the YouTube authorization; reconnect"
        ) from exc
    project_id = os.environ["GOOGLE_CLOUD_PROJECT"]
    token_secret_name = os.environ["YOUTUBE_OAUTH_SECRET_NAME"]
    secretmanager.SecretManagerServiceClient().add_secret_version(
        request={
            "parent": f"projects/{project_id}/secrets/{token_secret_name}",
            "payload": {"data": flow.credentials.to_json().encode("utf-8")},
        }
    )


class YouTubeApiError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        super().__init__(message)


def _youtube_credentials() -> Credentials:
    secret_name = os.getenv("YOUTUBE_OAUTH_SECRET_NAME")
    if not secret_name:
        raise YouTubeApiError(
            503,
            "YouTube channel is not connected; use Connect channel in the Android app",
        )
    try:
        payload = _secret_payload(secret_name).decode("utf-8")
    except NotFound as exc:
        raise YouTubeApiError(
            503,
            "YouTube channel is not connected; use Connect channel in the Android app",
        ) from exc
    return Credentials.from_authorized_user_info(
        json.loads(payload),
        scopes=YOUTUBE_SCOPES,
    )


def _execute(request: Any) -> Any:
    try:
        return request.execute()
    except HttpError as exc:
        status_code = int(getattr(exc.resp, "status", 502))
        try:
            error_body = json.loads(exc.content.decode("utf-8"))
            message = str(error_body.get("error", {}).get("message", ""))
        except (AttributeError, TypeError, ValueError):
            message = ""
        raise YouTubeApiError(
            status_code,
            message or "YouTube API request failed",
        ) from exc


def youtube_client() -> Any:
    return build(
        "youtube",
        "v3",
        credentials=_youtube_credentials(),
        cache_discovery=False,
    )


def youtube_analytics_client() -> Any:
    return build(
        "youtubeAnalytics",
        "v2",
        credentials=_youtube_credentials(),
        cache_discovery=False,
    )


def _single_channel(
    channels: list[dict[str, Any]],
    has_more: bool = False,
) -> dict[str, Any]:
    if not channels:
        raise ValueError("The connected Google account has no YouTube channel")
    if len(channels) > 1 or has_more:
        raise YouTubeApiError(
            409,
            "This Google account has multiple YouTube channels; connect an account "
            "with a single channel to avoid managing the wrong channel",
        )
    return channels[0]


def get_channel_overview() -> dict[str, Any]:
    youtube = youtube_client()
    response = _execute(
        youtube.channels().list(
            part="snippet,statistics,contentDetails",
            mine=True,
            maxResults=50,
        )
    )
    channel = _single_channel(
        response.get("items", []),
        has_more=bool(response.get("nextPageToken")),
    )
    return {
        "id": channel["id"],
        "title": channel.get("snippet", {}).get("title", ""),
        "custom_url": channel.get("snippet", {}).get("customUrl", ""),
        "published_at": channel.get("snippet", {}).get("publishedAt", ""),
        "statistics": channel.get("statistics", {}),
    }


def list_channel_videos(
    max_results: int = 25,
    page_token: str | None = None,
) -> dict[str, Any]:
    youtube = youtube_client()
    channel_response = _execute(
        youtube.channels().list(part="contentDetails", mine=True, maxResults=50)
    )
    channel = _single_channel(
        channel_response.get("items", []),
        has_more=bool(channel_response.get("nextPageToken")),
    )
    uploads_playlist = (
        channel.get("contentDetails", {})
        .get("relatedPlaylists", {})
        .get("uploads")
    )
    if not uploads_playlist:
        raise ValueError("Could not find the channel's uploads playlist")
    playlist_args: dict[str, Any] = {
        "part": "contentDetails",
        "playlistId": uploads_playlist,
        "maxResults": max_results,
    }
    if page_token:
        playlist_args["pageToken"] = page_token
    playlist_response = _execute(youtube.playlistItems().list(**playlist_args))
    video_ids = [
        str(item.get("contentDetails", {}).get("videoId", ""))
        for item in playlist_response.get("items", [])
    ]
    video_ids = [video_id for video_id in video_ids if video_id]
    videos = []
    if video_ids:
        video_response = _execute(
            youtube.videos().list(
                part="snippet,status,statistics,contentDetails",
                id=",".join(video_ids),
            )
        )
        videos = [
            {
                "id": video["id"],
                "title": video.get("snippet", {}).get("title", ""),
                "description": video.get("snippet", {}).get("description", ""),
                "tags": video.get("snippet", {}).get("tags", []),
                "category_id": video.get("snippet", {}).get("categoryId", "22"),
                "default_language": video.get("snippet", {}).get("defaultLanguage", ""),
                "published_at": video.get("snippet", {}).get("publishedAt", ""),
                "thumbnail_url": (
                    video.get("snippet", {}).get("thumbnails", {})
                    .get("medium", {})
                    .get("url", "")
                ),
                "privacy_status": video.get("status", {}).get("privacyStatus", ""),
                "view_count": video.get("statistics", {}).get("viewCount", "0"),
                "like_count": video.get("statistics", {}).get("likeCount", "0"),
                "comment_count": video.get("statistics", {}).get("commentCount", "0"),
                "duration": video.get("contentDetails", {}).get("duration", ""),
            }
            for video in video_response.get("items", [])
        ]
        video_by_id = {video["id"]: video for video in videos}
        videos = [
            video_by_id[video_id]
            for video_id in video_ids
            if video_id in video_by_id
        ]
    return {
        "videos": videos,
        "next_page_token": playlist_response.get("nextPageToken"),
    }


def update_channel_video(
    video_id: str,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str,
) -> dict[str, Any]:
    if privacy_status not in {"private", "unlisted", "public"}:
        raise ValueError("privacy_status must be private, unlisted, or public")
    if not title.strip() or len(title) > 100:
        raise ValueError("Title must contain 1-100 characters")
    if len(description) > 5000:
        raise ValueError("Description must not exceed 5000 characters")
    normalized_tags = [tag.strip() for tag in tags]
    if len(normalized_tags) > 15 or any(not tag for tag in normalized_tags):
        raise ValueError("Provide up to 15 non-empty tags")
    if sum(map(len, normalized_tags)) + max(0, len(normalized_tags) - 1) > 500:
        raise ValueError("YouTube tags must total no more than 500 characters")

    youtube = youtube_client()
    current_response = _execute(
        youtube.videos().list(part="snippet,status", id=video_id)
    )
    items = current_response.get("items", [])
    if not items:
        raise ValueError(f"YouTube video {video_id} was not found")
    current = items[0]
    old_snippet = current.get("snippet", {})
    snippet = {
        "title": title.strip(),
        "description": description,
        "tags": normalized_tags,
        "categoryId": old_snippet.get("categoryId", "22"),
    }
    for field in ("defaultLanguage", "defaultAudioLanguage"):
        if old_snippet.get(field):
            snippet[field] = old_snippet[field]
    current_status = current.get("status", {})
    writable_status_fields = {
        "license",
        "embeddable",
        "publicStatsViewable",
        "selfDeclaredMadeForKids",
        "containsSyntheticMedia",
    }
    status = {
        key: value
        for key, value in current_status.items()
        if key in writable_status_fields
    }
    status["privacyStatus"] = privacy_status
    updated = _execute(
        youtube.videos().update(
            part="snippet,status",
            body={"id": video_id, "snippet": snippet, "status": status},
        )
    )
    return {
        "id": updated.get("id", video_id),
        "title": updated.get("snippet", {}).get("title", title.strip()),
        "privacy_status": updated.get("status", {}).get(
            "privacyStatus", privacy_status
        ),
    }


def delete_channel_video(video_id: str) -> None:
    _execute(youtube_client().videos().delete(id=video_id))


def list_video_comments(
    video_id: str,
    page_token: str | None = None,
) -> dict[str, Any]:
    youtube = youtube_client()
    request_args: dict[str, Any] = {
        "part": "snippet,replies",
        "videoId": video_id,
        "maxResults": 100,
        "order": "time",
        "textFormat": "plainText",
    }
    if page_token:
        request_args["pageToken"] = page_token
    response = _execute(youtube.commentThreads().list(**request_args))
    comments = []
    for thread in response.get("items", []):
        snippet = thread.get("snippet", {})
        top_level = snippet.get("topLevelComment", {})
        comment = top_level.get("snippet", {})
        comments.append(
            {
                "id": top_level.get("id", ""),
                "author": comment.get("authorDisplayName", ""),
                "text": comment.get("textDisplay", ""),
                "published_at": comment.get("publishedAt", ""),
                "like_count": comment.get("likeCount", 0),
                "total_reply_count": snippet.get("totalReplyCount", 0),
                "replies": [
                    {
                        "id": reply.get("id", ""),
                        "author": reply.get("snippet", {}).get(
                            "authorDisplayName", ""
                        ),
                        "text": reply.get("snippet", {}).get("textDisplay", ""),
                        "published_at": reply.get("snippet", {}).get(
                            "publishedAt", ""
                        ),
                    }
                    for reply in thread.get("replies", {}).get("comments", [])
                ],
            }
        )
    return {
        "comments": comments,
        "next_page_token": response.get("nextPageToken"),
    }


def reply_to_video_comment(parent_id: str, text: str) -> dict[str, Any]:
    if not text.strip() or len(text) > 10000:
        raise ValueError("Reply must contain 1-10000 characters")
    response = _execute(
        youtube_client().comments().insert(
            part="snippet",
            body={
                "snippet": {
                    "parentId": parent_id,
                    "textOriginal": text.strip(),
                }
            },
        )
    )
    return {
        "id": response.get("id", ""),
        "text": response.get("snippet", {}).get("textDisplay", text.strip()),
    }


def moderate_video_comment(comment_id: str, action: str) -> None:
    if action not in {"published", "heldForReview", "rejected"}:
        raise ValueError("Unsupported comment moderation action")
    _execute(
        youtube_client().comments().setModerationStatus(
            id=comment_id,
            moderationStatus=action,
        )
    )


def get_channel_analytics(days: int = 28) -> dict[str, Any]:
    if days not in {7, 28, 90}:
        raise ValueError("Analytics range must be 7, 28, or 90 days")
    channel = get_channel_overview()
    end_date = datetime.now(timezone.utc).date()
    start_date = end_date - timedelta(days=days - 1)
    analytics = youtube_analytics_client()
    response = _execute(
        analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics=(
                "views,estimatedMinutesWatched,averageViewDuration,"
                "subscribersGained,subscribersLost"
            ),
            dimensions="day",
            sort="day",
        )
    )
    return {
        "channel": channel,
        "range_days": days,
        "column_headers": response.get("columnHeaders", []),
        "rows": response.get("rows", []),
    }


def upload_private_video(
    path: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "private",
    language_code: str | None = None,
) -> str:
    if privacy_status not in {"private", "unlisted", "public"}:
        raise ValueError("privacy_status must be private, unlisted, or public")
    youtube = youtube_client()
    snippet: dict[str, object] = {
        "title": title[:100],
        "description": description[:5000],
        "tags": tags[:15],
        "categoryId": os.getenv("YOUTUBE_CATEGORY_ID", "22"),
    }
    if language_code:
        snippet["defaultLanguage"] = language_code
        snippet["defaultAudioLanguage"] = language_code
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": snippet,
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        },
        media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True),
    )
    response = _execute(request)
    return str(response["id"])


def publish_unlisted_video(video_id: str) -> None:
    youtube = youtube_client()
    response = _execute(youtube.videos().list(part="status", id=video_id))
    items = response.get("items", [])
    if not items:
        raise ValueError(f"YouTube video {video_id} was not found")

    current_status = items[0].get("status", {})
    if current_status.get("privacyStatus") == "public":
        return
    writable_status_fields = {
        "privacyStatus",
        "license",
        "embeddable",
        "publicStatsViewable",
        "selfDeclaredMadeForKids",
        "containsSyntheticMedia",
    }
    status = {
        key: value
        for key, value in current_status.items()
        if key in writable_status_fields
    }
    status["privacyStatus"] = "public"
    _execute(
        youtube.videos().update(
            part="status",
            body={"id": video_id, "status": status},
        )
    )
