from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd
import pytest

from quant_okx.backtest import (
    analyze_with_rust,
    exit_is_allowed,
    minimum_exit_price,
    run_backtest,
    _serialize_candles,
    rust_engine_version,
)
from quant_okx.config import Settings


def make_candles(count=80):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        price = 100.0
        rows.append({
            "timestamp": start + timedelta(hours=4 * index),
            "open": price,
            "high": price + 0.5,
            "low": price - 0.5,
            "close": price,
            "volume": 1000.0,
        })
    return pd.DataFrame(rows)


def test_native_engine_is_rust_and_returns_expected_schema():
    candles = make_candles()
    report = analyze_with_rust(candles, initial_cash=250.0)
    assert report["engine"] == "rust"
    assert report["engine_version"] == rust_engine_version()
    assert report["signal"]["action"] == "HOLD"
    assert report["backtest"]["initial_cash"] == 250.0
    assert report["backtest"]["closed_trades"] == 0


def test_backtest_returns_flat_result_with_too_few_candles():
    result = run_backtest(make_candles(30), initial_cash=250.0)
    assert result.initial_cash == 250.0
    assert result.final_equity == 250.0
    assert result.closed_trades == 0
    assert result.open_position is None
    assert result.engine == "rust"


def test_blocks_exact_tiny_loss_of_about_minus_0000001_percent():
    entry_cost = Decimal("100.1")
    target_pnl = entry_cost * Decimal("-0.000001") / Decimal("100")
    exit_price = (entry_cost + target_pnl) / Decimal("0.999")

    allowed, net_pnl, net_return = exit_is_allowed(
        quantity=Decimal("1"),
        entry_price=Decimal("100"),
        entry_fee=Decimal("0.1"),
        exit_price=exit_price,
        fee_rate=Decimal("0.001"),
        min_net_profit_pct=Decimal("1.5"),
    )
    assert net_pnl < 0
    assert abs(net_return - Decimal("-0.000001")) < Decimal("0.000000000001")
    assert allowed is False


def test_positive_but_below_1_5_percent_is_blocked():
    allowed, net_pnl, net_return = exit_is_allowed(
        quantity=1,
        entry_price=100,
        entry_fee=0.1,
        exit_price=100.25,
        fee_rate=0.001,
        min_net_profit_pct=1.5,
    )
    assert net_pnl > 0
    assert Decimal("0") < net_return < Decimal("1.5")
    assert allowed is False


def test_minimum_exit_price_clears_the_net_profit_hurdle_after_fees():
    target = minimum_exit_price(
        quantity=1,
        entry_price=100,
        entry_fee=0.1,
        fee_rate=0.001,
        min_net_profit_pct=1.5,
    )
    allowed, net_pnl, net_return = exit_is_allowed(
        quantity=1,
        entry_price=100,
        entry_fee=0.1,
        exit_price=target,
        fee_rate=0.001,
        min_net_profit_pct=1.5,
    )
    assert allowed
    assert net_pnl > 0
    assert net_return >= Decimal("1.5")


def test_config_rejects_daily_or_sell_targets_below_1_5_percent():
    with pytest.raises(ValueError):
        Settings(min_net_profit_pct=1.499).validate()
    with pytest.raises(ValueError):
        Settings(daily_return_target_pct=1.499).validate()


def test_no_trade_is_forced_to_meet_daily_target():
    result = run_backtest(make_candles(), initial_cash=1000.0)
    assert result.daily_return_target_pct == 1.5
    assert result.daily_target_days_met <= result.daily_observation_days
    assert result.closed_trades == 0
    assert result.open_position is None


def test_engine_rejects_invalid_profit_floor():
    with pytest.raises(ValueError):
        analyze_with_rust(make_candles(), min_net_profit_pct=1.49)



def test_native_report_contains_multi_factor_model_diagnostics():
    report = analyze_with_rust(make_candles(260), initial_cash=250.0)
    signal = report["signal"]
    model = signal["quant_model"]

    assert model["version"] == "multi_factor_v1"
    assert -100 <= model["composite_score"] <= 100
    assert 0 <= model["confidence_pct"] <= 100
    assert model["regime"] in {
        "bull_trend", "bear_trend", "range_or_transition",
        "high_volatility", "warming_up_or_range",
    }
    assert set(model["factors"]) == {
        "trend", "momentum", "trend_strength", "volume_flow",
        "volatility_regime", "market_structure",
    }
    assert signal["action"] in {"BUY", "SELL", "HOLD"}



def test_backtest_reports_marked_to_market_sharpe_sortino_and_volatility_fields():
    report = analyze_with_rust(make_candles(120), initial_cash=1000.0)
    metrics = report["backtest"]
    assert "daily_volatility_pct" in metrics
    assert "risk_exit_count" in metrics
    assert metrics["risk_exit_count"] >= 0
    assert "annualized_sharpe_ratio" in metrics
    assert "annualized_sortino_ratio" in metrics
    if metrics["annualized_sharpe_ratio"] is not None:
        assert abs(metrics["annualized_sharpe_ratio"]) < 1e9


def test_daily_target_escalates_after_each_miss_and_reports_weekly_goal():
    report = analyze_with_rust(make_candles(120), initial_cash=1000.0)
    metrics = report["backtest"]

    daily = metrics["daily_performance"]
    assert len(daily) >= 4
    assert [item["daily_target_pct"] for item in daily[:4]] == pytest.approx([
        1.5, 2.0, 2.5, 3.0
    ])
    assert all(item["target_met"] is False for item in daily[:4])
    assert metrics["weekly_return_target_pct"] == 20.0
    assert metrics["report_timezone"] == "Asia/Ho_Chi_Minh"
    assert metrics["assumed_additional_latency_ms"] == 0


def test_rust_backtest_serializes_trade_timestamps_in_vietnam_timezone():
    serialized = _serialize_candles(make_candles(2))
    import json
    rows = json.loads(serialized)
    assert rows[0]["timestamp"].endswith("+07:00")
    assert rows[0]["timestamp"].startswith("2026-01-01T07:00:00")
