"""Lower-timeframe confirmation for the 1H/4H/1D probability workflow.

The high-level forecast remains anchored to 1H, 4H or 1D. 30S, 5M and 15M
are independent short-term confirmations, not replacements for the primary
trend and not calibrated probabilities.
"""
from __future__ import annotations

from typing import Any

from .okx_client import OKXPublicClient
from .portfolio_brain import evaluate_portfolio_brain

SUPPORTING_TIMEFRAMES = ("30S", "5M", "15M")
TIMEFRAME_WEIGHTS = {"30S": 0.15, "5M": 0.35, "15M": 0.50}
BLOCKING_RISK_GATES = {
    "BLOCK_NEW_ENTRY_HIGH_VOLATILITY",
    "BLOCK_NEW_ENTRY_DOWNTREND",
    "INSUFFICIENT_MODEL_COVERAGE",
}


def build_intraday_confirmation(
    client: OKXPublicClient,
    instrument: str,
    *,
    fee_rate: float = 0.001,
) -> dict[str, Any]:
    """Fetch and score 30S/5M/15M data independently through the Rust Quant brain."""
    frames: dict[str, dict[str, Any]] = {}
    weighted_score = 0.0
    available_weight = 0.0
    bullish_count = 0
    bearish_count = 0
    blocking_timeframes: list[str] = []

    for timeframe in SUPPORTING_TIMEFRAMES:
        try:
            candles = client.get_supporting_candles(instrument, timeframe, limit=300)
            if len(candles) < 60:
                raise RuntimeError(
                    f"Chỉ có {len(candles)} nến hoàn chỉnh; cần ít nhất 60."
                )

            brain = evaluate_portfolio_brain(
                candles,
                available_cash=100.0,
                fee_rate=fee_rate,
                max_deploy_pct=0.50,
            )
            quant = brain.get("quant", {})
            score = float(quant.get("composite_score", 0.0))
            action = str(quant.get("action", "HOLD"))
            regime = str(quant.get("regime", "unknown"))
            risk_gate = str(quant.get("risk_gate", "unknown"))
            weight = TIMEFRAME_WEIGHTS[timeframe]

            is_bullish = action == "BUY" or (
                regime == "bull_trend" and score >= 20.0
            )
            is_bearish = (
                action == "SELL"
                or regime == "bear_trend"
                or risk_gate in BLOCKING_RISK_GATES
            )
            if is_bullish:
                bullish_count += 1
            elif is_bearish:
                bearish_count += 1

            if timeframe in {"5M", "15M"} and risk_gate in BLOCKING_RISK_GATES:
                blocking_timeframes.append(timeframe)

            weighted_score += score * weight
            available_weight += weight
            frames[timeframe] = {
                "status": "OK",
                "candles": int(len(candles)),
                "last_candle_utc": str(candles.iloc[-1]["timestamp"]),
                "history_mode": candles.attrs.get("history_mode", "unknown"),
                "score": round(score, 3),
                "confidence_pct": round(float(quant.get("confidence_pct", 0.0)), 3),
                "action": action,
                "regime": regime,
                "risk_gate": risk_gate,
                "weight": weight,
                "role": "short_term_confirmation_not_probability",
                "history_details": {
                    key: value
                    for key, value in candles.attrs.items()
                    if key in {
                        "source_bar", "source_rows", "source_oldest_utc",
                        "source_newest_utc", "history_complete",
                    }
                },
            }
        except Exception as exc:
            frames[timeframe] = {
                "status": "UNAVAILABLE",
                "error": str(exc),
                "weight": TIMEFRAME_WEIGHTS[timeframe],
                "role": "short_term_confirmation_not_probability",
            }

    all_available = all(frames[item]["status"] == "OK" for item in SUPPORTING_TIMEFRAMES)
    aggregate_score = (
        weighted_score / available_weight if available_weight > 0 else None
    )

    if not all_available:
        confirmation = "INCOMPLETE_SUPPORTING_DATA"
    elif blocking_timeframes or bearish_count >= 2:
        confirmation = "BEARISH_OR_RISK_BLOCKED"
    elif bullish_count >= 2 and aggregate_score is not None and aggregate_score >= 15.0:
        confirmation = "BULLISH_CONFIRMED"
    else:
        confirmation = "MIXED_OR_NO_BULLISH_CONFIRMATION"

    return {
        "status": "COMPLETE" if all_available else "PARTIAL",
        "instrument": instrument,
        "timeframes": frames,
        "weights": TIMEFRAME_WEIGHTS,
        "weighted_score": (
            round(aggregate_score, 3) if aggregate_score is not None else None
        ),
        "bullish_count": bullish_count,
        "bearish_count": bearish_count,
        "blocking_timeframes": blocking_timeframes,
        "confirmation": confirmation,
        "policy": (
            "Cần ít nhất 2/3 khung 30S, 5M, 15M xác nhận tăng và điểm tổng có trọng số >=15. "
            "Khung 5M/15M có risk gate chặn sẽ không cho xác nhận bullish. "
            "Các điểm này là điểm Quant, không phải xác suất thắng."
        ),
    }
