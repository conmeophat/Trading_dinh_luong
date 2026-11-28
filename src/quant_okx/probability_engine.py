"""Scenario-based probability forecasts for BTC/ETH/SOL.

The statistical forecaster is deliberately separate from the Rust trade signal:
it produces distributions and scenario frequencies, not guaranteed outcomes.
All probabilities are raw model frequencies until walk-forward calibration exists.
"""
from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pandas as pd

from . import _rust_engine
from .config import ALLOWED_INSTRUMENTS, load_settings
from .forecast_tracking import record_engine_forecast
from .okx_client import OKXPublicClient
from .portfolio_brain import evaluate_portfolio_brain
from .quant_factors import add_quant_factors, factor_snapshot

ASSETS = ("BTC", "ETH", "SOL")
BARS_PER_DAY = {"1H": 24, "4H": 6, "1D": 1}
DEFAULT_HORIZONS_DAYS = (1, 7, 30, 90)
MODEL_WEIGHTS = {"block_bootstrap": 0.50, "student_t": 0.30, "gaussian": 0.20}


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def classify_wyckoff_context(candles: pd.DataFrame) -> dict[str, Any]:
    """Heuristic Wyckoff-style context; labels are not objective ground truth."""
    if len(candles) < 60:
        return {
            "label": "insufficient_history",
            "confidence_pct": None,
            "evidence": ["Cần ít nhất 60 nến."],
            "role": "qualitative_context_only",
        }
    frame = candles.tail(80).copy()
    close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
    high = pd.to_numeric(frame["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(frame["low"], errors="coerce").to_numpy(dtype=float)
    volume = (
        pd.to_numeric(frame["volume"], errors="coerce").to_numpy(dtype=float)
        if "volume" in frame else np.ones(len(frame), dtype=float)
    )
    support = float(np.min(low[-60:-5]))
    resistance = float(np.max(high[-60:-5]))
    latest_close = float(close[-1])
    latest_low = float(low[-1])
    latest_high = float(high[-1])
    range_width = max(resistance - support, 1e-12)
    range_position = (latest_close - support) / range_width
    trend_20 = latest_close / max(float(close[-21]), 1e-12) - 1.0
    recent_volume = float(np.nanmean(volume[-5:]))
    prior_volume = float(np.nanmean(volume[-30:-5]))
    volume_ratio = recent_volume / max(prior_volume, 1e-12)
    spring = latest_low < support * 0.998 and latest_close > support
    upthrust = latest_high > resistance * 1.002 and latest_close < resistance
    evidence: list[str] = [
        f"Vị trí giá trong biên 55 nến: {range_position:.2f}",
        f"Biến động giá 20 nến: {trend_20 * 100:.2f}%",
        f"Volume 5 nến / 25 nến trước: {volume_ratio:.2f}x",
    ]
    if spring:
        label, confidence = "possible_spring_accumulation", 62.0
        evidence.append("Có râu nến xuyên hỗ trợ rồi đóng cửa trở lại phía trên.")
    elif upthrust:
        label, confidence = "possible_upthrust_distribution", 62.0
        evidence.append("Có nến xuyên kháng cự rồi đóng cửa trở lại phía dưới.")
    elif range_position <= 0.25 and trend_20 < -0.03 and volume_ratio > 1.15:
        label, confidence = "possible_accumulation_watch", 52.0
        evidence.append("Giá nằm gần đáy biên sau nhịp giảm; volume tăng có thể là hấp thụ hoặc bán tháo.")
    elif range_position >= 0.75 and trend_20 > 0.03 and volume_ratio > 1.15:
        label, confidence = "possible_distribution_watch", 52.0
        evidence.append("Giá nằm gần đỉnh biên sau nhịp tăng; volume tăng cần được xác nhận.")
    elif trend_20 > 0.04:
        label, confidence = "markup_like_trend", 45.0
    elif trend_20 < -0.04:
        label, confidence = "markdown_like_trend", 45.0
    else:
        label, confidence = "trading_range_or_transition", 35.0
    return {
        "label": label,
        "confidence_pct": confidence,
        "support_estimate": round(support, 6),
        "resistance_estimate": round(resistance, 6),
        "range_position_0_to_1": round(float(range_position), 4),
        "volume_ratio": round(float(volume_ratio), 4),
        "evidence": evidence,
        "role": "qualitative_context_only",
        "warning": (
            "Wyckoff là khung diễn giải giá-volume; nhãn có thể đổi khi có nến mới, "
            "không được xem là xác suất đã hiệu chuẩn."
        ),
    }


def benner_cycle_context(year: int | None = None) -> dict[str, Any]:
    """Expose the commonly circulated Benner calendar extension as a weak annotation."""
    from datetime import datetime, timezone

    selected_year = year or datetime.now(timezone.utc).year
    panic_years = {2019, 2035, 2053}
    high_price_years = {2016, 2026, 2034, 2043, 2053}
    hard_times_years = {2023, 2032, 2039, 2050, 2059}
    labels = []
    if selected_year in panic_years:
        labels.append("panic_cycle_annotation")
    if selected_year in high_price_years:
        labels.append("high_price_sell_timing_annotation")
    if selected_year in hard_times_years:
        labels.append("hard_times_low_price_annotation")
    return {
        "year": selected_year,
        "labels": labels or ["no_listed_marker_for_year"],
        "role": "historical_calendar_context_only",
        "model_weight_in_engine_probability": 0.0,
        "warning": (
            "Bản mở rộng lưu hành của sơ đồ Benner có nhiều cách ghi năm; "
            "đây là chu kỳ hàng hóa/kinh tế Mỹ thế kỷ 19, chưa được kiểm chứng "
            "cho BTC/ETH/SOL. Không cộng điểm hoặc ép xác suất theo năm."
        ),
    }


def forecast_from_candles(
    candles: pd.DataFrame,
    instrument: str,
    bar: str,
    *,
    simulations: int = 6000,
    seed: int = 20261127,
    fee_rate: float = 0.001,
    scalp_min_probability: float = 0.70,
    scalp_min_expected_net_return_pct: float = 1.5,
    intraday_confirmation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run an uncalibrated, three-model Monte Carlo scenario ensemble."""
    pair = instrument.upper()
    if pair not in ALLOWED_INSTRUMENTS:
        raise ValueError(f"Tài sản chưa được hỗ trợ: {pair}")
    timeframe = bar.upper()
    if timeframe not in BARS_PER_DAY:
        raise ValueError("Khung nến chỉ nhận 1H, 4H hoặc 1D.")
    if not 1000 <= simulations <= 50000:
        raise ValueError("simulations phải nằm trong khoảng 1.000 đến 50.000.")
    if not math.isfinite(fee_rate) or not 0 <= fee_rate < 0.1:
        raise ValueError("fee_rate phải nằm trong [0, 0.1).")
    if not 0.5 <= scalp_min_probability < 1.0:
        raise ValueError("scalp_min_probability phải nằm trong [0.5, 1).")
    if not math.isfinite(scalp_min_expected_net_return_pct):
        raise ValueError("scalp_min_expected_net_return_pct phải hữu hạn.")
    required = {"open", "high", "low", "close"}
    missing = required - set(candles.columns)
    if missing:
        raise ValueError(f"Thiếu cột OHLC nến: {sorted(missing)}")

    frame = candles.copy()
    if "timestamp" in frame.columns:
        frame = frame.sort_values("timestamp", kind="stable")
    for column in ("open", "high", "low", "close"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if "volume" in frame.columns:
        frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce")
    else:
        frame["volume"] = 1.0

    o = frame["open"].to_numpy(dtype=float)
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    volume = frame["volume"].to_numpy(dtype=float)
    valid = (
        np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(close)
        & np.isfinite(volume) & (o > 0) & (h > 0) & (l > 0) & (close > 0)
        & (volume >= 0) & (h >= np.maximum(o, close)) & (l <= np.minimum(o, close))
    )
    if not bool(np.all(valid)):
        raise ValueError("Dữ liệu OHLCV chứa nến lỗi, không hữu hạn hoặc high/low không khớp open/close.")
    frame = frame.reset_index(drop=True)
    candles = frame
    o = frame["open"].to_numpy(dtype=float)
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    volume = frame["volume"].to_numpy(dtype=float)
    if close.size < 60:
        raise ValueError("Cần ít nhất 60 nến OHLCV hợp lệ.")

    log_returns = np.diff(np.log(close))
    if log_returns.size < 40:
        raise ValueError("Cần tối thiểu 40 suất sinh lợi lịch sử.")

    # KiT-inspired causal candle state:
    # [log gap, log body, log upper wick, log lower wick, log(volume / prior EMA)].
    # EMA for bar t only uses volume from bars strictly before t.
    half_life_bars = 5.0 * BARS_PER_DAY[timeframe]
    volume_alpha = 1.0 - 2.0 ** (-1.0 / half_life_bars)
    volume_ema = float(volume[0])
    candle_features: list[list[float]] = []
    for index in range(1, len(close)):
        body_high = max(float(o[index]), float(close[index]))
        body_low = min(float(o[index]), float(close[index]))
        gap = math.log(float(o[index]) / float(close[index - 1]))
        body = math.log(float(close[index]) / float(o[index]))
        upper_wick = math.log(float(h[index]) / body_high)
        lower_wick = math.log(body_low / float(l[index]))
        relative_volume = math.log((float(volume[index]) + 1.0) / (volume_ema + 1.0))
        candle_features.append([
            gap, body, max(0.0, upper_wick), max(0.0, lower_wick), relative_volume,
        ])
        volume_ema = (1.0 - volume_alpha) * volume_ema + volume_alpha * float(volume[index])
    current_price = float(close[-1])
    block_length = max(2, min(20, int(round(math.sqrt(log_returns.size) / 2.0))))
    bars_per_day = BARS_PER_DAY[timeframe]
    native_input = {
        "log_returns": log_returns.tolist(),
        "candle_features": candle_features,
        "current_price": current_price,
        "simulations": simulations,
        "seed": int(seed),
        "fee_rate": fee_rate,
        "block_length": block_length,
        "bars_per_day": bars_per_day,
        "horizons_days": list(DEFAULT_HORIZONS_DAYS),
    }
    try:
        native_result = json.loads(
            _rust_engine.probability_forecast_json(
                json.dumps(native_input, separators=(",", ":"), allow_nan=False)
            )
        )
    except Exception as exc:
        raise RuntimeError(f"Rust probability engine không chạy được: {exc}") from exc

    horizon_results = native_result["horizons"]

    factors = add_quant_factors(candles)
    snapshot = factor_snapshot(factors, pair)
    rust_context: dict[str, Any] | None = None
    if len(candles) >= 60:
        try:
            brain = evaluate_portfolio_brain(candles, available_cash=100.0)
            quant = brain.get("quant", {})
            rust_context = {
                "engine": "rust",
                "model_version": quant.get("version"),
                "score": quant.get("composite_score"),
                "action": quant.get("action"),
                "regime": quant.get("regime"),
                "internal_confidence_pct": quant.get("confidence_pct"),
                "risk_gate": quant.get("risk_gate"),
                "regime_policy": quant.get("regime_policy"),
                "role": "independent_technical_context_not_probability",
            }
        except Exception as exc:
            rust_context = {"engine": "rust", "error": str(exc)}

    one_day = horizon_results["1d"]["ensemble"]
    one_day_net_probability = float(one_day["probability_net_gain_at_least_1_5pct_after_fees"])
    one_day_expected_net_return = float(one_day["expected_net_return_after_entry_and_exit_fees_pct"])
    rust_regime = (rust_context or {}).get("regime")
    rust_risk_gate = (rust_context or {}).get("risk_gate")
    if not rust_context or "error" in rust_context or not rust_regime or not rust_risk_gate:
        scalp_status = "BLOCKED_RUST_MARKET_CONTEXT_UNAVAILABLE"
    elif rust_risk_gate in {
        "BLOCK_NEW_ENTRY_HIGH_VOLATILITY",
        "BLOCK_NEW_ENTRY_DOWNTREND",
        "INSUFFICIENT_MODEL_COVERAGE",
    } or rust_regime in {"high_volatility", "bear_trend"}:
        scalp_status = "BLOCKED_BY_MARKET_RISK_GATE"
    elif intraday_confirmation is not None and intraday_confirmation.get("status") != "COMPLETE":
        scalp_status = "BLOCKED_INTRADAY_CONFIRMATION_UNAVAILABLE"
    elif intraday_confirmation is not None and intraday_confirmation.get("confirmation") == "BEARISH_OR_RISK_BLOCKED":
        scalp_status = "BLOCKED_BY_INTRADAY_CONFIRMATION"
    elif intraday_confirmation is not None and intraday_confirmation.get("confirmation") != "BULLISH_CONFIRMED":
        scalp_status = "WAIT_FOR_INTRADAY_CONFIRMATION"
    elif (
        one_day_net_probability >= scalp_min_probability
        and one_day_expected_net_return >= scalp_min_expected_net_return_pct
    ):
        scalp_status = (
            "SIDEWAYS_GRID_SCALP_RESEARCH_CANDIDATE"
            if rust_regime == "range_or_transition"
            else "SCALP_RESEARCH_CANDIDATE"
        )
    else:
        scalp_status = "WAIT_PROBABILITY_OR_EXPECTED_NET_PNL_TOO_LOW"

    scalp_gate = {
        "horizon": "1d",
        "target_net_return_after_fees_pct": 1.5,
        "probability_net_return_at_least_target": one_day_net_probability,
        "minimum_probability_screen": scalp_min_probability,
        "expected_net_return_after_fees_pct": one_day_expected_net_return,
        "minimum_expected_net_return_screen_pct": scalp_min_expected_net_return_pct,
        "round_trip_fee_rate_assumption": fee_rate,
        "rust_regime": rust_regime,
        "rust_risk_gate": rust_risk_gate,
        "intraday_confirmation": (
            intraday_confirmation.get("confirmation") if intraday_confirmation else "NOT_REQUESTED"
        ),
        "status": scalp_status,
        "role": "research_screen_only_not_an_order_or_calibrated_probability",
        "warning": (
            "P(net return >=1.5%) trong scalp_gate là tần suất mô phỏng giá cuối kỳ sau phí; "
            "chưa hiệu chuẩn ngoài mẫu. Chỉ số first-touch nằm riêng trong path_risk và cũng chỉ là OHLC mô phỏng."
        ),
    }

    last_candle_open = pd.Timestamp(candles.iloc[-1]["timestamp"])
    bar_duration = {"1H": pd.Timedelta(hours=1), "4H": pd.Timedelta(hours=4), "1D": pd.Timedelta(days=1)}[timeframe]
    forecast_as_of = (last_candle_open + bar_duration).isoformat()

    return {
        "schema_version": 2,
        "instrument": pair,
        "bar": timeframe,
        "as_of": forecast_as_of,
        "current_price": current_price,
        "history_candles": int(len(candles)),
        "history_returns": int(log_returns.size),
        "history_limit_requested": int(len(candles)),
        "history_start_utc": str(candles.iloc[0].get("timestamp")),
        "history_end_utc": str(candles.iloc[-1].get("timestamp")),
        "history_span_days": round(
            (pd.Timestamp(candles.iloc[-1]["timestamp"]) - pd.Timestamp(candles.iloc[0]["timestamp"])).total_seconds() / 86400.0,
            2,
        ),
        "simulations_per_horizon": simulations,
        "models": native_result["model_weights"],
        "probability_engine": {
            "engine": native_result["engine"],
            "engine_version": native_result["engine_version"],
            "algorithm": native_result["algorithm"],
            "seed": native_result["seed"],
            "simulations_per_horizon": native_result["simulations_per_horizon"],
        },
        "block_length_bars": native_result["block_length_bars"],
        "horizons": horizon_results,
        "scalp_gate": scalp_gate,
        "intraday_confirmation": intraday_confirmation,
        "quant_factors": snapshot,
        "rust_quant_context": rust_context,
        "wyckoff_context": classify_wyckoff_context(candles),
        "benner_context": benner_cycle_context(),
        "calibration": {
            "status": "NOT_CALIBRATED",
            "real_world_accuracy": None,
            "note": (
                "Tần suất mô phỏng là xác suất thô có điều kiện theo mô hình, "
                "không phải xác suất thực tế đã được chứng minh. Sai số Monte Carlo "
                "chỉ đo nhiễu lấy mẫu mô phỏng, không đo sai số mô hình."
            ),
        },
        "limitations": [
            "Các path OHLC được dựng bằng log-ratio gap/body/wicks và volume tương đối; chỉ là kịch bản tổng hợp từ lịch sử, không phải dự báo đã huấn luyện như KiT.",
            "Barrier first-touch dùng high/low mô phỏng; nếu cùng một nến chạm cả hai phía, thứ tự được đánh dấu không rõ. Không mô phỏng tick, order book hoặc khớp lệnh.",
            "Kết quả phụ thuộc dữ liệu đầu vào, khung nến, giả định phân phối và seed.",
            "Các tài sản crypto có đuôi dày, thay đổi chế độ và cú sốc ngoài mẫu.",
            "Wyckoff và Benner chỉ là bối cảnh; Benner không được dùng để tăng xác suất.",
            "Không phải dự báo chắc chắn, không phải lệnh mua/bán.",
        ],
    }


def forecast_asset(
    instrument: str,
    *,
    bar: str | None = None,
    candle_limit: int | None = None,
    history_limit: int | None = None,
    simulations: int = 6000,
    include_prediction_markets: bool = True,
) -> dict[str, Any]:
    """Fetch multiple years of OKX candles and create one asset forecast."""

    pair = instrument.upper()
    if pair not in ALLOWED_INSTRUMENTS:
        raise ValueError(f"Tài sản chưa được hỗ trợ: {pair}")
    settings = load_settings()
    effective_bar = (bar or settings.bar).upper()
    limit = candle_limit if candle_limit is not None else history_limit
    if limit is not None and not 100 <= limit <= 100000:
        raise ValueError("history_limit phải từ 100 đến 100.000 nến, hoặc None để lấy toàn bộ.")
    client = OKXPublicClient(settings.base_url)
    candles = client.get_history_candles(pair, effective_bar, limit=limit, closed_only=True)
    if len(candles) < 100:
        raise RuntimeError(f"{pair}: chỉ có {len(candles)} nến đã đóng; cần ít nhất 100.")
    from .multi_timeframe import build_intraday_confirmation

    intraday_confirmation = build_intraday_confirmation(
        client, pair, fee_rate=settings.fee_rate
    )
    result = forecast_from_candles(
        candles, pair, effective_bar, simulations=simulations,
        fee_rate=settings.fee_rate,
        intraday_confirmation=intraday_confirmation,
    )
    try:
        result["tracking_records_added"] = record_engine_forecast(result)
    except Exception as exc:
        result["tracking_warning"] = str(exc)
    result["history_collection"] = {
        "mode": candles.attrs.get("history_mode", "unknown"),
        "history_complete": candles.attrs.get("history_complete"),
        "safety_cap_reached": candles.attrs.get("history_safety_cap_reached", False),
        "oldest_candle_utc": str(candles.iloc[0]["timestamp"]),
        "newest_candle_utc": str(candles.iloc[-1]["timestamp"]),
        "rows": len(candles),
    }
    if include_prediction_markets:
        try:
            from .prediction_markets import fetch_prediction_market_context
            result["prediction_markets"] = fetch_prediction_market_context(pair.split("-")[0])
        except Exception as exc:
            result["prediction_markets"] = {"status": "unavailable", "error": str(exc)}
    return result


def forecast_all_assets(
    *,
    bar: str | None = None,
    candle_limit: int | None = None,
    history_limit: int | None = None,
    simulations: int = 6000,
) -> dict[str, Any]:
    reports = []
    errors = []
    for instrument in ALLOWED_INSTRUMENTS:
        try:
            reports.append(forecast_asset(
                instrument, bar=bar, candle_limit=candle_limit,
                history_limit=history_limit, simulations=simulations,
                include_prediction_markets=True
            ))
        except Exception as exc:
            errors.append({"instrument": instrument, "error": str(exc)})
    return {
        "schema_version": 1,
        "assets": reports,
        "errors": errors,
        "note": "BTC/ETH/SOL được mô phỏng riêng; đây không phải mô hình tương quan danh mục.",
    }


def format_probability_forecast(report: dict[str, Any]) -> str:
    """Render one or many forecast reports for Telegram/terminal."""
    assets = report.get("assets") if isinstance(report.get("assets"), list) else [report]
    lines = [
        "🧮 QUANT PROBABILITY ENGINE — KỊCH BẢN THỐNG KÊ",
        "Xác suất dưới đây là tần suất mô phỏng thô, chưa hiệu chuẩn.",
        "",
    ]
    for item in assets:
        if not isinstance(item, dict) or "instrument" not in item:
            continue
        asset = item["instrument"].split("-")[0]
        lines.extend([
            f"{asset} | {item.get('bar')} | Giá tham chiếu: {item.get('current_price'):,.4f} USDT",
            f"Nến lịch sử: {item.get('history_candles')} | Mô phỏng/hạn: {item.get('simulations_per_horizon'):,}",
        ])
        engine = item.get("probability_engine") or {}
        lines.append(
            f"Engine xác suất: {engine.get('engine', 'N/A')} | "
            f"{engine.get('algorithm', 'N/A')} | v{engine.get('engine_version', 'N/A')}"
        )
        confirmation = item.get("intraday_confirmation") or {}
        lines.append(
            f"  Xác nhận đa khung 30S/5M/15M: {confirmation.get('confirmation', 'N/A')}"
            f" | điểm tổng {confirmation.get('weighted_score', 'N/A')}"
            f" | tăng {confirmation.get('bullish_count', 0)}/3"
            f" | giảm/rủi ro {confirmation.get('bearish_count', 0)}/3"
        )
        for timeframe in ("30S", "5M", "15M"):
            lower = confirmation.get("timeframes", {}).get(timeframe, {})
            if lower.get("status") == "OK":
                lines.append(
                    f"    {timeframe}: {lower.get('action')} | score {lower.get('score')}"
                    f" | regime {lower.get('regime')} | {lower.get('risk_gate')}"
                )
            else:
                lines.append(f"    {timeframe}: KHÔNG CÓ DỮ LIỆU — {lower.get('error', 'N/A')}")
        for days in DEFAULT_HORIZONS_DAYS:
            horizon = f"{days}d"
            value = item.get("horizons", {}).get(horizon)
            if not value:
                continue
            summary = value["ensemble"]
            q = summary["price_quantiles_usdt"]
            lines.append(
                f"  {horizon}: P(tăng) {summary['probability_up'] * 100:.1f}%"
                f" | P(giảm) {summary['probability_down'] * 100:.1f}%"
            )
            lines.append(
                f"    P(lãi >=5%) {summary['probability_gain_at_least_5pct'] * 100:.1f}%"
                f" | P(lỗ >=5%) {summary['probability_loss_at_least_5pct'] * 100:.1f}%"
            )
            lines.append(
                f"    Dải giá mô phỏng P10/P50/P90: {q['p10']:,.4f}"
                f" / {q['p50']:,.4f} / {q['p90']:,.4f} USDT"
            )
            lines.append(
                f"    Độ lớn dịch chuyển kỳ vọng E[|log return|]: "
                f"{summary['expected_absolute_log_return_pct']:.2f}%"
                f" | Độ phân tán lợi suất cuối kỳ: "
                f"{summary['terminal_log_return_dispersion_pct']:.2f}%"
            )
            lines.append(
                f"    ES 5% PNL ròng: {summary['expected_shortfall_5pct_net_return_pct']:.2f}%"
                f" | Tệ nhất mô phỏng: {summary['worst_simulated_net_return_pct']:.2f}%"
            )
            path_risk = summary["path_risk"]
            lines.append(
                f"    Path DD P50/P95/tệ nhất: {path_risk['max_drawdown_p50_pct']:.2f}%"
                f" / {path_risk['max_drawdown_p95_pct']:.2f}%"
                f" / {path_risk['max_drawdown_worst_pct']:.2f}%"
                f" | Vol mỗi nến TB: {path_risk['mean_realized_volatility_per_bar_pct']:.3f}%"
            )
            lines.append(
                f"    P(chạm mục tiêu ròng +1,5% trước giảm gộp 5%): "
                f"{path_risk['probability_net_target_1_5pct_before_gross_adverse_5pct'] * 100:.1f}%"
                f" | P(giảm trước): "
                f"{path_risk['probability_gross_adverse_5pct_before_net_target_1_5pct'] * 100:.1f}%"
                f" | Cùng nến/không rõ thứ tự: "
                f"{path_risk['probability_both_barriers_touched_same_bar'] * 100:.1f}%"
            )
            lines.append("    Mốc -5% chỉ là phép đo rủi ro tham khảo, không phải lệnh cắt lỗ.")
        rust = item.get("rust_quant_context") or {}
        wyckoff = item.get("wyckoff_context") or {}
        scalp = item.get("scalp_gate") or {}
        scalp_expected = scalp.get("expected_net_return_after_fees_pct")
        scalp_expected_text = "N/A" if scalp_expected is None else f"{float(scalp_expected):.2f}%"
        lines.extend([
            f"  Scalp 1 ngày: {scalp.get('status', 'N/A')}",
            f"    P(PNL ròng >= +1,5% sau phí): {float(scalp.get('probability_net_return_at_least_target', 0))*100:.1f}%"
            f" | E[PNL ròng]: {scalp_expected_text}",
            f"  Rust Quant: {rust.get('action', 'N/A')} | điểm {rust.get('score', 'N/A')}"
            f" | regime {rust.get('regime', 'N/A')}",
            f"  Wyckoff heuristic: {wyckoff.get('label', 'N/A')}"
            f" | độ mạnh quy tắc {wyckoff.get('confidence_pct', 'N/A')}",
            f"  Benner: {', '.join(item.get('benner_context', {}).get('labels', [])) or 'không có'}"
            " (trọng số xác suất = 0%)",
        ])
        market_context = item.get("prediction_markets") or {}
        for source, source_data in market_context.get("sources", {}).items():
            markets = source_data.get("markets", []) if isinstance(source_data, dict) else []
            lines.append(f"  {source}: {len(markets)} thị trường phù hợp tìm thấy")
            for market in markets[:3]:
                lines.append(
                    f"    YES {market.get('yes_probability', 0) * 100:.1f}%"
                    f" | {str(market.get('question', ''))[:120]}"
                )
        lines.append("")
    if report.get("errors"):
        lines.append("LỖI DỮ LIỆU:")
        for error in report["errors"]:
            lines.append(f"  {error['instrument']}: {error['error']}")
    lines.extend([
        "Lưu ý: P(tăng) nghĩa là giá cuối kỳ cao hơn giá tại AS_OF; không phải xác suất khớp lệnh hoặc có lãi sau phí.",
        "Sai số Monte Carlo chỉ phản ánh số lần lấy mẫu, không phản ánh sai số mô hình hay cú sốc ngoài dự kiến.",
        "Không cộng điểm Wyckoff/Benner hoặc thị trường prediction vào P(tăng) khi câu hỏi/hạn thanh toán không tương đương.",
        "Không có xác suất/độ chính xác 100% được bảo đảm.",
    ])
    return "\n".join(lines)
