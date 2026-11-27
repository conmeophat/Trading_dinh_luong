"""Command-line entry point for OKX Spot analysis and backtests."""

from __future__ import annotations

import argparse
import json

from .backtest import run_backtest
from .config import load_settings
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


def main() -> None:
    args = parse_args()
    settings = load_settings()
    bar = (args.bar or settings.bar).upper()
    limit = args.limit or settings.candle_limit
    instruments = (
        tuple(item.strip().upper() for item in args.instruments.split(",") if item.strip())
        if args.instruments
        else settings.instruments
    )
    cash = args.initial_cash or settings.initial_cash

    from dataclasses import replace
    settings = replace(settings, bar=bar, candle_limit=limit, instruments=instruments, initial_cash=cash)
    settings.validate()

    client = OKXPublicClient(settings.base_url)
    output = []
    for instrument in settings.instruments:
        candles = client.get_candles(instrument, settings.bar, settings.candle_limit)
        if candles.empty:
            output.append({"instrument": instrument, "error": "Không có nến đã đóng được trả về."})
            continue

        enriched = add_indicators(candles)
        signal = evaluate_signal(enriched)
        result = run_backtest(
            candles,
            initial_cash=settings.initial_cash,
            fee_rate=settings.fee_rate,
            risk_per_trade=settings.risk_per_trade,
            max_allocation=settings.max_allocation,
            stop_atr_multiple=settings.stop_atr_multiple,
        )
        output.append({
            "instrument": instrument,
            "bar": settings.bar,
            "candles": len(candles),
            "last_candle_utc": str(candles.iloc[-1]["timestamp"]),
            "signal": {
                "action": signal.action,
                "reason": signal.reason,
                "close": signal.close,
                "rsi": signal.rsi,
                "atr": signal.atr,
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

    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
