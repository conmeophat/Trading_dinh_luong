from datetime import datetime, timedelta, timezone

import pandas as pd

from quant_okx.config import Settings
from quant_okx.portfolio_store import PortfolioStore
from quant_okx import account_brain


def _sample_candles():
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    close = [100 + ((index % 8) - 3.5) * 0.2 for index in range(100)]
    return pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * index) for index in range(100)],
        "open": close,
        "high": [value + 0.5 for value in close],
        "low": [value - 0.5 for value in close],
        "close": close,
        "volume": [1000.0] * len(close),
    })


def test_account_brain_compares_all_three_assets_and_uses_one_shared_cash_limit(
    monkeypatch, tmp_path
):
    store = PortfolioStore(tmp_path / "portfolio.json")
    store.set_balances(
        usdt="500",
        holdings={
            "BTC": {"quantity": 0, "average_entry_price_usdt": 0},
            "ETH": {"quantity": 0, "average_entry_price_usdt": 0},
            "SOL": {"quantity": 0, "average_entry_price_usdt": 0},
        },
    )

    class FakeOKXClient:
        def __init__(self, base_url):
            self.base_url = base_url

        def get_history_candles(self, instrument, bar, *, limit=None, closed_only=True):
            assert closed_only is True
            assert bar == "4H"
            return _sample_candles()

    def fake_single_asset_brain(candles, available_cash, **kwargs):
        return {
            "current_price": 100.0,
            "last_candle_utc": str(candles.iloc[-1]["timestamp"]),
            "selected_strategy": "GRID_RANGE_MARKET",
            "overall_gate": "RESEARCH_GRID_ONLY",
            "quant": {
                "composite_score": 20.0,
                "confidence_pct": 80.0,
                "regime": "range_or_transition",
                "action": "HOLD",
                "raw_action_before_pnl_gate": "SELL",
                "sell_gate": {
                    "status": "SELL_BLOCKED_HOLD_POSITION",
                    "minimum_net_return_pct": 1.5,
                    "net_pnl_after_estimated_entry_and_exit_fees_usdt": -1.0,
                    "net_return_after_estimated_entry_and_exit_fees_pct": -1.0,
                    "sell_allowed_by_pnl_gate": False,
                },
            },
            "darvas": {"status": "INSIDE_DARVAS_BOX", "trigger_price": None},
            "grid": {
                "status": "ACTIVE_RESEARCH_GRID",
                "buy_rungs": [{
                    "level": 1,
                    "buy_price": 98.0,
                    "take_profit_price": 100.0,
                    "allocation_usdt": 20.0,
                    "estimated_quantity_before_exchange_rounding": 0.2,
                    "estimated_net_edge_after_fees_pct": 0.8,
                }],
            },
            "dca": None,
        }

    monkeypatch.setattr(account_brain, "load_settings", lambda: Settings())
    monkeypatch.setattr(account_brain, "OKXPublicClient", FakeOKXClient)
    monkeypatch.setattr(account_brain, "evaluate_portfolio_brain", fake_single_asset_brain)

    result = account_brain.analyze_account_portfolio(store, bar="4H", candle_limit=100)

    assert result["engine"] == "rust"
    assert result["allocation_model_version"] == "account_allocator_v1"
    assert {item["instrument"] for item in result["recommendations"]} == {
        "BTC-USDT", "ETH-USDT", "SOL-USDT"
    }
    assert result["deployment_cap_usdt"] == 250.0
    assert result["total_allocated_usdt"] <= 250.0
    assert all(item["allocation_usdt"] <= 125.0 for item in result["recommendations"])
    assert all(item["strategy"] == "GRID" for item in result["recommendations"])
    assert all(item["quant_action"] == "HOLD" for item in result["recommendations"])
    assert all(item["raw_quant_action"] == "SELL" for item in result["recommendations"])
    assert all(item["sell_gate"]["sell_allowed_by_pnl_gate"] is False for item in result["recommendations"])
    assert result["history_collection"]["BTC-USDT"]["rows"] == 100



def test_account_brain_hard_blocks_new_buy_when_position_loss_exceeds_ten_percent(
    monkeypatch, tmp_path
):
    store = PortfolioStore(tmp_path / "portfolio.json")
    store.set_balances(
        usdt="500",
        holdings={
            "BTC": {"quantity": "1", "average_entry_price_usdt": "120"},
            "ETH": {"quantity": "0", "average_entry_price_usdt": "0"},
            "SOL": {"quantity": "0", "average_entry_price_usdt": "0"},
        },
    )

    class FakeOKXClient:
        def __init__(self, base_url):
            self.base_url = base_url

        def get_history_candles(self, instrument, bar, *, limit=None, closed_only=True):
            assert bar == "4H"
            return _sample_candles()

    def fake_single_asset_brain(candles, available_cash, **kwargs):
        return {
            "current_price": 100.0,
            "last_candle_utc": str(candles.iloc[-1]["timestamp"]),
            "selected_strategy": "GRID_RANGE_MARKET",
            "overall_gate": "RESEARCH_GRID_ONLY",
            "quant": {
                "composite_score": 40.0,
                "confidence_pct": 80.0,
                "regime": "range_or_transition",
                "action": "BUY",
                "sell_gate": {"status": "SELL_BLOCKED_HOLD_POSITION"},
            },
            "darvas": {"status": "INSIDE_DARVAS_BOX", "trigger_price": None},
            "grid": {
                "status": "ACTIVE_RESEARCH_GRID",
                "buy_rungs": [{
                    "level": 1,
                    "buy_price": 98.0,
                    "take_profit_price": 100.0,
                    "allocation_usdt": 20.0,
                    "estimated_quantity_before_exchange_rounding": 0.2,
                    "estimated_net_edge_after_fees_pct": 0.8,
                }],
            },
            "dca": None,
        }

    monkeypatch.setattr(account_brain, "load_settings", lambda: Settings())
    monkeypatch.setattr(account_brain, "OKXPublicClient", FakeOKXClient)
    monkeypatch.setattr(account_brain, "evaluate_portfolio_brain", fake_single_asset_brain)

    result = account_brain.analyze_account_portfolio(store, bar="4H", candle_limit=100)
    btc = next(item for item in result["recommendations"] if item["instrument"] == "BTC-USDT")

    assert btc["reinforcement_policy"]["status"] == "HARD_BLOCK_DURING_DEEP_LOSS"
    assert btc["reinforcement_policy"]["action"] == "BLOCK_NEW_ENTRY"
    assert btc["allocation_usdt"] == 0.0
    assert btc["dca_budget_usdt"] == 0.0
    assert btc["status"] == "BLOCKED_BY_REINFORCEMENT_POLICY"
