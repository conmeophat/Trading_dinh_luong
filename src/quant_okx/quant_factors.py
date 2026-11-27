"""Transparent quant diagnostics; these features do not create trading orders."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from .halving_cycle import add_halving_features


def add_quant_factors(
    candles: pd.DataFrame,
    bars_per_year: float = 365.0,
    momentum_lookback: int = 20,
    volatility_lookback: int = 20,
    drawdown_lookback: int = 60,
    volume_lookback: int = 20,
) -> pd.DataFrame:
    """Add point-in-time price/volume factors and BTC halving context.

    Annualized realized volatility is descriptive and depends on the supplied
    bar frequency. For 1D use 365, 4H use 365*6, and 1H use 365*24.
    """
    required = {"timestamp", "high", "low", "close"}
    missing = required - set(candles.columns)
    if missing:
        raise ValueError(f"Missing required candle columns: {sorted(missing)}")
    if bars_per_year <= 0:
        raise ValueError("bars_per_year must be positive.")
    if min(momentum_lookback, volatility_lookback, drawdown_lookback, volume_lookback) < 2:
        raise ValueError("Factor lookbacks must be at least 2.")

    frame = candles.copy()
    close = pd.to_numeric(frame["close"], errors="coerce")
    high = pd.to_numeric(frame["high"], errors="coerce")
    low = pd.to_numeric(frame["low"], errors="coerce")
    if close.isna().any() or (close <= 0).any():
        raise ValueError("Close prices must be positive numeric values.")

    if "halving_phase" not in frame.columns:
        frame = add_halving_features(frame)

    frame["return_1bar"] = close.pct_change()
    frame[f"momentum_{momentum_lookback}"] = close.pct_change(momentum_lookback)
    frame[f"momentum_{momentum_lookback * 3}"] = close.pct_change(momentum_lookback * 3)

    log_returns = np.log(close).diff()
    realized = log_returns.rolling(volatility_lookback, min_periods=volatility_lookback).std()
    frame[f"realized_vol_{volatility_lookback}_annualized"] = realized * math.sqrt(bars_per_year)

    rolling_high = high.rolling(drawdown_lookback, min_periods=drawdown_lookback).max()
    frame[f"drawdown_{drawdown_lookback}"] = close / rolling_high - 1.0

    ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
    ema_slow = close.ewm(span=50, adjust=False, min_periods=50).mean()
    frame["ema20"] = ema_fast
    frame["ema50"] = ema_slow
    frame["trend_strength_pct"] = close / ema_slow - 1.0
    frame["trend_alignment"] = np.select(
        [(close > ema_fast) & (ema_fast > ema_slow),
         (close < ema_fast) & (ema_fast < ema_slow)],
        [1, -1],
        default=0,
    )

    if "volume" in frame.columns:
        volume = pd.to_numeric(frame["volume"], errors="coerce")
        volume_mean = volume.rolling(volume_lookback, min_periods=volume_lookback).mean()
        volume_std = volume.rolling(volume_lookback, min_periods=volume_lookback).std()
        frame[f"volume_zscore_{volume_lookback}"] = (
            (volume - volume_mean) / volume_std.replace(0, np.nan)
        )
    else:
        frame[f"volume_zscore_{volume_lookback}"] = np.nan

    return frame


def factor_snapshot(factors: pd.DataFrame, instrument: str) -> dict[str, Any]:
    """Summarize the latest factor row without claiming predictive probability."""
    if factors.empty:
        raise ValueError("Cannot summarize an empty factor frame.")
    row = factors.iloc[-1]

    def finite(column: str) -> float | None:
        value = row.get(column)
        if value is None or pd.isna(value):
            return None
        number = float(value)
        return number if math.isfinite(number) else None

    momentum_20 = finite("momentum_20")
    drawdown_60 = finite("drawdown_60")
    vol_20 = finite("realized_vol_20_annualized")
    trend_alignment = finite("trend_alignment")
    trend_strength = finite("trend_strength_pct")

    if trend_alignment == -1 or (drawdown_60 is not None and drawdown_60 <= -0.15):
        regime = "defensive"
    elif trend_alignment == 1 and momentum_20 is not None and momentum_20 > 0:
        regime = "positive_trend_context"
    else:
        regime = "mixed_or_unconfirmed"

    return {
        "instrument": instrument.upper(),
        "as_of": str(row.get("timestamp")),
        "halving_phase": str(row.get("halving_phase", "unknown")),
        "halving_days_since": finite("halving_days_since"),
        "halving_cycle_progress_pct": finite("halving_cycle_progress_pct"),
        "momentum_20_bars_pct": None if momentum_20 is None else round(momentum_20 * 100, 3),
        "momentum_60_bars_pct": (
            None if finite("momentum_60") is None else round(finite("momentum_60") * 100, 3)
        ),
        "realized_vol_20_annualized_pct": None if vol_20 is None else round(vol_20 * 100, 3),
        "drawdown_60_bars_pct": None if drawdown_60 is None else round(drawdown_60 * 100, 3),
        "trend_strength_vs_ema50_pct": (
            None if trend_strength is None else round(trend_strength * 100, 3)
        ),
        "trend_alignment": None if trend_alignment is None else int(trend_alignment),
        "volume_zscore_20": finite("volume_zscore_20"),
        "descriptive_regime": regime,
        "warning": "Mô tả trạng thái dữ liệu, không phải xác suất sinh lời hay tín hiệu mua/bán.",
    }
