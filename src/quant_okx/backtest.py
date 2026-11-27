"""Long-only OKX Spot backtester with a strict profit-only exit guard.

Positions are never force-closed at the end of the sample. Sell decisions are
allowed only when estimated net proceeds, after entry and exit fees, meet the
configured minimum net profit. This can leave a losing position open forever.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, getcontext

import pandas as pd

from .indicators import add_indicators
from .strategy import evaluate_signal

getcontext().prec = 32
ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")


@dataclass
class BacktestResult:
    initial_cash: float
    final_equity: float
    return_pct: float
    closed_trades: int
    win_rate_pct: float
    total_fees: float
    trades: list[dict]
    open_position: dict | None
    unrealized_pnl: float
    blocked_loss_sell_count: int
    blocked_below_target_sell_count: int
    min_net_profit_pct: float
    daily_return_target_pct: float
    daily_observation_days: int
    daily_target_days_met: int
    daily_target_hit_rate_pct: float
    mean_daily_return_pct: float | None
    best_daily_return_pct: float | None
    worst_daily_return_pct: float | None
    max_drawdown_pct: float


def _d(value: float | int | Decimal | str) -> Decimal:
    try:
        return value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid decimal value: {value!r}") from exc


def calculate_net_exit_metrics(
    quantity: float,
    entry_price: float,
    entry_fee: float,
    exit_price: float,
    fee_rate: float,
) -> tuple[Decimal, Decimal]:
    """Return (net PnL in quote currency, net return percent) using Decimal.

    Entry fees are part of cost basis; exit fees are deducted from proceeds.
    No rounding is applied before the decision gate.
    """
    q = _d(quantity)
    entry = _d(entry_price)
    paid_entry_fee = _d(entry_fee)
    exit_ = _d(exit_price)
    fee = _d(fee_rate)
    if q <= ZERO or entry <= ZERO or exit_ <= ZERO or paid_entry_fee < ZERO:
        raise ValueError("Quantity and prices must be positive; entry fee cannot be negative.")
    if fee < ZERO or fee >= ONE:
        raise ValueError("fee_rate must be in [0, 1).")

    entry_cost = q * entry + paid_entry_fee
    net_proceeds = q * exit_ * (ONE - fee)
    net_pnl = net_proceeds - entry_cost
    net_return_pct = net_pnl / entry_cost * HUNDRED
    return net_pnl, net_return_pct


def minimum_exit_price(
    quantity: float,
    entry_price: float,
    entry_fee: float,
    fee_rate: float,
    min_net_profit_pct: float = 1.5,
) -> Decimal:
    """Compute the lowest exit price meeting the net-profit hurdle."""
    q = _d(quantity)
    entry_cost = q * _d(entry_price) + _d(entry_fee)
    fee = _d(fee_rate)
    hurdle = _d(min_net_profit_pct)
    if q <= ZERO or entry_cost <= ZERO or fee < ZERO or fee >= ONE or hurdle < _d("1.5"):
        raise ValueError("Invalid quantity/cost/fee or minimum profit below 1.5%.")
    # Decimal division is finite-context arithmetic. Add a tiny profit-side
    # buffer so a repeating-decimal result can never round below the hurdle.
    rounding_buffer_pct = _d("0.00000001")
    required_net_proceeds = entry_cost * (ONE + (hurdle + rounding_buffer_pct) / HUNDRED)
    return required_net_proceeds / (q * (ONE - fee))


def exit_is_allowed(
    quantity: float,
    entry_price: float,
    entry_fee: float,
    exit_price: float,
    fee_rate: float,
    min_net_profit_pct: float = 1.5,
) -> tuple[bool, Decimal, Decimal]:
    """Strictly require positive net PnL AND the configured net return hurdle."""
    net_pnl, net_return_pct = calculate_net_exit_metrics(
        quantity, entry_price, entry_fee, exit_price, fee_rate
    )
    allowed = net_pnl > ZERO and net_return_pct >= _d(min_net_profit_pct)
    return allowed, net_pnl, net_return_pct


def _float(value: Decimal) -> float:
    return float(value)


def run_backtest(
    candles: pd.DataFrame,
    initial_cash: float = 1000.0,
    fee_rate: float = 0.001,
    risk_per_trade: float = 0.005,
    max_allocation: float = 0.25,
    atr_sizing_multiple: float = 2.0,
    min_net_profit_pct: float = 1.5,
    daily_return_target_pct: float = 1.5,
) -> BacktestResult:
    """Backtest one Spot instrument; never realize a loss.

    Entry signals fill at the next bar open. A resting take-profit threshold
    can fill when a later candle high reaches the price needed for the minimum
    net return. A strategy SELL signal can fill at the next open only when it
    passes the exact same profit guard.

    ATR is used only as a position-sizing scale. It is NOT a stop-loss because
    stop-loss exits would violate the user's no-loss-sale rule.

    Equity is marked to market, including an estimated exit fee. An open
    position is not liquidated at the end of the data sample.
    """
    if initial_cash <= 0 or not 0 <= fee_rate < 0.1:
        raise ValueError("Invalid cash or fee rate.")
    if not 0 < risk_per_trade <= 0.02 or not 0 < max_allocation <= 1:
        raise ValueError("Invalid risk-sizing or allocation setting.")
    if atr_sizing_multiple <= 0:
        raise ValueError("atr_sizing_multiple must be positive.")
    if min_net_profit_pct < 1.5 or daily_return_target_pct < 1.5:
        raise ValueError("Minimum net profit and daily target cannot be below 1.5%.")

    frame = add_indicators(candles).reset_index(drop=True)
    start_cash = _d(initial_cash)
    fee = _d(fee_rate)
    cash = start_cash
    quantity = ZERO
    entry_price = ZERO
    entry_fee = ZERO
    entry_cost = ZERO
    entry_timestamp: object = None
    total_fees = ZERO
    trades: list[dict] = []
    blocked_loss_sells = 0
    blocked_below_target_sells = 0
    daily_equity: dict[str, Decimal] = {}
    equity_marks: list[Decimal] = []

    def mark_equity(mark_price: Decimal) -> Decimal:
        if quantity <= ZERO:
            return cash
        # Estimate liquidation value after taker fee; this is not an actual sale.
        return cash + quantity * mark_price * (ONE - fee)

    def close_position(price: Decimal, timestamp: object, reason: str) -> None:
        nonlocal cash, quantity, entry_price, entry_fee, entry_cost, entry_timestamp, total_fees
        gross_proceeds = quantity * price
        exit_fee = gross_proceeds * fee
        net_proceeds = gross_proceeds - exit_fee
        net_pnl = net_proceeds - entry_cost
        net_return_pct = net_pnl / entry_cost * HUNDRED

        # Defensive invariant: never record a negative or sub-threshold sale.
        if net_pnl <= ZERO or net_return_pct < _d(min_net_profit_pct):
            raise RuntimeError("Profit guard invariant violated; refusing to close losing position.")

        cash += net_proceeds
        total_fees += exit_fee
        trades.append({
            "entry_price": _float(entry_price),
            "exit_price": _float(price),
            "quantity": _float(quantity),
            "entry_fee": _float(entry_fee),
            "exit_fee": _float(exit_fee),
            "pnl_after_fees": _float(net_pnl),
            "net_return_pct": _float(net_return_pct),
            "exit_reason": reason,
            "entry_time": str(entry_timestamp),
            "exit_time": str(timestamp),
        })
        quantity = ZERO
        entry_price = ZERO
        entry_fee = ZERO
        entry_cost = ZERO
        entry_timestamp = None

    if len(frame) < 60:
        return BacktestResult(
            initial_cash=float(initial_cash),
            final_equity=float(initial_cash),
            return_pct=0.0,
            closed_trades=0,
            win_rate_pct=0.0,
            total_fees=0.0,
            trades=[],
            open_position=None,
            unrealized_pnl=0.0,
            blocked_loss_sell_count=0,
            blocked_below_target_sell_count=0,
            min_net_profit_pct=float(min_net_profit_pct),
            daily_return_target_pct=float(daily_return_target_pct),
            daily_observation_days=0,
            daily_target_days_met=0,
            daily_target_hit_rate_pct=0.0,
            mean_daily_return_pct=None,
            best_daily_return_pct=None,
            worst_daily_return_pct=None,
            max_drawdown_pct=0.0,
        )

    for index in range(50, len(frame)):
        row = frame.iloc[index]
        current_open = _d(row["open"])
        current_high = _d(row["high"])
        current_close = _d(row["close"])
        current_timestamp = row.get("timestamp", index)

        # A take-profit order is considered filled only if the candle's high
        # reaches its fee-adjusted threshold. If the market gaps above it,
        # model the better opening price.
        if quantity > ZERO:
            target_price = minimum_exit_price(
                _float(quantity), _float(entry_price), _float(entry_fee),
                fee_rate, min_net_profit_pct
            )
            if current_high >= target_price:
                fill_price = max(current_open, target_price)
                close_position(fill_price, current_timestamp, "Net profit target reached")

        # Record end-of-bar liquidation-equivalent equity before placing any
        # order that would execute at the NEXT bar open.
        equity = mark_equity(current_close)
        equity_marks.append(equity)
        if "timestamp" in frame.columns:
            stamp = pd.to_datetime(current_timestamp, utc=True, errors="coerce")
            if not pd.isna(stamp):
                daily_equity[stamp.date().isoformat()] = equity

        if index >= len(frame) - 1:
            break

        next_row = frame.iloc[index + 1]
        next_open = _d(next_row["open"])
        if next_open <= ZERO:
            continue
        signal = evaluate_signal(frame.iloc[: index + 1], in_position=quantity > ZERO)

        if signal.action == "BUY" and quantity == ZERO:
            atr = float(signal.atr)
            if not pd.notna(atr) or atr <= 0:
                continue

            # ATR is a volatility-based sizing denominator only. There is no
            # automatic stop because loss exits are forbidden by this policy.
            sizing_distance = _d(atr) * _d(atr_sizing_multiple)
            risk_budget = cash * _d(risk_per_trade)
            quantity_by_risk = risk_budget / sizing_distance
            quantity_by_allocation = cash * _d(max_allocation) / next_open
            quantity_by_cash = cash / (next_open * (ONE + fee))
            candidate_quantity = min(quantity_by_risk, quantity_by_allocation, quantity_by_cash)
            if candidate_quantity <= ZERO:
                continue

            quantity = candidate_quantity
            entry_price = next_open
            entry_fee = quantity * entry_price * fee
            entry_cost = quantity * entry_price + entry_fee
            entry_timestamp = next_row.get("timestamp", index + 1)
            total_fees += entry_fee
            cash -= entry_cost

        elif signal.action == "SELL" and quantity > ZERO:
            allowed, net_pnl, net_return_pct = exit_is_allowed(
                _float(quantity),
                _float(entry_price),
                _float(entry_fee),
                _float(next_open),
                fee_rate,
                min_net_profit_pct,
            )
            if allowed:
                close_position(
                    next_open,
                    next_row.get("timestamp", index + 1),
                    signal.reason,
                )
            elif net_pnl <= ZERO:
                blocked_loss_sells += 1
            else:
                blocked_below_target_sells += 1

    last_close = _d(frame.iloc[-1]["close"])
    final_equity_decimal = mark_equity(last_close)
    unrealized_pnl_decimal = ZERO
    open_position = None

    if quantity > ZERO:
        estimated_net_proceeds = quantity * last_close * (ONE - fee)
        unrealized_pnl_decimal = estimated_net_proceeds - entry_cost
        target_price = minimum_exit_price(
            _float(quantity), _float(entry_price), _float(entry_fee),
            fee_rate, min_net_profit_pct
        )
        held_days = None
        if entry_timestamp is not None and "timestamp" in frame.columns:
            entry_dt = pd.to_datetime(entry_timestamp, utc=True, errors="coerce")
            last_dt = pd.to_datetime(frame.iloc[-1]["timestamp"], utc=True, errors="coerce")
            if not pd.isna(entry_dt) and not pd.isna(last_dt):
                held_days = max(0.0, (last_dt - entry_dt).total_seconds() / 86_400)
        _, current_net_return = calculate_net_exit_metrics(
            _float(quantity), _float(entry_price), _float(entry_fee),
            _float(last_close), fee_rate
        )
        open_position = {
            "status": "OPEN_NOT_SOLD_BELOW_PROFIT_FLOOR",
            "entry_price": _float(entry_price),
            "last_close": _float(last_close),
            "quantity": _float(quantity),
            "entry_cost_including_fee": _float(entry_cost),
            "unrealized_pnl_after_estimated_exit_fee": _float(unrealized_pnl_decimal),
            "unrealized_net_return_pct": _float(current_net_return),
            "minimum_net_profit_to_sell_pct": float(min_net_profit_pct),
            "minimum_exit_price_after_fees": _float(target_price),
            "held_days": held_days,
        }

    daily_returns: list[float] = []
    previous_equity = start_cash
    for day in sorted(daily_equity):
        current_equity = daily_equity[day]
        if previous_equity > ZERO:
            daily_returns.append(_float((current_equity / previous_equity - ONE) * HUNDRED))
        previous_equity = current_equity

    daily_met = sum(1 for value in daily_returns if value >= daily_return_target_pct)
    daily_count = len(daily_returns)
    daily_hit_rate = (daily_met / daily_count * 100) if daily_count else 0.0

    running_peak = start_cash
    max_drawdown = ZERO
    for mark in equity_marks:
        if mark > running_peak:
            running_peak = mark
        if running_peak > ZERO:
            drawdown = (mark / running_peak - ONE) * HUNDRED
            if drawdown < max_drawdown:
                max_drawdown = drawdown

    wins = sum(1 for trade in trades if trade["pnl_after_fees"] > 0)
    win_rate = (wins / len(trades) * 100) if trades else 0.0
    daily_mean = sum(daily_returns) / daily_count if daily_count else None

    return BacktestResult(
        initial_cash=float(initial_cash),
        final_equity=_float(final_equity_decimal),
        return_pct=_float((final_equity_decimal / start_cash - ONE) * HUNDRED),
        closed_trades=len(trades),
        win_rate_pct=win_rate,
        total_fees=_float(total_fees),
        trades=trades,
        open_position=open_position,
        unrealized_pnl=_float(unrealized_pnl_decimal),
        blocked_loss_sell_count=blocked_loss_sells,
        blocked_below_target_sell_count=blocked_below_target_sells,
        min_net_profit_pct=float(min_net_profit_pct),
        daily_return_target_pct=float(daily_return_target_pct),
        daily_observation_days=daily_count,
        daily_target_days_met=daily_met,
        daily_target_hit_rate_pct=daily_hit_rate,
        mean_daily_return_pct=daily_mean,
        best_daily_return_pct=max(daily_returns) if daily_returns else None,
        worst_daily_return_pct=min(daily_returns) if daily_returns else None,
        max_drawdown_pct=_float(max_drawdown),
    )
