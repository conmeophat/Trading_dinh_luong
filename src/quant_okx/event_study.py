"""Descriptive historical event study for Bitcoin halving dates."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

HALVING_DATES = (
    ("2012-11-28", 210_000),
    ("2016-07-09", 420_000),
    ("2020-05-11", 630_000),
    ("2024-04-20", 840_000),
)


def load_ohlcv_csv(path: str) -> pd.DataFrame:
    """Load historical candles from a CSV with timestamp and close columns."""
    frame = pd.read_csv(path)
    required = {"timestamp", "close"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"CSV thiếu cột bắt buộc: {sorted(missing)}")
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    for column in ("high", "low", "volume"):
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["timestamp", "close"])
    frame = frame[frame["close"] > 0]
    frame = frame.sort_values("timestamp").drop_duplicates("timestamp")
    if frame.empty:
        raise ValueError("CSV không có dữ liệu OHLCV hợp lệ.")
    return frame.reset_index(drop=True)


def _price_at_or_before(frame: pd.DataFrame, target: pd.Timestamp) -> float | None:
    eligible = frame.loc[frame["timestamp"] <= target, "close"]
    if eligible.empty:
        return None
    return float(eligible.iloc[-1])


def _price_at_or_after(frame: pd.DataFrame, target: pd.Timestamp) -> float | None:
    eligible = frame.loc[frame["timestamp"] >= target, "close"]
    if eligible.empty:
        return None
    return float(eligible.iloc[0])


def _window_risk(frame: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, base: float) -> dict[str, float | None]:
    window = frame[(frame["timestamp"] >= start) & (frame["timestamp"] <= end)]
    if window.empty or base <= 0:
        return {"max_upside_pct": None, "max_intrawindow_drawdown_pct": None}
    high = pd.to_numeric(window["high"], errors="coerce") if "high" in window else window["close"]
    low = pd.to_numeric(window["low"], errors="coerce") if "low" in window else window["close"]
    max_up = float(high.max() / base - 1) * 100
    min_down = float(low.min() / base - 1) * 100
    return {
        "max_upside_pct": round(max_up, 3),
        "max_intrawindow_drawdown_pct": round(min_down, 3),
    }


def halving_event_study(candles: pd.DataFrame) -> dict[str, Any]:
    """Measure observed price changes around completed BTC halving dates.

    Requires user-supplied or separately downloaded historical BTC daily data.
    It does not interpolate missing price observations and reports unavailable
    horizons as null. Historical events are a very small sample.
    """
    required = {"timestamp", "close"}
    missing = required - set(candles.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    frame = candles.copy()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna(subset=["timestamp", "close"])
    frame = frame[frame["close"] > 0].sort_values("timestamp").drop_duplicates("timestamp")
    frame = frame.reset_index(drop=True)
    horizons = (30, 90, 180, 365)
    results: list[dict[str, Any]] = []

    for date_text, block_height in HALVING_DATES:
        event = pd.Timestamp(datetime.fromisoformat(date_text).replace(tzinfo=timezone.utc))
        base = _price_at_or_before(frame, event)
        pre_base = _price_at_or_before(frame, event - pd.Timedelta(days=30))
        item: dict[str, Any] = {
            "halving_date": date_text,
            "block_height": block_height,
            "event_close": base,
            "pre_30d_return_pct": (
                None if base is None or pre_base is None else round((base / pre_base - 1) * 100, 3)
            ),
            "post_returns_pct": {},
            "post_window_risk": {},
        }
        for horizon in horizons:
            future = _price_at_or_after(frame, event + pd.Timedelta(days=horizon))
            item["post_returns_pct"][str(horizon)] = (
                None if base is None or future is None else round((future / base - 1) * 100, 3)
            )
            if base is not None and future is not None:
                item["post_window_risk"][str(horizon)] = _window_risk(
                    frame, event, event + pd.Timedelta(days=horizon), base
                )
            else:
                item["post_window_risk"][str(horizon)] = {
                    "max_upside_pct": None,
                    "max_intrawindow_drawdown_pct": None,
                }
        results.append(item)

    return {
        "asset": "BTC-USDT",
        "event_count": len(results),
        "available_data_start": str(frame["timestamp"].min()),
        "available_data_end": str(frame["timestamp"].max()),
        "events": results,
        "methodology": (
            "Price return from the last available close at or before the halving date "
            "to the first available close on or after each horizon. No missing data is "
            "interpolated. These four events are a small, non-independent sample."
        ),
    }


def halving_phase_forward_returns(
    candles: pd.DataFrame,
    forward_days: int = 30,
    sample_every_days: int = 30,
) -> dict[str, Any]:
    """Descriptive 30-day forward returns, sampled at spaced intervals by cycle phase."""
    from .halving_cycle import add_halving_features

    if forward_days < 1 or sample_every_days < forward_days:
        raise ValueError("sample_every_days must be >= forward_days >= 1.")
    frame = add_halving_features(candles)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna(subset=["timestamp", "close"]).sort_values("timestamp").reset_index(drop=True)

    if len(frame) <= forward_days:
        return {
            "forward_days": forward_days,
            "sample_every_days": sample_every_days,
            "by_phase": {},
            "note": "Không đủ dữ liệu để tính lợi nhuận kỳ hạn.",
        }

    sampled_positions = range(0, len(frame) - forward_days, sample_every_days)
    rows = []
    for index in sampled_positions:
        current = frame.iloc[index]
        future = frame.iloc[index + forward_days]
        ret = (float(future["close"]) / float(current["close"]) - 1) * 100
        rows.append({"phase": str(current["halving_phase"]), "forward_return_pct": ret})

    sampled = pd.DataFrame(rows)
    summary: dict[str, Any] = {}
    for phase, group in sampled.groupby("phase"):
        returns = group["forward_return_pct"]
        summary[phase] = {
            "observations": int(len(returns)),
            "mean_forward_return_pct": round(float(returns.mean()), 3),
            "median_forward_return_pct": round(float(returns.median()), 3),
            "positive_return_rate_pct": round(float((returns > 0).mean() * 100), 2),
        }

    return {
        "forward_days": forward_days,
        "sample_every_days": sample_every_days,
        "by_phase": summary,
        "note": (
            "Mẫu được lấy cách nhau theo số phiên; đây là thống kê mô tả, không phải "
            "kiểm định nhân quả. Số quan sát ít và các chu kỳ không độc lập."
        ),
    }
