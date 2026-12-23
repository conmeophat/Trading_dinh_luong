import pytest
from quant_okx.risk_engine import RiskPolicy, evaluate_risk_gate


def healthy(**overrides):
    values = dict(equity_usdt=10_000, cash_usdt=5_000,
        positions_market_value_usdt={"BTC": 2_000, "ETH": 1_000},
        daily_pnl_pct=-0.5, drawdown_pct=3.0, market_data_fresh=True,
        account_reconciled=True, proposed_asset="SOL",
        proposed_notional_usdt=1_000, proposed_risk_pct=0.4)
    values.update(overrides)
    return evaluate_risk_gate(**values)


def test_healthy_reconciled_portfolio_passes_pretrade_gate():
    r=healthy()
    assert r.status=="PRETRADE_CHECK_PASSED"
    assert r.new_entries_allowed and r.risk_exits_allowed
    assert r.risk_budget_usdt==pytest.approx(50)
    assert r.gross_exposure_pct==pytest.approx(30)
    assert r.projected_gross_exposure_pct==pytest.approx(40)


@pytest.mark.parametrize(("override","reason"),[
    ({"market_data_fresh":False},"STALE_OR_UNVERIFIED_MARKET_DATA"),
    ({"account_reconciled":False},"ACCOUNT_LEDGER_NOT_RECONCILED"),
    ({"daily_pnl_pct":-2.0},"DAILY_LOSS_LIMIT_REACHED"),
    ({"drawdown_pct":10.0},"PORTFOLIO_DRAWDOWN_LIMIT_REACHED"),
    ({"positions_market_value_usdt":{"BTC":5_100}},"CURRENT_GROSS_EXPOSURE_LIMIT_EXCEEDED"),
    ({"positions_market_value_usdt":{"BTC":2_600}},"CURRENT_SINGLE_ASSET_EXPOSURE_LIMIT_EXCEEDED"),
    ({"proposed_notional_usdt":2_600},"PROPOSED_SINGLE_ASSET_EXPOSURE_LIMIT_EXCEEDED"),
    ({"proposed_notional_usdt":3_000},"PROPOSED_GROSS_EXPOSURE_LIMIT_EXCEEDED"),
    ({"proposed_risk_pct":0.51},"PROPOSED_TRADE_RISK_LIMIT_EXCEEDED"),
    ({"proposed_notional_usdt":5_001},"INSUFFICIENT_RECONCILED_CASH"),
])
def test_hard_limit_blocks_new_entries_but_keeps_risk_exit(override,reason):
    r=healthy(**override)
    assert not r.new_entries_allowed and r.risk_exits_allowed
    assert reason in r.reasons


def test_policy_rejects_inconsistent_exposure_caps():
    with pytest.raises(ValueError):
        RiskPolicy(max_gross_exposure_pct=20,max_single_asset_exposure_pct=30).validate()


def test_risk_gate_rejects_nan_negative_and_bad_drawdown():
    with pytest.raises(ValueError): healthy(equity_usdt=float("nan"))
    with pytest.raises(ValueError): healthy(positions_market_value_usdt={"BTC":-1})
    with pytest.raises(ValueError): healthy(drawdown_pct=-1)


def test_health_check_without_order_does_not_claim_pretrade_execution():
    r=healthy(proposed_asset=None,proposed_notional_usdt=0,proposed_risk_pct=0)
    assert r.status=="RISK_STATE_WITHIN_LIMITS"
    assert r.new_entries_allowed
