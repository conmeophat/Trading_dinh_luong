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
    assert int(calls[0][1]["limit"]) <= 100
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
        client.get_history_candles("BTC-USDT", "1D", limit=101, max_bars=100)
    except ValueError as exc:
        assert "100" in str(exc)
    else:
        raise AssertionError("Expected invalid history limit to fail")


def test_full_history_pages_until_oldest_available_is_reached(monkeypatch):
    client = OKXPublicClient()
    calls = []

    def fake_get(path, params):
        calls.append(dict(params))
        cursor = params.get("after")
        if cursor is None:
            return {"data": [row(9000, 90), row(8000, 80)]}
        if cursor == "8000":
            return {"data": [row(7000, 70), row(6000, 60)]}
        return {"data": []}

    monkeypatch.setattr(client, "_get", fake_get)
    monkeypatch.setattr("quant_okx.okx_client.time.sleep", lambda _: None)

    result = client.get_history_candles("BTC-USDT", "1D")

    assert result["close"].tolist() == [60, 70, 80, 90]
    assert result.attrs["history_complete"] is True
    assert result.attrs["history_safety_cap_reached"] is False
    assert calls[-1]["after"] == "6000"
    assert all(int(item["limit"]) <= 100 for item in calls)



def test_aggregate_1s_candles_into_only_complete_30s_bars():
    timestamps = pd.date_range("2026-01-01T00:00:00Z", periods=65, freq="s")
    source = pd.DataFrame({
        "timestamp": timestamps,
        "open": [100.0 + index for index in range(65)],
        "high": [101.0 + index for index in range(65)],
        "low": [99.0 + index for index in range(65)],
        "close": [100.5 + index for index in range(65)],
        "volume": [1.0] * 65,
        "volume_currency": [2.0] * 65,
        "volume_quote": [3.0] * 65,
        "confirm": ["1"] * 65,
    })

    result = OKXPublicClient.aggregate_1s_to_30s(source)

    assert len(result) == 2
    assert result.iloc[0]["timestamp"] == pd.Timestamp("2026-01-01T00:00:00Z")
    assert result.iloc[0]["open"] == 100.0
    assert result.iloc[0]["high"] == 130.0
    assert result.iloc[0]["low"] == 99.0
    assert result.iloc[0]["close"] == 129.5
    assert result.iloc[0]["volume"] == 30.0
    assert result.iloc[1]["volume"] == 30.0


def test_supporting_30s_requests_one_second_history_and_marks_short_lookback(monkeypatch):
    client = OKXPublicClient()
    calls = []

    def fake_history(instrument, bar, **kwargs):
        calls.append((instrument, bar, kwargs))
        timestamps = pd.date_range("2026-01-01T00:00:00Z", periods=120, freq="s")
        return pd.DataFrame({
            "timestamp": timestamps,
            "open": [100.0] * 120,
            "high": [101.0] * 120,
            "low": [99.0] * 120,
            "close": [100.0] * 120,
            "volume": [1.0] * 120,
            "volume_currency": [1.0] * 120,
            "volume_quote": [100.0] * 120,
            "confirm": ["1"] * 120,
        })

    monkeypatch.setattr(client, "get_history_candles", fake_history)
    result = client.get_supporting_candles(
        "BTC-USDT", "30S", limit=100, one_second_source_limit=1_000
    )

    assert calls[0][1] == "1s"
    assert calls[0][2]["limit"] == 1_000
    assert len(result) == 4
    assert result.attrs["source_bar"] == "1s"
    assert result.attrs["history_mode"] == "recent_1s_resampled_30s"


def test_public_ticker_returns_latest_last_price(monkeypatch):
    client = OKXPublicClient()
    monkeypatch.setattr(
        client,
        "_get",
        lambda path, params: {"data": [{"instId": "BTC-USDT", "last": "65000.5"}]},
    )
    assert client.get_last_price("BTC-USDT") == 65000.5


def test_public_ticker_rejects_non_finite_last_price(monkeypatch):
    client = OKXPublicClient()
    monkeypatch.setattr(
        client,
        "_get",
        lambda path, params: {"data": [{"instId": "BTC-USDT", "last": "NaN"}]},
    )
    try:
        client.get_last_price("BTC-USDT")
    except Exception as exc:
        assert "không hợp lệ" in str(exc)
    else:
        raise AssertionError("Expected non-finite ticker price to be rejected")
