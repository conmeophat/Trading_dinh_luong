from decimal import Decimal

import pandas as pd

from quant_okx.backtest import (
    calculate_net_exit_metrics,
    exit_is_allowed,
    minimum_exit_price,
    run_backtest,
)
from quant_okx.strategy import Signal


def _candles(count=70):
    close = [100.0] * count
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=count, freq="4h", tz="UTC"),
        "open": close,
        "high": [100.5] * count,
        "low": [99.5] * count,
        "close": close,
        "volume": [1000.0] * count,
    })


def test_backtest_returns_flat_result_with_too_few_candles():
    close = [100 + index for index in range(30)]
    candles = pd.DataFrame({
        "open": close,
        "high": [value + 1 for value in close],
        "low": [value - 1 for value in close],
        "close": close,
        "volume": [1000] * len(close),
    })
    result = run_backtest(candles, initial_cash=250.0)
    assert result.initial_cash == 250.0
    assert result.final_equity == 250.0
    assert result.closed_trades == 0
    assert result.open_position is None


def test_any_negative_net_pnl_is_blocked_even_if_loss_is_tiny():
    quantity = 1.0
    entry_price = 100.0
    entry_fee = 0.1
    fee_rate = 0.001
    tiny_loss_exit = Decimal("100.200000")

    allowed, net_pnl, net_return = exit_is_allowed(
        quantity, entry_price, entry_fee, float(tiny_loss_exit), fee_rate, 1.5
    )
    assert net_pnl < Decimal("0")
    assert net_return < Decimal("0")
    assert allowed is False


def test_positive_but_below_1_5_percent_is_also_blocked():
    allowed, net_pnl, net_return = exit_is_allowed(
        1.0, 100.0, 0.1, 100.25, 0.001, 1.5
    )
    assert net_pnl > Decimal("0")
    assert Decimal("0") < net_return < Decimal("1.5")
    assert allowed is False


def test_minimum_exit_price_covers_both_sides_of_fees():
    threshold = minimum_exit_price(
        quantity=1.0,
        entry_price=100.0,
        entry_fee=0.1,
        fee_rate=0.001,
        min_net_profit_pct=1.5,
    )
    allowed, net_pnl, net_return = exit_is_allowed(
        1.0, 100.0, 0.1, float(threshold + Decimal("0.0000001")), 0.001, 1.5
    )
    assert allowed is True
    assert net_pnl > 0
    assert net_return >= Decimal("1.5")


def test_backtest_never_sells_losing_position_and_keeps_it_open(monkeypatch):
    def fake_signal(frame, in_position=False):
        if len(frame) == 51 and not in_position:
            return Signal("BUY", "test entry", 100.0, 55.0, 1.0)
        if in_position:
            return Signal("SELL", "test sell signal", 100.0, 45.0, 1.0)
        return Signal("HOLD", "wait", 100.0, 50.0, 1.0)

    monkeypatch.setattr("quant_okx.backtest.evaluate_signal", fake_signal)
    result = run_backtest(
        _candles(),
        initial_cash=1000.0,
        fee_rate=0.001,
        min_net_profit_pct=1.5,
        daily_return_target_pct=1.5,
    )

    assert result.closed_trades == 0
    assert result.blocked_loss_sell_count > 0
    assert result.open_position is not None
    assert result.open_position["status"] == "OPEN_NOT_SOLD_BELOW_PROFIT_FLOOR"
    assert result.unrealized_pnl < 0
    assert result.final_equity < result.initial_cash
    assert all(trade["pnl_after_fees"] > 0 for trade in result.trades)
    assert result.daily_observation_days > 0


def test_backtest_closes_only_after_net_profit_target_is_reached(monkeypatch):
    candles = _candles()
    candles.loc[51, "high"] = 103.0

    def fake_signal(frame, in_position=False):
        if len(frame) == 51 and not in_position:
            return Signal("BUY", "test entry", 100.0, 55.0, 1.0)
        return Signal("HOLD", "wait", 100.0, 55.0, 1.0)

    monkeypatch.setattr("quant_okx.backtest.evaluate_signal", fake_signal)
    result = run_backtest(
        candles,
        initial_cash=1000.0,
        fee_rate=0.001,
        min_net_profit_pct=1.5,
    )

    assert result.closed_trades == 1
    assert result.open_position is None
    assert result.trades[0]["pnl_after_fees"] > 0
    assert result.trades[0]["net_return_pct"] >= 1.5
    assert result.trades[0]["exit_reason"] == "Net profit target reached"


def test_daily_1_5_percent_is_reported_as_a_target_not_forced_trading():
    result = run_backtest(_candles(), initial_cash=1000.0, min_net_profit_pct=1.5)
    assert result.daily_return_target_pct == 1.5
    assert result.daily_target_days_met <= result.daily_observation_days
    assert result.daily_target_hit_rate_pct <= 100.0
