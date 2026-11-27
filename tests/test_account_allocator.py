import json

from quant_okx import _rust_engine


def test_native_rust_account_allocator_returns_shared_budget_and_strategy_prices():
    candidates = [
        {
            "instrument": "BTC-USDT",
            "current_price": 91000.0,
            "quant_score": 28.0,
            "confidence_pct": 82.0,
            "regime": "range_or_transition",
            "action": "HOLD",
            "selected_strategy": "GRID_RANGE_MARKET",
            "overall_gate": "RESEARCH_GRID_ONLY",
            "darvas_status": "INSIDE_DARVAS_BOX",
            "darvas_trigger_price": None,
            "grid_status": "ACTIVE_RESEARCH_GRID",
            "grid_buy_levels": [{
                "level": 1,
                "buy_price": 90000.0,
                "take_profit_price": 91000.0,
                "allocation_usdt": 20.0,
                "estimated_quantity_before_exchange_rounding": 0.0002,
                "estimated_net_edge_after_fees_pct": 0.9,
            }],
            "average_entry_price": 0.0,
            "current_quantity": 0.0,
            "dca_execution_gate": None,
        },
        {
            "instrument": "ETH-USDT",
            "current_price": 3000.0,
            "quant_score": -40.0,
            "confidence_pct": 90.0,
            "regime": "bear_trend",
            "action": "HOLD",
            "selected_strategy": "DEFENSIVE_WAIT_FOR_TREND",
            "overall_gate": "BLOCK_NEW_ORDERS_DOWNTREND",
            "darvas_status": "DOWNSIDE_BREAKDOWN",
            "darvas_trigger_price": None,
            "grid_status": "BLOCKED_BY_MARKET_REGIME",
            "grid_buy_levels": [],
            "average_entry_price": 0.0,
            "current_quantity": 0.0,
            "dca_execution_gate": None,
        },
    ]
    config = {
        "usdt_balance": "500",
        "fee_rate": "0.001",
        "max_deploy_pct": "0.50",
        "max_asset_pct": "0.25",
    }

    result = json.loads(_rust_engine.allocate_account_json(
        json.dumps(candidates),
        json.dumps(config),
    ))

    assert result["engine"] == "rust"
    assert result["deployment_cap_usdt"] == 250.0
    assert result["total_allocated_usdt"] <= 250.0
    btc = next(item for item in result["recommendations"] if item["instrument"] == "BTC-USDT")
    eth = next(item for item in result["recommendations"] if item["instrument"] == "ETH-USDT")
    assert btc["strategy"] == "GRID"
    assert btc["entry_reference_price"] == 90000.0
    assert btc["grid_levels"][0]["buy_price"] == 90000.0
    assert btc["allocation_usdt"] <= 125.0
    assert eth["strategy"] == "HOLD"
    assert eth["allocation_usdt"] == 0.0
