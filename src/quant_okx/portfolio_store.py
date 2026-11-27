"""Persistent manual account ledger for P2P deposits and OKX Spot balances.

The ledger is user-entered and is not an authenticated OKX account balance.
Amounts are stored as decimal strings to avoid binary-float money drift.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

DEFAULT_PORTFOLIO_STORE = Path(
    os.getenv("PORTFOLIO_STORE_PATH", "data/portfolio_state.json")
)
ASSETS = ("BTC", "ETH", "SOL")


class PortfolioStoreError(ValueError):
    """Invalid portfolio ledger input or corrupted ledger."""


def _decimal(value: Any, field: str, *, allow_zero: bool = True) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PortfolioStoreError(f"{field} phải là số hợp lệ.") from exc
    if not result.is_finite() or result < 0 or (not allow_zero and result <= 0):
        qualifier = "lớn hơn 0" if not allow_zero else "không âm"
        raise PortfolioStoreError(f"{field} phải là số hữu hạn và {qualifier}.")
    return result


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _empty_state() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": None,
        "balances": {
            "USDT": "0",
            **{
                asset: {"quantity": "0", "average_entry_price_usdt": "0"}
                for asset in ASSETS
            },
        },
        "p2p_deposits": [],
        "balance_adjustments": [],
        "cost_basis": {
            "usdt_p2p_acquired": "0",
            "usdt_p2p_cost_vnd": "0",
            "usdt_average_cost_vnd_per_usdt": "0",
        },
    }


class PortfolioStore:
    """Read/write one user's manual account ledger on persistent local storage."""

    def __init__(self, path: str | Path = DEFAULT_PORTFOLIO_STORE) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return _empty_state()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PortfolioStoreError(
                f"Không đọc được sổ tài sản {self.path}: {exc}"
            ) from exc
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise PortfolioStoreError("Sổ tài sản không đúng schema_version=1.")
        balances = data.get("balances")
        if not isinstance(balances, dict):
            raise PortfolioStoreError("Sổ tài sản thiếu mục balances.")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data["updated_at"] = _utc_now()
        fd, temp_name = tempfile.mkstemp(
            prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def get_state(self) -> dict[str, Any]:
        state = self._read()
        defaults = _empty_state()
        defaults.update(state)
        defaults["balances"] = {**_empty_state()["balances"], **state["balances"]}
        for asset in ASSETS:
            current = defaults["balances"].get(asset)
            if not isinstance(current, dict):
                current = {}
            defaults["balances"][asset] = {
                "quantity": str(current.get("quantity", "0")),
                "average_entry_price_usdt": str(
                    current.get("average_entry_price_usdt", "0")
                ),
            }
        defaults.setdefault("p2p_deposits", [])
        defaults.setdefault("balance_adjustments", [])
        return defaults

    def add_p2p_deposit(self, vnd_paid: Any, vnd_per_usdt: Any) -> dict[str, Any]:
        """Record ATM/P2P VND spend and credit estimated USDT at the entered FX rate."""
        vnd = _decimal(vnd_paid, "Số VND đã chuyển", allow_zero=False)
        rate = _decimal(vnd_per_usdt, "Tỷ giá VND/USDT", allow_zero=False)
        usdt_received = vnd / rate
        if usdt_received <= 0:
            raise PortfolioStoreError("Lượng USDT tính được phải lớn hơn 0.")

        state = self.get_state()
        previous_usdt = _decimal(state["balances"].get("USDT", "0"), "Số dư USDT")
        state["balances"]["USDT"] = _number(previous_usdt + usdt_received)
        basis = state.setdefault("cost_basis", {})
        previous_p2p_quantity = _decimal(basis.get("usdt_p2p_acquired", "0"), "P2P USDT acquired")
        previous_p2p_cost = _decimal(basis.get("usdt_p2p_cost_vnd", "0"), "P2P VND cost")
        total_p2p_quantity = previous_p2p_quantity + usdt_received
        total_p2p_cost = previous_p2p_cost + vnd
        basis["usdt_p2p_acquired"] = _number(total_p2p_quantity)
        basis["usdt_p2p_cost_vnd"] = _number(total_p2p_cost)
        basis["usdt_average_cost_vnd_per_usdt"] = _number(
            total_p2p_cost / total_p2p_quantity
        )
        deposit = {
            "recorded_at": _utc_now(),
            "vnd_paid": _number(vnd),
            "vnd_per_usdt": _number(rate),
            "usdt_credited_estimate": _number(usdt_received),
            "method": "P2P_ATM_TRANSFER",
            "note": (
                "USDT được ước tính bằng VND đã chuyển / tỷ giá VND cho 1 USDT; "
                "đối soát với số dư OKX thực tế sau khi P2P hoàn tất."
            ),
        }
        state["p2p_deposits"].append(deposit)
        self._write(state)
        return deposit

    def set_balances(
        self,
        *,
        usdt: Any,
        holdings: dict[str, dict[str, Any]],
        source: str = "manual_okx_reconciliation",
    ) -> dict[str, Any]:
        """Replace current balances after the user reconciles the OKX account."""
        cash = _decimal(usdt, "USDT")
        normalized: dict[str, dict[str, str]] = {}
        for asset in ASSETS:
            item = holdings.get(asset, {})
            quantity = _decimal(item.get("quantity", 0), f"{asset} quantity")
            average = _decimal(
                item.get("average_entry_price_usdt", 0),
                f"{asset} average entry price",
            )
            if quantity > 0 and average <= 0:
                raise PortfolioStoreError(
                    f"{asset}: khi số lượng lớn hơn 0, cần nhập giá vốn bình quân USDT."
                )
            if quantity == 0:
                average = Decimal("0")
            normalized[asset] = {
                "quantity": _number(quantity),
                "average_entry_price_usdt": _number(average),
            }

        state = self.get_state()
        before = state["balances"]
        after = {
            "USDT": _number(cash),
            **normalized,
        }
        state["balances"] = after
        state["balance_adjustments"].append({
            "recorded_at": _utc_now(),
            "source": source,
            "before": before,
            "after": after,
            "note": "Số dư được thay thế theo số liệu người dùng đối soát từ OKX.",
        })
        self._write(state)
        return state

    def summary(self) -> dict[str, Any]:
        state = self.get_state()
        balances = state["balances"]
        return {
            "updated_at": state.get("updated_at"),
            "usdt": balances.get("USDT", "0"),
            "holdings": {
                asset: balances[asset] for asset in ASSETS
            },
            "p2p_deposit_count": len(state.get("p2p_deposits", [])),
            "latest_p2p_deposit": (
                state.get("p2p_deposits", [])[-1]
                if state.get("p2p_deposits") else None
            ),
            "usdt_average_cost_vnd_per_usdt": state.get("cost_basis", {}).get(
                "usdt_average_cost_vnd_per_usdt", "0"
            ),
            "source": "manual_ledger_not_live_exchange_sync",
        }
