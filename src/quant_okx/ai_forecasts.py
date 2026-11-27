"""Manual three-AI forecast prompts, validation and consensus ledger."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

DEFAULT_STORE = Path("data/ai_forecasts.jsonl")
PROVIDERS = {"chatgpt", "deepseek", "gemini"}
ASSETS = {"BTC", "ETH", "SOL"}
HORIZONS = {"1d", "7d", "30d", "90d"}
BARS = {"1H", "4H", "1D"}


class AIForecastError(ValueError):
    pass


def _extract_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^\s*```(?:json)?\s*", "", raw, flags=re.I)
        raw = re.sub(r"\s*```\s*$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise AIForecastError("Không tìm thấy đối tượng JSON trong câu trả lời AI.")
    try:
        value = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AIForecastError(f"JSON AI không hợp lệ: {exc}") from exc
    if not isinstance(value, dict):
        raise AIForecastError("JSON AI phải là một object.")
    return value


def parse_ai_forecast(text: str, *, imported_at: datetime | None = None) -> dict[str, Any]:
    value = _extract_json(text)
    provider = str(value.get("provider", "")).lower().strip()
    if provider not in PROVIDERS:
        raise AIForecastError("provider phải là chatgpt, deepseek hoặc gemini.")
    as_of = value.get("as_of")
    if not isinstance(as_of, str):
        raise AIForecastError("Thiếu as_of dạng ISO-8601 có múi giờ.")
    try:
        parsed_as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AIForecastError("as_of không phải thời gian ISO-8601 hợp lệ.") from exc
    if parsed_as_of.tzinfo is None:
        raise AIForecastError("as_of phải có múi giờ, ví dụ +07:00 hoặc Z.")
    forecasts = value.get("forecasts")
    if not isinstance(forecasts, list) or not forecasts:
        raise AIForecastError("forecasts phải là một danh sách không rỗng.")

    normalized = []
    seen = set()
    for item in forecasts:
        if not isinstance(item, dict):
            raise AIForecastError("Mỗi phần tử forecasts phải là object.")
        asset = str(item.get("asset", "")).upper()
        horizon = str(item.get("horizon", "")).lower()
        key = (asset, horizon)
        if asset not in ASSETS or horizon not in HORIZONS or key in seen:
            raise AIForecastError(f"Tài sản/khung dự báo không hợp lệ hoặc lặp: {key}.")
        seen.add(key)
        try:
            probability = float(item["probability_up"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AIForecastError(f"{asset}/{horizon} thiếu probability_up.") from exc
        if not 0.0 <= probability <= 1.0:
            raise AIForecastError(f"{asset}/{horizon}: probability_up phải nằm trong [0,1].")
        bar = str(item.get("bar", "")).upper()
        if bar and bar not in BARS:
            raise AIForecastError(f"Khung nến không hợp lệ cho {asset}/{horizon}: {bar}.")
        forecast = {
            "asset": asset,
            "horizon": horizon,
            "probability_up": probability,
            "probability_down": 1.0 - probability,
            **({"bar": bar} if bar else {}),
        }
        if item.get("reference_price") is not None:
            if not bar:
                raise AIForecastError(f"reference_price của {asset}/{horizon} yêu cầu trường bar.")
            try:
                reference_price = float(item["reference_price"])
            except (TypeError, ValueError) as exc:
                raise AIForecastError(f"reference_price của {asset}/{horizon} phải là số.") from exc
            if not (reference_price > 0 and reference_price < float("inf")):
                raise AIForecastError(f"reference_price của {asset}/{horizon} phải hữu hạn và dương.")
            forecast["reference_price"] = reference_price
        for field in ("price_p10", "price_median", "price_p90", "confidence_pct"):
            if item.get(field) is not None:
                try:
                    number = float(item[field])
                except (TypeError, ValueError) as exc:
                    raise AIForecastError(f"{field} của {asset}/{horizon} phải là số.") from exc
                if not (number >= 0.0 and number < float("inf")):
                    raise AIForecastError(f"{field} của {asset}/{horizon} không hợp lệ.")
                if field == "confidence_pct" and number > 100:
                    raise AIForecastError("confidence_pct phải nằm trong [0,100].")
                forecast[field] = number
        forecast["reasoning_summary"] = str(item.get("reasoning_summary", ""))[:1200]
        forecast["evidence_urls"] = [
            str(url) for url in item.get("evidence_urls", [])
            if isinstance(url, str) and url.startswith("https://")
        ][:12]
        normalized.append(forecast)

    return {
        "schema_version": 1,
        "provider": provider,
        "as_of": parsed_as_of.astimezone(timezone.utc).isoformat(),
        "imported_at": (imported_at or datetime.now(timezone.utc)).isoformat(),
        "forecasts": normalized,
        "limitations": [
            "Đây là ý kiến AI nhập thủ công; không tự xác minh rằng AI đã đọc mọi nguồn.",
            "Độ tự tin do AI tự khai không phải xác suất chính xác.",
            "Không gộp thành xác suất cuối cùng khi chưa có kiểm định độ tin cậy theo từng nhà cung cấp.",
        ],
    }


def save_ai_forecast(record: dict[str, Any], path: str | Path = DEFAULT_STORE) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return target


def import_ai_forecast(text: str, path: str | Path = DEFAULT_STORE) -> dict[str, Any]:
    record = parse_ai_forecast(text)
    save_ai_forecast(record, path)
    return record


def load_ai_forecasts(path: str | Path = DEFAULT_STORE) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    records = []
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                item = json.loads(line)
                if item.get("schema_version") == 1 and item.get("provider") in PROVIDERS:
                    records.append(item)
            except (json.JSONDecodeError, AttributeError):
                continue
    return records


def ai_forecast_consensus(path: str | Path = DEFAULT_STORE) -> dict[str, Any]:
    records = load_ai_forecasts(path)
    latest_by_provider = {}
    for record in records:
        provider = record["provider"]
        if provider not in latest_by_provider or record["imported_at"] > latest_by_provider[provider]["imported_at"]:
            latest_by_provider[provider] = record
    consensus = {}
    for asset in sorted(ASSETS):
        for horizon in sorted(HORIZONS, key=lambda item: ("1d", "7d", "30d", "90d").index(item)):
            values = {}
            for provider, record in latest_by_provider.items():
                match = next(
                    (item for item in record["forecasts"]
                     if item["asset"] == asset and item["horizon"] == horizon),
                    None,
                )
                if match:
                    values[provider] = match["probability_up"]
            if values:
                ordered = sorted(values.values())
                consensus[f"{asset}_{horizon}"] = {
                    "provider_probabilities": values,
                    "median_probability_up": median(ordered),
                    "range_spread_percentage_points": round((ordered[-1] - ordered[0]) * 100.0, 2),
                    "providers_present": len(values),
                    "role": "unweighted_ai_opinion_summary_not_calibrated",
                }
    return {
        "records": len(records),
        "latest_providers": sorted(latest_by_provider),
        "consensus": consensus,
        "note": "Median chỉ tóm tắt ý kiến; không phải xác suất đã hiệu chuẩn và không có trọng số hiệu năng.",
    }


def _prompt_for(provider: str, role: str, report: dict[str, Any]) -> str:
    compact = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    assets = report.get("assets", []) if isinstance(report, dict) else []
    default_bar = next(
        (str(item.get("bar")).upper() for item in assets if isinstance(item, dict) and item.get("bar")),
        "4H",
    )
    return f"""# FORECAST RED-TEAM — {provider.upper()}

Bạn là một nhà nghiên cứu xác suất độc lập. Vai trò riêng của bạn: {role}

MỤC TIÊU
Tạo dự báo xác suất cho BTC, ETH, SOL ở 1 ngày, 7 ngày, 30 ngày và 90 ngày. Không được khẳng định chắc chắn 100%. Phải sử dụng tìm kiếm web nếu khả dụng, ghi thời điểm dữ liệu và URL nguồn. Hãy đưa ra cả luận điểm tăng, giảm và phản biện chính quan điểm của chính bạn.

DỮ LIỆU ENGINE VÀ BỐI CẢNH THỊ TRƯỜNG
{compact}

NGUYÊN TẮC NGHIÊN CỨU
1. Tự kiểm tra tin tức và dữ liệu mới; giữ as_of đúng bằng thời điểm gốc của engine để reference_price và kết quả được chấm cùng một mốc.
2. Phân biệt xác suất giá đóng cửa cao hơn giá hiện tại tại đúng hạn với xác suất chạm một mức giá trong kỳ.
3. Không biến confidence của mô hình, điểm kỹ thuật, volume, Wyckoff hoặc Benner thành xác suất.
4. Wyckoff là diễn giải giá-volume và có thể chỉ rõ sau sự kiện; nêu những dấu hiệu xác nhận và vô hiệu.
5. Benner là chu kỳ lịch sử không được xác nhận cho crypto; chỉ xem như giả thuyết phụ, không dùng như quy luật.
6. Đối với Polymarket/Kalshi, đọc đúng câu hỏi, ngưỡng, thời điểm thanh toán, thanh khoản, spread và khối lượng. Không so sánh các hợp đồng không tương đương.
7. Tìm tin tức mới, phân biệt ngày sự kiện/ngày đăng; ưu tiên nguồn gốc chính thức và nhiều nguồn độc lập.
8. Không bịa dữ liệu. Trường nào không kiểm chứng được thì null và nêu lý do.
9. Không sao chép con số từ các AI khác; đây là dự báo độc lập.
10. Mỗi xác suất phải có luận cứ, độ bất định và điều kiện làm thay đổi dự báo.

ĐỊNH NGHĨA probability_up
P(giá đóng cửa tại thời điểm kết thúc horizon > giá hiện tại tại AS_OF). Xác suất này phải trong khoảng 0 đến 1. Không được dùng xác suất tăng như xác suất đạt lợi nhuận sau phí.

ĐẦU RA
Trả lời phân tích chi tiết trước. Cuối cùng xuất đúng một JSON object không có Markdown fence, theo schema sau:
{{
  "provider": "{provider}",
  "as_of": "ISO-8601 có múi giờ",
  "forecasts": [
    {{
      "asset": "BTC",
      "bar": "{default_bar}",
      "horizon": "1d",
      "reference_price": null,
      "probability_up": 0.53,
      "price_p10": null,
      "price_median": null,
      "price_p90": null,
      "confidence_pct": 55,
      "reasoning_summary": "Tóm tắt bằng chứng và phản biện",
      "evidence_urls": ["https://..."]
    }}
  ]
}}
Tạo đủ 12 dòng forecasts: BTC/ETH/SOL nhân với 1d/7d/30d/90d. Trường bar phải khớp khung nến trong dữ liệu engine. reference_price phải được sao chép chính xác từ current_price của đúng tài sản trong báo cáo engine; không được tự đoán. Dùng null cho mức giá không có cơ sở. Không dùng trường hợp 100% trừ khi là sự kiện toán học tất định; giá crypto không phải tất định. Đảm bảo JSON phân tích được bằng json.loads.
"""


def build_three_ai_prompts(report: dict[str, Any]) -> dict[str, str]:
    return {
        "chatgpt": _prompt_for(
            "chatgpt",
            "Chuyên gia định lượng phản biện: ưu tiên dữ liệu gốc, phân tích chu kỳ/biến động, định lượng rủi ro và tự tìm lỗi trong giả định engine.",
            report,
        ),
        "deepseek": _prompt_for(
            "deepseek",
            "Chuyên gia mô hình xác suất độc lập: xây dựng ba kịch bản bear/base/bull, chú trọng xác suất có điều kiện, phân phối đuôi dày và yếu tố làm đảo chiều.",
            report,
        ),
        "gemini": _prompt_for(
            "gemini",
            "Chuyên gia xác minh thông tin và đối chiếu đa nguồn: tìm các dữ liệu/sự kiện mới nhất, kiểm tra prediction markets, tìm bằng chứng trái chiều và đánh giá độ tin cậy nguồn.",
            report,
        ),
    }
