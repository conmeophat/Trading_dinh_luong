import numpy as np
import pandas as pd
import pytest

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
    assert result["probability_engine"]["engine"] == "rust"
    assert result["probability_engine"]["algorithm"] == "rust_monte_carlo_ensemble_v2"
    assert set(result["horizons"]) == {"1d", "7d", "30d", "90d"}
    for horizon in result["horizons"].values():
        summary = horizon["ensemble"]
        assert 0 < summary["probability_up"] < 1
        assert 0 < summary["probability_down"] < 1
        assert summary["probability_up"] + summary["probability_down"] == pytest.approx(1.0)
        assert summary["price_quantiles_usdt"]["p10"] <= summary["price_quantiles_usdt"]["p50"]
        assert summary["price_quantiles_usdt"]["p50"] <= summary["price_quantiles_usdt"]["p90"]
        assert summary["expected_absolute_log_return_pct"] >= 0
        assert summary["terminal_log_return_dispersion_pct"] >= 0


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



def test_forecast_blocks_scalp_when_lower_timeframe_confirmation_is_incomplete(monkeypatch):
    from quant_okx import probability_engine

    def neutral_rust_context(*args, **kwargs):
        return {
            "quant": {
                "version": "multi_factor_v1",
                "composite_score": 5.0,
                "action": "HOLD",
                "regime": "range_or_transition",
                "confidence_pct": 70.0,
                "risk_gate": "ALLOW_RESEARCH_ONLY",
                "regime_policy": "SIDEWAYS_RANGE_GRID_ONLY",
            }
        }

    monkeypatch.setattr(probability_engine, "evaluate_portfolio_brain", neutral_rust_context)
    result = forecast_from_candles(
        candles(), "BTC-USDT", "4H", simulations=1000, seed=19,
        intraday_confirmation={
            "status": "PARTIAL",
            "confirmation": "INCOMPLETE_SUPPORTING_DATA",
            "timeframes": {"30S": {"status": "UNAVAILABLE"}},
        },
    )

    assert result["scalp_gate"]["status"] == "BLOCKED_INTRADAY_CONFIRMATION_UNAVAILABLE"
