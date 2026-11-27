import pandas as pd

from quant_okx.okx_client import OKXPublicClient


def row(ts, close, confirm="1"):
    return [
        str(ts), str(close), str(close + 1), str(close - 1), str(close),
        "10", "10", "10", confirm,
    ]


def test_history_candles_paginate_by_oldest_timestamp_and_sort(monkeypatch):
    client = OKXPublicClient()
    calls = []

    def fake_get(path, params):
        calls.append((path, dict(params)))
        if "after" not in params:
            return {"data": [row(5000, 50), row(4000, 40), row(3000, 30)]}
        if params["after"] == "3000":
            return {"data": [row(2000, 20), row(1000, 10)]}
        return {"data": []}

    monkeypatch.setattr(client, "_get", fake_get)
    monkeypatch.setattr("quant_okx.okx_client.time.sleep", lambda _: None)

    result = client.get_history_candles("BTC-USDT", "1D", limit=5)

    assert result["close"].tolist() == [10, 20, 30, 40, 50]
    assert result["timestamp"].is_monotonic_increasing
    assert calls[0][0] == "/api/v5/market/history-candles"
    assert calls[1][1]["after"] == "3000"


def test_history_candles_can_exclude_unclosed_bars(monkeypatch):
    client = OKXPublicClient()
    calls = 0

    def fake_get(path, params):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"data": [row(3000, 30), row(2000, 20, "0"), row(1000, 10)]}
        return {"data": []}

    monkeypatch.setattr(client, "_get", fake_get)
    monkeypatch.setattr("quant_okx.okx_client.time.sleep", lambda _: None)

    result = client.get_history_candles("BTC-USDT", "1D", limit=10, closed_only=True)

    assert result["close"].tolist() == [10, 30]


def test_history_candle_limit_is_bounded():
    client = OKXPublicClient()
    try:
        client.get_history_candles("BTC-USDT", "1D", limit=5001)
    except ValueError as exc:
        assert "5000" in str(exc)
    else:
        raise AssertionError("Expected invalid history limit to fail")
