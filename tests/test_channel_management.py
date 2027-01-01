import base64
import json
import os
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from app.youtube import (
    YOUTUBE_SCOPES,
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
    _single_channel,
    update_channel_video,
)


class ChannelManagementTests(unittest.TestCase):
    def test_management_oauth_requests_the_required_channel_and_analytics_scopes(self):
        self.assertEqual(
            set(YOUTUBE_SCOPES),
            {
                "https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube.readonly",
                "https://www.googleapis.com/auth/youtube.force-ssl",
                "https://www.googleapis.com/auth/yt-analytics.readonly",
            },
        )

    def test_oauth_start_creates_a_signed_mobile_consent_url(self):
        client_config = {
            "web": {
                "client_id": "client-id",
                "client_secret": "not-a-real-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [
                    "https://service.example/api/channel/oauth/callback"
                ],
            }
        }
        environment = {
            "YOUTUBE_OAUTH_CLIENT_SECRET_NAME": "youtube-oauth-client",
            "YOUTUBE_OAUTH_STATE_SECRET_NAME": "youtube-oauth-state",
            "YOUTUBE_OAUTH_REDIRECT_URI": (
                "https://service.example/api/channel/oauth/callback"
            ),
        }
        with patch.dict(os.environ, environment), patch(
            "app.youtube._secret_payload",
            side_effect=[
                json.dumps(client_config).encode(),
                b"a" * 32,
            ],
        ):
            url = start_channel_oauth("firebase-user")

        self.assertIn("https://accounts.google.com/o/oauth2/auth?", url)
        self.assertIn("access_type=offline", url)
        self.assertIn("select_account", url)
        self.assertIn("youtube.force-ssl", url)
        self.assertIn("yt-analytics.readonly", url)

    def test_oauth_callback_stores_authorized_user_credentials_in_secret_manager(self):
        payload = {
            "uid": "firebase-user",
            "exp": 4_102_444_800,
            "nonce": "a-unique-one-time-oauth-state-nonce",
        }
        encoded = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode()
        ).decode().rstrip("=")
        state = f"{encoded}.signed"
        client_config = {
            "web": {
                "client_id": "client-id",
                "client_secret": "not-a-real-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }
        flow = unittest.mock.Mock()
        flow.credentials.to_json.return_value = '{"refresh_token":"test"}'
        bucket = unittest.mock.Mock()
        secret_client = unittest.mock.Mock()
        environment = {
            "YOUTUBE_OAUTH_CLIENT_SECRET_NAME": "youtube-oauth-client",
            "YOUTUBE_OAUTH_STATE_SECRET_NAME": "youtube-oauth-state",
            "YOUTUBE_OAUTH_REDIRECT_URI": (
                "https://service.example/api/channel/oauth/callback"
            ),
            "YOUTUBE_OAUTH_SECRET_NAME": "youtube-oauth-json",
            "GOOGLE_CLOUD_PROJECT": "test-project",
            "VIDEO_BUCKET": "private-bucket",
        }
        with patch.dict(os.environ, environment), patch(
            "app.youtube._youtube_state_signature", return_value="signed"
        ), patch(
            "app.youtube._secret_payload",
            return_value=json.dumps(client_config).encode(),
        ), patch(
            "app.youtube.storage.Client"
        ) as storage_client, patch(
            "app.youtube._youtube_flow", return_value=flow
        ), patch(
            "app.youtube.secretmanager.SecretManagerServiceClient",
            return_value=secret_client,
        ):
            storage_client.return_value.bucket.return_value = bucket
            finish_channel_oauth(state, "authorization-code")

        flow.fetch_token.assert_called_once_with(code="authorization-code")
        bucket.blob.assert_called_once_with(
            "automation/oauth-states/a-unique-one-time-oauth-state-nonce.json"
        )
        secret_client.add_secret_version.assert_called_once_with(
            request={
                "parent": "projects/test-project/secrets/youtube-oauth-json",
                "payload": {"data": b'{"refresh_token":"test"}'},
            }
        )

    def test_oauth_callback_rejects_expired_or_replayed_state(self):
        with patch(
            "app.youtube._youtube_state_signature", return_value="signed"
        ), patch("app.youtube.storage.Client") as storage_client:
            with self.assertRaisesRegex(ValueError, "expired"):
                payload = {
                    "uid": "firebase-user",
                    "exp": 1,
                    "nonce": "a-unique-one-time-oauth-state-nonce",
                }
                encoded = base64.urlsafe_b64encode(
                    json.dumps(payload, separators=(",", ":")).encode()
                ).decode().rstrip("=")
                finish_channel_oauth(f"{encoded}.signed", "code")
        storage_client.assert_not_called()

    def test_channel_video_listing_uses_the_owned_uploads_playlist(self):
        youtube = unittest.mock.Mock()
        youtube.channels.return_value.list.return_value.execute.return_value = {
            "items": [
                {
                    "contentDetails": {
                        "relatedPlaylists": {"uploads": "uploads-playlist"}
                    }
                }
            ]
        }
        youtube.playlistItems.return_value.list.return_value.execute.return_value = {
            "items": [{"contentDetails": {"videoId": "video-id"}}],
            "nextPageToken": "next",
        }
        youtube.videos.return_value.list.return_value.execute.return_value = {
            "items": [
                {
                    "id": "video-id",
                    "snippet": {
                        "title": "Title",
                        "description": "Description",
                        "tags": ["education"],
                        "categoryId": "22",
                        "thumbnails": {"medium": {"url": "https://example.com/thumb"}},
                    },
                    "status": {"privacyStatus": "unlisted"},
                    "statistics": {"viewCount": "123"},
                    "contentDetails": {"duration": "PT2M"},
                }
            ]
        }
        with patch("app.youtube.youtube_client", return_value=youtube):
            result = list_channel_videos(page_token="previous")

        self.assertEqual(result["next_page_token"], "next")
        self.assertEqual(result["videos"][0]["view_count"], "123")
        self.assertEqual(
            youtube.playlistItems.return_value.list.call_args.kwargs["pageToken"],
            "previous",
        )

    def test_multiple_channels_are_rejected_instead_of_selecting_the_first(self):
        with self.assertRaisesRegex(YouTubeApiError, "multiple YouTube channels"):
            _single_channel([{"id": "first"}, {"id": "second"}])

    def test_video_update_preserves_category_and_writable_status(self):
        youtube = unittest.mock.Mock()
        youtube.videos.return_value.list.return_value.execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "categoryId": "27",
                        "defaultLanguage": "en",
                    },
                    "status": {
                        "privacyStatus": "unlisted",
                        "license": "youtube",
                        "embeddable": True,
                        "uploadStatus": "processed",
                    },
                }
            ]
        }
        youtube.videos.return_value.update.return_value.execute.return_value = {
            "id": "video-id",
            "snippet": {"title": "Revised"},
            "status": {"privacyStatus": "public"},
        }
        with patch("app.youtube.youtube_client", return_value=youtube):
            result = update_channel_video(
                "video-id",
                "Revised",
                "New description",
                [" education "],
                "public",
            )

        body = youtube.videos.return_value.update.call_args.kwargs["body"]
        self.assertEqual(body["snippet"]["categoryId"], "27")
        self.assertEqual(body["snippet"]["defaultLanguage"], "en")
        self.assertEqual(body["status"]["privacyStatus"], "public")
        self.assertEqual(body["status"]["license"], "youtube")
        self.assertNotIn("uploadStatus", body["status"])
        self.assertEqual(result["privacy_status"], "public")

    def test_video_update_rejects_invalid_metadata(self):
        with patch("app.youtube.youtube_client") as youtube:
            with self.assertRaisesRegex(ValueError, "up to 15"):
                update_channel_video(
                    "video-id",
                    "Title",
                    "",
                    ["tag"] * 16,
                    "public",
                )
        youtube.assert_not_called()

    def test_video_delete_uses_youtube_delete_endpoint(self):
        youtube = unittest.mock.Mock()
        with patch("app.youtube.youtube_client", return_value=youtube):
            delete_channel_video("video-id")
        youtube.videos.return_value.delete.assert_called_once_with(id="video-id")

    def test_comments_can_be_listed_replied_to_and_moderated(self):
        youtube = unittest.mock.Mock()
        youtube.commentThreads.return_value.list.return_value.execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "topLevelComment": {
                            "id": "comment-id",
                            "snippet": {
                                "authorDisplayName": "Viewer",
                                "textDisplay": "Nice video",
                                "likeCount": 2,
                            },
                        },
                        "totalReplyCount": 1,
                    },
                    "replies": {
                        "comments": [
                            {
                                "id": "reply-comment-id",
                                "snippet": {
                                    "authorDisplayName": "Creator",
                                    "textDisplay": "Thank you!",
                                },
                            },
                        ]
                    },
                }
            ],
            "nextPageToken": "older",
        }
        youtube.comments.return_value.insert.return_value.execute.return_value = {
            "id": "reply-id",
            "snippet": {"textDisplay": "Thanks!"},
        }
        with patch("app.youtube.youtube_client", return_value=youtube):
            comments = list_video_comments("video-id")
            reply = reply_to_video_comment("comment-id", "Thanks!")
            moderate_video_comment("comment-id", "heldForReview")

        self.assertEqual(comments["comments"][0]["author"], "Viewer")
        self.assertEqual(comments["next_page_token"], "older")
        self.assertEqual(
            comments["comments"][0]["replies"][0]["text"],
            "Thank you!",
        )
        self.assertEqual(reply["text"], "Thanks!")
        youtube.comments.return_value.setModerationStatus.assert_called_once_with(
            id="comment-id",
            moderationStatus="heldForReview",
        )

    def test_analytics_returns_channel_report_for_selected_period(self):
        youtube_analytics = unittest.mock.Mock()
        youtube_analytics.reports.return_value.query.return_value.execute.return_value = {
            "columnHeaders": [{"name": "day"}, {"name": "views"}],
            "rows": [[date.today().isoformat(), 42]],
        }
        with patch(
            "app.youtube.get_channel_overview",
            return_value={"id": "channel-id", "title": "Channel"},
        ), patch(
            "app.youtube.youtube_analytics_client",
            return_value=youtube_analytics,
        ):
            result = get_channel_analytics(7)

        self.assertEqual(result["rows"][0][1], 42)
        kwargs = youtube_analytics.reports.return_value.query.call_args.kwargs
        self.assertEqual(kwargs["ids"], "channel==MINE")
        self.assertEqual(kwargs["startDate"], (date.today() - timedelta(days=6)).isoformat())
        with self.assertRaisesRegex(ValueError, "7, 28, or 90"):
            get_channel_analytics(30)

    def test_reply_and_moderation_reject_invalid_user_actions(self):
        with patch("app.youtube.youtube_client") as youtube:
            with self.assertRaisesRegex(ValueError, "Reply must contain"):
                reply_to_video_comment("comment-id", " ")
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                moderate_video_comment("comment-id", "delete-all")
        youtube.assert_not_called()


if __name__ == "__main__":
    unittest.main()
