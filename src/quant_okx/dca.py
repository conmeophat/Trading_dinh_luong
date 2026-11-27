"""Adaptive multi-level DCA planning backed by the native Rust engine.

This module creates a research plan only. It never submits exchange orders.
"""

from __future__ import annotations

import json
import math
from typing import Any

from . import _rust_engine
from .backtest import _serialize_candles
from .config import ALLOWED_INSTRUMENTS, load_settings
from .okx_client import OKXPublicClient


def normalize_instrument(value: str) -> str:
    """Accept BTC, BTC-USDT or BTC/USDT and return an allowed OKX instrument."""
    normalized = value.strip().upper().replace("/", "-")
    if not normalized.endswith("-USDT"):
        normalized = f"{normalized}-USDT"
    if normalized not in ALLOWED_INSTRUMENTS:
        raise ValueError("Chỉ hỗ trợ BTC, ETH và SOL trên thị trường OKX Spot.")
    return normalized


def calculate_dca_plan(
    instrument: str,
    average_entry_price: float,
    current_quantity: float,
    budget_usdt: float,
    *,
    bar: str = "4H",
    candle_limit: int | None = None,
    fee_rate: float | None = None,
    min_order_usdt: float = 10.0,
    max_levels: int = 12,
) -> dict[str, Any]:
    """Fetch closed OKX candles and ask Rust to build an adaptive DCA ladder."""
    pair = normalize_instrument(instrument)
    bar = bar.upper()
    if bar not in {"1H", "4H", "1D"}:
        raise ValueError("Khung nến DCA chỉ nhận 1H, 4H hoặc 1D.")
    if candle_limit is not None and not 60 <= candle_limit <= 100000:
        raise ValueError("DCA cần từ 60 đến 100.000 nến, hoặc bỏ trống để lấy toàn bộ lịch sử.")
    for value, label in (
        (average_entry_price, "Giá vốn bình quân"),
        (current_quantity, "Số lượng đang nắm giữ"),
        (budget_usdt, "Ngân sách DCA"),
        (min_order_usdt, "Giá trị lệnh tối thiểu"),
    ):
        if not math.isfinite(float(value)) or float(value) <= 0:
            raise ValueError(f"{label} phải là số dương hợp lệ.")
    if not 1 <= max_levels <= 20:
        raise ValueError("Giới hạn tầng DCA phải từ 1 đến 20.")

    settings = load_settings()
    effective_fee = settings.fee_rate if fee_rate is None else float(fee_rate)
    if not math.isfinite(effective_fee) or not 0 <= effective_fee < 0.1:
        raise ValueError("Phí giao dịch phải nằm trong khoảng [0, 0.1).")

    client = OKXPublicClient(settings.base_url)
    candles = client.get_history_candles(
        pair, bar, limit=candle_limit, closed_only=True
    )
    if len(candles) < 60:
        raise RuntimeError(
            f"OKX chỉ trả về {len(candles)} nến đã đóng; cần ít nhất 60 nến."
        )

    config = {
        "average_entry_price": str(average_entry_price),
        "current_quantity": str(current_quantity),
        "budget_usdt": str(budget_usdt),
        "fee_rate": str(effective_fee),
        "min_order_usdt": str(min_order_usdt),
        "max_levels": max_levels,
    }
    raw = _rust_engine.plan_dca_json(
        _serialize_candles(candles),
        json.dumps(config, ensure_ascii=False, separators=(",", ":")),
    )
    result = json.loads(raw)
    result["instrument"] = pair
    result["bar"] = bar
    result["last_candle_utc"] = str(candles.iloc[-1]["timestamp"])
    result["history_collection"] = {
        "mode": candles.attrs.get("history_mode", "unknown"),
        "history_complete": candles.attrs.get("history_complete"),
        "safety_cap_reached": candles.attrs.get("history_safety_cap_reached", False),
        "rows": len(candles),
        "oldest_candle": str(candles.iloc[0]["timestamp"]),
        "newest_candle": str(candles.iloc[-1]["timestamp"]),
    }
    result["fee_rate"] = effective_fee
    result["note"] = (
        "Các tầng giá được tính từ nến đã đóng, ATR14, EMA20/50 và các vùng đáy cục bộ. "
        "Số tầng thay đổi theo biến động và ngân sách; không phải một lịch mua cố định."
    )
    return result
