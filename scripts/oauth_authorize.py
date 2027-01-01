#!/usr/bin/env python3
"""Run the channel owner's YouTube upload OAuth flow and save a local token."""

import argparse
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--client-secrets",
        default="client_secret.json",
        help="OAuth desktop-client JSON downloaded from Google Cloud",
    )
    parser.add_argument("--output", default="token.json")
    args = parser.parse_args()

    flow = InstalledAppFlow.from_client_secrets_file(
        args.client_secrets,
        scopes=YOUTUBE_SCOPES,
    )
    credentials = flow.run_local_server(port=0)
    output = Path(args.output)
    output.write_text(credentials.to_json(), encoding="utf-8")
    output.chmod(0o600)
    print(f"OAuth token saved to {output}. Treat it as a password.")


if __name__ == "__main__":
    main()
