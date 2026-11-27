import pandas as pd

from quant_okx.quant_factors import add_quant_factors, factor_snapshot


def make_candles(count=180):
    close = [100 + index * 0.4 for index in range(count)]
    return pd.DataFrame({
        "timestamp": pd.date_range("2025-01-01", periods=count, freq="4h", tz="UTC"),
        "open": close,
        "high": [value + 1 for value in close],
        "low": [value - 1 for value in close],
        "close": close,
        "volume": [1000 + index for index in range(count)],
    })


def test_quant_factors_add_expected_columns_without_mutating_input():
    source = make_candles()
    enriched = add_quant_factors(source, bars_per_year=365 * 6)
    assert "momentum_20" in enriched.columns
    assert "momentum_60" in enriched.columns
    assert "realized_vol_20_annualized" in enriched.columns
    assert "drawdown_60" in enriched.columns
    assert "trend_alignment" in enriched.columns
    assert "volume_zscore_20" in enriched.columns
    assert "halving_phase" in enriched.columns
    assert "halving_phase" not in source.columns


def test_factor_snapshot_is_descriptive_not_probability():
    factors = add_quant_factors(make_candles(), bars_per_year=365 * 6)
    snapshot = factor_snapshot(factors, "BTC-USDT")
    assert snapshot["instrument"] == "BTC-USDT"
    assert snapshot["descriptive_regime"] in {
        "defensive", "positive_trend_context", "mixed_or_unconfirmed"
    }
    assert "probability" in snapshot["warning"].lower() or "xác suất" in snapshot["warning"].lower()
