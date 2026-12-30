import unittest

from app.market import analyze_market


class AnalyzeMarketTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "symbol": "demo",
            "candles": [
                {
                    "timestamp": f"2026-01-0{index}",
                    "open": close,
                    "high": close + 1,
                    "low": close - 1,
                    "close": close,
                }
                for index, close in enumerate((100, 101, 102, 103, 105), start=1)
            ],
        }

    def test_computes_change_and_educational_narration(self):
        summary = analyze_market(self.manifest)
        self.assertEqual(summary.symbol, "DEMO")
        self.assertAlmostEqual(summary.change_percent, 5.0)
        self.assertEqual(summary.direction, "higher")
        self.assertIn("financial advice", summary.narration)

    def test_rejects_invalid_ohlc(self):
        self.manifest["candles"][0]["high"] = 99
        with self.assertRaisesRegex(ValueError, "inconsistent high/low"):
            analyze_market(self.manifest)

    def test_rejects_out_of_order_candles(self):
        self.manifest["candles"][1]["timestamp"] = "2025-12-31"
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            analyze_market(self.manifest)

    def test_accepts_intraday_candles(self):
        for index, candle in enumerate(self.manifest["candles"]):
            candle["timestamp"] = f"2026-01-01T0{index}:00:00Z"
        summary = analyze_market(self.manifest)
        self.assertEqual(len(summary.closes), 5)


if __name__ == "__main__":
    unittest.main()
