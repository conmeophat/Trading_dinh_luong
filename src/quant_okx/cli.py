"""Command-line entry point for OKX Spot analysis and backtests."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace

from .backtest import run_backtest
from .config import load_settings
from .event_study import halving_event_study, halving_phase_forward_returns, load_ohlcv_csv
from .halving_cycle import add_halving_features, context_for_asset, get_current_halving_context
from .indicators import add_indicators
from .okx_client import OKXPublicClient
from .quant_factors import add_quant_factors, factor_snapshot
from .strategy import evaluate_signal


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OKX Spot quantitative research")
    parser.add_argument("--bar", default=None, help="1H, 4H or 1D")
    parser.add_argument("--limit", type=int, default=None, help="Number of recent candles (max 300)")
    parser.add_argument("--instruments", default=None, help="Comma-separated allowed pairs")
    parser.add_argument("--initial-cash", type=float, default=None, help="Backtest capital in USDT")
    parser.add_argument(
        "--btc-daily-csv",
        default=None,
        help="CSV lịch sử BTC daily (timestamp, open, high, low, close, volume) cho Halving Event Study",
    )
    return parser.parse_args()


def _finite_or_none(value: float) -> float | None:
    return float(value) if math.isfinite(float(value)) else None


def main() -> None:
    args = parse_args()
    settings = load_settings()
    bar = (args.bar if args.bar is not None else settings.bar).upper()
    limit = args.limit if args.limit is not None else settings.candle_limit
    instruments = (
        tuple(item.strip().upper() for item in args.instruments.split(",") if item.strip())
        if args.instruments is not None
        else settings.instruments
    )
    cash = args.initial_cash if args.initial_cash is not None else settings.initial_cash

    settings = replace(
        settings,
        bar=bar,
        candle_limit=limit,
        instruments=instruments,
        initial_cash=cash,
    )
    settings.validate()

    bars_per_year = {"1H": 365 * 24, "4H": 365 * 6, "1D": 365}[settings.bar]
    client = OKXPublicClient(settings.base_url)
    halving_context = get_current_halving_context()
    output = []
    for instrument in settings.instruments:
        candles = client.get_candles(instrument, settings.bar, settings.candle_limit)
        if len(candles) < 2:
            output.append({
                "instrument": instrument,
                "error": "OKX chưa trả về đủ hai nến đã đóng để phân tích.",
            })
            continue

        candles_with_cycle = add_halving_features(candles)
        enriched = add_indicators(candles_with_cycle)
        factors = add_quant_factors(candles, bars_per_year=bars_per_year)
        signal = evaluate_signal(enriched)
        result = run_backtest(
            candles,
            initial_cash=settings.initial_cash,
            fee_rate=settings.fee_rate,
            risk_per_trade=settings.risk_per_trade,
            max_allocation=settings.max_allocation,
            atr_sizing_multiple=settings.atr_sizing_multiple,
            min_net_profit_pct=settings.min_net_profit_pct,
            daily_return_target_pct=settings.daily_return_target_pct,
        )
        latest = enriched.iloc[-1]
        output.append({
            "instrument": instrument,
            "market": "OKX Spot",
            "bar": settings.bar,
            "candles": len(candles),
            "last_candle_utc": str(candles.iloc[-1]["timestamp"]),
            "halving_cycle": {
                **context_for_asset(halving_context, instrument),
                "phase_at_last_candle": str(latest["halving_phase"]),
                "days_since_last_halving_at_last_candle": float(latest["halving_days_since"]),
                "estimated_cycle_progress_pct_at_last_candle": float(latest["halving_cycle_progress_pct"]),
                "note": (
                    "Halving is a BTC supply event. This context is reported for research; "
                    "it does not independently create BUY/SELL signals or alter position size."
                ),
            },
            "quant_factors": factor_snapshot(factors, instrument),
            "signal": {
                "raw_strategy_action": signal.action,
                "reason": signal.reason,
                "close": _finite_or_none(signal.close),
                "rsi": _finite_or_none(signal.rsi),
                "atr": _finite_or_none(signal.atr),
                "note": "SELL signals are subject to the strict net-profit exit guard when a position is open.",
            },
            "backtest": {
                "initial_cash": result.initial_cash,
                "final_equity_marked_to_market": result.final_equity,
                "return_pct_marked_to_market": result.return_pct,
                "closed_trades": result.closed_trades,
                "win_rate_pct": result.win_rate_pct,
                "total_fees": result.total_fees,
                "min_net_profit_pct_to_sell": result.min_net_profit_pct,
                "daily_return_target_pct": result.daily_return_target_pct,
                "daily_observation_days": result.daily_observation_days,
                "daily_target_days_met": result.daily_target_days_met,
                "daily_target_hit_rate_pct": result.daily_target_hit_rate_pct,
                "mean_daily_return_pct": result.mean_daily_return_pct,
                "best_daily_return_pct": result.best_daily_return_pct,
                "worst_daily_return_pct": result.worst_daily_return_pct,
                "max_drawdown_pct": result.max_drawdown_pct,
                "blocked_loss_sell_count": result.blocked_loss_sell_count,
                "blocked_below_target_sell_count": result.blocked_below_target_sell_count,
                "unrealized_pnl_after_estimated_exit_fee": result.unrealized_pnl,
                "open_position": result.open_position,
                "policy": (
                    "No loss sale. Sell only when net PnL is positive and net return after "
                    "entry+exit fees is at least the configured profit floor. Open positions "
                    "are not force-closed at the end of the sample."
                ),
            },
        })

    report = {
        "risk_notice": (
            "Daily return target is a benchmark, not a guarantee. No-loss selling can keep "
            "capital locked in a falling asset indefinitely; marked-to-market equity can fall."
        ),
        "assets": output,
    }
    if args.btc_daily_csv:
        historical_btc = load_ohlcv_csv(args.btc_daily_csv)
        report["btc_halving_event_study"] = halving_event_study(historical_btc)
        report["btc_halving_phase_performance"] = halving_phase_forward_returns(historical_btc)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
