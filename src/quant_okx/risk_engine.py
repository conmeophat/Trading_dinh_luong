"""Fail-closed Spot portfolio risk gate. Never submits exchange orders."""
from __future__ import annotations
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import math
from typing import Mapping


def _d(value: float | int | str | Decimal, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be finite.")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite.") from exc
    if not result.is_finite():
        raise ValueError(f"{name} must be finite.")
    return result


@dataclass(frozen=True)
class RiskPolicy:
    max_risk_per_trade_pct: float = 0.50
    max_daily_loss_pct: float = 2.0
    max_portfolio_drawdown_pct: float = 10.0
    max_gross_exposure_pct: float = 50.0
    max_single_asset_exposure_pct: float = 25.0

    def validate(self) -> None:
        limits = {
            "max_risk_per_trade_pct": (self.max_risk_per_trade_pct, 0.0, 2.0),
            "max_daily_loss_pct": (self.max_daily_loss_pct, 0.0, 20.0),
            "max_portfolio_drawdown_pct": (self.max_portfolio_drawdown_pct, 0.0, 50.0),
            "max_gross_exposure_pct": (self.max_gross_exposure_pct, 0.0, 100.0),
            "max_single_asset_exposure_pct": (self.max_single_asset_exposure_pct, 0.0, 100.0),
        }
        for name, (raw, lower, upper) in limits.items():
            try:
                value = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name} must be numeric.") from exc
            if not math.isfinite(value) or not lower < value <= upper:
                raise ValueError(f"{name} must be in ({lower}, {upper}].")
        if self.max_single_asset_exposure_pct > self.max_gross_exposure_pct:
            raise ValueError("Single-asset cap cannot exceed gross-exposure cap.")


@dataclass(frozen=True)
class RiskAssessment:
    status: str
    new_entries_allowed: bool
    risk_exits_allowed: bool
    risk_budget_usdt: float
    gross_exposure_pct: float
    projected_gross_exposure_pct: float
    proposed_asset_exposure_pct: float | None
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        result = asdict(self)
        result["reasons"] = list(self.reasons)
        return result


def evaluate_risk_gate(
    *,
    equity_usdt: float,
    cash_usdt: float,
    positions_market_value_usdt: Mapping[str, float],
    daily_pnl_pct: float,
    drawdown_pct: float,
    market_data_fresh: bool,
    account_reconciled: bool,
    proposed_asset: str | None = None,
    proposed_notional_usdt: float = 0.0,
    proposed_risk_pct: float = 0.0,
    policy: RiskPolicy = RiskPolicy(),
) -> RiskAssessment:
    """Block new entries on stale/unreconciled data or breached account limits.

    Position values are mark-to-market USDT values, not token quantities.
    drawdown_pct is a positive peak-to-current drawdown. Risk exits are never
    vetoed by this new-entry gate.
    """
    policy.validate()
    if not isinstance(market_data_fresh, bool) or not isinstance(account_reconciled, bool):
        raise ValueError("Freshness and reconciliation flags must be booleans.")
    equity, cash = _d(equity_usdt, "equity_usdt"), _d(cash_usdt, "cash_usdt")
    daily, drawdown = _d(daily_pnl_pct, "daily_pnl_pct"), _d(drawdown_pct, "drawdown_pct")
    proposed = _d(proposed_notional_usdt, "proposed_notional_usdt")
    proposed_risk = _d(proposed_risk_pct, "proposed_risk_pct")
    if equity <= 0 or cash < 0 or cash > equity:
        raise ValueError("Equity must be positive and cash must be between zero and equity.")
    if drawdown < 0 or drawdown > 100 or proposed < 0 or proposed_risk < 0:
        raise ValueError("Drawdown must be 0-100 and proposed exposure/risk cannot be negative.")
    if proposed > 0 and not (proposed_asset and proposed_asset.strip()):
        raise ValueError("proposed_asset is required for a non-zero proposed notional.")
    if proposed_asset is not None and not proposed_asset.strip():
        raise ValueError("proposed_asset cannot be blank.")

    positions: dict[str, Decimal] = {}
    for asset, raw in positions_market_value_usdt.items():
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Asset keys must be non-empty strings.")
        value = _d(raw, f"position[{asset}]")
        if value < 0:
            raise ValueError("Position market values cannot be negative.")
        if value > 0:
            key = asset.strip().upper()
            positions[key] = positions.get(key, Decimal("0")) + value

    hundred = Decimal("100")
    gross = sum(positions.values(), Decimal("0"))
    gross_pct = gross / equity * hundred
    projected_gross_pct = (gross + proposed) / equity * hundred
    asset_pct = None
    if proposed_asset:
        asset_value = positions.get(proposed_asset.strip().upper(), Decimal("0")) + proposed
        asset_pct = float(asset_value / equity * hundred)

    reasons: list[str] = []
    if not market_data_fresh:
        reasons.append("STALE_OR_UNVERIFIED_MARKET_DATA")
    if not account_reconciled:
        reasons.append("ACCOUNT_LEDGER_NOT_RECONCILED")
    if daily <= -Decimal(str(policy.max_daily_loss_pct)):
        reasons.append("DAILY_LOSS_LIMIT_REACHED")
    if drawdown >= Decimal(str(policy.max_portfolio_drawdown_pct)):
        reasons.append("PORTFOLIO_DRAWDOWN_LIMIT_REACHED")
    if gross_pct > Decimal(str(policy.max_gross_exposure_pct)):
        reasons.append("CURRENT_GROSS_EXPOSURE_LIMIT_EXCEEDED")
    if any(v / equity * hundred > Decimal(str(policy.max_single_asset_exposure_pct)) for v in positions.values()):
        reasons.append("CURRENT_SINGLE_ASSET_EXPOSURE_LIMIT_EXCEEDED")
    if proposed_risk > Decimal(str(policy.max_risk_per_trade_pct)):
        reasons.append("PROPOSED_TRADE_RISK_LIMIT_EXCEEDED")
    if proposed > cash:
        reasons.append("INSUFFICIENT_RECONCILED_CASH")
    if projected_gross_pct > Decimal(str(policy.max_gross_exposure_pct)):
        reasons.append("PROPOSED_GROSS_EXPOSURE_LIMIT_EXCEEDED")
    if asset_pct is not None and asset_pct > policy.max_single_asset_exposure_pct:
        reasons.append("PROPOSED_SINGLE_ASSET_EXPOSURE_LIMIT_EXCEEDED")

    blocked = bool(reasons)
    status = "HALT_NEW_ENTRIES" if blocked else (
        "PRETRADE_CHECK_PASSED" if proposed > 0 else "RISK_STATE_WITHIN_LIMITS"
    )
    return RiskAssessment(
        status=status,
        new_entries_allowed=not blocked,
        risk_exits_allowed=True,
        risk_budget_usdt=float(equity * Decimal(str(policy.max_risk_per_trade_pct)) / hundred),
        gross_exposure_pct=float(gross_pct),
        projected_gross_exposure_pct=float(projected_gross_pct),
        proposed_asset_exposure_pct=asset_pct,
        reasons=tuple(reasons),
    )
