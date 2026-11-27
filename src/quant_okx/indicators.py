"""Technical and statistical indicators used by the baseline strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd


def add_indicators(
    candles: pd.DataFrame,
    fast_period: int = 20,
    slow_period: int = 50,
    rsi_period: int = 14,
    atr_period: int = 14,
) -> pd.DataFrame:
    required = {"high", "low", "close"}
    missing = required - set(candles.columns)
    if missing:
        raise ValueError(f"Missing candle columns: {sorted(missing)}")
    if min(fast_period, slow_period, rsi_period, atr_period) < 2:
        raise ValueError("Indicator periods must be at least 2.")
    if fast_period >= slow_period:
        raise ValueError("fast_period must be smaller than slow_period.")

    frame = candles.copy()
    close = pd.to_numeric(frame["close"], errors="coerce")
    high = pd.to_numeric(frame["high"], errors="coerce")
    low = pd.to_numeric(frame["low"], errors="coerce")

    frame["ema_fast"] = close.ewm(span=fast_period, adjust=False, min_periods=fast_period).mean()
    frame["ema_slow"] = close.ewm(span=slow_period, adjust=False, min_periods=slow_period).mean()

    change = close.diff()
    gains = change.clip(lower=0)
    losses = -change.clip(upper=0)
    avg_gain = gains.ewm(alpha=1 / rsi_period, adjust=False, min_periods=rsi_period).mean()
    avg_loss = losses.ewm(alpha=1 / rsi_period, adjust=False, min_periods=rsi_period).mean()
    relative_strength = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + relative_strength))
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss > 0), 0)
    frame["rsi"] = rsi

    previous_close = close.shift(1)
    true_range = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    frame["atr"] = true_range.ewm(
        alpha=1 / atr_period, adjust=False, min_periods=atr_period
    ).mean()
    return frame
