import pandas as pd

from quant_okx.strategy import evaluate_signal


def test_signal_is_hold_when_indicator_values_are_missing():
    frame = pd.DataFrame([
        {"close": 100.0, "ema_fast": None, "ema_slow": None, "rsi": None, "atr": None},
        {"close": 101.0, "ema_fast": None, "ema_slow": None, "rsi": None, "atr": None},
    ])
    signal = evaluate_signal(frame)
    assert signal.action == "HOLD"


def test_signal_returns_valid_action_with_complete_data():
    frame = pd.DataFrame([
        {"close": 99.0, "ema_fast": 100.0, "ema_slow": 98.0, "rsi": 55.0, "atr": 2.0},
        {"close": 101.0, "ema_fast": 100.0, "ema_slow": 99.0, "rsi": 56.0, "atr": 2.1},
    ])
    signal = evaluate_signal(frame)
    assert signal.action in {"BUY", "SELL", "HOLD"}
    assert signal.close == 101.0
