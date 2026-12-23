"""Python boundary for the native Rust quantitative engine.

All core indicators, strategy decisions, sizing, PnL checks and backtests are
executed by the compiled Rust extension. Python only serializes market data and
maps the Rust result into application-friendly objects.
"""

from __future__ import annotations

import json
import math
from zoneinfo import ZoneInfo

import pandas as pd
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from . import _rust_engine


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
    risk_exit_count: int
    min_net_profit_pct: float
    daily_return_target_pct: float
    daily_return_target_step_pct: float
    weekly_return_target_pct: float
    weekly_observation_weeks: int
    weekly_target_weeks_met: int
    weekly_target_hit_rate_pct: float
    best_weekly_return_pct: float | None
    worst_weekly_return_pct: float | None
    daily_performance: list[dict]
    weekly_performance: list[dict]
    assumed_additional_latency_ms: int
    report_timezone: str
    daily_observation_days: int
    daily_target_days_met: int
    daily_target_hit_rate_pct: float
    mean_daily_return_pct: float | None
    best_daily_return_pct: float | None
    worst_daily_return_pct: float | None
    daily_volatility_pct: float | None
    annualized_sharpe_ratio: float | None
    annualized_sortino_ratio: float | None
    max_drawdown_pct: float
    engine: str = "rust"
    engine_version: str = "unknown"
    latest_signal: dict | None = None


def _number_string(value: Any, field: str) -> str:
    if value is None:
        raise ValueError(f"Candle field {field!r} is missing.")
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"Candle field {field!r} is not finite.")
    return format(Decimal(str(value)), "f")


def _serialize_candles(candles: Any) -> str:
    required = {"timestamp", "open", "high", "low", "close"}
    missing = required - set(candles.columns)
    if missing:
        raise ValueError(f"Missing candle columns: {sorted(missing)}")

    records = []
    for row in candles.to_dict(orient="records"):
        timestamp = pd.Timestamp(row["timestamp"])
        if timestamp.tzinfo is None:
            # OKX candles are normalized to UTC before they reach Rust.
            timestamp = timestamp.tz_localize("UTC")
        timestamp = timestamp.tz_convert(ZoneInfo("Asia/Ho_Chi_Minh"))
        record = {
            "timestamp": timestamp.isoformat(),
            "open": _number_string(row["open"], "open"),
            "high": _number_string(row["high"], "high"),
            "low": _number_string(row["low"], "low"),
            "close": _number_string(row["close"], "close"),
        }
        if row.get("volume") is not None:
            record["volume"] = _number_string(row["volume"], "volume")
        records.append(record)
    return json.dumps(records, ensure_ascii=False, separators=(",", ":"))


def analyze_with_rust(
    candles: Any,
    *,
    initial_cash: float = 1000.0,
    fee_rate: float = 0.001,
    risk_per_trade: float = 0.005,
    max_allocation: float = 0.25,
    atr_sizing_multiple: float = 2.0,
    min_net_profit_pct: float = 1.5,
    daily_return_target_pct: float = 1.5,
    daily_return_target_step_pct: float = 0.5,
    weekly_return_target_pct: float = 20.0,
    assumed_additional_latency_ms: int = 0,
) -> dict:
    """Run the complete quant decision and backtest path in Rust."""
    config = {
        "initial_cash": str(initial_cash),
        "fee_rate": str(fee_rate),
        "risk_per_trade": str(risk_per_trade),
        "max_allocation": str(max_allocation),
        "atr_sizing_multiple": str(atr_sizing_multiple),
        "min_net_profit_pct": str(min_net_profit_pct),
        "daily_return_target_pct": str(daily_return_target_pct),
        "daily_return_target_step_pct": str(daily_return_target_step_pct),
        "weekly_return_target_pct": str(weekly_return_target_pct),
        "assumed_additional_latency_ms": int(assumed_additional_latency_ms),
    }
    raw = _rust_engine.analyze_candles(
        _serialize_candles(candles),
        json.dumps(config, separators=(",", ":")),
    )
    return json.loads(raw)


def run_backtest(
    candles: Any,
    initial_cash: float = 1000.0,
    fee_rate: float = 0.001,
    risk_per_trade: float = 0.005,
    max_allocation: float = 0.25,
    atr_sizing_multiple: float = 2.0,
    min_net_profit_pct: float = 1.5,
    daily_return_target_pct: float = 1.5,
    daily_return_target_step_pct: float = 0.5,
    weekly_return_target_pct: float = 20.0,
    assumed_additional_latency_ms: int = 0,
) -> BacktestResult:
    report = analyze_with_rust(
        candles,
        initial_cash=initial_cash,
        fee_rate=fee_rate,
        risk_per_trade=risk_per_trade,
        max_allocation=max_allocation,
        atr_sizing_multiple=atr_sizing_multiple,
        min_net_profit_pct=min_net_profit_pct,
        daily_return_target_pct=daily_return_target_pct,
        daily_return_target_step_pct=daily_return_target_step_pct,
        weekly_return_target_pct=weekly_return_target_pct,
        assumed_additional_latency_ms=assumed_additional_latency_ms,
    )
    backtest = dict(report["backtest"])
    backtest["engine"] = report["engine"]
    backtest["engine_version"] = report["engine_version"]
    backtest["latest_signal"] = report["signal"]
    return BacktestResult(**backtest)


def calculate_net_exit_metrics(
    quantity: float | Decimal,
    entry_price: float | Decimal,
    entry_fee: float | Decimal,
    exit_price: float | Decimal,
    fee_rate: float | Decimal,
) -> tuple[Decimal, Decimal]:
    pnl, return_pct = _rust_engine.exit_metrics(
        str(quantity), str(entry_price), str(entry_fee), str(exit_price), str(fee_rate)
    )
    return Decimal(pnl), Decimal(return_pct)


def minimum_exit_price(
    quantity: float | Decimal,
    entry_price: float | Decimal,
    entry_fee: float | Decimal,
    fee_rate: float | Decimal,
    min_net_profit_pct: float | Decimal = 1.5,
) -> Decimal:
    value = _rust_engine.minimum_exit_price_py(
        str(quantity), str(entry_price), str(entry_fee), str(fee_rate), str(min_net_profit_pct)
    )
    return Decimal(value)


def exit_is_allowed(
    quantity: float | Decimal,
    entry_price: float | Decimal,
    entry_fee: float | Decimal,
    exit_price: float | Decimal,
    fee_rate: float | Decimal,
    min_net_profit_pct: float | Decimal = 1.5,
) -> tuple[bool, Decimal, Decimal]:
    allowed, pnl, return_pct = _rust_engine.exit_is_allowed_py(
        str(quantity),
        str(entry_price),
        str(entry_fee),
        str(exit_price),
        str(fee_rate),
        str(min_net_profit_pct),
    )
    return bool(allowed), Decimal(pnl), Decimal(return_pct)


def rust_engine_version() -> str:
    return _rust_engine.engine_version()
