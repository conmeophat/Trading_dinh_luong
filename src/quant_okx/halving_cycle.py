"""Bitcoin halving-cycle context features for multi-asset Spot research.

The halving schedule is block-height based. Historical dates below are the
observed dates of completed Bitcoin subsidy halvings. Calendar estimates for
future events are approximate because block production time varies.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pandas as pd

BLOCKS_PER_HALVING = 210_000
TARGET_BLOCK_SECONDS = 600
BLOCKS_PER_DAY_ESTIMATE = 144
NEXT_HALVING_BLOCK = 1_050_000
DEFAULT_HEIGHT_URL = "https://mempool.space/api/blocks/tip/height"

# UTC dates are calendar labels for known block-height events.
HALVING_EVENTS = (
    (datetime(2012, 11, 28, tzinfo=timezone.utc), 210_000, "halving_1"),
    (datetime(2016, 7, 9, tzinfo=timezone.utc), 420_000, "halving_2"),
    (datetime(2020, 5, 11, tzinfo=timezone.utc), 630_000, "halving_3"),
    (datetime(2024, 4, 20, tzinfo=timezone.utc), 840_000, "halving_4"),
)


@dataclass(frozen=True)
class HalvingContext:
    as_of_utc: str
    current_block_height: int
    block_height_source: str
    last_halving_date: str
    last_halving_block: int
    days_since_last_halving: float
    next_halving_block: int
    blocks_remaining: int
    estimated_days_until_next_halving: float
    estimated_next_halving_utc: str
    cycle_progress_pct: float
    phase: str


def _as_utc(value: datetime | pd.Timestamp | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _last_event(at: datetime) -> tuple[datetime, int, str]:
    eligible = [event for event in HALVING_EVENTS if event[0] <= at]
    if eligible:
        return eligible[-1]
    # Before the first halving, treat genesis as the start of the first cycle.
    return (datetime(2009, 1, 3, tzinfo=timezone.utc), 0, "genesis")


def _next_height(last_halving_block: int) -> int:
    return last_halving_block + BLOCKS_PER_HALVING


def _phase(days_since: float, days_until_next: float) -> str:
    if days_until_next <= 365:
        return "pre_halving_window"
    if days_since < 365:
        return "early_post_halving"
    if days_since < 730:
        return "mid_cycle"
    return "late_cycle"


def estimate_block_height(at: datetime | None = None) -> int:
    """Estimate height from the last known halving using a 10-minute block time."""
    moment = _as_utc(at)
    event_date, event_block, _ = _last_event(moment)
    elapsed_seconds = max(0.0, (moment - event_date).total_seconds())
    estimated_blocks = int(elapsed_seconds // TARGET_BLOCK_SECONDS)
    return event_block + estimated_blocks


def fetch_current_block_height(
    url: str | None = None,
    timeout: float = 8.0,
) -> int | None:
    """Read current Bitcoin block height from a public mempool.space endpoint."""
    endpoint = url or os.getenv("HALVING_BLOCK_HEIGHT_URL", DEFAULT_HEIGHT_URL)
    try:
        response = httpx.get(endpoint, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
        height = int(response.text.strip())
        return height if height > 0 else None
    except (httpx.HTTPError, ValueError):
        return None


def get_current_halving_context(
    now: datetime | None = None,
    block_height: int | None = None,
    fetch_live_height: bool = True,
) -> HalvingContext:
    """Return current-cycle context, using live height when available."""
    moment = _as_utc(now)
    source = "provided"
    if block_height is None and fetch_live_height:
        block_height = fetch_current_block_height()
        if block_height is not None:
            source = "mempool.space"
    if block_height is None:
        block_height = estimate_block_height(moment)
        source = "time_estimate"
    if block_height < 0:
        raise ValueError("block_height cannot be negative.")

    last_date, last_block, _ = _last_event(moment)
    next_block = _next_height(last_block)
    remaining = max(0, next_block - block_height)
    seconds_until = remaining * TARGET_BLOCK_SECONDS
    eta = moment + timedelta(seconds=seconds_until)
    days_since = max(0.0, (moment - last_date).total_seconds() / 86_400)
    days_until = seconds_until / 86_400
    progress = min(100.0, max(0.0, (block_height - last_block) / BLOCKS_PER_HALVING * 100))

    return HalvingContext(
        as_of_utc=moment.isoformat(),
        current_block_height=int(block_height),
        block_height_source=source,
        last_halving_date=last_date.date().isoformat(),
        last_halving_block=last_block,
        days_since_last_halving=round(days_since, 2),
        next_halving_block=next_block,
        blocks_remaining=remaining,
        estimated_days_until_next_halving=round(days_until, 2),
        estimated_next_halving_utc=eta.isoformat(),
        cycle_progress_pct=round(progress, 2),
        phase=_phase(days_since, days_until),
    )


def add_halving_features(candles: pd.DataFrame) -> pd.DataFrame:
    """Add point-in-time BTC halving-cycle features to historical candle rows.

    Historical block heights are estimated from elapsed time at 10 minutes
    per block. They are contextual estimates, not reconstructed chain data.
    """
    if "timestamp" not in candles.columns:
        raise ValueError("Candles must contain a timestamp column.")

    frame = candles.copy()
    timestamps = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    if timestamps.isna().any():
        raise ValueError("Candle timestamps must be valid UTC-compatible dates.")

    days_since_values: list[float] = []
    blocks_since_values: list[int] = []
    days_until_values: list[float] = []
    progress_values: list[float] = []
    phase_values: list[str] = []
    last_date_values: list[str] = []
    next_block_values: list[int] = []

    for stamp in timestamps:
        moment = stamp.to_pydatetime()
        last_date, last_block, _ = _last_event(moment)
        days_since = max(0.0, (moment - last_date).total_seconds() / 86_400)
        blocks_since = int(days_since * BLOCKS_PER_DAY_ESTIMATE)
        next_block = _next_height(last_block)
        blocks_remaining = max(0, next_block - (last_block + blocks_since))
        days_until = blocks_remaining / BLOCKS_PER_DAY_ESTIMATE
        progress = min(100.0, max(0.0, blocks_since / BLOCKS_PER_HALVING * 100))

        days_since_values.append(round(days_since, 2))
        blocks_since_values.append(blocks_since)
        days_until_values.append(round(days_until, 2))
        progress_values.append(round(progress, 2))
        phase_values.append(_phase(days_since, days_until))
        last_date_values.append(last_date.date().isoformat())
        next_block_values.append(next_block)

    frame["halving_last_date"] = last_date_values
    frame["halving_days_since"] = days_since_values
    frame["halving_estimated_blocks_since"] = blocks_since_values
    frame["halving_estimated_days_to_next"] = days_until_values
    frame["halving_cycle_progress_pct"] = progress_values
    frame["halving_phase"] = phase_values
    frame["halving_next_block"] = next_block_values
    return frame


def context_for_asset(context: HalvingContext, instrument: str) -> dict[str, Any]:
    """Explain whether BTC halving is direct or only a macro proxy for an asset."""
    normalized = instrument.upper()
    direct = normalized == "BTC-USDT"
    result = asdict(context)
    result["instrument"] = normalized
    result["relationship"] = (
        "direct_bitcoin_supply_schedule"
        if direct
        else "bitcoin_cycle_macro_proxy_not_asset_halving"
    )
    return result
