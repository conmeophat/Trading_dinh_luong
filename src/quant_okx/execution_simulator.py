"""Conservative Level-2 market-order estimator; never submits exchange orders."""
from __future__ import annotations
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Sequence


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
class BookLevel:
    price: float
    quantity: float


@dataclass(frozen=True)
class OrderBookSnapshot:
    instrument: str
    bids: Sequence[BookLevel]
    asks: Sequence[BookLevel]
    exchange_timestamp_ms: int
    received_timestamp_ms: int


@dataclass(frozen=True)
class ExecutionEstimate:
    status: str
    instrument: str
    side: str
    requested_quantity: float
    rounded_quantity: float
    estimated_filled_quantity: float
    estimated_unfilled_quantity: float
    book_age_ms: int
    spread_bps: float | None
    estimated_vwap: float | None
    estimated_vwap_after_stress: float | None
    estimated_slippage_bps: float | None
    estimated_market_impact_bps: float | None
    estimated_fee_quote: float | None
    estimated_quote_cash_flow: float | None
    full_depth_available: bool
    order_submission_authorized: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _levels(raw: Sequence[BookLevel], side: str) -> list[tuple[Decimal, Decimal]]:
    if not raw:
        raise ValueError(f"{side} side of order book is empty.")
    values = [(_d(x.price, f"{side}.price"), _d(x.quantity, f"{side}.quantity")) for x in raw]
    if any(p <= 0 or q <= 0 for p, q in values):
        raise ValueError("Book prices and quantities must be positive.")
    prices = [p for p, _ in values]
    if side == "bids" and any(prices[i] < prices[i + 1] for i in range(len(prices) - 1)):
        raise ValueError("Bid levels must be sorted highest to lowest.")
    if side == "asks" and any(prices[i] > prices[i + 1] for i in range(len(prices) - 1)):
        raise ValueError("Ask levels must be sorted lowest to highest.")
    return values


def simulate_market_order(
    snapshot: OrderBookSnapshot,
    *,
    side: str,
    quantity: float,
    fee_rate: float,
    now_ms: int,
    lot_size: float,
    min_notional: float,
    max_book_age_ms: int = 1_000,
    extra_slippage_bps: float = 0.0,
) -> ExecutionEstimate:
    """Walk visible depth, include fee and adverse stress, and block stale/thin books.

    This is an estimate for one snapshot. It does not model queue priority,
    resting limit fills, hidden liquidity, latency races or actual exchange fills.
    """
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")
    if not snapshot.instrument or not snapshot.instrument.strip():
        raise ValueError("instrument must be non-empty.")
    times = (now_ms, snapshot.exchange_timestamp_ms, snapshot.received_timestamp_ms)
    if any(not isinstance(t, int) for t in times):
        raise ValueError("Timestamps must be integer milliseconds.")
    if now_ms < snapshot.received_timestamp_ms or snapshot.received_timestamp_ms < snapshot.exchange_timestamp_ms:
        raise ValueError("Order-book timestamps are inconsistent or in the future.")
    if not isinstance(max_book_age_ms, int) or max_book_age_ms <= 0:
        raise ValueError("max_book_age_ms must be a positive integer.")

    requested, fee = _d(quantity, "quantity"), _d(fee_rate, "fee_rate")
    lot, minimum = _d(lot_size, "lot_size"), _d(min_notional, "min_notional")
    stress = _d(extra_slippage_bps, "extra_slippage_bps")
    if requested <= 0 or lot <= 0 or fee < 0 or fee >= 1:
        raise ValueError("Quantity/lot must be positive and fee_rate must be in [0, 1).")
    if minimum < 0 or stress < 0 or stress > 5_000:
        raise ValueError("min_notional must be non-negative and stress must be 0-5000 bps.")

    age = now_ms - snapshot.exchange_timestamp_ms
    if age > max_book_age_ms:
        return ExecutionEstimate(
            "BLOCK_STALE_ORDER_BOOK", snapshot.instrument, side, float(requested), 0.0,
            0.0, float(requested), age, None, None, None, None, None, None, None, False,
        )

    bids, asks = _levels(snapshot.bids, "bids"), _levels(snapshot.asks, "asks")
    best_bid, best_ask = bids[0][0], asks[0][0]
    if best_bid >= best_ask:
        raise ValueError("Order book is crossed or locked.")
    mid = (best_bid + best_ask) / Decimal("2")
    spread = (best_ask - best_bid) / mid * Decimal("10000")
    rounded = (requested / lot).to_integral_value(rounding=ROUND_DOWN) * lot
    if rounded <= 0:
        raise ValueError("Requested quantity is below one exchange lot.")
    if rounded * mid < minimum:
        raise ValueError("Rounded order notional is below the exchange minimum.")

    remaining, filled, notional = rounded, Decimal("0"), Decimal("0")
    for price, available in (asks if side == "BUY" else bids):
        take = min(remaining, available)
        filled += take
        notional += take * price
        remaining -= take
        if remaining <= 0:
            break
    full = remaining <= 0
    vwap = notional / filled if filled > 0 else None
    if vwap is None:
        stress_vwap = slippage = impact = fee_quote = cash_flow = None
    else:
        factor = Decimal("1") + stress / Decimal("10000") if side == "BUY" else Decimal("1") - stress / Decimal("10000")
        stress_vwap = vwap * factor
        slippage = ((stress_vwap - mid) if side == "BUY" else (mid - stress_vwap)) / mid * Decimal("10000")
        top = best_ask if side == "BUY" else best_bid
        impact = ((vwap - top) if side == "BUY" else (top - vwap)) / mid * Decimal("10000")
        stressed_notional = filled * stress_vwap
        fee_quote = stressed_notional * fee
        cash_flow = stressed_notional + fee_quote if side == "BUY" else stressed_notional - fee_quote

    return ExecutionEstimate(
        "ESTIMATE_ONLY_FULL_DEPTH" if full else "BLOCK_INSUFFICIENT_VISIBLE_DEPTH",
        snapshot.instrument, side, float(requested), float(rounded), float(filled),
        float(max(remaining, Decimal("0")) + requested - rounded), age, float(spread),
        float(vwap) if vwap is not None else None,
        float(stress_vwap) if stress_vwap is not None else None,
        float(slippage) if slippage is not None else None,
        float(impact) if impact is not None else None,
        float(fee_quote) if fee_quote is not None else None,
        float(cash_flow) if cash_flow is not None else None, full, False,
    )
