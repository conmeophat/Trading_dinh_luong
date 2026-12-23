from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from quant_okx.portfolio_brain import evaluate_portfolio_brain


def make_range_candles(count=180):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    close = [100 + 2.0 * __import__("math").sin(index * 0.25) for index in range(count)]
    return pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * index) for index in range(count)],
        "open": close,
        "high": [value + 0.3 for value in close],
        "low": [value - 0.3 for value in close],
        "close": close,
        "volume": [1000.0] * count,
    })


def test_hybrid_brain_returns_all_four_strategy_layers_from_rust():
    result = evaluate_portfolio_brain(make_range_candles(), available_cash=500.0)

    assert result["engine"] == "rust"
    assert result["brain_version"] == "hybrid_grid_darvas_dca_quant_v1"
    assert result["quant"]["version"] == "multi_factor_v1"
    assert result["darvas"]["status"]
    assert result["grid"]["status"]
    assert result["dca"] is None
    assert result["capital"]["deployment_cap_usdt"] == pytest.approx(250.0)
    assert result["capital"]["earmarked_budget_usdt"] <= 250.0
    assert result["capital"]["unallocated_reserve_usdt"] >= 250.0


def test_hybrid_brain_caps_dca_budget_inside_shared_deployment_limit():
    result = evaluate_portfolio_brain(
        make_range_candles(),
        available_cash=500.0,
        average_entry_price=110.0,
        current_quantity=1.0,
        dca_budget_usdt=500.0,
    )

    assert result["dca"] is not None
    assert result["dca"]["budget_usdt"] <= result["capital"]["dca_budget_cap_usdt"] + 1e-8
    assert result["capital"]["earmarked_budget_usdt"] <= result["capital"]["deployment_cap_usdt"] + 1e-8
    assert result["capital"]["unallocated_reserve_usdt"] >= 125.0 - 1e-8


def test_hybrid_brain_requires_position_inputs_as_a_pair():
    with pytest.raises(ValueError, match="đồng thời"):
        evaluate_portfolio_brain(
            make_range_candles(),
            available_cash=500.0,
            average_entry_price=110.0,
        )


def test_hybrid_brain_rejects_deploying_more_than_75_percent_of_cash():
    with pytest.raises(ValueError, match="0.75"):
        evaluate_portfolio_brain(
            make_range_candles(),
            available_cash=500.0,
            max_deploy_pct=0.9,
        )



def test_risk_sell_is_not_suppressed_when_position_is_below_profit_target():
    import math

    count = 260
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    closes = [
        200.0 - index * 0.22 + math.sin(index * 0.31) * 0.35
        for index in range(count)
    ]
    candles = pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * index) for index in range(count)],
        "open": closes,
        "high": [value + 0.5 for value in closes],
        "low": [value - 0.5 for value in closes],
        "close": closes,
        "volume": [1000.0 + (index % 7) * 20.0 for index in range(count)],
    })
    current_price = closes[-1]
    result = evaluate_portfolio_brain(
        candles,
        available_cash=500.0,
        average_entry_price=current_price * 1.10,
        current_quantity=1.0,
    )

    assert result["quant"]["raw_action_before_exit_context"] == "SELL"
    assert result["quant"]["action"] == "SELL"
    assert result["quant"]["sell_gate"]["risk_exit_recommended"] is True
    assert result["quant"]["sell_gate"]["profit_target_reached"] is False
    assert result["quant"]["sell_gate"]["status"] == "RISK_EXIT_RECOMMENDED_BELOW_PROFIT_TARGET"


def test_brain_fail_closes_new_entries_when_account_context_is_missing():
    result = evaluate_portfolio_brain(make_range_candles(), available_cash=500.0)
    assert result["risk_gate"]["status"] == "RISK_CONTEXT_MISSING_FAIL_CLOSED"
    assert result["risk_gate"]["new_entries_allowed"] is False
    assert result["risk_gate"]["risk_exits_allowed"] is True
    assert result["overall_gate"] == "RISK_GATE_BLOCKED_NEW_ENTRIES"


def test_brain_allows_pretrade_review_only_with_fresh_reconciled_context():
    context = {
        "equity_usdt": 500.0,
        "cash_usdt": 500.0,
        "positions_market_value_usdt": {},
        "daily_pnl_pct": 0.0,
        "drawdown_pct": 0.0,
        "market_data_fresh": True,
        "account_reconciled": True,
        "proposed_asset": "SOL",
        "proposed_notional_usdt": 100.0,
        "proposed_risk_pct": 0.25,
    }
    result = evaluate_portfolio_brain(
        make_range_candles(), available_cash=500.0, risk_context=context
    )
    assert result["risk_gate"]["new_entries_allowed"] is True
    assert result["risk_gate"]["risk_exits_allowed"] is True
    assert result["overall_gate"] == "PRETRADE_RISK_CHECK_PASSED_RESEARCH_ONLY"


def test_brain_blocks_unreconciled_account_but_keeps_risk_exit_available():
    context = {
        "equity_usdt": 500.0,
        "cash_usdt": 500.0,
        "positions_market_value_usdt": {},
        "daily_pnl_pct": 0.0,
        "drawdown_pct": 0.0,
        "market_data_fresh": True,
        "account_reconciled": False,
        "proposed_asset": "SOL",
        "proposed_notional_usdt": 100.0,
        "proposed_risk_pct": 0.25,
    }
    result = evaluate_portfolio_brain(
        make_range_candles(), available_cash=500.0, risk_context=context
    )
    assert result["risk_gate"]["new_entries_allowed"] is False
    assert result["risk_gate"]["risk_exits_allowed"] is True
    assert "ACCOUNT_LEDGER_NOT_RECONCILED" in result["risk_gate"]["reasons"]
    assert result["overall_gate"] == "RISK_GATE_BLOCKED_NEW_ENTRIES"
