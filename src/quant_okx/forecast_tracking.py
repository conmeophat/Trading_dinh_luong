"""Track forecasts and evaluate them only after their horizons mature.

This module makes probability claims auditable with out-of-sample outcomes.
It does not claim that a good historical score guarantees future accuracy.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

DEFAULT_PREDICTIONS_STORE = Path(os.getenv("FORECAST_PREDICTIONS_STORE_PATH", "data/forecast_predictions.jsonl"))
DEFAULT_OUTCOMES_STORE = Path(os.getenv("FORECAST_OUTCOMES_STORE_PATH", "data/forecast_outcomes.jsonl"))
ALLOWED_ASSETS = {"BTC", "ETH", "SOL"}
ALLOWED_BARS = {"1H", "4H", "1D"}


class ForecastTrackingError(ValueError):
    """Raised for malformed forecast-tracking records."""


def _parse_time(value: str | datetime) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        raise ForecastTrackingError("Thời gian dự báo phải kèm múi giờ.")
    return parsed.astimezone(timezone.utc)


def _load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    records = []
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    records.append(item)
            except json.JSONDecodeError:
                continue
    return records


def _append_unique(
    records: list[dict[str, Any]],
    path: str | Path,
    *,
    id_key: str,
) -> int:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = {
        item.get(id_key) for item in _load_jsonl(target) if item.get(id_key)
    }
    added = 0
    with target.open("a", encoding="utf-8", newline="\n") as handle:
        for record in records:
            identity = record[id_key]
            if identity in existing:
                continue
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            existing.add(identity)
            added += 1
    return added


def _build_record(
    *,
    source: str,
    provider: str,
    asset: str,
    bar: str,
    horizon_days: int,
    as_of: str | datetime,
    reference_price: float,
    probability_up: float,
    model_version: str,
) -> dict[str, Any]:
    symbol = asset.upper()
    timeframe = bar.upper()
    if symbol not in ALLOWED_ASSETS:
        raise ForecastTrackingError(f"Tài sản không được hỗ trợ: {symbol}.")
    if timeframe not in ALLOWED_BARS:
        raise ForecastTrackingError(f"Khung nến không hợp lệ: {timeframe}.")
    if horizon_days not in {1, 7, 30, 90}:
        raise ForecastTrackingError("Horizon phải là 1, 7, 30 hoặc 90 ngày.")
    reference = float(reference_price)
    probability = float(probability_up)
    if not (reference > 0 and reference < float("inf")):
        raise ForecastTrackingError("Giá tham chiếu phải là số hữu hạn dương.")
    if not (0 <= probability <= 1):
        raise ForecastTrackingError("Xác suất phải nằm trong [0,1].")
    origin = _parse_time(as_of)
    target = origin + timedelta(days=horizon_days)
    identity_source = "|".join(map(str, (
        source, provider, symbol, timeframe, horizon_days, origin.isoformat(),
        f"{reference:.12g}", f"{probability:.12g}", model_version,
    )))
    prediction_id = hashlib.sha256(identity_source.encode("utf-8")).hexdigest()[:24]
    return {
        "schema_version": 1,
        "prediction_id": prediction_id,
        "source": source,
        "provider": provider,
        "asset": symbol,
        "instrument": f"{symbol}-USDT",
        "bar": timeframe,
        "horizon_days": horizon_days,
        "as_of": origin.isoformat(),
        "target_time": target.isoformat(),
        "reference_price": reference,
        "probability_up": probability,
        "model_version": model_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def record_engine_forecast(
    report: dict[str, Any],
    path: str | Path = DEFAULT_PREDICTIONS_STORE,
) -> int:
    """Persist engine forecast probabilities so they can be scored later."""
    instrument = str(report.get("instrument", ""))
    if not instrument.endswith("-USDT"):
        return 0
    asset = instrument.split("-")[0].upper()
    records = []
    for horizon, item in report.get("horizons", {}).items():
        summary = item.get("ensemble", {})
        records.append(_build_record(
            source="engine",
            provider="native_ensemble",
            asset=asset,
            bar=str(report.get("bar", "1D")),
            horizon_days=int(item.get("horizon_days", horizon.rstrip("d"))),
            as_of=str(report["as_of"]),
            reference_price=float(report["current_price"]),
            probability_up=float(summary["probability_up"]),
            model_version="scenario_ensemble_v1",
        ))
    return _append_unique(records, path, id_key="prediction_id")


def record_ai_forecast(
    report: dict[str, Any],
    path: str | Path = DEFAULT_PREDICTIONS_STORE,
) -> int:
    """Track AI forecasts only when they include a verifiable reference price."""
    records = []
    provider = str(report.get("provider", "")).lower()
    for item in report.get("forecasts", []):
        reference = item.get("reference_price")
        if reference is None:
            continue
        records.append(_build_record(
            source="ai",
            provider=provider,
            asset=str(item["asset"]),
            bar=str(item.get("bar", "1D")),
            horizon_days=int(str(item["horizon"]).rstrip("d")),
            as_of=str(report["as_of"]),
            reference_price=float(reference),
            probability_up=float(item["probability_up"]),
            model_version="manual_web_ai_forecast_v1",
        ))
    return _append_unique(records, path, id_key="prediction_id")


def _load_outcomes(path: str | Path) -> dict[str, dict[str, Any]]:
    return {
        item["prediction_id"]: item
        for item in _load_jsonl(path)
        if item.get("prediction_id")
    }


def _score_records(
    predictions: list[dict[str, Any]],
    outcomes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    groups: dict[tuple[str, str, str, int], list[tuple[float, int]]] = defaultdict(list)
    for prediction in predictions:
        outcome = outcomes.get(prediction.get("prediction_id", ""))
        if not outcome:
            continue
        key = (
            str(prediction.get("source", "unknown")),
            str(prediction.get("provider", "unknown")),
            str(prediction.get("asset", "unknown")),
            int(prediction.get("horizon_days", 0)),
        )
        groups[key].append((
            float(prediction["probability_up"]),
            int(bool(outcome["actual_up"])),
        ))

    scores = []
    for key, observations in sorted(groups.items()):
        probabilities = [item[0] for item in observations]
        actuals = [item[1] for item in observations]
        size = len(observations)
        brier = sum((p - y) ** 2 for p, y in observations) / size
        accuracy = sum((p >= 0.5) == bool(y) for p, y in observations) / size
        calibration_bins = []
        weighted_gap = 0.0
        for bin_index in range(10):
            selected = [
                (p, y) for p, y in observations
                if min(int(p * 10), 9) == bin_index
            ]
            if not selected:
                continue
            mean_probability = sum(p for p, _ in selected) / len(selected)
            observed_rate = sum(y for _, y in selected) / len(selected)
            gap = abs(mean_probability - observed_rate)
            weighted_gap += len(selected) / size * gap
            calibration_bins.append({
                "bin": f"{bin_index / 10:.1f}-{(bin_index + 1) / 10:.1f}",
                "count": len(selected),
                "mean_probability": round(mean_probability, 4),
                "observed_up_rate": round(observed_rate, 4),
            })
        scores.append({
            "source": key[0],
            "provider": key[1],
            "asset": key[2],
            "horizon_days": key[3],
            "sample_size": size,
            "brier_score": round(brier, 6),
            "directional_accuracy_pct": round(accuracy * 100.0, 2),
            "mean_probability_up_pct": round(sum(probabilities) / size * 100.0, 2),
            "observed_up_rate_pct": round(sum(actuals) / size * 100.0, 2),
            "expected_calibration_error_pct": round(weighted_gap * 100.0, 2),
            "calibration_bins": calibration_bins,
        })
    return {
        "scored_predictions": sum(len(items) for items in groups.values()),
        "groups": scores,
        "interpretation": (
            "Brier score là trung bình (p - outcome)^2; thấp hơn tốt hơn, 0 là hoàn hảo. "
            "Directional accuracy dùng ngưỡng 50%. Cần mẫu lớn và kiểm định ngoài mẫu; "
            "mẫu nhỏ không thể chứng minh độ chính xác tương lai."
        ),
    }


def summarize_forecast_scores(
    predictions_path: str | Path = DEFAULT_PREDICTIONS_STORE,
    outcomes_path: str | Path = DEFAULT_OUTCOMES_STORE,
) -> dict[str, Any]:
    predictions = _load_jsonl(predictions_path)
    outcomes = _load_outcomes(outcomes_path)
    pending = sum(
        1 for item in predictions
        if item.get("prediction_id") not in outcomes
    )
    result = _score_records(predictions, outcomes)
    result.update({
        "total_predictions": len(predictions),
        "pending_predictions": pending,
        "outcomes_recorded": len(outcomes),
    })
    return result


def evaluate_matured_forecasts(
    predictions_path: str | Path = DEFAULT_PREDICTIONS_STORE,
    outcomes_path: str | Path = DEFAULT_OUTCOMES_STORE,
    *,
    now: datetime | None = None,
    client: Any | None = None,
    history_limit: int = 5000,
) -> dict[str, Any]:
    """Resolve matured forecasts with the first completed candle at/after target."""
    predictions = _load_jsonl(predictions_path)
    outcomes = _load_outcomes(outcomes_path)
    current = now or datetime.now(timezone.utc)
    current = _parse_time(current)
    pending = [
        item for item in predictions
        if item.get("prediction_id") not in outcomes
        and _parse_time(item["target_time"]) <= current
    ]

    if client is None and pending:
        from .config import load_settings
        from .okx_client import OKXPublicClient
        client = OKXPublicClient(load_settings().base_url)

    market_cache: dict[tuple[str, str], pd.DataFrame] = {}
    errors = []
    new_outcomes = []
    for prediction in pending:
        key = (prediction["instrument"], prediction["bar"])
        if key not in market_cache:
            try:
                market_cache[key] = client.get_history_candles(
                    prediction["instrument"],
                    prediction["bar"],
                    limit=history_limit,
                    closed_only=True,
                )
            except Exception as exc:
                errors.append({
                    "instrument": prediction["instrument"],
                    "bar": prediction["bar"],
                    "error": str(exc),
                })
                market_cache[key] = pd.DataFrame()

        frame = market_cache[key]
        if frame.empty or "timestamp" not in frame or "close" not in frame:
            continue
        target = pd.Timestamp(prediction["target_time"])
        # Never substitute the oldest retained candle when the requested target
        # predates the available history window; that would create look-ahead error.
        if target < pd.Timestamp(frame.iloc[0]["timestamp"]):
            continue
        future = frame.loc[frame["timestamp"] >= target]
        if future.empty:
            continue
        candle = future.iloc[0]
        close = float(candle["close"])
        reference = float(prediction["reference_price"])
        new_outcomes.append({
            "schema_version": 1,
            "prediction_id": prediction["prediction_id"],
            "outcome_time": pd.Timestamp(candle["timestamp"]).isoformat(),
            "outcome_price": close,
            "actual_up": close > reference,
            "realized_return_pct": (close / reference - 1.0) * 100.0,
        })

    added = _append_unique(new_outcomes, outcomes_path, id_key="prediction_id")
    result = summarize_forecast_scores(predictions_path, outcomes_path)
    result.update({
        "newly_scored": added,
        "fetch_errors": errors,
        "note": (
            "Mỗi forecast được đối chiếu với nến đóng cửa đầu tiên có timestamp >= thời điểm mục tiêu. "
            "Nếu chưa có nến tương ứng, forecast vẫn ở trạng thái pending."
        ),
    })
    return result
