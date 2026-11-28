"""Private Telegram interface for the OKX quantitative research engine.

Run with: python -m quant_okx.telegram_bot

This bot uses Telegram long polling and the existing httpx dependency. It never
places orders. News scores are imported only as research context.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
import sys
import time
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx

from .dca import calculate_dca_plan, normalize_instrument
from .probability_engine import forecast_asset, forecast_all_assets, format_probability_forecast
from .forecast_tracking import evaluate_matured_forecasts, record_ai_forecast
from .ai_forecasts import (
    DEFAULT_STORE as DEFAULT_AI_FORECAST_STORE,
    AIForecastError,
    ai_forecast_consensus,
    build_three_ai_prompts,
    import_ai_forecast,
)
from .portfolio_brain import calculate_portfolio_brain
from .account_brain import analyze_account_portfolio
from .portfolio_store import ASSETS as PORTFOLIO_ASSETS, PortfolioStore, PortfolioStoreError
from .reinforcement_learning import check_positions_and_learn, format_learning_status
from .news_intelligence import (
    DEFAULT_STORE,
    NewsScoreError,
    build_news_prompt,
    import_ai_assessment,
    load_latest_assessment,
    news_context_for_asset,
)

LOG = logging.getLogger("quant_okx.telegram")
TELEGRAM_API = "https://api.telegram.org"
MAX_TELEGRAM_TEXT = 3900
ASSETS = ("BTC", "ETH", "SOL")
SCORE_LINE_RE = re.compile(r"(?im)^\s*(BTC|ETH|SOL)\s*=\s*(N/A|[+-]?\d+(?:\.\d+)?)\s*$")


class TelegramBotError(RuntimeError):
    """Raised for Telegram configuration or API failures."""


def split_telegram_text(text: str, limit: int = MAX_TELEGRAM_TEXT) -> list[str]:
    """Split long plain text into safe Telegram messages, preferring line breaks."""
    if limit < 100:
        raise ValueError("limit must be at least 100 characters.")
    remaining = text.strip()
    if not remaining:
        return ["(Không có nội dung.)"]

    parts: list[str] = []
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit + 1)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        part = remaining[:cut].strip()
        if part:
            parts.append(part)
        remaining = remaining[cut:].strip()

    if remaining:
        parts.append(remaining)
    return parts


def parse_command(text: str) -> tuple[str | None, str]:
    """Return a lower-case command and its remaining argument."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None, stripped
    first, _, argument = stripped.partition(" ")
    command = first[1:].split("@", 1)[0].lower()
    return command, argument.strip()


def looks_like_assessment(text: str) -> bool:
    """Identify a pasted AI score block before attempting strict validation."""
    found = {match.group(1).upper() for match in SCORE_LINE_RE.finditer(text)}
    return set(ASSETS).issubset(found)


def parse_dca_arguments(argument: str) -> tuple[str, float, float, float]:
    """Parse /dca ASSET AVERAGE_ENTRY CURRENT_QUANTITY BUDGET_USDT."""
    from .dca import normalize_instrument

    parts = argument.split()
    if parts and (parts[0].lower() == "/dca" or parts[0].lower().startswith("/dca@")):
        parts = parts[1:]
    if len(parts) != 4:
        raise ValueError(
            "Cú pháp: /dca BTC GIÁ_VỐN_BQ SỐ_LƯỢNG_BTC NGÂN_SÁCH_USDT\n"
            "Ví dụ: /dca BTC 95000 0.002 150\n"
            "Có thể thay BTC bằng ETH hoặc SOL."
        )
    instrument = normalize_instrument(parts[0])
    try:
        average_entry, quantity, budget = (float(value) for value in parts[1:])
    except ValueError as exc:
        raise ValueError("Ba tham số giá vốn, số lượng và ngân sách phải là số.") from exc
    if not all(value > 0 and value < float("inf") for value in (average_entry, quantity, budget)):
        raise ValueError("Giá vốn, số lượng và ngân sách phải là số dương hữu hạn.")
    return instrument, average_entry, quantity, budget




BALANCE_FIELDS = ("USDT", "BTC", "BTC_AVG", "ETH", "ETH_AVG", "SOL", "SOL_AVG")


def parse_positive_decimal(value: str, label: str) -> Decimal:
    try:
        number = Decimal(value.strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} phải là số hợp lệ. Không dùng dấu phân tách hàng nghìn.") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError(f"{label} phải lớn hơn 0 và là số hữu hạn.")
    return number


def parse_nonnegative_decimal(value: str, label: str) -> Decimal:
    try:
        number = Decimal(value.strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} phải là số hợp lệ.") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label} phải không âm và là số hữu hạn.")
    return number


def parse_balance_update(text: str) -> dict[str, Any]:
    """Parse a complete seven-field OKX balance reconciliation message."""
    values: dict[str, Decimal] = {}
    for token in re.split(r"[\s,;]+", text.strip()):
        if not token:
            continue
        if "=" not in token:
            raise ValueError("Mỗi trường phải có dạng TEN_TRUONG=GIATRI.")
        key, raw = token.split("=", 1)
        key = key.upper()
        if key not in BALANCE_FIELDS:
            raise ValueError(f"Trường không hợp lệ: {key}.")
        if key in values:
            raise ValueError(f"Trường {key} bị nhập lặp.")
        values[key] = parse_nonnegative_decimal(raw, key)

    missing = set(BALANCE_FIELDS) - set(values)
    if missing:
        raise ValueError("Thiếu trường: " + ", ".join(sorted(missing)))
    holdings: dict[str, dict[str, str]] = {}
    for asset in PORTFOLIO_ASSETS:
        quantity = values[asset]
        average = values[f"{asset}_AVG"]
        if quantity > 0 and average <= 0:
            raise ValueError(f"{asset} đang có số dư; {asset}_AVG phải lớn hơn 0.")
        holdings[asset] = {
            "quantity": format(quantity, "f"),
            "average_entry_price_usdt": format(average if quantity > 0 else Decimal("0"), "f"),
        }
    return {
        "usdt": format(values["USDT"], "f"),
        "holdings": holdings,
    }


def format_portfolio_summary(summary: dict[str, Any]) -> str:
    """Format the manually reconciled account balances for Telegram."""
    lines = [
        "💼 SỔ TÀI SẢN OKX — SỐ LIỆU NHẬP/ĐỐI SOÁT",
        f"USDT khả dụng theo sổ: {_format_number(summary.get('usdt'), 4, ' USDT')}",
        f"Giá vốn USDT bình quân: {_format_number(summary.get('usdt_average_cost_vnd_per_usdt'), 2, ' VND/USDT')}",
        "",
    ]
    for asset in PORTFOLIO_ASSETS:
        item = summary.get("holdings", {}).get(asset, {})
        lines.extend([
            f"{asset}: {_format_number(item.get('quantity'), 8, ' ' + asset)}",
            f"  Giá vốn bình quân: {_format_number(item.get('average_entry_price_usdt'), 4, ' USDT')}",
        ])
    latest = summary.get("latest_p2p_deposit")
    lines.extend([
        "",
        f"Số giao dịch P2P đã lưu: {summary.get('p2p_deposit_count', 0)}",
    ])
    if latest:
        lines.extend([
            "Giao dịch P2P gần nhất:",
            f"  Đã chuyển: {_format_number(latest.get('vnd_paid'), 0, ' VND')}",
            f"  Tỷ giá: {_format_number(latest.get('vnd_per_usdt'), 2, ' VND/USDT')}",
            f"  USDT cộng vào sổ: {_format_number(latest.get('usdt_credited_estimate'), 6, ' USDT')}",
        ])
    lines.extend([
        "",
        "Lưu ý: đây là sổ thủ công trên máy chủ chạy bot, không phải API số dư riêng tư từ OKX.",
        "Sau khi P2P hoàn tất, hãy đối chiếu USDT thực tế. Dùng nút sửa số dư khi có chênh lệch.",
    ])
    return "\n".join(lines)


def format_account_recommendations(report: dict[str, Any]) -> str:
    """Render the account-wide Rust allocation and per-asset price plans."""
    lines = [
        "🧠 KẾ HOẠCH PHÂN BỔ DANH MỤC — RUST",
        f"Khung nến: {report.get('bar', 'N/A')} | Cập nhật nến UTC+7: {report.get('last_candle_utc', 'N/A')}",
        f"USDT khả dụng: {_format_number(report.get('available_usdt'), 4, ' USDT')}",
        "Lịch sử: dùng toàn bộ nến OKX còn truy cập được; kiểm tra mốc sớm nhất bên dưới.",
        f"Giá vốn P2P bình quân: {_format_number(report.get('usdt_average_cost_vnd_per_usdt'), 2, ' VND/USDT')}",
        f"Trần triển khai: {_format_number(report.get('deployment_cap_usdt'), 2, ' USDT')}",
        f"Ngân sách chiến lược chính: {_format_number(report.get('primary_strategy_allocated_usdt'), 2, ' USDT')}",
        f"Ngân sách DCA: {_format_number(report.get('dca_budget_allocated_usdt'), 2, ' USDT')}",
        f"USDT dự trữ: {_format_number(report.get('unallocated_usdt_reserve'), 2, ' USDT')}",
        "",
    ]
    balances = report.get("account_balances", {})
    for asset in PORTFOLIO_ASSETS:
        item_balance = balances.get(asset, {})
        lines.append(
            f"  Đang giữ {asset}: {_format_number(item_balance.get('quantity'), 8, ' ' + asset)}"
            f" | giá vốn {_format_number(item_balance.get('average_entry_price_usdt'), 4, ' USDT')}"
        )
    lines.append("")
    history = report.get("history_collection", {})
    for instrument, history_item in history.items():
        asset = instrument.split("-", 1)[0]
        lines.append(
            f"Lịch sử {asset}: {history_item.get('rows', 0)} nến | "
            f"từ {history_item.get('oldest_candle', 'N/A')} đến {history_item.get('newest_candle', 'N/A')} | "
            f"đã chạm đáy dữ liệu: {history_item.get('history_complete', 'N/A')}"
        )
    lines.append("")
    for item in report.get("recommendations", []):
        instrument = item.get("instrument", "UNKNOWN")
        asset = instrument.split("-", 1)[0]
        gate = item.get("sell_gate", {})
        lines.extend([
            f"{asset} — {item.get('strategy', 'WAIT')}",
            f"  Quant action: {item.get('quant_action', 'HOLD')} "
            f"(trước cổng PNL: {item.get('raw_quant_action', 'N/A')})",
            f"  Regime: {item.get('regime', 'N/A')} | Quant: {_format_number(item.get('quant_score'), 1)}/100"
            f" | Confidence: {_format_number(item.get('confidence_pct'), 0, '%')}",
        ])
        rl_policy = item.get("reinforcement_policy", {})
        if rl_policy.get("status") not in {None, "NOT_TRAINED"}:
            lines.append(
                f"  DQN: {rl_policy.get('action', 'N/A')} | "
                f"model generation {rl_policy.get('model_generation', 'N/A')} | "
                f"{rl_policy.get('status')}"
            )
        if gate.get("status") not in {None, "NO_OPEN_POSITION"}:
            lines.append(
                f"  SELL gate: {_format_number(gate.get('net_return_after_estimated_entry_and_exit_fees_pct'), 3, '%')} "
                f"| PNL {_format_number(gate.get('net_pnl_after_estimated_entry_and_exit_fees_usdt'), 4, ' USDT')} "
                f"| tối thiểu +{_format_number(gate.get('minimum_net_return_pct'), 2, '%')} "
                f"| {gate.get('status')}"
            )
        if item.get("allocation_usdt", 0) > 0:
            lines.extend([
                f"  Vốn dự kiến: {_format_number(item.get('allocation_usdt'), 2, ' USDT')}",
                *(
                    [f"  Vốn quy đổi theo giá vốn USDT P2P: {_format_number(item.get('allocation_cost_estimate_vnd'), 0, ' VND')}"]
                    if item.get("allocation_cost_estimate_vnd") is not None else []
                ),
                f"  Giá hiện tại: {_format_number(item.get('current_price'), 4, ' USDT')}",
                f"  Giá tham chiếu/kích hoạt: {_format_number(item.get('entry_reference_price'), 4, ' USDT')}",
                f"  Lượng mua ước tính: {_format_number(item.get('estimated_quantity_before_exchange_rounding'), 8, ' ' + asset)}",
                f"  Cổng: {item.get('risk_gate', 'N/A')}",
            ])
            for level in item.get("grid_levels", []):
                lines.append(
                    f"  Grid {level['level']}: mua {_format_number(level['buy_price'], 4)}"
                    f" → mục tiêu {_format_number(level['take_profit_price'], 4)} USDT"
                    f" | vốn {_format_number(level['allocation_usdt'], 2, ' USDT')}"
                )
        else:
            lines.extend([
                "  Không cấp vốn mua mới.",
                f"  Lý do: {item.get('reason', 'Chưa đủ điều kiện.')}",
            ])
        dca = item.get("dca")
        if dca:
            lines.append(
                f"  DCA: {dca.get('execution_gate', 'N/A')} | "
                f"{dca.get('number_of_levels', 0)} tầng | "
                f"ngân sách {_format_number(dca.get('planned_budget_usdt'), 2, ' USDT')}"
            )
            if item.get("dca_cost_estimate_vnd") is not None:
                lines.append(
                    f"    VND tham chiếu theo giá vốn USDT P2P: "
                    f"{_format_number(item.get('dca_cost_estimate_vnd'), 0, ' VND')}"
                )
            for level in dca.get("levels", []):
                lines.append(
                    f"    DCA {level['level']}: {_format_number(level['price'], 4, ' USDT')}"
                    f" | vốn {_format_number(level['allocation_usdt'], 2, ' USDT')}"
                )
        elif item.get("dca_budget_usdt", 0) > 0:
            lines.append(f"  DCA chưa tạo được: {item.get('dca_error', 'cần kiểm tra dữ liệu nến/vị thế')}")
        lines.append("")
    if report.get("market_errors"):
        lines.append("TÀI SẢN THIẾU DỮ LIỆU:")
        for error in report["market_errors"]:
            lines.append(f"  {error['instrument']}: {error['error']}")
        lines.append("")
    lines.extend([
        "Đây là kế hoạch tham khảo theo nến đã đóng, không phải lệnh đã đặt hay lời hứa lợi nhuận.",
        "Giá/khối lượng chỉ là tham chiếu; kiểm tra phí, spread, slippage, tickSz, lotSz và minSz.",
        "SELL chỉ được phép khi PNL ròng ước tính sau phí mua và bán đạt ít nhất +1,5%; nếu không, engine giữ HOLD.",
        "Chế độ sideway ưu tiên Grid theo cổng xác nhận; biến động mạnh dùng quan sát/phòng thủ, không ép mở lệnh.",
        "Dữ liệu số dư là số liệu người dùng nhập/đối soát, không được xác thực trực tiếp bởi OKX.",
    ])
    return "\n".join(lines)

def parse_brain_arguments(argument: str) -> tuple[str, float, float | None, float | None, float]:
    """Parse /brain ASSET CASH [AVERAGE_ENTRY CURRENT_QUANTITY DCA_BUDGET]."""
    parts = argument.split()
    if parts and (parts[0].lower() == "/brain" or parts[0].lower().startswith("/brain@")):
        parts = parts[1:]
    if len(parts) not in {2, 5}:
        raise ValueError(
            "Cú pháp: /brain BTC TIỀN_MẶT_USDT [GIÁ_VỐN_BQ SỐ_LƯỢNG NGÂN_SÁCH_DCA]\n"
            "Ví dụ chỉ Grid/Darvas/Quant: /brain BTC 500\n"
            "Ví dụ có cả DCA: /brain BTC 500 95000 0.002 150"
        )
    instrument = normalize_instrument(parts[0])
    try:
        cash = float(parts[1])
        if len(parts) == 5:
            average_entry, quantity, dca_budget = (float(value) for value in parts[2:])
        else:
            average_entry, quantity, dca_budget = None, None, 0.0
    except ValueError as exc:
        raise ValueError("Các tham số vốn, giá vốn, số lượng và ngân sách phải là số.") from exc
    values = [cash, dca_budget]
    if average_entry is not None and quantity is not None:
        values.extend([average_entry, quantity])
    if not all(math.isfinite(value) for value in values) or cash <= 0 or dca_budget < 0:
        raise ValueError("Tiền mặt phải dương; ngân sách DCA không âm; tất cả số phải hữu hạn.")
    if average_entry is not None and (average_entry <= 0 or quantity <= 0 or dca_budget <= 0):
        raise ValueError("Khi dùng DCA, giá vốn, số lượng và ngân sách DCA phải lớn hơn 0.")
    return instrument, cash, average_entry, quantity, dca_budget


def format_portfolio_brain_message(plan: dict[str, Any]) -> str:
    """Render the integrated Grid/Darvas/DCA/Quant research plan."""
    asset = plan.get("instrument", "UNKNOWN").split("-", 1)[0]
    quant = plan.get("quant", {})
    darvas = plan.get("darvas", {})
    grid = plan.get("grid", {})
    capital = plan.get("capital", {})
    lines = [
        f"🧠 HYBRID STRATEGY BRAIN — {asset}",
        f"Khung: {plan.get('bar', 'N/A')} | Nến cuối UTC: {plan.get('last_candle_utc', 'N/A')}",
        f"Giá tham chiếu: {_format_number(plan.get('current_price'), 4, ' USDT')}",
        f"Chiến lược ưu tiên: {plan.get('selected_strategy', 'N/A')}",
        f"Cổng tổng: {plan.get('overall_gate', 'N/A')}",
        plan.get("decision_reason", ""),
        "",
        "QUANT",
        f"  Điểm: {_format_number(quant.get('composite_score'), 1)}/100"
        f" | Đồng thuận/độ phủ: {_format_number(quant.get('confidence_pct'), 0, '%')}",
        f"  Regime: {quant.get('regime', 'N/A')} | Risk gate: {quant.get('risk_gate', 'N/A')}",
        "",
        "DARVAS",
        f"  Trạng thái: {darvas.get('status', 'N/A')}",
        f"  Hộp giá: {_format_number(darvas.get('box_low'), 4)} — {_format_number(darvas.get('box_high'), 4)}",
        f"  Giá kích hoạt: {_format_number(darvas.get('trigger_price'), 4)}"
        f" | Vô hiệu: {_format_number(darvas.get('invalidation_price'), 4)}"
        f" | Mục tiêu đo lường: {_format_number(darvas.get('measured_target_price'), 4)}",
        f"  {darvas.get('reason', '')}",
        "",
        "GRID",
        f"  Trạng thái: {grid.get('status', 'N/A')} | Ngân sách: {_format_number(grid.get('grid_budget_usdt'), 2, ' USDT')}",
        f"  Khoảng cách: {_format_number(grid.get('spacing_usdt'), 4, ' USDT')}",
    ]
    for rung in grid.get("buy_rungs", []):
        lines.append(
            f"  Rung {rung['level']}: mua {rung['buy_price']:,.4f} → "
            f"mục tiêu {rung['take_profit_price']:,.4f} USDT"
            f" | vốn {_format_number(rung.get('allocation_usdt'), 2, ' USDT')}"
            f" | edge sau phí {_format_number(rung.get('estimated_net_edge_after_fees_pct'), 2, '%')}"
        )
    lines.extend(["", "DCA"])
    dca = plan.get("dca")
    if dca:
        lines.append(
            f"  Cổng: {dca.get('execution_gate', 'N/A')} | "
            f"{dca.get('number_of_levels', 0)} tầng | "
            f"ngân sách kế hoạch {_format_number(dca.get('planned_budget_usdt'), 2, ' USDT')}"
        )
        for level in dca.get("levels", []):
            lines.append(
                f"  Tầng {level['level']}: {_format_number(level['price'], 4, ' USDT')}"
                f" | vốn {_format_number(level.get('allocation_usdt'), 2, ' USDT')}"
                f" | giá vốn giả định {_format_number(level.get('projected_average_price_including_new_fees'), 4, ' USDT')}"
            )
        lines.append(f"  {dca.get('execution_gate_reason', '')}")
    else:
        lines.append("  Chưa cấu hình vị thế hiện tại hoặc ngân sách DCA; chỉ có các lớp Grid/Darvas/Quant.")
    lines.extend([
        "",
        "QUẢN LÝ VỐN",
        f"  Tiền mặt khai báo: {_format_number(capital.get('available_cash_usdt'), 2, ' USDT')}",
        f"  Trần triển khai: {_format_number(capital.get('deployment_cap_usdt'), 2, ' USDT')}"
        f" ({_format_number(capital.get('max_deploy_pct'), 0, '%')})",
        f"  Đã earmark: {_format_number(capital.get('earmarked_budget_usdt'), 2, ' USDT')}"
        f" | Dự trữ chưa phân bổ: {_format_number(capital.get('unallocated_reserve_usdt'), 2, ' USDT')}",
        "",
        "Kế hoạch chỉ là nghiên cứu, không phải lệnh đã đặt. Bot không gửi lệnh OKX.",
        "Kiểm tra lại phí, spread, slippage, tickSz/lotSz/minSz và tồn kho trước khi giao dịch.",
    ])
    return "\n".join(line for line in lines if line is not None)


def format_dca_plan_message(plan: dict[str, Any]) -> str:
    """Render the dynamic Rust DCA ladder for Telegram."""
    instrument = plan.get("instrument", "UNKNOWN")
    asset = instrument.split("-", 1)[0]
    lines = [
        f"🧮 KẾ HOẠCH DCA ĐỊNH LƯỢNG — {asset}",
        f"Khung nến: {plan.get('bar', 'N/A')} | Nến cuối UTC: {plan.get('last_candle_utc', 'N/A')}",
        f"Giá thị trường tham chiếu: {_format_number(plan.get('current_market_price'), 4, ' USDT')}",
        f"Giá vốn bình quân hiện tại: {_format_number(plan.get('average_entry_price'), 4, ' USDT')}",
        f"Số lượng đang nắm giữ: {_format_number(plan.get('current_quantity'), 8, f' {asset}')}",
        f"Ngân sách DCA: {_format_number(plan.get('budget_usdt'), 2, ' USDT')}",
        f"Số tầng được tính động: {plan.get('number_of_levels', 0)}",
        f"Khoảng cách tầng theo ATR: {_format_number(plan.get('dynamic_spacing_pct'), 2, '%')}",
        f"Độ sâu kế hoạch tối đa: {_format_number(plan.get('max_planned_depth_pct'), 2, '%')}",
        f"ATR14: {_format_number(plan.get('atr_pct'), 2, '%')} | RSI14: {_format_number(plan.get('rsi14'), 2)}",
        f"Trạng thái xu hướng: {plan.get('trend_state', 'N/A')}",
        f"Cổng an toàn: {plan.get('execution_gate', 'N/A')}",
        plan.get("execution_gate_reason", ""),
        "",
        "CÁC VÙNG MUA DỰ KIẾN (không phải lệnh đã đặt)",
    ]
    for level in plan.get("levels", []):
        lines.extend([
            f"Tầng {level['level']}: {_format_number(level['price'], 4, ' USDT')}",
            (
                f"  Vốn: {_format_number(level['allocation_usdt'], 2, ' USDT')} | "
                f"Lượng ước tính: {_format_number(level['estimated_quantity'], 8, f' {asset}')}"
            ),
            (
                f"  Giá vốn dự kiến sau tầng này: "
                f"{_format_number(level['projected_average_price_including_new_fees'], 4, ' USDT')}"
            ),
            (
                f"  Thấp hơn giá vốn: {_format_number(level['discount_from_average_entry_pct'], 2, '%')} | "
                f"Thấp hơn giá hiện tại: {_format_number(level['discount_from_current_market_pct'], 2, '%')}"
            ),
            f"  Cơ sở vùng giá: {level.get('price_source', 'N/A')}",
        ])
    lines.extend([
        "",
        f"Tổng vốn dự kiến: {_format_number(plan.get('planned_budget_usdt'), 2, ' USDT')}",
        f"Giá vốn bình quân giả định sau khi khớp tất cả tầng: "
        f"{_format_number(plan.get('projected_average_price_after_all_levels'), 4, ' USDT')}",
        "",
        plan.get("warning", ""),
        "Bot chỉ lập kế hoạch; không tự đặt lệnh và không bảo đảm giá sẽ khớp.",
    ])
    return "\n".join(line for line in lines if line is not None)


def _format_number(value: Any, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "N/A"
    try:
        return f"{float(value):,.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return f"{value}{suffix}"


def format_score_message(assessment: dict[str, Any] | None) -> str:
    """Format the latest imported AI news assessment for Telegram."""
    if assessment is None:
        return (
            "Chưa có điểm AI nào được nhập.\n\n"
            "Gõ /news để lấy prompt, dán prompt vào ChatGPT bản web, "
            "rồi gửi khối máy đọc kết quả trở lại đây."
        )

    lines = [
        "🧠 AI NEWS INTELLIGENCE — BTC / ETH / SOL",
        f"Thời điểm đánh giá: {assessment.get('as_of', 'N/A')}",
        f"Thời điểm nhập: {assessment.get('imported_at', 'N/A')}",
        f"Độ bao phủ: {_format_number(assessment.get('coverage_pct'), 0, '%')}",
        f"Sự kiện chưa xác minh: {assessment.get('unverified_events', 'N/A')}",
        f"Rủi ro nổi bật: {assessment.get('top_risk') or 'N/A'}",
        "",
    ]
    for asset in ASSETS:
        item = assessment.get("scores", {}).get(asset, {})
        context = news_context_for_asset(assessment, asset)
        score = item.get("score")
        score_text = "N/A" if score is None else f"{float(score):+.1f}/100"
        confidence = item.get("confidence")
        confidence_text = _format_number(confidence, 0, "%")
        lines.extend([
            f"{asset}: {score_text}",
            f"  Tin cậy: {confidence_text} | Trạng thái: {context.get('status', 'unknown')}",
            f"  Chi tiết 9 nhóm: {'đủ' if item.get('factor_breakdown_complete') else 'chưa đủ'}",
        ])
    lines.extend([
        "",
        "Điểm tin tức chỉ là bối cảnh nghiên cứu; không tự đổi BUY/SELL/HOLD và không gửi lệnh.",
    ])
    return "\n".join(lines)


def format_quant_report(report: dict[str, Any]) -> str:
    """Create a compact user-facing summary from the existing CLI JSON report."""
    assets = report.get("assets", [])
    lines = [
        "📊 QUANT TRADING — OKX SPOT",
        f"Số tài sản: {len(assets)} | Dữ liệu: nến đã đóng từ OKX",
        "",
    ]
    for item in assets:
        instrument = item.get("instrument", "UNKNOWN")
        asset = instrument.split("-", 1)[0]
        signal = item.get("signal", {})
        backtest = item.get("backtest", {})
        news = item.get("news_intelligence", {})
        action = signal.get("raw_strategy_action", "N/A")
        close = _format_number(signal.get("close"), 4, " USDT")
        rsi = _format_number(signal.get("rsi"), 2)
        model = signal.get("quant_model", {})
        model_score = _format_number(model.get("composite_score"), 1)
        confidence = _format_number(model.get("confidence_pct"), 0, "%")
        regime = model.get("regime", "N/A")
        return_pct = _format_number(backtest.get("return_pct_marked_to_market"), 2, "%")
        drawdown = _format_number(backtest.get("max_drawdown_pct"), 2, "%")
        sharpe = _format_number(backtest.get("annualized_sharpe_ratio"), 2)
        sortino = _format_number(backtest.get("annualized_sortino_ratio"), 2)
        score = news.get("score")
        score_text = "N/A" if score is None else f"{float(score):+.1f}/100"
        history = item.get("history_mode", "unknown")
        first_candle = item.get("first_candle_utc", "N/A")
        last_candle = item.get("last_candle_utc", "N/A")
        regime_policy = model.get("regime_policy", "N/A")
        daily_rows = backtest.get("daily_performance", [])
        latest_daily = daily_rows[-1] if daily_rows else {}
        weekly_rows = backtest.get("weekly_performance", [])
        latest_week = weekly_rows[-1] if weekly_rows else {}
        lines.extend([
            f"{asset} / {item.get('bar', 'N/A')}",
            f"  Tín hiệu Rust: {action}",
            f"  Điểm mô hình: {model_score}/100 | Tin cậy: {confidence}",
            f"  Regime: {regime} | Chính sách: {regime_policy}",
            f"  Giá đóng cửa: {close} | RSI14: {rsi}",
            f"  Lịch sử: {item.get('candles', 0)} nến | {history}",
            f"  Từ nến: {first_candle} đến {last_candle}",
            f"  Backtest: {return_pct} | Max drawdown: {drawdown}",
            f"  PNL ngày: mục tiêu {_format_number(latest_daily.get('daily_target_pct'), 2, '%')}"
            f" | thực tế {_format_number(latest_daily.get('realized_return_pct'), 2, '%')}"
            f" | đạt {'CÓ' if latest_daily.get('target_met') else 'CHƯA'}",
            f"  PNL tuần: mục tiêu >{backtest.get('weekly_return_target_pct', 20):.2f}%"
            f" | thực tế {_format_number(latest_week.get('weekly_return_pct'), 2, '%')}"
            f" | trạng thái tuần {('ĐẠT' if latest_week.get('target_met') else 'CHƯA ĐẠT') if latest_week.get('complete_week') else 'ĐANG DIỄN RA'}",
            f"  Tuần đạt mục tiêu: {backtest.get('weekly_target_weeks_met', 0)}/{backtest.get('weekly_observation_weeks', 0)}",
            f"  Latency giả lập bổ sung: {backtest.get('assumed_additional_latency_ms', 0)} ms"
            " (không phải độ trễ mạng/khớp lệnh thực tế)",
            f"  Sharpe (năm hóa): {sharpe} | Sortino (năm hóa): {sortino}",
            f"  AI news: {score_text} | {news.get('status', 'missing')}",
        ])
        brain = item.get("portfolio_brain") or {}
        if brain:
            lines.extend([
                f"  Hybrid brain: {brain.get('selected_strategy', 'N/A')} | gate: {brain.get('overall_gate', 'N/A')}",
                f"  Grid: {brain.get('grid', {}).get('status', 'N/A')} | Darvas: {brain.get('darvas', {}).get('status', 'N/A')}",
                f"  Reserve: {_format_number(brain.get('capital', {}).get('unallocated_reserve_usdt'), 2, ' USDT')}",
            ])
        lines.append("")
        if item.get("error"):
            lines.append(f"{asset}: {item['error']}")
    lines.extend([
        "Lưu ý: đây là tín hiệu nghiên cứu/backtest, không phải lệnh giao dịch.",
        "Engine hiện chưa gửi lệnh thật lên OKX.",
    ])
    return "\n".join(lines)


class TelegramQuantBot:
    """Long-polling Telegram bot restricted to explicitly allowed user IDs."""

    def __init__(
        self,
        token: str,
        allowed_user_ids: set[int],
        *,
        news_store: str | Path = DEFAULT_STORE,
        bar: str = "4H",
        candle_limit: int = 300,
        max_news_age_hours: float = 6.0,
        request_timeout: float = 40.0,
        portfolio_store: PortfolioStore | None = None,
    ) -> None:
        if not token or ":" not in token:
            raise TelegramBotError("TELEGRAM_BOT_TOKEN không hợp lệ hoặc đang trống.")
        if bar not in {"1H", "4H", "1D"}:
            raise TelegramBotError("TELEGRAM_BAR chỉ nhận 1H, 4H hoặc 1D.")
        if not 1 <= candle_limit <= 300:
            raise TelegramBotError("TELEGRAM_CANDLE_LIMIT phải từ 1 đến 300.")

        self.token = token
        self.allowed_user_ids = allowed_user_ids
        self.news_store = Path(news_store)
        self.ai_forecast_store = Path(os.getenv("AI_FORECAST_STORE_PATH", str(DEFAULT_AI_FORECAST_STORE)))
        self.portfolio_store = portfolio_store or PortfolioStore(
            os.getenv("PORTFOLIO_STORE_PATH", "data/portfolio_state.json")
        )
        self.pending_flows: dict[int, dict[str, Any]] = {}
        self.bar = bar
        self.candle_limit = candle_limit
        self.max_news_age_hours = max_news_age_hours
        self.client = httpx.Client(
            timeout=httpx.Timeout(request_timeout, connect=10.0),
            headers={"User-Agent": "quant-okx-telegram/1.0"},
        )
        self.base_url = f"{TELEGRAM_API}/bot{self.token}"
        self.reinforcement_check_interval_seconds = 300.0
        # A negative initial timestamp guarantees one scan immediately at startup.
        self.last_reinforcement_check_at = -self.reinforcement_check_interval_seconds

    @classmethod
    def from_environment(cls) -> "TelegramQuantBot":
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        raw_ids = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").strip()
        allowed: set[int] = set()
        if raw_ids:
            try:
                allowed = {int(value.strip()) for value in raw_ids.split(",") if value.strip()}
            except ValueError as exc:
                raise TelegramBotError(
                    "TELEGRAM_ALLOWED_USER_IDS phải là danh sách số, phân cách bằng dấu phẩy."
                ) from exc

        return cls(
            token=token,
            allowed_user_ids=allowed,
            news_store=os.getenv("NEWS_STORE_PATH", str(DEFAULT_STORE)),
            bar=os.getenv("TELEGRAM_BAR", os.getenv("OKX_BAR", "4H")).upper(),
            candle_limit=int(os.getenv("TELEGRAM_CANDLE_LIMIT", "300")),
            max_news_age_hours=float(os.getenv("NEWS_MAX_AGE_HOURS", "6")),
        )

    def close(self) -> None:
        self.client.close()

    def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        response = self.client.post(
            f"{self.base_url}/{method}",
            json=payload or {},
        )
        response.raise_for_status()
        body = response.json()
        if not body.get("ok"):
            description = body.get("description", "Telegram API trả về lỗi không rõ.")
            raise TelegramBotError(f"Telegram {method}: {description}")
        return body.get("result")

    def send_text(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        chunks = split_telegram_text(text)
        total = len(chunks)
        for index, chunk in enumerate(chunks, start=1):
            prefix = f"[{index}/{total}]\n" if total > 1 else ""
            self._call(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": prefix + chunk,
                    "disable_web_page_preview": True,
                    **({"reply_markup": reply_markup} if reply_markup and index == total else {}),
                },
            )


    @staticmethod
    def _portfolio_keyboard() -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [{"text": "💸 Đã nạp USDT bằng P2P", "callback_data": "portfolio:p2p"}],
                [{"text": "✏️ Sửa số dư USDT/BTC/ETH/SOL", "callback_data": "portfolio:edit"}],
                [{"text": "📊 Xem số dư", "callback_data": "portfolio:balances"}],
                [{"text": "🧠 Engine đề xuất phân bổ", "callback_data": "portfolio:recommend"}],
            ]
        }

    @staticmethod
    def _confirm_p2p_keyboard(flow_id: str) -> dict[str, Any]:
        return {
            "inline_keyboard": [[
                {"text": "✅ Xác nhận đã nhận USDT", "callback_data": f"p2p:confirm:{flow_id}"},
                {"text": "Hủy", "callback_data": f"p2p:cancel:{flow_id}"},
            ]]
        }

    def _portfolio_summary(self) -> dict[str, Any]:
        return self.portfolio_store.summary()

    def _show_portfolio(self, chat_id: int) -> None:
        self.send_text(
            chat_id,
            format_portfolio_summary(self._portfolio_summary()),
            reply_markup=self._portfolio_keyboard(),
        )

    def _start_p2p_flow(self, chat_id: int, user_id: int) -> None:
        self.pending_flows[user_id] = {
            "type": "p2p", "stage": "vnd", "flow_id": uuid.uuid4().hex[:12]
        }
        self.send_text(
            chat_id,
            "💸 GHI NHẬN ĐÃ NẠP USDT BẰNG P2P\n\n"
            "Bước 1/2: Nhập tổng số tiền VND bạn đã chuyển từ ATM/ngân hàng cho giao dịch P2P.\n"
            "Nhập số thuần, không dùng dấu phân tách hàng nghìn. Ví dụ: 5000000\n\n"
            "Chỉ tiếp tục khi giao dịch P2P đã hoàn tất và USDT đã vào tài khoản OKX. Gõ /cancel để hủy.",
        )

    def _start_balance_edit(self, chat_id: int, user_id: int) -> None:
        summary = self._portfolio_summary()
        holdings = summary.get("holdings", {})
        parts = [f"USDT={summary.get('usdt', '0')}"]
        for asset in PORTFOLIO_ASSETS:
            item = holdings.get(asset, {})
            parts.extend([
                f"{asset}={item.get('quantity', '0')}",
                f"{asset}_AVG={item.get('average_entry_price_usdt', '0')}",
            ])
        example = " ".join(parts)
        self.pending_flows[user_id] = {"type": "balances", "stage": "all"}
        self.send_text(
            chat_id,
            "✏️ ĐỐI SOÁT / SỬA SỐ DƯ\n\n"
            "Hãy gửi một tin nhắn theo đúng 7 trường dưới đây. Đây là số dư thực tế bạn nhìn thấy trong OKX sau khi cập nhật.\n\n"
            + example
            + "\n\n"
            "USDT là số dư có thể dùng. BTC/ETH/SOL là số lượng coin đang nắm. "
            "AVG là giá vốn bình quân của coin bằng USDT. Coin không nắm giữ thì nhập quantity=0 và AVG=0.\n"
            "Ví dụ giữ nguyên các giá trị ở trên và sửa trường cần thiết. Gõ /cancel để hủy.",
        )

    def _handle_pending_input(self, chat_id: int, user_id: int, text: str) -> None:
        flow = self.pending_flows.get(user_id)
        if not flow:
            return
        if text.strip().lower() in {"/cancel", "huy", "hủy"}:
            self.pending_flows.pop(user_id, None)
            self.send_text(chat_id, "Đã hủy thao tác. Không thay đổi sổ tài sản.")
            return

        if flow["type"] == "p2p" and flow["stage"] == "vnd":
            try:
                vnd = parse_positive_decimal(text, "Số VND đã chuyển")
            except ValueError as exc:
                self.send_text(chat_id, str(exc) + "\nHãy nhập lại số VND.")
                return
            flow["vnd_paid"] = format(vnd, "f")
            flow["stage"] = "rate"
            self.send_text(
                chat_id,
                "Bước 2/2: Nhập tỷ giá mua USDT tại thời điểm giao dịch, theo đơn vị VND cho 1 USDT.\n"
                "Ví dụ: 26350 (nghĩa là 1 USDT = 26.350 VND).",
            )
            return

        if flow["type"] == "p2p" and flow["stage"] == "rate":
            try:
                rate = parse_positive_decimal(text, "Tỷ giá VND/USDT")
                vnd = Decimal(flow["vnd_paid"])
            except ValueError as exc:
                self.send_text(chat_id, str(exc) + "\nHãy nhập lại tỷ giá.")
                return
            credited = vnd / rate
            flow["vnd_per_usdt"] = format(rate, "f")
            flow["usdt_estimate"] = format(credited, "f")
            flow["stage"] = "confirm"
            self.send_text(
                chat_id,
                "🔎 XÁC NHẬN GIAO DỊCH P2P\n\n"
                f"VND đã chuyển: {_format_number(vnd, 0, ' VND')}\n"
                f"Tỷ giá lúc mua: {_format_number(rate, 2, ' VND/USDT')}\n"
                f"USDT tính được: {_format_number(credited, 6, ' USDT')}\n\n"
                "Công thức: USDT = VND đã chuyển ÷ tỷ giá VND/USDT.\n"
                "Khi xác nhận, số USDT tính được sẽ cộng vào sổ tài sản; hãy đối chiếu lại số thực nhận trên OKX.",
                reply_markup=self._confirm_p2p_keyboard(flow["flow_id"]),
            )
            return

        if flow["type"] == "balances" and flow["stage"] == "all":
            try:
                update = parse_balance_update(text)
                state = self.portfolio_store.set_balances(
                    usdt=update["usdt"],
                    holdings=update["holdings"],
                )
            except (ValueError, PortfolioStoreError) as exc:
                self.send_text(
                    chat_id,
                    "❌ Chưa cập nhật số dư: " + str(exc)
                    + "\nHãy gửi lại đủ 7 trường hoặc gõ /cancel.",
                )
                return
            self.pending_flows.pop(user_id, None)
            self.send_text(
                chat_id,
                "✅ ĐÃ CẬP NHẬT SỔ SỐ DƯ THEO DỮ LIỆU BẠN ĐỐI SOÁT.\n\n"
                + format_portfolio_summary(self.portfolio_store.summary()),
                reply_markup=self._portfolio_keyboard(),
            )
            self._run_account_recommendations(chat_id)
            return

    def _handle_callback_query(self, update: dict[str, Any]) -> None:
        callback = update.get("callback_query")
        if not isinstance(callback, dict):
            return
        sender = callback.get("from", {})
        user_id = sender.get("id")
        message = callback.get("message", {})
        chat = message.get("chat", {})
        chat_id = chat.get("id")
        callback_id = callback.get("id")
        if chat.get("type") != "private" or not isinstance(user_id, int) or not isinstance(chat_id, int):
            return
        if user_id not in self.allowed_user_ids:
            if callback_id:
                self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": "Không được cấp quyền."})
            return
        if callback_id:
            self._call("answerCallbackQuery", {"callback_query_id": callback_id})
        action = str(callback.get("data", ""))
        if action == "portfolio:p2p":
            self._start_p2p_flow(chat_id, user_id)
        elif action == "portfolio:edit":
            self._start_balance_edit(chat_id, user_id)
        elif action == "portfolio:balances":
            self._show_portfolio(chat_id)
        elif action == "portfolio:recommend":
            self._run_account_recommendations(chat_id)
        elif action.startswith("p2p:confirm:"):
            flow = self.pending_flows.get(user_id)
            flow_id = action.rsplit(":", 1)[-1]
            if not flow or flow.get("type") != "p2p" or flow.get("stage") != "confirm" or flow.get("flow_id") != flow_id:
                self.send_text(chat_id, "Nút xác nhận P2P đã hết hạn hoặc không còn khớp phiên nhập liệu.")
                return
            try:
                deposit = self.portfolio_store.add_p2p_deposit(
                    flow["vnd_paid"], flow["vnd_per_usdt"]
                )
            except (ValueError, PortfolioStoreError) as exc:
                self.pending_flows.pop(user_id, None)
                self.send_text(chat_id, "Không ghi được giao dịch P2P: " + str(exc))
                return
            self.pending_flows.pop(user_id, None)
            self.send_text(
                chat_id,
                "✅ ĐÃ GHI NHẬN GIAO DỊCH P2P VÀ CỘNG USDT VÀO SỔ\n\n"
                f"VND: {_format_number(deposit['vnd_paid'], 0, ' VND')}\n"
                f"Tỷ giá: {_format_number(deposit['vnd_per_usdt'], 2, ' VND/USDT')}\n"
                f"USDT ước tính cộng: {_format_number(deposit['usdt_credited_estimate'], 6, ' USDT')}\n\n"
                + format_portfolio_summary(self.portfolio_store.summary()),
                reply_markup=self._portfolio_keyboard(),
            )
            self._run_account_recommendations(chat_id)
        elif action.startswith("p2p:cancel:"):
            flow = self.pending_flows.get(user_id)
            flow_id = action.rsplit(":", 1)[-1]
            if flow and flow.get("type") == "p2p" and flow.get("flow_id") == flow_id:
                self.pending_flows.pop(user_id, None)
                self.send_text(chat_id, "Đã hủy giao dịch P2P. Không thay đổi số dư.")
            else:
                self.send_text(chat_id, "Nút hủy P2P đã hết hạn.")
        else:
            self.send_text(chat_id, "Nút không còn hiệu lực. Mở lại /portfolio.")

    def _run_account_recommendations(self, chat_id: int) -> None:
        try:
            report = analyze_account_portfolio(self.portfolio_store, bar=self.bar, candle_limit=self.candle_limit)
        except (ValueError, RuntimeError, PortfolioStoreError) as exc:
            self.send_text(chat_id, "Không tạo được đề xuất danh mục:\n" + str(exc))
            return
        except Exception:
            LOG.exception("Could not analyze account portfolio")
            self.send_text(chat_id, "Có lỗi khi phân tích danh mục. Hãy kiểm tra log của bot.")
            return
        self.send_text(chat_id, format_account_recommendations(report), reply_markup=self._portfolio_keyboard())

    def _send_help(self, chat_id: int) -> None:
        self.send_text(
            chat_id,
            "🤖 QUANT TRADING TELEGRAM BOT\n\n"
            "/report — Phân tích BTC, ETH, SOL bằng dữ liệu OKX và lõi Rust.\n"
            "/dca BTC AVG_ENTRY QTY BUDGET — Tính các tầng mua trung bình giá xuống.\n"
            "/brain BTC CASH [AVG_ENTRY QTY DCA_BUDGET] — Điều phối Grid + Darvas + DCA + Quant trong Rust.\n"
            "/portfolio — Mở sổ tài sản P2P và số dư USDT/BTC/ETH/SOL.\n"
            "/p2p — Ghi nhận VND chuyển ATM và tỷ giá mua USDT.\n"
            "/balances — Xem số dư và nút đối soát/chỉnh sửa.\n"
            "/recommend — Engine Rust phân bổ vốn cho BTC/ETH/SOL.\n"
            "/cancel — Hủy quy trình nhập liệu đang thực hiện.\n"
            "/news — Tạo prompt nghiên cứu tin tức để dán vào ChatGPT web.\n"
            "/forecast [BTC|ETH|SOL|ALL] [SIMULATIONS] — Mô phỏng 1/7/30/90 ngày; xác nhận thêm 30S/5M/15M.\n"
            "/ai-prompts — Tạo ba prompt riêng cho ChatGPT, DeepSeek và Gemini.\n"
            "/ai-forecast — Xem dự báo AI đã nhập và mức bất đồng.\n"
            "/forecast-score — Chấm dự báo đã đến hạn bằng giá thực tế và Brier score.\n"
            "/learning — Kiểm tra trạng thái học tăng cường DQN và kích hoạt học nếu vị thế lỗ ròng >=10%.\n"
            "/score — Xem điểm AI đã nhập gần nhất.\n"
            "/status — Kiểm tra cấu hình và trạng thái dữ liệu.\n"
            "/import — Hướng dẫn gửi khối điểm AI.\n"
            "/whoami — Hiển thị Telegram ID của chính bạn để cấu hình whitelist.\n"
            "/help — Xem hướng dẫn này.\n\n"
            "Sau khi ChatGPT trả kết quả, hãy gửi khối máy đọc có BTC=, ETH=, SOL= "
            "trong cùng một tin nhắn. Bot sẽ kiểm tra và lưu lịch sử.\n\n"
            "Bot không gửi lệnh mua/bán lên OKX.",
        )

    def _handle_command(
        self, chat_id: int, command: str, argument: str, *, user_id: int | None = None
    ) -> None:
        if command in {"start", "help"}:
            self._send_help(chat_id)
            return

        if command in {"portfolio", "balances"}:
            self._show_portfolio(chat_id)
            return

        if command == "p2p":
            if user_id is None:
                self.send_text(chat_id, "Không xác định được người dùng Telegram.")
            else:
                self._start_p2p_flow(chat_id, user_id)
            return

        if command == "editbalances":
            if user_id is None:
                self.send_text(chat_id, "Không xác định được người dùng Telegram.")
            else:
                self._start_balance_edit(chat_id, user_id)
            return

        if command == "recommend":
            self._run_account_recommendations(chat_id)
            return

        if command == "learning":
            self._run_reinforcement_learning_check(chat_id)
            return

        if command in {"forecast", "probability"}:
            self._run_probability_forecast(chat_id, argument)
            return

        if command in {"ai-prompts", "forecast-prompts"}:
            self._run_three_ai_prompts(chat_id)
            return

        if command in {"forecast-score", "forecast-scorecard"}:
            try:
                report = evaluate_matured_forecasts()
                self.send_text(chat_id, json.dumps(report, ensure_ascii=False, indent=2))
            except Exception:
                LOG.exception("Forecast scoring failed")
                self.send_text(chat_id, "Không chấm được dự báo. Kiểm tra nguồn dữ liệu OKX và log bot.")
            return

        if command in {"ai-forecast", "ai-score"}:
            summary = ai_forecast_consensus(self.ai_forecast_store)
            self.send_text(chat_id, json.dumps(summary, ensure_ascii=False, indent=2))
            return

        if command == "ai-import":
            self.send_text(chat_id, "Hãy gửi nguyên JSON cuối câu trả lời AI, gồm provider, as_of và forecasts. provider phải là chatgpt, deepseek hoặc gemini.")
            return

        if command in {"news", "prompt"}:
            prompt = build_news_prompt(self.news_store)
            self.send_text(
                chat_id,
                "📝 PROMPT NGHIÊN CỨU BTC / ETH / SOL\n"
                "Sao chép toàn bộ nội dung các phần dưới đây và dán vào ChatGPT bản web có tìm kiếm Internet. "
                "Sau khi AI trả lời, gửi riêng khối máy đọc trở lại bot.\n\n" + prompt,
            )
            return

        if command == "score":
            assessment, skipped = load_latest_assessment(self.news_store)
            message = format_score_message(assessment)
            if skipped:
                message += f"\n\nCó {skipped} bản ghi lịch sử lỗi đã được bỏ qua."
            self.send_text(chat_id, message)
            return

        if command == "report":
            self._run_quant_report(chat_id)
            return
        
        if command == "dca":
            self._run_dca_plan(chat_id, argument)
            return

        if command == "brain":
            self._run_brain_plan(chat_id, argument)
            return

        if command == "status":
            assessment, skipped = load_latest_assessment(self.news_store)
            latest = assessment.get("as_of") if assessment else "chưa có"
            self.send_text(
                chat_id,
                "🟢 BOT ĐANG HOẠT ĐỘNG\n"
                f"Khung nến: {self.bar}\n"
                f"Số nến: {self.candle_limit}\n"
                f"Lịch sử điểm AI: {self.news_store}\n"
                f"Đánh giá tin tức gần nhất: {latest}\n"
                f"Bản ghi lỗi bị bỏ qua: {skipped}\n"
                "Chế độ: OKX public data + Rust backtest + AI news nhập thủ công.",
            )
            return

        if command == "import":
            self.send_text(
                chat_id,
                "Hãy gửi một tin nhắn mới chứa khối máy đọc ở cuối báo cáo AI, gồm tối thiểu:\n"
                "BTC=...\nETH=...\nSOL=...\n\n"
                "Khuyến nghị gửi kèm AS_OF, CONFIDENCE_BTC/ETH/SOL, COVERAGE và 27 điểm thành phần. "
                "Bot sẽ xác thực rồi lưu lịch sử.",
            )
            return

        self.send_text(chat_id, "Lệnh không được hỗ trợ. Gõ /help để xem các lệnh.")

    def _run_probability_forecast(self, chat_id: int, argument: str) -> None:
        parts = argument.split()
        asset = parts[0].upper() if parts else "ALL"
        if asset not in {"ALL", *ASSETS}:
            self.send_text(chat_id, "Tài sản nhận ALL, BTC, ETH hoặc SOL.")
            return
        if len(parts) > 2:
            self.send_text(chat_id, "Cú pháp: /forecast [ALL|BTC|ETH|SOL] [1000–50000 mô phỏng]")
            return
        try:
            simulations = int(parts[1]) if len(parts) == 2 else 6000
            if not 1000 <= simulations <= 50000:
                raise ValueError("Số mô phỏng phải nằm trong khoảng 1.000–50.000.")
            if asset == "ALL":
                report = forecast_all_assets(bar=self.bar, simulations=simulations)
            else:
                report = forecast_asset(f"{asset}-USDT", bar=self.bar, simulations=simulations, include_prediction_markets=True)
            self.send_text(chat_id, format_probability_forecast(report))
        except (ValueError, RuntimeError) as exc:
            self.send_text(chat_id, "Không tạo được dự báo xác suất:\n" + str(exc))
        except Exception:
            LOG.exception("Probability forecast failed")
            self.send_text(chat_id, "Có lỗi khi mô phỏng xác suất. Hãy kiểm tra log bot.")

    def _run_three_ai_prompts(self, chat_id: int) -> None:
        try:
            self.send_text(chat_id, "Đang tạo dữ liệu giá, mô phỏng engine và đối chiếu thị trường dự đoán cho BTC/ETH/SOL...")
            report = forecast_all_assets(bar=self.bar, simulations=6000)
            prompts = build_three_ai_prompts(report)
            for provider, prompt in prompts.items():
                self.send_text(chat_id, "===== PROMPT " + provider.upper() + " =====\n\n" + prompt)
            self.send_text(chat_id, "Sau khi từng AI trả lời, hãy gửi nguyên JSON ở cuối báo cáo vào bot. Bot lưu riêng từng nhà cung cấp và chỉ tóm tắt mức đồng thuận; chưa gộp thành xác suất cuối cùng.")
        except Exception:
            LOG.exception("Could not build three-AI prompts")
            self.send_text(chat_id, "Không tạo được prompt AI. Hãy kiểm tra log bot.")

    def _run_dca_plan(self, chat_id: int, argument: str) -> None:
        try:
            instrument, average_entry, quantity, budget = parse_dca_arguments(argument)
            plan = calculate_dca_plan(
                instrument,
                average_entry,
                quantity,
                budget,
                bar=self.bar,
            )
        except (ValueError, RuntimeError) as exc:
            self.send_text(chat_id, "Không tạo được kế hoạch DCA:\n" + str(exc))
            return
        except Exception:
            LOG.exception("Could not create DCA plan")
            self.send_text(chat_id, "Có lỗi khi tính kế hoạch DCA. Hãy kiểm tra log của bot.")
            return
        self.send_text(chat_id, format_dca_plan_message(plan))


    def _run_brain_plan(self, chat_id: int, argument: str) -> None:
        try:
            instrument, cash, average_entry, quantity, dca_budget = parse_brain_arguments(argument)
            plan = calculate_portfolio_brain(
                instrument,
                cash,
                bar=self.bar,
                average_entry_price=average_entry,
                current_quantity=quantity,
                dca_budget_usdt=dca_budget,
            )
        except (ValueError, RuntimeError) as exc:
            self.send_text(chat_id, "Không tạo được kế hoạch Hybrid Brain:\n" + str(exc))
            return
        except Exception:
            LOG.exception("Could not create hybrid portfolio plan")
            self.send_text(chat_id, "Có lỗi khi tính Hybrid Brain. Hãy kiểm tra log của bot.")
            return
        self.send_text(chat_id, format_portfolio_brain_message(plan))

    def _run_quant_report(self, chat_id: int) -> None:
        command = [
            sys.executable,
            "-m",
            "quant_okx.cli",
            "--bar",
            self.bar,
            "--news-store",
            str(self.news_store),
            "--news-max-age-hours",
            str(self.max_news_age_hours),
        ]
        try:
            completed = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=600,
            )
            report = __import__("json").loads(completed.stdout)
        except subprocess.TimeoutExpired:
            self.send_text(chat_id, "Phân tích mất quá 600 giây khi tải lịch sử đầy đủ. Hãy kiểm tra mạng/OKX hoặc dùng CLI với --history-limit để giới hạn dữ liệu.")
            return
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "Không có log chi tiết.")[-2500:]
            LOG.error("Quant CLI failed: %s", detail)
            self.send_text(chat_id, "Không chạy được Quant Engine.\n" + detail)
            return
        except (ValueError, OSError) as exc:
            LOG.exception("Could not build Quant report")
            self.send_text(chat_id, f"Lỗi tạo báo cáo: {exc}")
            return
        self.send_text(chat_id, format_quant_report(report))

    def handle_update(self, update: dict[str, Any]) -> None:
        if isinstance(update.get("callback_query"), dict):
            self._handle_callback_query(update)
            return
        message = update.get("message")
        if not isinstance(message, dict):
            return

        chat = message.get("chat", {})
        sender = message.get("from", {})
        if chat.get("type") != "private":
            return
        user_id = sender.get("id")
        if not isinstance(user_id, int):
            return

        chat_id = chat.get("id")
        if not isinstance(chat_id, int):
            return
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            if user_id in self.allowed_user_ids:
                self.send_text(chat_id, "Bot hiện chỉ xử lý tin nhắn văn bản. Gõ /help.")
            return

        command, argument = parse_command(text)

        # Bootstrap mode: when the allowlist is empty, expose only the sender's
        # own numeric ID so the owner can configure TELEGRAM_ALLOWED_USER_IDS.
        # No market data, news history or other bot commands are accessible yet.
        if not self.allowed_user_ids:
            if command == "whoami":
                self.send_text(
                    chat_id,
                    f"Telegram user ID của tài khoản này: {user_id}\n"
                    "Hãy đặt TELEGRAM_ALLOWED_USER_IDS bằng số này rồi khởi động lại bot.",
                )
            return

        if user_id not in self.allowed_user_ids:
            LOG.warning("Ignored message from non-allowed Telegram user")
            return

        # An allowlisted owner can also confirm their own ID after setup.
        if command == "whoami":
            self.send_text(
                chat_id,
                f"Telegram user ID của tài khoản này: {user_id}\n"
                "Tài khoản này đã nằm trong TELEGRAM_ALLOWED_USER_IDS.",
            )
            return

        if command == "cancel":
            self.pending_flows.pop(user_id, None)
            self.send_text(chat_id, "Đã hủy thao tác đang nhập.")
            return

        if user_id in self.pending_flows:
            if command:
                self.send_text(chat_id, "Bạn đang ở giữa quy trình nhập liệu. Gõ /cancel để hủy trước khi dùng lệnh khác.")
                return
            self._handle_pending_input(chat_id, user_id, text)
            return

        if command:
            self._handle_command(chat_id, command, argument, user_id=user_id)
            return

        if '"forecasts"' in text and '"provider"' in text:
            try:
                record = import_ai_forecast(text, self.ai_forecast_store)
                tracking_added = record_ai_forecast(record)
            except AIForecastError as exc:
                self.send_text(chat_id, "❌ JSON dự báo AI chưa hợp lệ: " + str(exc))
                return
            summary = ai_forecast_consensus(self.ai_forecast_store)
            self.send_text(chat_id, f"✅ Đã lưu dự báo từ {record['provider'].upper()} — {len(record['forecasts'])} dòng.\n"
                f"Đã ghi {tracking_added} dự báo có giá tham chiếu vào sổ chấm điểm.\n\n"
                + json.dumps(summary, ensure_ascii=False, indent=2))
            return
        if looks_like_assessment(text):
            try:
                assessment = import_ai_assessment(text, self.news_store)
            except NewsScoreError as exc:
                self.send_text(
                    chat_id,
                    "❌ Chưa nhập được điểm AI: " + str(exc) +
                    "\n\nHãy gửi lại khối máy đọc ở cuối báo cáo.",
                )
                return
            self.send_text(
                chat_id,
                "✅ ĐÃ NHẬP ĐIỂM AI VÀO QUANT ENGINE\n\n"
                + format_score_message(assessment)
                + "\n\nGõ /report để xem báo cáo định lượng mới nhất.",
            )
            return

        self.send_text(
            chat_id,
            "Tôi chưa nhận ra lệnh hoặc khối điểm AI. Gõ /help để xem hướng dẫn.",
        )

    def _run_reinforcement_learning_check(self, chat_id: int) -> None:
        try:
            report = check_positions_and_learn(self.portfolio_store)
            self.send_text(chat_id, format_learning_status(report))
        except Exception as exc:
            LOG.exception("Reinforcement learning monitor failed")
            self.send_text(chat_id, "Không kiểm tra được bộ não học tăng cường: " + str(exc))

    def _maybe_run_reinforcement_learning_monitor(self) -> None:
        if not self.allowed_user_ids:
            return
        now = time.monotonic()
        if now - self.last_reinforcement_check_at < self.reinforcement_check_interval_seconds:
            return
        self.last_reinforcement_check_at = now
        try:
            report = check_positions_and_learn(self.portfolio_store)
            events = report.get("triggered_learning_events", [])
            if not events:
                return
            message = format_learning_status(report)
            # The bot only accepts private allowlisted users. User ID is the
            # destination chat ID for those private conversations.
            for user_id in sorted(self.allowed_user_ids):
                try:
                    self.send_text(user_id, message)
                except Exception:
                    LOG.exception("Could not send reinforcement learning notification")
        except Exception:
            LOG.exception("Automatic reinforcement learning monitor failed")

    def run_forever(self) -> None:
        # A bot token must use either webhooks or getUpdates, not both.
        webhook_info = self._call("getWebhookInfo")
        webhook_url = (webhook_info or {}).get("url", "")
        if webhook_url:
            raise TelegramBotError(
                "Bot token đang gắn webhook. Hãy dùng token bot riêng cho Quant Trading "
                "hoặc xóa webhook hiện tại trước khi chạy chế độ polling."
            )

        bot_info = self._call("getMe")
        LOG.info(
            "Telegram bot connected: @%s. Allowed user IDs: %s",
            bot_info.get("username"),
            sorted(self.allowed_user_ids),
        )
        if not self.allowed_user_ids:
            LOG.warning(
                "Bootstrap mode: only /whoami is available until TELEGRAM_ALLOWED_USER_IDS is configured."
            )
        offset: int | None = None
        while True:
            try:
                payload: dict[str, Any] = {"timeout": 25, "limit": 50}
                if offset is not None:
                    payload["offset"] = offset
                updates = self._call("getUpdates", payload)
                for update in updates or []:
                    try:
                        self.handle_update(update)
                    except Exception:
                        LOG.exception("Failed to process Telegram update")
                    finally:
                        offset = int(update["update_id"]) + 1
                self._maybe_run_reinforcement_learning_monitor()
            except KeyboardInterrupt:
                LOG.info("Telegram bot stopped by keyboard interrupt.")
                return
            except (httpx.HTTPError, TelegramBotError, ValueError) as exc:
                LOG.warning("Telegram polling error: %s", exc)
                time.sleep(5)


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    bot = TelegramQuantBot.from_environment()
    try:
        bot.run_forever()
    finally:
        bot.close()


if __name__ == "__main__":
    main()
