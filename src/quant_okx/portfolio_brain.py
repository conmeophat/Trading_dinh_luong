"""Hybrid strategy coordinator backed by the native Rust engine.

Python fetches and serializes OKX candles. Quant scoring, Darvas box checks,
Grid level construction, DCA sizing and combined capital limits run in Rust.
This module only creates research plans; it never sends exchange orders.
"""
from __future__ import annotations

import json
import math
from typing import Any

from . import _rust_engine
from .backtest import _serialize_candles
from .config import load_settings
from .dca import normalize_instrument
from .okx_client import OKXPublicClient


def evaluate_portfolio_brain(
    candles: Any,
    available_cash: float,
    *,
    fee_rate: float = 0.001,
    max_deploy_pct: float = 0.50,
    grid_levels: int = 5,
    darvas_lookback: int = 20,
    average_entry_price: float | None = None,
    current_quantity: float | None = None,
    dca_budget_usdt: float = 0.0,
    min_order_usdt: float = 10.0,
    max_dca_levels: int = 12,
) -> dict:
    """Evaluate Grid + Darvas + DCA + Quant together in the Rust core."""
    if len(candles) < 60:
        raise ValueError("Bộ não chiến lược cần tối thiểu 60 nến đã đóng.")
    numeric = {
        "available_cash": available_cash,
        "fee_rate": fee_rate,
        "max_deploy_pct": max_deploy_pct,
        "dca_budget_usdt": dca_budget_usdt,
        "min_order_usdt": min_order_usdt,
    }
    for name, value in numeric.items():
        if not math.isfinite(float(value)):
            raise ValueError(f"{name} phải là số hữu hạn.")
    if available_cash <= 0:
        raise ValueError("available_cash phải lớn hơn 0.")
    if not 0 < fee_rate < 0.1:
        raise ValueError("fee_rate phải nằm trong khoảng (0, 0.1).")
    if not 0 < max_deploy_pct <= 0.75:
        raise ValueError("max_deploy_pct phải nằm trong (0, 0.75].")
    if dca_budget_usdt < 0 or min_order_usdt <= 0:
        raise ValueError("Ngân sách DCA không được âm; lệnh tối thiểu phải dương.")
    if not 2 <= grid_levels <= 10:
        raise ValueError("grid_levels phải từ 2 đến 10.")
    if not 10 <= darvas_lookback <= 50:
        raise ValueError("darvas_lookback phải từ 10 đến 50.")
    if not 1 <= max_dca_levels <= 20:
        raise ValueError("max_dca_levels phải từ 1 đến 20.")

    if average_entry_price is None and current_quantity is None:
        average_entry_price = 0.0
        current_quantity = 0.0
    elif average_entry_price is None or current_quantity is None:
        raise ValueError("Phải nhập đồng thời giá vốn bình quân và số lượng đang nắm giữ.")
    if not math.isfinite(float(average_entry_price)) or not math.isfinite(float(current_quantity)):
        raise ValueError("Thông tin vị thế DCA phải là số hữu hạn.")
    if (average_entry_price > 0) != (current_quantity > 0):
        raise ValueError("Giá vốn và số lượng vị thế phải cùng lớn hơn 0 hoặc cùng bằng 0.")
    if dca_budget_usdt > 0 and average_entry_price <= 0:
        raise ValueError("Chỉ nhập ngân sách DCA khi đang có vị thế hiện tại.")

    config = {
        "available_cash": str(available_cash),
        "fee_rate": str(fee_rate),
        "max_deploy_pct": str(max_deploy_pct),
        "grid_levels": grid_levels,
        "darvas_lookback": darvas_lookback,
        "average_entry_price": str(average_entry_price),
        "current_quantity": str(current_quantity),
        "dca_budget_usdt": str(dca_budget_usdt),
        "min_order_usdt": str(min_order_usdt),
        "max_dca_levels": max_dca_levels,
    }
    raw = _rust_engine.portfolio_brain_json(
        _serialize_candles(candles),
        json.dumps(config, ensure_ascii=False, separators=(",", ":")),
    )
    return json.loads(raw)


def calculate_portfolio_brain(
    instrument: str,
    available_cash: float,
    *,
    bar: str | None = None,
    candle_limit: int | None = None,
    average_entry_price: float | None = None,
    current_quantity: float | None = None,
    dca_budget_usdt: float = 0.0,
    max_deploy_pct: float = 0.50,
    grid_levels: int = 5,
    darvas_lookback: int = 20,
) -> dict[str, Any]:
    """Fetch closed OKX candles and build the combined strategy plan."""
    pair = normalize_instrument(instrument)
    settings = load_settings()
    effective_bar = (bar or settings.bar).upper()
    effective_limit = candle_limit or settings.candle_limit
    if effective_bar not in {"1H", "4H", "1D"}:
        raise ValueError("Khung nến chỉ nhận 1H, 4H hoặc 1D.")
    if not 60 <= effective_limit <= 300:
        raise ValueError("Cần lấy từ 60 đến 300 nến đã đóng.")
    client = OKXPublicClient(settings.base_url)
    candles = client.get_candles(pair, effective_bar, effective_limit, closed_only=True)
    result = evaluate_portfolio_brain(
        candles,
        available_cash,
        fee_rate=settings.fee_rate,
        max_deploy_pct=max_deploy_pct,
        grid_levels=grid_levels,
        darvas_lookback=darvas_lookback,
        average_entry_price=average_entry_price,
        current_quantity=current_quantity,
        dca_budget_usdt=dca_budget_usdt,
    )
    result["instrument"] = pair
    result["bar"] = effective_bar
    result["last_candle_utc"] = str(candles.iloc[-1]["timestamp"])
    return result
