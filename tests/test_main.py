import unittest

from pydantic import ValidationError

from app.main import Candle, VideoManifest


class ManifestValidationTests(unittest.TestCase):
    def test_candles_reject_non_finite_prices(self):
        candle = {
            "timestamp": "2026-01-01",
            "open": 100,
            "high": 105,
            "low": 95,
            "close": 101,
        }
        for invalid_price in (float("inf"), float("-inf"), float("nan")):
            with self.subTest(price=invalid_price):
                with self.assertRaises(ValidationError):
                    Candle.model_validate({**candle, "open": invalid_price})

    def test_manifest_rejects_youtube_tags_over_api_limits(self):
        manifest = {
            "title": "Reviewed video",
            "symbol": "DEMO",
            "candles": [
                {
                    "timestamp": f"2026-01-0{index}",
                    "open": 100,
                    "high": 105,
                    "low": 95,
                    "close": 101,
                }
                for index in range(1, 6)
            ],
        }
        with self.assertRaises(ValidationError):
            VideoManifest.model_validate(
                {**manifest, "tags": ["tag"] * 16}
            )
        with self.assertRaises(ValidationError):
            VideoManifest.model_validate(
                {**manifest, "tags": ["x" * 501]}
            )

    def test_manifest_trims_whitespace_from_youtube_tags(self):
        manifest = {
            "title": "Reviewed video",
            "symbol": "DEMO",
            "candles": [
                {
                    "timestamp": f"2026-01-0{index}",
                    "open": 100,
                    "high": 105,
                    "low": 95,
                    "close": 101,
                }
                for index in range(1, 6)
            ],
            "tags": ["  finance  ", "education"],
        }
        validated = VideoManifest.model_validate(manifest)
        self.assertEqual(validated.tags, ["finance", "education"])


if __name__ == "__main__":
    unittest.main()
