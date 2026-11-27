"""AI-assisted crypto news scoring and manual import workflow.

This module never places orders and never changes the native Rust strategy.
It validates externally researched scores and exposes them as report context.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ASSETS = ("BTC", "ETH", "SOL")
FACTOR_WEIGHTS: dict[str, Decimal] = {
    "MACRO": Decimal("15"),
    "ETF": Decimal("15"),
    "ONCHAIN": Decimal("15"),
    "SPOT": Decimal("10"),
    "DERIVATIVES": Decimal("10"),
    "SENTIMENT": Decimal("10"),
    "REGULATORY": Decimal("10"),
    "FUNDAMENTALS": Decimal("10"),
    "CROSS_ASSET": Decimal("5"),
}
try:
    _VIETNAM_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except ZoneInfoNotFoundError:  # Windows may not ship an IANA timezone database.
    _VIETNAM_TZ = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")

DEFAULT_STORE = Path("data/news_assessments.jsonl")
DEFAULT_MAX_AGE_HOURS = 6
SCORE_RE = re.compile(
    r"(?im)^\s*(BTC|ETH|SOL)\s*=\s*(N/A|[+-]?\d+(?:\.\d+)?)\s*$"
)
FACTOR_RE = re.compile(
    r"(?im)^\s*(BTC|ETH|SOL)_"
    r"(MACRO|ETF|ONCHAIN|SPOT|DERIVATIVES|SENTIMENT|REGULATORY|FUNDAMENTALS|CROSS_ASSET)"
    r"\s*=\s*(N/A|[+-]?\d+(?:\.\d+)?)\s*$"
)
FIELD_RE = re.compile(r"(?im)^\s*([A-Z_]+)\s*=\s*(.*?)\s*$")


class NewsScoreError(ValueError):
    """Raised when pasted AI output cannot be safely imported."""


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_datetime(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise NewsScoreError(f"Timestamp không hợp lệ: {value!r}") from exc
    if parsed.tzinfo is None:
        raise NewsScoreError("AS_OF phải có múi giờ, ví dụ +07:00 hoặc Z.")
    return parsed.astimezone(timezone.utc)


def _bounded_number(value: str, label: str, minimum: int, maximum: int) -> int | float:
    number = Decimal(value)
    if not number.is_finite() or number < minimum or number > maximum:
        raise NewsScoreError(f"{label} phải nằm trong khoảng {minimum} đến {maximum}.")
    return int(number) if number == number.to_integral_value() else float(number)


def _field_map(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for match in FIELD_RE.finditer(text):
        key, value = match.group(1).upper(), match.group(2).strip()
        if key in fields and fields[key] != value:
            raise NewsScoreError(f"Trường {key} xuất hiện nhiều lần với giá trị khác nhau.")
        fields[key] = value
    return fields


def parse_ai_assessment(text: str, *, imported_at: datetime | None = None) -> dict[str, Any]:
    """Parse the fixed AI output block, validate values and recompute complete factor sets."""
    if not text or not text.strip():
        raise NewsScoreError("Nội dung dán vào đang trống.")

    imported = imported_at or _now_utc()
    if imported.tzinfo is None:
        raise NewsScoreError("imported_at phải là datetime có múi giờ.")

    fields = _field_map(text)
    reported: dict[str, int | float | None] = {}
    for match in SCORE_RE.finditer(text):
        symbol, raw = match.group(1).upper(), match.group(2).upper()
        value = None if raw == "N/A" else _bounded_number(raw, symbol, -100, 100)
        if symbol in reported and reported[symbol] != value:
            raise NewsScoreError(f"Điểm {symbol} bị lặp với giá trị khác nhau.")
        reported[symbol] = value

    factor_values: dict[str, dict[str, int | float | None]] = {asset: {} for asset in ASSETS}
    for match in FACTOR_RE.finditer(text):
        symbol, factor, raw = match.group(1).upper(), match.group(2).upper(), match.group(3).upper()
        value = None if raw == "N/A" else _bounded_number(raw, f"{symbol}_{factor}", -100, 100)
        if factor in factor_values[symbol] and factor_values[symbol][factor] != value:
            raise NewsScoreError(f"Điểm {symbol}_{factor} bị lặp với giá trị khác nhau.")
        factor_values[symbol][factor] = value

    scores: dict[str, dict[str, Any]] = {}
    for asset in ASSETS:
        factors = factor_values[asset]
        complete_factors = (
            len(factors) == len(FACTOR_WEIGHTS)
            and all(factors.get(name) is not None for name in FACTOR_WEIGHTS)
        )
        computed: float | None = None
        if complete_factors:
            weighted = sum(
                Decimal(str(factors[name])) * weight
                for name, weight in FACTOR_WEIGHTS.items()
            ) / Decimal("100")
            computed = float(weighted.quantize(Decimal("0.1")))

        if asset not in reported and computed is None:
            raise NewsScoreError(
                f"Thiếu điểm tổng {asset} và chưa có đủ 9 điểm thành phần để tự tính."
            )

        reported_score = reported.get(asset)
        final_score = computed if computed is not None else reported_score
        difference = None
        integrity_ok = True
        if computed is not None and reported_score is not None:
            difference = round(abs(computed - float(reported_score)), 2)
            integrity_ok = difference <= 3.0

        scores[asset] = {
            "score": final_score,
            "reported_total": reported_score,
            "computed_from_factors": computed,
            "reported_vs_computed_difference": difference,
            "factor_scores": factors,
            "factor_breakdown_complete": complete_factors,
            "integrity_ok": integrity_ok,
        }

    as_of_raw = fields.get("AS_OF")
    if as_of_raw:
        as_of = _parse_datetime(as_of_raw)
        time_source = "ai_as_of"
    else:
        as_of = imported.astimezone(timezone.utc)
        time_source = "import_time_fallback"

    confidence: dict[str, int | None] = {}
    for asset in ASSETS:
        key = f"CONFIDENCE_{asset}"
        confidence[asset] = (
            _bounded_number(fields[key], key, 0, 100) if key in fields else None
        )

    coverage = (
        _bounded_number(fields["COVERAGE"], "COVERAGE", 0, 100)
        if "COVERAGE" in fields else None
    )
    unverified = None
    if "UNVERIFIED_EVENTS" in fields:
        raw_unverified = fields["UNVERIFIED_EVENTS"]
        try:
            unverified = int(raw_unverified)
        except ValueError as exc:
            raise NewsScoreError("UNVERIFIED_EVENTS phải là số nguyên không âm.") from exc
        if unverified < 0:
            raise NewsScoreError("UNVERIFIED_EVENTS không được âm.")

    scores = {
        asset: {
            **scores[asset],
            "confidence": confidence[asset],
        }
        for asset in ASSETS
    }
    return {
        "schema_version": 1,
        "imported_at": _iso(imported),
        "as_of": _iso(as_of),
        "as_of_source": time_source,
        "scores": scores,
        "coverage_pct": coverage,
        "unverified_events": unverified,
        "top_risk": fields.get("TOP_RISK"),
        "raw_output": text,
    }


def save_assessment(assessment: dict[str, Any], path: str | Path = DEFAULT_STORE) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(assessment, ensure_ascii=False, separators=(",", ":")) + "\n")
    return target


def import_ai_assessment(
    text: str,
    path: str | Path = DEFAULT_STORE,
    *,
    imported_at: datetime | None = None,
) -> dict[str, Any]:
    assessment = parse_ai_assessment(text, imported_at=imported_at)
    save_assessment(assessment, path)
    return assessment


def load_latest_assessment(path: str | Path = DEFAULT_STORE) -> tuple[dict[str, Any] | None, int]:
    """Return newest valid JSONL record and count malformed records skipped."""
    target = Path(path)
    if not target.exists():
        return None, 0
    latest: dict[str, Any] | None = None
    skipped = 0
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if item.get("schema_version") != 1 or not isinstance(item.get("scores"), dict):
                    raise ValueError("unsupported record")
                timestamp = _parse_datetime(item["imported_at"])
                if latest is None or timestamp > _parse_datetime(latest["imported_at"]):
                    latest = item
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                skipped += 1
    return latest, skipped


def _asset_status(
    assessment: dict[str, Any] | None,
    asset: str,
    *,
    now: datetime,
    max_age_hours: float,
) -> dict[str, Any]:
    if assessment is None:
        return {
            "score": None, "status": "missing", "eligible_as_context": False,
            "reason": "Chưa nhập đánh giá tin tức nào.",
        }

    item = assessment.get("scores", {}).get(asset, {})
    score = item.get("score")
    if score is None:
        return {
            "score": None, "status": "missing_score", "eligible_as_context": False,
            "reason": "AI đánh dấu N/A hoặc chưa đủ dữ liệu.",
        }

    as_of = _parse_datetime(assessment["as_of"])
    age_hours = (now.astimezone(timezone.utc) - as_of).total_seconds() / 3600
    if age_hours < -0.25:
        status, reason = "future_timestamp", "Thời điểm đánh giá nằm trong tương lai."
    elif age_hours > max_age_hours:
        status, reason = "stale", f"Điểm đã cũ hơn {max_age_hours:g} giờ."
    elif not item.get("integrity_ok", True):
        status, reason = "integrity_warning", "Tổng điểm AI lệch đáng kể so với điểm thành phần."
    elif assessment.get("as_of_source") != "ai_as_of":
        status, reason = "unverified_timestamp", "Không có AS_OF; hệ thống dùng thời điểm nhập làm mốc."
    elif item.get("confidence") is None or assessment.get("coverage_pct") is None:
        status, reason = "incomplete_metadata", "Thiếu độ tin cậy hoặc tỷ lệ bao phủ."
    elif item["confidence"] < 60 or assessment["coverage_pct"] < 60:
        status, reason = "low_quality", "Độ tin cậy hoặc tỷ lệ bao phủ dưới 60%."
    else:
        status, reason = "fresh", "Đánh giá còn mới và vượt qua kiểm tra chất lượng cơ bản."

    return {
        "score": score,
        "reported_total": item.get("reported_total"),
        "computed_from_factors": item.get("computed_from_factors"),
        "confidence_pct": item.get("confidence"),
        "coverage_pct": assessment.get("coverage_pct"),
        "as_of": assessment.get("as_of"),
        "age_hours": round(age_hours, 2),
        "factor_breakdown_complete": item.get("factor_breakdown_complete", False),
        "status": status,
        "eligible_as_context": status == "fresh",
        "reason": reason,
        "top_risk": assessment.get("top_risk"),
    }


def news_context_for_asset(
    assessment: dict[str, Any] | None,
    asset: str,
    *,
    now: datetime | None = None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> dict[str, Any]:
    """Return validated news context; it is descriptive and never changes BUY/SELL/HOLD."""
    if asset not in ASSETS:
        raise ValueError(f"Unsupported asset: {asset}")
    if max_age_hours <= 0:
        raise ValueError("max_age_hours phải lớn hơn 0.")
    return _asset_status(
        assessment, asset, now=now or _now_utc(), max_age_hours=max_age_hours
    )


def build_news_prompt(
    history_path: str | Path = DEFAULT_STORE,
    *,
    now: datetime | None = None,
) -> str:
    """Build a Vietnamese research prompt using the previous assessment timestamp."""
    current = (now or datetime.now(_VIETNAM_TZ)).astimezone(
        _VIETNAM_TZ
    )
    previous, skipped = load_latest_assessment(history_path)
    if previous:
        since = _parse_datetime(previous["as_of"]).astimezone(_VIETNAM_TZ)
        if since >= current:
            since = current - timedelta(hours=72)
        previous_text = previous["as_of"]
    else:
        since = current - timedelta(hours=72)
        previous_text = "CHƯA CÓ — đây là lần đánh giá đầu tiên"

    factor_keys = ", ".join(
        f"{asset}_{factor}" for asset in ASSETS for factor in FACTOR_WEIGHTS
    )
    factor_weights = "\n".join(
        f"- {name}: {weight}%" for name, weight in FACTOR_WEIGHTS.items()
    )
    return f"""# CRYPTO NEWS & MARKET INTELLIGENCE — BTC / ETH / SOL

Bạn là chuyên gia nghiên cứu thị trường tài sản số. Nhiệm vụ là tìm kiếm và đối chiếu thông tin mới, không phải dự đoán chắc chắn giá và không được tạo lệnh giao dịch.

## Mốc thời gian
- Thời điểm chạy prompt: {current.isoformat(timespec="seconds")}
- Thời điểm đánh giá trước: {previous_text}
- Chỉ rà soát sự kiện mới từ {since.isoformat(timespec="seconds")} đến hiện tại.
- Nếu lần đầu, rà soát tối thiểu 72 giờ gần nhất và đưa thêm bối cảnh dài hạn đang có tác động.
- Múi giờ báo cáo: Asia/Ho_Chi_Minh. Ghi thời điểm sự kiện và thời điểm bài được đăng riêng biệt.

## Tài sản
Chỉ chấm điểm BTC, ETH, SOL. Tách biệt tác động chung của thị trường và tác động đặc thù từng tài sản.

## Quy tắc chống bỏ sót và chống bịa
1. Không thể cam kết bao quát toàn bộ Internet. Hãy rà soát có hệ thống từng nhóm dưới đây, ghi nguồn đã kiểm tra, khoảng thời gian, dữ liệu truy cập được và giới hạn dữ liệu.
2. Tìm kiếm bằng nhiều cách diễn đạt và từ khóa tiếng Anh/tiếng Việt; kiểm tra cả nguồn chính thức, dữ liệu thị trường và báo chí đáng tin cậy.
3. Xác định ngày đăng, ngày xảy ra sự kiện, múi giờ, nội dung gốc và cập nhật mới nhất. Không tính bài cũ được đăng lại là sự kiện mới.
4. Đối chiếu sự kiện quan trọng với nguồn chính thức hoặc ít nhất hai nguồn độc lập khi có thể. Ưu tiên nguồn gốc: Federal Reserve, BLS, BEA, SEC, CFTC, cơ quan quản lý, quỹ/nhà phát hành ETF, tài liệu dự án và dữ liệu on-chain có thể kiểm chứng.
5. Phân biệt: đã xác nhận / đang được đưa tin / chưa xác minh / suy đoán. Không biến tin đồn thành sự thật.
6. Không được suy diễn giao dịch ví lớn thành gom hàng hoặc xả hàng nếu không có bằng chứng. Phân biệt ví sàn, ví lưu ký, chuyển nội bộ, bridge, staking và giao dịch thực.
7. Không bịa số liệu ETF, ví, dòng tiền, funding, OI, thanh lý hoặc volume. Nêu rõ dữ liệu trả phí/không truy cập được.
8. Loại tin trùng lặp; một sự kiện được nhiều báo đưa tin chỉ tính là một sự kiện, đồng thời liệt kê nguồn xác nhận.
9. Nếu không có sự kiện mới trong một nhóm, ghi "không phát hiện sự kiện mới đáng kể" thay vì bỏ qua nhóm.
10. Không đưa khuyến nghị mua/bán cá nhân. Không hứa hẹn lợi nhuận hay độ chính xác tuyệt đối.

## Chín nhóm yếu tố bắt buộc — kiểm tra riêng BTC, ETH và SOL

1. Kinh tế vĩ mô (15%): Fed, lãi suất, phát biểu FOMC, CPI, PCE, việc làm, thất nghiệp, DXY, lợi suất trái phiếu, thanh khoản USD, repo, chính sách tiền tệ và lịch công bố dữ liệu.
2. ETF và tổ chức (15%): dòng tiền vào/ra từng ETF spot, tài sản quản lý, tạo lập/hoàn trả đơn vị, báo cáo tổ chức, công ty niêm yết nắm giữ crypto, quỹ lớn và sản phẩm đầu tư mới. Phân biệt số liệu chính thức và bên tổng hợp.
3. Cá voi và on-chain (15%): dòng tiền lên/xuống sàn, thay đổi số dư sàn, ví lớn, holder dài hạn/ngắn hạn, realized profit/loss, accumulation/distribution, staking, validator, bridge và giao dịch bất thường.
4. Spot market (10%): giá, volume, CVD/Delta nếu có, độ sâu sổ lệnh, bid/ask imbalance, thanh khoản, spread và lệnh lớn. Nêu sàn và thời điểm lấy dữ liệu.
5. Phái sinh (10%): funding, open interest, basis, long/short, liquidation, options, implied volatility, put/call, gamma và rủi ro đòn bẩy. Không dùng một chỉ số đơn lẻ làm kết luận.
6. Tâm lý (10%): Fear & Greed, mạng xã hội, cộng đồng, tìm kiếm, tin nóng, FOMO/FUD, sentiment và mức độ lan truyền. Đánh giá bot/spam nếu có.
7. Pháp lý và địa chính trị (10%): SEC/CFTC, luật/quy định quốc gia, kiện tụng, thuế, lệnh cấm, chiến tranh, trừng phạt, hack, sự cố sàn và rủi ro hệ thống.
8. Nội tại mạng lưới (10%): nâng cấp giao thức, lỗi/hack/outage, hoạt động developer, người dùng, phí, TVL, stablecoin, DApps, token unlock, phát hành/đốt, staking, validator và hoạt động hệ sinh thái.
9. Tài sản liên quan (5%): chứng khoán, Nasdaq/S&P 500, vàng, USD, stablecoin supply/flows, thanh khoản toàn cầu, tương quan và khẩu vị rủi ro.

## Trọng số để hệ thống tự tính lại
{factor_weights}

Mỗi điểm thành phần nằm trong [-100, +100]. Điểm dương có lợi cho giá tương đối; điểm âm bất lợi; gần 0 là trung tính. Điểm phải đo tác động có căn cứ trong khung ngắn/trung hạn, không phải mức tăng/giảm giá dự báo.

## Đầu ra báo cáo
A. Tóm tắt điều hành và thời điểm chốt dữ liệu.
B. Bảng tin quan trọng: tài sản, sự kiện, ngày/giờ, hướng tác động, cường độ, thời hạn ảnh hưởng, trạng thái xác minh, nguồn gốc và URL.
C. Bảng 9 nhóm điểm cho từng tài sản; giải thích ngắn cho từng điểm.
D. Dòng tiền ETF/tổ chức; cá voi/on-chain; spot; phái sinh; tâm lý; rủi ro pháp lý; lịch sự kiện sắp tới.
E. Nêu các nguồn đã kiểm tra, số sự kiện trùng lặp, dữ liệu không truy cập được và nhóm còn thiếu bằng chứng.
F. Đưa điểm tổng hợp độc lập và độ tin cậy 0-100 cho từng tài sản. Không nâng độ tin cậy chỉ vì có nhiều bài báo cùng sao chép một nguồn.
G. Tính điểm tổng hợp theo đúng trọng số. Không tự ý thay đổi trọng số.

## KHỐI MÁY ĐỌC — PHẢI ĐẶT CUỐI CÙNG
Xuất đủ các dòng sau, mỗi dòng một giá trị. Không thêm dấu Markdown vào bên trong khối. Không dùng dấu phẩy thập phân. Nếu không đủ bằng chứng, ghi N/A.

BTC=+X
ETH=+X
SOL=+X

{factor_keys}

AS_OF={current.isoformat(timespec="seconds")}
CONFIDENCE_BTC=0
CONFIDENCE_ETH=0
CONFIDENCE_SOL=0
COVERAGE=0
UNVERIFIED_EVENTS=0
TOP_RISK=mô tả ngắn

Điểm tổng BTC/ETH/SOL phải tương thích với 9 điểm thành phần. Động cơ sẽ tự tính lại điểm tổng từ 9 thành phần nếu đủ dữ liệu; hãy báo cáo và giải thích mọi chênh lệch.
""" + (
        f"\nLưu ý: đã bỏ qua {skipped} dòng lịch sử lỗi định dạng khi đọc lần trước.\n"
        if skipped else ""
    )
