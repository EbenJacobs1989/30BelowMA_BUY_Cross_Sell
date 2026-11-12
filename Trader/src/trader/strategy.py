from dataclasses import dataclass
import math
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class SignalSnapshot:
    symbol: str
    timeframe: str
    candle_timestamp: int
    close: float
    moving_average: float | None
    buy_threshold: float | None
    signal: str
    ready: bool
    message: str
    chart: list[dict[str, float | int]]


def timeframe_milliseconds(timeframe: str) -> int:
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000}
    try:
        amount = int(timeframe[:-1])
        unit = timeframe[-1]
        return amount * units[unit]
    except (ValueError, KeyError, IndexError) as error:
        raise ValueError(f"Unsupported candle timeframe: {timeframe}") from error


def analyze_closed_candles(
    symbol: str,
    timeframe: str,
    candles: list[list[Any]],
    ma_period: int,
    drop_pct: float,
) -> SignalSnapshot:
    if len(candles) < ma_period + 5:
        timestamp = int(candles[-1][0]) if candles else 0
        close = float(candles[-1][4]) if candles else 0.0
        return SignalSnapshot(
            symbol, timeframe, timestamp, close, None, None, "WARMUP", False,
            f"Need {ma_period + 5} finalized candles.", [],
        )

    frame = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
    frame = frame.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)
    if len(frame) < ma_period + 5:
        return SignalSnapshot(
            symbol, timeframe, int(frame.iloc[-1]["timestamp"]), float(frame.iloc[-1]["close"]),
            None, None, "DATA_GAP", False, "Not enough unique candles after validation.", [],
        )

    for column in ("timestamp", "close"):
        if not pd.api.types.is_numeric_dtype(frame[column]):
            raise ValueError(f"Candle field {column} is not numeric.")
    if not frame["close"].map(math.isfinite).all() or (frame["close"] <= 0).any():
        raise ValueError("Candle close prices must be positive.")

    interval_ms = timeframe_milliseconds(timeframe)
    timestamps = frame["timestamp"].astype("int64")
    if len(timestamps) > 1 and (timestamps.diff().dropna() != interval_ms).any():
        return SignalSnapshot(
            symbol, timeframe, int(timestamps.iloc[-1]), float(frame.iloc[-1]["close"]),
            None, None, "DATA_GAP", False, "Candle history contains a gap; signal blocked.", [],
        )

    frame["ma"] = frame["close"].ewm(span=ma_period, adjust=False).mean()
    latest = frame.iloc[-1]
    moving_average = float(latest["ma"])
    close = float(latest["close"])
    threshold = moving_average * (1.0 - drop_pct)
    signal = "ENTRY" if close <= threshold else "HOLD"
    chart_rows = frame.tail(96)
    chart = [
        {
            "timestamp": int(row.timestamp),
            "close": float(row.close),
            "ma": float(row.ma),
            "threshold": float(row.ma) * (1.0 - drop_pct),
        }
        for row in chart_rows.itertuples(index=False)
    ]
    return SignalSnapshot(
        symbol, timeframe, int(latest["timestamp"]), close, moving_average,
        threshold, signal, True, "Closed-candle analysis ready.", chart,
    )