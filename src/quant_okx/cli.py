"""Command-line entry point for OKX Spot analysis and backtests."""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

from .backtest import run_backtest
from .config import load_settings
from .event_study import halving_event_study, halving_phase_forward_returns, load_ohlcv_csv
from .halving_cycle import add_halving_features, context_for_asset, get_current_halving_context
from .ai_forecasts import DEFAULT_STORE as DEFAULT_AI_FORECAST_STORE, ai_forecast_consensus, build_three_ai_prompts, import_ai_forecast
from .probability_engine import forecast_all_assets
from .forecast_tracking import evaluate_matured_forecasts, record_ai_forecast
from .news_intelligence import (
    DEFAULT_STORE,
    NewsScoreError,
    build_news_prompt,
    import_ai_assessment,
    load_latest_assessment,
    news_context_for_asset,
)
from .okx_client import OKXPublicClient
from .portfolio_brain import evaluate_portfolio_brain
from .quant_factors import add_quant_factors, factor_snapshot


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OKX Spot quantitative research")
    parser.add_argument("--bar", default=None, help="Main forecast timeframe: 1H, 4H or 1D; 30S/5M/15M are loaded as supporting confirmations.")
    parser.add_argument("--limit", type=int, default=None, help="Use only the newest candles (max 300); omitted means all available history.")
    parser.add_argument("--recent-only", action="store_true", help="Force a recent-candles backtest instead of full listing history.")
    parser.add_argument("--instruments", default=None, help="Comma-separated allowed pairs")
    parser.add_argument("--initial-cash", type=float, default=None, help="Backtest capital in USDT")
    parser.add_argument(
        "--btc-daily-csv",
        default=None,
        help="CSV lịch sử BTC daily (timestamp, open, high, low, close, volume) cho Halving Event Study",
    )
    parser.add_argument("--forecast", action="store_true", help="Mô phỏng xác suất BTC/ETH/SOL từ dữ liệu OKX.")
    parser.add_argument("--forecast-prompts", action="store_true", help="Tạo prompt riêng cho ChatGPT/DeepSeek/Gemini.")
    parser.add_argument("--forecast-simulations", type=int, default=6000, help="Số kịch bản mỗi horizon và tài sản (1.000–50.000).")
    parser.add_argument("--history-limit", type=int, default=0, help="Số nến tối đa cho forecast (100–100.000); 0 means paginate to the oldest available candle.")
    parser.add_argument("--import-ai-forecast", default=None, metavar="FILE|-", help="Nhập JSON dự báo từ một trong ba AI.")
    parser.add_argument("--ai-forecast-consensus", action="store_true", help="Xem dự báo AI đã nhập.")
    parser.add_argument("--forecast-score", action="store_true", help="Chấm forecast đã đến hạn bằng giá OKX thực tế và Brier score.")
    parser.add_argument("--ai-forecast-store", default=str(DEFAULT_AI_FORECAST_STORE), help="Đường dẫn lịch sử dự báo AI.")
    parser.add_argument(
        "--news-prompt",
        action="store_true",
        help="Tạo prompt nghiên cứu tin tức BTC/ETH/SOL để dán vào ChatGPT bản web.",
    )
    parser.add_argument(
        "--import-news-score",
        default=None,
        metavar="FILE|-",
        help="Nhập khối điểm AI từ file UTF-8; dùng dấu - để đọc nội dung từ stdin.",
    )
    parser.add_argument(
        "--news-store",
        default=str(DEFAULT_STORE),
        help=f"Đường dẫn lưu lịch sử điểm AI (mặc định: {DEFAULT_STORE}).",
    )
    parser.add_argument(
        "--news-max-age-hours",
        type=float,
        default=6.0,
        help="Tuổi tối đa của điểm tin tức để được đánh dấu đủ mới (mặc định 6 giờ).",
    )
    return parser.parse_args()


def _finite_or_none(value: float | None) -> float | None:
    if value is None:
        return None
    return float(value) if math.isfinite(float(value)) else None


def _handle_news_commands(args: argparse.Namespace) -> bool:
    if args.news_prompt and args.import_news_score is not None:
        raise NewsScoreError("Chỉ chọn một trong --news-prompt hoặc --import-news-score.")

    if args.news_prompt:
        print(build_news_prompt(args.news_store))
        return True

    if args.import_news_score is not None:
        if args.import_news_score == "-":
            pasted = sys.stdin.read()
        else:
            pasted = Path(args.import_news_score).read_text(encoding="utf-8")
        assessment = import_ai_assessment(pasted, args.news_store)
        print(json.dumps({
            "status": "imported",
            "store": args.news_store,
            "as_of": assessment["as_of"],
            "as_of_source": assessment["as_of_source"],
            "scores": {
                asset: {
                    "score": item["score"],
                    "confidence": item["confidence"],
                    "factor_breakdown_complete": item["factor_breakdown_complete"],
                    "integrity_ok": item["integrity_ok"],
                }
                for asset, item in assessment["scores"].items()
            },
            "coverage_pct": assessment["coverage_pct"],
            "note": (
                "Đã lưu lịch sử. Điểm được hiển thị trong báo cáo nghiên cứu; "
                "không tự thay đổi BUY/SELL/HOLD hoặc gửi lệnh."
            ),
        }, ensure_ascii=False, indent=2))
        return True

    return False


def main() -> None:
    args = parse_args()
    if args.forecast and args.forecast_prompts:
        raise ValueError("Chỉ chọn một trong --forecast hoặc --forecast-prompts.")
    if args.forecast or args.forecast_prompts:
        result = forecast_all_assets(
            bar=args.bar, history_limit=(args.history_limit or None), simulations=args.forecast_simulations,
        )
        if args.forecast_prompts:
            prompts = build_three_ai_prompts(result)
            for provider, prompt in prompts.items():
                print("\n\n" + "=" * 24 + " " + provider.upper() + " " + "=" * 24 + "\n")
                print(prompt)
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return
    if args.import_ai_forecast is not None:
        pasted = sys.stdin.read() if args.import_ai_forecast == "-" else Path(args.import_ai_forecast).read_text(encoding="utf-8")
        record = import_ai_forecast(pasted, args.ai_forecast_store)
        tracking_added = record_ai_forecast(record)
        print(json.dumps({"status": "imported", "provider": record["provider"], "as_of": record["as_of"], "forecast_count": len(record["forecasts"]), "tracking_records_added": tracking_added, "store": args.ai_forecast_store}, ensure_ascii=False, indent=2))
        return
    if args.ai_forecast_consensus:
        print(json.dumps(ai_forecast_consensus(args.ai_forecast_store), ensure_ascii=False, indent=2))
        return
    if args.forecast_score:
        print(json.dumps(evaluate_matured_forecasts(), ensure_ascii=False, indent=2))
        return
    if _handle_news_commands(args):
        return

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
    if args.history_limit and not 100 <= args.history_limit <= 100000:
        raise ValueError("--history-limit phải bằng 0 hoặc nằm trong 100–100.000.")

    latest_news, skipped_news_records = load_latest_assessment(args.news_store)
    bars_per_year = {"1H": 365 * 24, "4H": 365 * 6, "1D": 365}[settings.bar]
    client = OKXPublicClient(settings.base_url)
    halving_context = get_current_halving_context()
    output = []
    for instrument in settings.instruments:
        if args.recent_only or args.limit is not None:
            candles = client.get_candles(instrument, settings.bar, settings.candle_limit)
            history_mode = "recent_only"
        else:
            candles = client.get_history_candles(
                instrument, settings.bar,
                limit=(args.history_limit or None),
                closed_only=True,
            )
            history_mode = "all_available_history" if not args.history_limit else "historical_limit"
        if len(candles) < 2:
            output.append({
                "instrument": instrument,
                "error": "OKX chưa trả về đủ hai nến đã đóng để phân tích.",
            })
            continue

        candles_with_cycle = add_halving_features(candles)
        factors = add_quant_factors(candles, bars_per_year=bars_per_year)
        result = run_backtest(
            candles,
            initial_cash=settings.initial_cash,
            fee_rate=settings.fee_rate,
            risk_per_trade=settings.risk_per_trade,
            max_allocation=settings.max_allocation,
            atr_sizing_multiple=settings.atr_sizing_multiple,
            min_net_profit_pct=settings.min_net_profit_pct,
            daily_return_target_pct=settings.daily_return_target_pct,
            daily_return_target_step_pct=settings.daily_return_target_step_pct,
            weekly_return_target_pct=settings.weekly_return_target_pct,
            assumed_additional_latency_ms=settings.assumed_additional_latency_ms,
        )
        signal = result.latest_signal
        brain = (
            evaluate_portfolio_brain(
                candles,
                settings.initial_cash,
                fee_rate=settings.fee_rate,
                max_deploy_pct=0.50,
            )
            if len(candles) >= 60
            else None
        )
        latest = candles_with_cycle.iloc[-1]
        asset = instrument.split("-")[0]
        news_context = (
            news_context_for_asset(
                latest_news,
                asset,
                max_age_hours=args.news_max_age_hours,
            )
            if asset in {"BTC", "ETH", "SOL"}
            else {
                "score": None,
                "status": "unsupported_asset",
                "eligible_as_context": False,
                "reason": "News scoring is configured for BTC, ETH and SOL only.",
            }
        )
        output.append({
            "instrument": instrument,
            "market": "OKX Spot",
            "bar": settings.bar,
            "candles": len(candles),
            "history_mode": history_mode,
            "history_complete": candles.attrs.get("history_complete"),
            "history_safety_cap_reached": candles.attrs.get("history_safety_cap_reached", False),
            "first_candle_utc": str(candles.iloc[0]["timestamp"]),
            "last_candle_utc": str(candles.iloc[-1]["timestamp"]),
            "news_intelligence": {
                **news_context,
                "role": "research_context_only",
                "note": (
                    "Điểm AI không thay đổi tín hiệu Rust BUY/SELL/HOLD, sizing, "
                    "quy tắc không bán lỗ hoặc gửi lệnh."
                ),
            },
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
            "portfolio_brain": brain,
            "signal": {
                "raw_strategy_action": signal["action"],
                "reason": signal["reason"],
                "close": _finite_or_none(signal["close"]),
                "rsi": _finite_or_none(signal["rsi"]),
                "atr": _finite_or_none(signal["atr"]),
                "quant_model": signal.get("quant_model", {}),
                "note": "BUY/SELL/HOLD được chấm bởi Rust multi-factor model; SELL vẫn phải vượt qua cổng lợi nhuận ròng.",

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
                "daily_return_target_step_pct": result.daily_return_target_step_pct,
                "daily_target_escalation_policy": "1.5% initial, +0.5 percentage points after each consecutive missed VN calendar day; reset to 1.5% after a hit",
                "daily_performance": result.daily_performance,
                "daily_observation_days": result.daily_observation_days,
                "daily_target_days_met": result.daily_target_days_met,
                "daily_target_hit_rate_pct": result.daily_target_hit_rate_pct,
                "mean_daily_return_pct": result.mean_daily_return_pct,
                "best_daily_return_pct": result.best_daily_return_pct,
                "worst_daily_return_pct": result.worst_daily_return_pct,
                "daily_volatility_pct": result.daily_volatility_pct,
                "annualized_sharpe_ratio": result.annualized_sharpe_ratio,
                "annualized_sortino_ratio": result.annualized_sortino_ratio,
                "max_drawdown_pct": result.max_drawdown_pct,
                "weekly_return_target_pct": result.weekly_return_target_pct,
                "weekly_observation_weeks": result.weekly_observation_weeks,
                "weekly_target_weeks_met": result.weekly_target_weeks_met,
                "weekly_target_hit_rate_pct": result.weekly_target_hit_rate_pct,
                "best_weekly_return_pct": result.best_weekly_return_pct,
                "worst_weekly_return_pct": result.worst_weekly_return_pct,
                "weekly_performance": result.weekly_performance,
                "assumed_additional_latency_ms": result.assumed_additional_latency_ms,
                "report_timezone": result.report_timezone,
                "blocked_loss_sell_count": result.blocked_loss_sell_count,
                "blocked_below_target_sell_count": result.blocked_below_target_sell_count,
                "unrealized_pnl_after_estimated_exit_fee": result.unrealized_pnl,
                "open_position": result.open_position,
                "policy": (
                    "No loss sale. SELL only when net PnL after estimated entry and exit "
                    "fees is positive and net return is at least +1.5%. Daily and weekly "
                    "targets are scorecard benchmarks, never forced entries or position-size escalation."
                ),
                "latency_policy": (
                    "ASSUMED_ADDITIONAL_LATENCY_MS applies only as a backtest assumption. "
                    "No live execution is implemented; market/network/order/fill latency is not zero or guaranteed."
                ),
            },
        })

    report = {
        "risk_notice": (
            "Daily return escalation and weekly >20% target are benchmarks, not guarantees. "
            "No-loss selling can lock capital in a falling asset indefinitely; marked-to-market equity can fall. "
            "Targets never force a new trade or larger position."
        ),
        "report_timezone": "Asia/Ho_Chi_Minh",
        "history_policy": "All available OKX historical candles by default, subject to API retention and 100000-bar safety cap; earliest retrieved timestamp is reported per asset.",
        "assumed_additional_latency_ms": settings.assumed_additional_latency_ms,
        "news_intelligence": {
            "latest_assessment_as_of": latest_news.get("as_of") if latest_news else None,
            "latest_assessment_imported_at": latest_news.get("imported_at") if latest_news else None,
            "max_age_hours": args.news_max_age_hours,
            "malformed_history_records_skipped": skipped_news_records,
            "mode": "manual_chatgpt_web_prompt_and_import",
            "strategy_effect": "none",
        },
        "assets": output,
    }
    if args.btc_daily_csv:
        historical_btc = load_ohlcv_csv(args.btc_daily_csv)
        report["btc_halving_event_study"] = halving_event_study(historical_btc)
        report["btc_halving_phase_performance"] = halving_phase_forward_returns(historical_btc)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
