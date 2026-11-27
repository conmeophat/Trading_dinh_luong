"""Technical indicators computed by the native Rust engine."""

from __future__ import annotations

import json

import pandas as pd

from . import _rust_engine
from .backtest import _serialize_candles


def add_indicators(
    candles: pd.DataFrame,
    fast_period: int = 20,
    slow_period: int = 50,
    rsi_period: int = 14,
    atr_period: int = 14,
) -> pd.DataFrame:
    """Return a copy with Rust-computed EMA, RSI and ATR columns.

    The production engine currently standardizes these periods at EMA20/EMA50,
    RSI14 and ATR14 so the backtest and signal path use identical parameters.
    """
    if (fast_period, slow_period, rsi_period, atr_period) != (20, 50, 14, 14):
        raise ValueError("Rust engine indicator periods are fixed at EMA20/EMA50, RSI14 and ATR14.")

    frame = candles.copy()
    raw = _rust_engine.indicators_json(_serialize_candles(candles))
    values = json.loads(raw)
    if len(values) != len(frame):
        raise RuntimeError("Rust indicator output length does not match the candle frame.")

    for key, column in (
        ("ema_fast", "ema_fast"),
        ("ema_slow", "ema_slow"),
        ("rsi", "rsi"),
        ("atr", "atr"),
    ):
        frame[column] = pd.to_numeric(
            pd.Series([item[key] for item in values], index=frame.index),
            errors="coerce",
        )
    return frame
