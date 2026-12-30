from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class MarketSummary:
    symbol: str
    first_close: float
    latest_close: float
    change_percent: float
    sma: float
    direction: str
    narration: str
    dates: list[str]
    closes: list[float]


def analyze_market(manifest: dict[str, Any]) -> MarketSummary:
    symbol = str(manifest["symbol"]).strip().upper()
    candles = manifest["candles"]
    if not symbol:
        raise ValueError("symbol must not be empty")
    if not isinstance(candles, list) or len(candles) < 5:
        raise ValueError("candles must contain at least 5 OHLC records")

    dates: list[str] = []
    closes: list[float] = []
    previous_timestamp: datetime | None = None
    for index, candle in enumerate(candles):
        try:
            timestamp = str(candle["timestamp"])
            parsed_timestamp = datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            )
            if parsed_timestamp.tzinfo is None:
                parsed_timestamp = parsed_timestamp.replace(tzinfo=timezone.utc)
            parsed_timestamp = parsed_timestamp.astimezone(timezone.utc)
            open_price = float(candle["open"])
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"candle {index} has invalid OHLC data or timestamp") from exc

        if min(open_price, high, low, close) <= 0:
            raise ValueError(f"candle {index} prices must be greater than zero")
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            raise ValueError(f"candle {index} has inconsistent high/low values")
        if previous_timestamp is not None and parsed_timestamp <= previous_timestamp:
            raise ValueError("candle timestamps must be strictly increasing")
        previous_timestamp = parsed_timestamp
        label_format = "%Y-%m-%d" if len(timestamp) == 10 else "%m-%d %H:%M"
        dates.append(parsed_timestamp.strftime(label_format))
        closes.append(close)

    first_close = closes[0]
    latest_close = closes[-1]
    change_percent = (latest_close / first_close - 1) * 100
    direction = "higher" if change_percent > 1 else "lower" if change_percent < -1 else "roughly unchanged"
    sma = sum(closes[-min(20, len(closes)):]) / min(20, len(closes))
    narration = (
        f"Here is an educational chart review of {symbol}. "
        f"Across the supplied data, the closing price moved from {first_close:.2f} "
        f"to {latest_close:.2f}, which is {abs(change_percent):.2f} percent {direction}. "
        f"The average of the latest {min(20, len(closes))} closing prices is {sma:.2f}. "
        "These observations describe historical data only. They are not a forecast, "
        "a recommendation, or financial advice. Always verify the data and consider "
        "your own circumstances before making financial decisions."
    )
    return MarketSummary(
        symbol=symbol,
        first_close=first_close,
        latest_close=latest_close,
        change_percent=change_percent,
        sma=sma,
        direction=direction,
        narration=narration,
        dates=dates,
        closes=closes,
    )
