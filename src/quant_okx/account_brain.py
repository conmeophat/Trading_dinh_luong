"""Account-level recommendation orchestration for the Rust trading brain.

Python loads the user's portfolio ledger and fetches public candles. Rust computes
per-asset strategy regimes and the final account-wide capital allocation. Nothing
in this module reads private exchange balances or sends orders.
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from . import _rust_engine
from .backtest import _serialize_candles
from .config import ALLOWED_INSTRUMENTS, load_settings
from .okx_client import OKXPublicClient
from .portfolio_brain import evaluate_portfolio_brain
from .portfolio_store import ASSETS, PortfolioStore


def analyze_account_portfolio(
    store: PortfolioStore | None = None,
    *,
    bar: str | None = None,
    candle_limit: int | None = None,
    max_deploy_pct: float = 0.50,
    max_asset_pct: float = 0.25,
) -> dict[str, Any]:
    """Generate one cross-asset plan using the manually reconciled account ledger."""
    settings = load_settings()
    ledger = store or PortfolioStore()
    state = ledger.get_state()
    balances = state["balances"]
    usdt_balance = Decimal(str(balances.get("USDT", "0")))
    if usdt_balance < 0:
        raise ValueError("Sổ tài sản có số dư USDT âm; hãy đối soát lại.")

    effective_bar = (bar or settings.bar).upper()
    effective_limit = candle_limit
    if effective_bar not in {"1H", "4H", "1D"}:
        raise ValueError("Khung nến chỉ nhận 1H, 4H hoặc 1D.")
    if effective_limit is not None and not 60 <= effective_limit <= 100000:
        raise ValueError("candle_limit phải từ 60 đến 100.000; bỏ trống để lấy toàn bộ lịch sử.")
    if not 0 < max_deploy_pct <= 0.75:
        raise ValueError("max_deploy_pct phải nằm trong (0, 0.75].")
    if not 0 < max_asset_pct <= 0.50:
        raise ValueError("max_asset_pct phải nằm trong (0, 0.50].")

    # The account allocator always compares all three supported spot assets.
    instruments = ALLOWED_INSTRUMENTS

    client = OKXPublicClient(settings.base_url)
    market_candidates: list[dict[str, Any]] = []
    candle_cache: dict[str, Any] = {}
    market_errors: list[dict[str, str]] = []

    for instrument in instruments:
        asset = instrument.split("-", 1)[0]
        holding = balances.get(asset, {})
        quantity = Decimal(str(holding.get("quantity", "0")))
        average_entry = Decimal(str(holding.get("average_entry_price_usdt", "0")))

        try:
            candles = client.get_history_candles(
                instrument, effective_bar, limit=effective_limit, closed_only=True
            )
            if len(candles) < 60:
                raise RuntimeError(
                    f"OKX trả về {len(candles)} nến đã đóng; cần ít nhất 60."
                )
            candle_cache[instrument] = candles

            # A small neutral analysis budget creates the same market conditions
            # for all assets. It is not used as the account's real balance.
            probe_dca_budget = 10.0 if quantity > 0 and average_entry > 0 else 0.0
            brain = evaluate_portfolio_brain(
                candles,
                available_cash=100.0,
                fee_rate=settings.fee_rate,
                max_deploy_pct=0.50,
                average_entry_price=float(average_entry) if quantity > 0 else None,
                current_quantity=float(quantity) if quantity > 0 else None,
                dca_budget_usdt=probe_dca_budget,
            )
            dca_probe = brain.get("dca") or {}
            quant = brain["quant"]
            market_candidates.append({
                "instrument": instrument,
                "current_price": brain["current_price"],
                "quant_score": quant["composite_score"],
                "confidence_pct": quant["confidence_pct"],
                "regime": quant["regime"],
                "action": quant["action"],
                "selected_strategy": brain["selected_strategy"],
                "overall_gate": brain["overall_gate"],
                "darvas_status": brain["darvas"]["status"],
                "darvas_trigger_price": brain["darvas"].get("trigger_price"),
                "grid_status": brain["grid"]["status"],
                "grid_buy_levels": brain["grid"].get("buy_rungs", []),
                "average_entry_price": float(average_entry),
                "current_quantity": float(quantity),
                "dca_execution_gate": dca_probe.get("execution_gate"),
                "raw_action_before_pnl_gate": quant.get("raw_action_before_pnl_gate", quant["action"]),
                "sell_gate": quant.get("sell_gate", {"status": "NO_OPEN_POSITION"}),
                "last_candle_utc": brain["last_candle_utc"],
            })
        except Exception as exc:
            market_errors.append({"instrument": instrument, "error": str(exc)})

    if not market_candidates:
        raise RuntimeError(
            "Không lấy được dữ liệu nến đủ điều kiện cho BTC/ETH/SOL: "
            + "; ".join(item["instrument"] + ": " + item["error"] for item in market_errors)
        )

    allocation_config = {
        "usdt_balance": str(usdt_balance),
        "fee_rate": str(settings.fee_rate),
        "max_deploy_pct": str(max_deploy_pct),
        "max_asset_pct": str(max_asset_pct),
    }
    raw = _rust_engine.allocate_account_json(
        json.dumps(market_candidates, ensure_ascii=False, separators=(",", ":")),
        json.dumps(allocation_config, ensure_ascii=False, separators=(",", ":")),
    )
    allocation = json.loads(raw)

    # Expand the DCA budget assigned by Rust into detailed, fee-aware levels.
    for recommendation in allocation["recommendations"]:
        recommendation["dca"] = None
        dca_budget = float(recommendation.get("dca_budget_usdt", 0.0))
        if dca_budget < 10.0:
            continue
        instrument = recommendation["instrument"]
        asset = instrument.split("-", 1)[0]
        holding = balances.get(asset, {})
        quantity = Decimal(str(holding.get("quantity", "0")))
        average_entry = Decimal(str(holding.get("average_entry_price_usdt", "0")))
        candles = candle_cache[instrument]
        dca_config = {
            "average_entry_price": str(average_entry),
            "current_quantity": str(quantity),
            "budget_usdt": str(dca_budget),
            "fee_rate": str(settings.fee_rate),
            "min_order_usdt": "10",
            "max_levels": 12,
        }
        try:
            dca_raw = _rust_engine.plan_dca_json(
                _serialize_candles(candles),
                json.dumps(dca_config, ensure_ascii=False, separators=(",", ":")),
            )
            recommendation["dca"] = json.loads(dca_raw)
        except Exception as exc:
            recommendation["dca_error"] = str(exc)

    allocation["bar"] = effective_bar
    allocation["history_collection"] = {
        instrument: {
            "rows": len(frame),
            "history_complete": frame.attrs.get("history_complete"),
            "safety_cap_reached": frame.attrs.get("history_safety_cap_reached", False),
            "oldest_candle": str(frame.iloc[0]["timestamp"]),
            "newest_candle": str(frame.iloc[-1]["timestamp"]),
            "mode": frame.attrs.get("history_mode", "unknown"),
        }
        for instrument, frame in candle_cache.items()
    }
    allocation["last_candle_utc"] = max(
        item["last_candle_utc"] for item in market_candidates
    )
    allocation["market_candidates"] = [
        {
            key: item[key]
            for key in (
                "instrument", "current_price", "quant_score", "confidence_pct",
                "regime", "action", "raw_action_before_pnl_gate", "sell_gate",
                "selected_strategy", "overall_gate", "darvas_status", "grid_status",
                "last_candle_utc",
            )
        }
        for item in market_candidates
    ]
    candidate_by_instrument = {
        item["instrument"]: item for item in market_candidates
    }
    for recommendation in allocation["recommendations"]:
        candidate = candidate_by_instrument.get(recommendation["instrument"], {})
        recommendation["quant_action"] = candidate.get("action", "HOLD")
        recommendation["raw_quant_action"] = candidate.get(
            "raw_action_before_pnl_gate", candidate.get("action", "HOLD")
        )
        recommendation["sell_gate"] = candidate.get("sell_gate", {"status": "NO_OPEN_POSITION"})
    allocation["market_errors"] = market_errors
    allocation["account_balances"] = {
        "USDT": balances.get("USDT", "0"),
        **{
            asset: balances.get(asset, {"quantity": "0", "average_entry_price_usdt": "0"})
            for asset in ASSETS
        },
    }
    allocation["usdt_average_cost_vnd_per_usdt"] = state.get(
        "cost_basis", {}
    ).get("usdt_average_cost_vnd_per_usdt", "0")
    average_vnd_rate = Decimal(str(allocation["usdt_average_cost_vnd_per_usdt"]))
    for recommendation in allocation["recommendations"]:
        recommendation["allocation_cost_estimate_vnd"] = (
            str(Decimal(str(recommendation["allocation_usdt"])) * average_vnd_rate)
            if average_vnd_rate > 0 else None
        )
        recommendation["dca_cost_estimate_vnd"] = (
            str(Decimal(str(recommendation["dca_budget_usdt"])) * average_vnd_rate)
            if average_vnd_rate > 0 else None
        )
    allocation["portfolio_store_updated_at"] = state.get("updated_at")
    allocation["account_data_source"] = (
        "Số dư do người dùng nhập hoặc đối soát; dữ liệu giá lấy từ nến Spot công khai OKX."
    )
    allocation["notes"].extend([
        "Lượng BTC/ETH/SOL ước tính là số lượng mua thêm, không phải tổng vị thế sau giao dịch.",
        "Giá tham chiếu không phải giá khớp được bảo đảm; cần kiểm tra spread, slippage và metadata trước khi đặt lệnh.",
        "DCA chỉ được cấp ngân sách khi vị thế đã có và cổng DCA là MANUAL_REVIEW_ONLY; mức chờ không phải tín hiệu mua ngay.",
    ])
    return allocation
