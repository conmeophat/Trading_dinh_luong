import json

import numpy as np
import pandas as pd
import pytest

from quant_okx import _rust_engine
from quant_okx.probability_engine import (
    benner_cycle_context,
    classify_wyckoff_context,
    forecast_from_candles,
)


def candles(count=220, drift=0.0005):
    returns = np.full(count, drift)
    close = 100 * np.exp(np.cumsum(returns))
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=count, freq="4h", tz="UTC"),
        "open": close,
        "high": close * 1.005,
        "low": close * 0.995,
        "close": close,
        "volume": np.linspace(1000, 1500, count),
    })


def test_forecast_returns_probabilities_and_quantiles():
    result = forecast_from_candles(candles(), "BTC-USDT", "4H", simulations=1000, seed=7)
    assert result["calibration"]["status"] == "NOT_CALIBRATED"
    assert result["instrument"] == "BTC-USDT"
    assert set(result["horizons"]) == {"1d", "7d", "30d", "90d"}
    for horizon in result["horizons"].values():
        summary = horizon["ensemble"]
        assert 0 < summary["probability_up"] < 1
        assert 0 < summary["probability_down"] < 1
        assert summary["probability_up"] + summary["probability_down"] == pytest.approx(1.0)
        assert summary["price_quantiles_usdt"]["p10"] <= summary["price_quantiles_usdt"]["p50"]
        assert summary["price_quantiles_usdt"]["p50"] <= summary["price_quantiles_usdt"]["p90"]


def test_simulation_limit_is_validated():
    with pytest.raises(ValueError):
        forecast_from_candles(candles(), "BTC-USDT", "4H", simulations=100)


def test_wyckoff_context_is_explicitly_heuristic():
    result = classify_wyckoff_context(candles())
    assert result["role"] == "qualitative_context_only"
    assert "warning" in result


def test_benner_has_zero_weight_in_forecasts():
    result = benner_cycle_context(2026)
    assert result["model_weight_in_engine_probability"] == 0.0
    assert "high_price_sell_timing_annotation" in result["labels"]


def test_fee_adjusted_net_pnl_includes_entry_and_exit_fees():
    payload = {
        "log_returns": [0.0] * 400,
        "current_price": 100.0,
        "simulations": 1000,
        "seed": 7,
        "fee_rate": 0.001,
        "block_length": 2,
        "bars_per_day": 24,
        "horizons_days": [1],
    }
    result = json.loads(
        _rust_engine.probability_forecast_json(json.dumps(payload))
    )
    summary = result["horizons"]["1d"]["ensemble"]
    assert summary["expected_net_return_after_entry_and_exit_fees_pct"] < 0
    assert summary["probability_net_gain_at_least_1_5pct_after_fees"] < 0.01
    assert summary["round_trip_fee_rate_assumption"] == pytest.approx(0.001)


def test_one_day_scalp_screen_requires_high_probability_and_net_expectancy():
    result = forecast_from_candles(
        candles(drift=0.0005), "BTC-USDT", "4H", simulations=1000, seed=7
    )
    gate = result["scalp_gate"]
    assert result["probability_engine"]["engine"] == "rust"
    assert result["probability_engine"]["engine_version"]
    assert gate["horizon"] == "1d"
    assert gate["target_net_return_after_fees_pct"] == 1.5
    assert gate["minimum_probability_screen"] == 0.70
    assert gate["status"] in {
        "WAIT_PROBABILITY_OR_EXPECTED_NET_PNL_TOO_LOW",
        "BLOCKED_BY_MARKET_RISK_GATE",
    }
    assert gate["role"] == "research_screen_only_not_an_order_or_calibrated_probability"


def test_high_volatility_blocks_scalp_screen_even_if_monte_carlo_is_positive():
    frame = candles(drift=0.0005)
    frame["high"] = frame["close"] * 1.10
    frame["low"] = frame["close"] * 0.90
    result = forecast_from_candles(
        frame, "BTC-USDT", "4H", simulations=1000, seed=9
    )
    assert result["rust_quant_context"]["regime"] == "high_volatility"
    assert result["scalp_gate"]["status"] == "BLOCKED_BY_MARKET_RISK_GATE"


def test_scalp_screen_blocks_when_rust_regime_context_is_unavailable(monkeypatch):
    from quant_okx import probability_engine

    def rust_unavailable(*args, **kwargs):
        raise RuntimeError("native market regime unavailable")

    monkeypatch.setattr(probability_engine, "evaluate_portfolio_brain", rust_unavailable)
    result = forecast_from_candles(
        candles(drift=0.001), "BTC-USDT", "4H", simulations=1000, seed=11
    )
    assert result["scalp_gate"]["status"] == "BLOCKED_RUST_MARKET_CONTEXT_UNAVAILABLE"
