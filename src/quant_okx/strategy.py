"""Strategy signal interface backed by the native Rust engine."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd

from . import _rust_engine
from .backtest import _serialize_candles


@dataclass(frozen=True)
class Signal:
    action: str
    reason: str
    close: float
    rsi: float
    atr: float
    quant_model: dict = field(default_factory=dict)


def evaluate_signal(candles_with_indicators: pd.DataFrame, in_position: bool = False) -> Signal:
    """Evaluate a completed candle series using the Rust strategy implementation."""
    raw = _rust_engine.evaluate_signal_json(
        _serialize_candles(candles_with_indicators),
        bool(in_position),
    )
    value = json.loads(raw)
    return Signal(
        action=value["action"],
        reason=value["reason"],
        close=float(value["close"]),
        rsi=float("nan") if value["rsi"] is None else float(value["rsi"]),
        atr=float("nan") if value["atr"] is None else float(value["atr"]),
        quant_model=value.get("quant_model", {}),
    )


def latest_signal(candles: pd.DataFrame, in_position: bool = False) -> Signal:
    """Compute and return the latest signal through Rust."""
    return evaluate_signal(candles, in_position=in_position)
