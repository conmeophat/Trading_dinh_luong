from datetime import datetime, timedelta, timezone

import pandas as pd

from quant_okx.indicators import add_indicators


def sample_candles(count: int = 100) -> pd.DataFrame:
    close = [100 + index * 0.5 for index in range(count)]
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * index) for index in range(count)],
        "open": close,
        "high": [value + 1 for value in close],
        "low": [value - 1 for value in close],
        "close": close,
        "volume": [1000] * count,
    })


def test_indicators_add_expected_columns_using_rust():
    result = add_indicators(sample_candles())
    assert {"ema_fast", "ema_slow", "rsi", "atr"}.issubset(result.columns)
    assert pd.notna(result.iloc[-1]["ema_fast"])
    assert pd.notna(result.iloc[-1]["ema_slow"])
    assert 0 <= result.iloc[-1]["rsi"] <= 100
    assert result.iloc[-1]["atr"] > 0


def test_input_frame_is_not_mutated():
    original = sample_candles()
    columns_before = list(original.columns)
    add_indicators(original)
    assert list(original.columns) == columns_before



def test_advanced_indicators_are_calculated_in_rust():
    result = add_indicators(sample_candles(260))
    expected = {
        "ema200", "macd_hist", "adx14", "plus_di14", "minus_di14",
        "volume_ratio20", "obv_flow20", "bb_position20", "structure_score20",
    }
    assert expected.issubset(result.columns)
    assert pd.notna(result.iloc[-1]["ema200"])
    assert pd.notna(result.iloc[-1]["macd_hist"])
    assert pd.notna(result.iloc[-1]["adx14"])
    assert result.iloc[-1]["volume_ratio20"] > 0
