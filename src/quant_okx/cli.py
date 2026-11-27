"""Command-line entry point for OKX Spot analysis and backtests."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace

from .backtest import run_backtest
from .config import load_settings
from .halving_cycle import add_halving_features, context_for_asset, get_current_halving_context
from .indicators import add_indicators
from .okx_client import OKXPublicClient
from .strategy import evaluate_signal


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OKX Spot quantitative research")
    parser.add_argument("--bar", default=None, help="1H, 4H or 1D")
    parser.add_argument("--limit", type=int, default=None, help="Number of recent candles (max 300)")
    parser.add_argument("--instruments", default=None, help="Comma-separated allowed pairs")
    parser.add_argument("--initial-cash", type=float, default=None, help="Backtest capital in USDT")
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
        signal = evaluate_signal(enriched)
        result = run_backtest(
            candles,
            initial_cash=settings.initial_cash,
            fee_rate=settings.fee_rate,
            risk_per_trade=settings.risk_per_trade,
            max_allocation=settings.max_allocation,
            stop_atr_multiple=settings.stop_atr_multiple,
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
            "signal": {
                "action": signal.action,
                "reason": signal.reason,
                "close": _finite_or_none(signal.close),
                "rsi": _finite_or_none(signal.rsi),
                "atr": _finite_or_none(signal.atr),
            },
            "backtest": {
                "initial_cash": result.initial_cash,
                "final_equity": result.final_equity,
                "return_pct": result.return_pct,
                "closed_trades": result.closed_trades,
                "win_rate_pct": result.win_rate_pct,
                "total_fees": result.total_fees,
            },
        })

    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
