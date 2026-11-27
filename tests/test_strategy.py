from datetime import datetime, timedelta, timezone

import pandas as pd

from quant_okx.strategy import evaluate_signal, latest_signal


def make_candles():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    close = [100.0 + ((index % 6) - 2.5) * 0.15 for index in range(80)]
    return pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * index) for index in range(len(close))],
        "open": close,
        "high": [value + 0.7 for value in close],
        "low": [value - 0.7 for value in close],
        "close": close,
        "volume": [1000.0] * len(close),
    })


def test_signal_returns_valid_action_from_native_rust_engine():
    signal = latest_signal(make_candles())
    assert signal.action in {"BUY", "SELL", "HOLD"}
    assert signal.close > 0


def test_in_position_signal_is_also_computed_by_rust():
    signal = evaluate_signal(make_candles(), in_position=True)
    assert signal.action in {"SELL", "HOLD"}
    assert signal.close > 0



def test_strategy_object_exposes_rust_model_diagnostics():
    signal = latest_signal(make_candles())
    assert isinstance(signal.quant_model, dict)
    assert signal.quant_model["version"] == "multi_factor_v1"
    assert -100 <= signal.quant_model["composite_score"] <= 100
    assert 0 <= signal.quant_model["confidence_pct"] <= 100
