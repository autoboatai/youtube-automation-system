import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from google.api_core.exceptions import PreconditionFailed

from app.automation import (
    _claim_daily_run,
    _upload_privacy_status,
    run_daily_automation,
)
from app.content_render import MAX_TTS_CHARS, _split_text
from app.trending import _validate_script, discover_trends


class TrendingScriptTests(unittest.TestCase):
    def _script(self):
        words = ("Original educational narration. " * 900).split()
        long_text = " ".join(words[:2700])
        chapter_words = long_text.split()
        chapters = [
            {
                "heading": f"Chapter {index + 1}",
                "narration": " ".join(chapter_words[index * 450:(index + 1) * 450]),
            }
            for index in range(6)
        ]
        return {
            "topic": "A broad topic",
            "long_title": "Long title",
            "short_title": "Short title",
            "description": "Description",
            "tags": ["education"],
            "long_chapters": chapters,
            "short_narration": " ".join(["Short"] * 85),
        }

    def test_accepts_long_and_short_script_lengths(self):
        script = self._script()
        _validate_script(script)
        self.assertEqual(len(script["long_chapters"]), 6)

    def test_rejects_short_script_that_is_too_short(self):
        script = self._script()
        script["short_narration"] = "Too short"
        with self.assertRaisesRegex(ValueError, "45-second length"):
            _validate_script(script)

    def test_speech_chunks_respect_text_limit(self):
        text = "This is a sentence. " * 300
        chunks = _split_text(text)
        self.assertTrue(chunks)
        self.assertTrue(all(len(chunk) <= MAX_TTS_CHARS for chunk in chunks))
        self.assertEqual(" ".join(chunks).replace("  ", " "), text.strip())

    def test_trends_are_ranked_by_recent_view_velocity(self):
        now = datetime.now(timezone.utc)
        youtube = unittest.mock.Mock()
        youtube.videos.return_value.list.return_value.execute.return_value = {
            "items": [
                {
                    "id": "older",
                    "snippet": {
                        "title": "Older high view",
                        "publishedAt": (now - timedelta(days=1)).isoformat(),
                    },
                    "statistics": {"viewCount": "100000"},
                },
                {
                    "id": "newer",
                    "snippet": {
                        "title": "New high velocity",
                        "publishedAt": (now - timedelta(minutes=1)).isoformat(),
                    },
                    "statistics": {"viewCount": "5000"},
                },
            ]
        }
        with patch("app.trending.youtube_client", return_value=youtube):
            trends = discover_trends("IN")
        self.assertEqual(trends[0]["video_id"], "newer")
        call_kwargs = youtube.videos.return_value.list.call_args.kwargs
        self.assertEqual(call_kwargs["chart"], "mostPopular")
        self.assertEqual(call_kwargs["regionCode"], "IN")


class PublicPublishingGateTests(unittest.TestCase):
    def test_public_automation_is_disabled_unless_explicitly_enabled(self):
        with patch.dict(os.environ, {"AUTO_PUBLISH_ENABLED": "false"}):
            with self.assertRaisesRegex(RuntimeError, "disabled"):
                run_daily_automation()

    def test_public_uploads_require_a_separate_explicit_flag(self):
        with patch.dict(os.environ, {"PUBLIC_PUBLISH_ENABLED": "false"}):
            self.assertEqual(_upload_privacy_status(), "private")
        with patch.dict(os.environ, {"PUBLIC_PUBLISH_ENABLED": "true"}):
            self.assertEqual(_upload_privacy_status(), "public")

    def test_daily_pipeline_uploads_one_video_of_each_format_with_selected_privacy(self):
        script = TrendingScriptTests()._script()
        trends = [{
            "title": "Popular topic",
            "url": "https://youtube.com/watch?v=example",
            "views": 12345,
        }]
        bucket = unittest.mock.Mock()
        storage_client = unittest.mock.Mock()
        storage_client.bucket.return_value = bucket

        def render(_script, _language, output_dir):
            paths = {}
            for name in ("long", "short"):
                path = Path(output_dir) / f"{name}.mp4"
                path.write_bytes(b"video")
                paths[name] = path
            return paths

        environment = {
            "AUTO_PUBLISH_ENABLED": "true",
            "PUBLIC_PUBLISH_ENABLED": "false",
            "VIDEO_BUCKET": "private-bucket",
        }
        with patch.dict(os.environ, environment), patch(
            "app.automation.storage.Client", return_value=storage_client
        ), patch("app.automation.discover_trends", return_value=trends), patch(
            "app.automation.generate_video_script", return_value=script
        ), patch("app.automation.render_trending_videos", side_effect=render), patch(
            "app.automation.upload_private_video",
            side_effect=["long-id", "short-id"],
        ) as upload:
            result = run_daily_automation("en", "IN")

        self.assertEqual(set(result["videos"]), {"long", "short"})
        self.assertEqual(result["privacy_status"], "private")
        self.assertEqual(upload.call_count, 2)
        self.assertTrue(
            all(call.kwargs["privacy_status"] == "private" for call in upload.call_args_list)
        )
        self.assertTrue(
            all(
                video["privacy_status"] == "private"
                for video in result["videos"].values()
            )
        )
        bucket.blob.assert_any_call(
            f"automation/results/{datetime.now(timezone.utc).date().isoformat()}.json"
        )

    def test_daily_lock_prevents_a_second_run(self):
        blob = unittest.mock.Mock()
        blob.upload_from_string.side_effect = PreconditionFailed("already exists")
        bucket = unittest.mock.Mock()
        bucket.blob.return_value = blob
        with self.assertRaisesRegex(ValueError, "already claimed"):
            _claim_daily_run(bucket, "2026-12-30", "en", "IN")
        blob.upload_from_string.assert_called_once()


if __name__ == "__main__":
    unittest.main()
