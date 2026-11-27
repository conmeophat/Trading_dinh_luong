"""Long-only Spot backtester with next-bar fills and simple fee modelling."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .indicators import add_indicators
from .strategy import evaluate_signal


@dataclass
class BacktestResult:
    initial_cash: float
    final_equity: float
    return_pct: float
    closed_trades: int
    win_rate_pct: float
    total_fees: float
    trades: list[dict]


def run_backtest(
    candles: pd.DataFrame,
    initial_cash: float = 1000.0,
    fee_rate: float = 0.001,
    risk_per_trade: float = 0.005,
    max_allocation: float = 0.25,
    stop_atr_multiple: float = 2.0,
) -> BacktestResult:
    """Backtest a single instrument; signals fill at the next bar open.

    This is a simplified research simulator. It does not model order-book
    liquidity, partial fills, exchange filters, latency, or market impact.
    """
    if initial_cash <= 0 or not 0 <= fee_rate < 0.1:
        raise ValueError("Invalid cash or fee rate.")
    if not 0 < risk_per_trade <= 0.02 or not 0 < max_allocation <= 1:
        raise ValueError("Invalid risk or allocation setting.")
    if stop_atr_multiple <= 0:
        raise ValueError("stop_atr_multiple must be positive.")

    frame = add_indicators(candles).reset_index(drop=True)
    if len(frame) < 60:
        return BacktestResult(initial_cash, initial_cash, 0.0, 0, 0.0, 0.0, [])

    cash = float(initial_cash)
    quantity = 0.0
    entry_price = 0.0
    stop_price = 0.0
    entry_fee = 0.0
    total_fees = 0.0
    trades: list[dict] = []

    def close_position(price: float, timestamp: object, reason: str) -> None:
        nonlocal cash, quantity, entry_price, entry_fee, total_fees, stop_price
        exit_fee = quantity * price * fee_rate
        cash += quantity * price - exit_fee
        total_fees += exit_fee
        pnl = quantity * (price - entry_price) - entry_fee - exit_fee
        trades.append({
            "entry_price": entry_price,
            "exit_price": price,
            "quantity": quantity,
            "pnl_after_fees": pnl,
            "exit_reason": reason,
            "exit_time": str(timestamp),
        })
        quantity = 0.0
        entry_price = 0.0
        entry_fee = 0.0
        stop_price = 0.0

    for index in range(50, len(frame) - 1):
        row = frame.iloc[index]
        next_row = frame.iloc[index + 1]
        next_open = float(next_row["open"])
        if pd.isna(next_open) or next_open <= 0:
            continue

        # A gap below the stop is filled at the worse opening price.
        if quantity > 0 and float(row["low"]) <= stop_price:
            row_open = float(row["open"])
            stop_fill = min(stop_price, row_open) if row_open > 0 else stop_price
            close_position(stop_fill, row.get("timestamp", index), "ATR stop")
            continue

        signal = evaluate_signal(frame.iloc[: index + 1], in_position=quantity > 0)
        if signal.action == "BUY" and quantity == 0:
            atr = float(signal.atr)
            if not pd.notna(atr) or atr <= 0:
                continue
            stop_distance = atr * stop_atr_multiple
            risk_budget = cash * risk_per_trade
            quantity_by_risk = risk_budget / stop_distance
            quantity_by_allocation = cash * max_allocation / next_open
            candidate_quantity = min(quantity_by_risk, quantity_by_allocation)
            candidate_quantity = min(candidate_quantity, cash / (next_open * (1 + fee_rate)))
            if candidate_quantity <= 0:
                continue

            quantity = candidate_quantity
            entry_price = next_open
            entry_fee = quantity * entry_price * fee_rate
            total_fees += entry_fee
            cash -= quantity * entry_price + entry_fee
            stop_price = entry_price - stop_distance
        elif signal.action == "SELL" and quantity > 0:
            close_position(next_open, next_row.get("timestamp", index + 1), signal.reason)

    if quantity > 0:
        last = frame.iloc[-1]
        close_position(float(last["close"]), last.get("timestamp", len(frame) - 1), "End of data")

    final_equity = cash
    wins = sum(1 for trade in trades if trade["pnl_after_fees"] > 0)
    win_rate = (wins / len(trades) * 100) if trades else 0.0
    return BacktestResult(
        initial_cash=float(initial_cash),
        final_equity=final_equity,
        return_pct=(final_equity / initial_cash - 1) * 100,
        closed_trades=len(trades),
        win_rate_pct=win_rate,
        total_fees=total_fees,
        trades=trades,
    )
