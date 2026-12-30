from __future__ import annotations

import json
import os
from pathlib import Path

from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube.upload"


def upload_private_video(path: Path, title: str, description: str, tags: list[str]) -> str:
    project_id = os.environ["GOOGLE_CLOUD_PROJECT"]
    secret_name = os.environ["YOUTUBE_OAUTH_SECRET_NAME"]
    secret_path = (
        f"projects/{project_id}/secrets/{secret_name}/versions/latest"
    )
    secret_client = secretmanager.SecretManagerServiceClient()
    payload = secret_client.access_secret_version(
        request={"name": secret_path}
    ).payload.data.decode("utf-8")
    credential_data = json.loads(payload)
    credentials = Credentials.from_authorized_user_info(
        credential_data,
        scopes=[YOUTUBE_SCOPE],
    )

    youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags[:20],
                "categoryId": "27",
            },
            "status": {
                "privacyStatus": "private",
                "selfDeclaredMadeForKids": False,
            },
        },
        media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True),
    )
    response = request.execute()
    return str(response["id"])
