from datetime import datetime, timezone

import pandas as pd

from quant_okx.halving_cycle import (
    add_halving_features,
    context_for_asset,
    get_current_halving_context,
)


def test_current_context_uses_supplied_block_height_and_2024_halving():
    context = get_current_halving_context(
        now=datetime(2026, 11, 27, tzinfo=timezone.utc),
        block_height=977_800,
        fetch_live_height=False,
    )
    assert context.current_block_height == 977_800
    assert context.last_halving_date == "2024-04-20"
    assert context.last_halving_block == 840_000
    assert context.next_halving_block == 1_050_000
    assert context.blocks_remaining == 72_200
    assert context.phase == "late_cycle"


def test_halving_features_are_added_without_changing_input():
    source = pd.DataFrame({
        "timestamp": pd.to_datetime([
            "2024-04-20T00:00:00Z",
            "2025-04-20T00:00:00Z",
            "2026-11-27T00:00:00Z",
        ]),
        "close": [64000.0, 85000.0, 60000.0],
    })
    enriched = add_halving_features(source)
    assert "halving_phase" not in source.columns
    assert enriched.iloc[0]["halving_last_date"] == "2024-04-20"
    assert enriched.iloc[0]["halving_phase"] == "early_post_halving"
    assert enriched.iloc[-1]["halving_phase"] == "late_cycle"
    assert 60 < enriched.iloc[-1]["halving_cycle_progress_pct"] < 70


def test_halving_is_direct_for_btc_and_macro_proxy_for_eth_sol():
    context = get_current_halving_context(
        now=datetime(2026, 11, 27, tzinfo=timezone.utc),
        block_height=977_800,
        fetch_live_height=False,
    )
    assert context_for_asset(context, "BTC-USDT")["relationship"] == "direct_bitcoin_supply_schedule"
    assert context_for_asset(context, "ETH-USDT")["relationship"] == "bitcoin_cycle_macro_proxy_not_asset_halving"
    assert context_for_asset(context, "SOL-USDT")["relationship"] == "bitcoin_cycle_macro_proxy_not_asset_halving"
