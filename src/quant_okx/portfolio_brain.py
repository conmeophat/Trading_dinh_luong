"""Hybrid strategy coordinator backed by the native Rust engine.

Python fetches and serializes OKX candles. Quant scoring, Darvas box checks,
Grid level construction, DCA sizing and combined capital limits run in Rust.
This module only creates research plans; it never sends exchange orders.
"""
from __future__ import annotations

import json
import math
from typing import Any
from decimal import Decimal

from . import _rust_engine
from .backtest import _serialize_candles
from .config import load_settings
from .dca import normalize_instrument
from .okx_client import OKXPublicClient
from .risk_engine import evaluate_risk_gate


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
    risk_context: dict[str, Any] | None = None,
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
    result = json.loads(raw)
    position_is_open = float(current_quantity or 0.0) > 0 and float(average_entry_price or 0.0) > 0
    if position_is_open:
        quantity = float(current_quantity)
        entry_price = float(average_entry_price)
        current_price = float(candles.iloc[-1]["close"])
        entry_fee = quantity * entry_price * fee_rate
        net_pnl, net_return = _rust_engine.exit_metrics(
            str(quantity), str(entry_price), str(entry_fee), str(current_price), str(fee_rate)
        )
        raw_action = result["quant"]["action"]
        guarded = json.loads(_rust_engine.evaluate_position_signal_json(
            _serialize_candles(candles),
            str(quantity),
            str(entry_price),
            str(fee_rate),
            "1.5",
        ))
        result["quant"]["action"] = guarded["action"]
        result["quant"]["reason"] = guarded["reason"]
        result["quant"]["raw_action_before_exit_context"] = raw_action
        profit_target_reached = float(net_pnl) > 0 and float(net_return) >= 1.5
        risk_exit_recommended = guarded["action"] == "SELL"
        result["quant"]["sell_gate"] = {
            "profit_target_pct": 1.5,
            "net_pnl_after_estimated_entry_and_exit_fees_usdt": float(net_pnl),
            "net_return_after_estimated_entry_and_exit_fees_pct": float(net_return),
            "profit_target_reached": profit_target_reached,
            "risk_exit_recommended": risk_exit_recommended,
            "status": (
                "RISK_EXIT_RECOMMENDED_BELOW_PROFIT_TARGET"
                if risk_exit_recommended and not profit_target_reached
                else "RISK_EXIT_AND_PROFIT_TARGET_REACHED"
                if risk_exit_recommended and profit_target_reached
                else "PROFIT_TARGET_REACHED_NO_SELL_SIGNAL"
                if profit_target_reached
                else "NO_RISK_EXIT_SIGNAL"
            ),
            "note": (
                "Mục tiêu +1,5% chỉ dùng để đánh dấu mục tiêu lợi nhuận. "
                "Không được dùng nó để chặn tín hiệu SELL quản trị rủi ro. "
                "Đây vẫn là khuyến nghị nghiên cứu, không phải lệnh đã gửi hoặc khớp."
            ),
        }
    else:
        result["quant"]["sell_gate"] = {
            "status": "NO_OPEN_POSITION",
            "minimum_net_return_pct": 1.5,
            "sell_allowed_by_pnl_gate": False,
        }

    # A research plan is not trade authorization. Require a caller-supplied
    # reconciled account snapshot before allowing a new entry.
    if risk_context is None:
        risk_gate = {
            "status": "RISK_CONTEXT_MISSING_FAIL_CLOSED",
            "new_entries_allowed": False,
            "risk_exits_allowed": True,
            "reasons": ["ACCOUNT_CONTEXT_NOT_PROVIDED"],
        }
    else:
        risk_gate = evaluate_risk_gate(**risk_context).to_dict()
    result["risk_gate"] = risk_gate
    if not risk_gate["new_entries_allowed"]:
        result["planned_strategy_before_risk_gate"] = result["selected_strategy"]
        result["selected_strategy"] = "RISK_GATE_BLOCKED_NEW_ENTRIES"
        result["overall_gate"] = "RISK_GATE_BLOCKED_NEW_ENTRIES"
        result["decision_reason"] = (
            str(result["decision_reason"]) + " Risk Gate khóa entry mới: "
            + ", ".join(risk_gate["reasons"])
        )
        result.setdefault("safety_notes", []).append(
            "Risk Gate đang khóa entry mới; tín hiệu SELL/thoát rủi ro vẫn được phép đánh giá."
        )
    else:
        result["overall_gate"] = "PRETRADE_RISK_CHECK_PASSED_RESEARCH_ONLY"
        result.setdefault("safety_notes", []).append(
            "Risk Gate qua kiểm tra đầu vào; đây vẫn chưa phải xác nhận gửi/khớp lệnh."
        )
    return result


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
    risk_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch closed OKX candles and build the combined strategy plan."""
    pair = normalize_instrument(instrument)
    settings = load_settings()
    effective_bar = (bar or settings.bar).upper()
    effective_limit = candle_limit
    if effective_bar not in {"1H", "4H", "1D"}:
        raise ValueError("Khung nến chỉ nhận 1H, 4H hoặc 1D.")
    if effective_limit is not None and not 60 <= effective_limit <= 100000:
        raise ValueError("candle_limit phải từ 60 đến 100.000; bỏ trống để lấy toàn bộ lịch sử.")
    client = OKXPublicClient(settings.base_url)
    candles = client.get_history_candles(
        pair, effective_bar, limit=effective_limit, closed_only=True
    )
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
        risk_context=risk_context,
    )
    result["instrument"] = pair
    result["bar"] = effective_bar
    result["last_candle_utc"] = str(candles.iloc[-1]["timestamp"])
    result["history_collection"] = {
        "mode": candles.attrs.get("history_mode", "unknown"),
        "history_complete": candles.attrs.get("history_complete"),
        "safety_cap_reached": candles.attrs.get("history_safety_cap_reached", False),
        "rows": len(candles),
        "oldest_candle": str(candles.iloc[0]["timestamp"]),
        "newest_candle": str(candles.iloc[-1]["timestamp"]),
    }
    return result
