import json

import pandas as pd
import pytest

from quant_okx import dca


def test_normalize_instrument_accepts_only_btc_eth_sol():
    assert dca.normalize_instrument("btc") == "BTC-USDT"
    assert dca.normalize_instrument("ETH/USDT") == "ETH-USDT"
    assert dca.normalize_instrument("SOL-USDT") == "SOL-USDT"
    with pytest.raises(ValueError):
        dca.normalize_instrument("DOGE")


def test_calculate_dca_plan_calls_rust_with_closed_ohlcv(monkeypatch):
    rows = []
    for index in range(80):
        close = 100 + index * 0.1
        rows.append({
            "timestamp": pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(hours=4 * index),
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 1000,
        })
    frame = pd.DataFrame(rows)

    class FakeClient:
        def __init__(self, base_url):
            self.base_url = base_url

        def get_history_candles(self, instrument, bar, *, limit=None, closed_only=True):
            assert instrument == "BTC-USDT"
            assert bar == "4H"
            assert limit == 80
            assert closed_only is True
            return frame

    captured = {}

    def fake_rust(candles_json, config_json):
        captured["candles"] = json.loads(candles_json)
        captured["config"] = json.loads(config_json)
        return json.dumps({"engine": "rust", "number_of_levels": 3, "levels": []})

    monkeypatch.setattr(dca, "OKXPublicClient", FakeClient)
    monkeypatch.setattr(dca._rust_engine, "plan_dca_json", fake_rust)

    result = dca.calculate_dca_plan(
        "BTC", 120.0, 0.5, 100.0, bar="4H", candle_limit=80, fee_rate=0.001
    )

    assert result["engine"] == "rust"
    assert result["instrument"] == "BTC-USDT"
    assert result["number_of_levels"] == 3
    assert len(captured["candles"]) == 80
    assert captured["config"]["average_entry_price"] == "120.0"
    assert captured["config"]["budget_usdt"] == "100.0"
    assert result["history_collection"]["rows"] == 80


def test_calculate_dca_plan_rejects_invalid_budgets_before_network(monkeypatch):
    def should_not_construct(_base_url):
        raise AssertionError("Network client should not be constructed for invalid input.")

    monkeypatch.setattr(dca, "OKXPublicClient", should_not_construct)
    with pytest.raises(ValueError):
        dca.calculate_dca_plan("BTC", 100.0, 1.0, 0.0)
