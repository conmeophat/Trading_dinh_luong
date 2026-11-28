from __future__ import annotations

import pandas as pd

from quant_okx import multi_timeframe


class FakeClient:
    def get_supporting_candles(self, instrument, timeframe, *, limit):
        base = pd.Timestamp("2026-01-01T00:00:00Z")
        frame = pd.DataFrame({
            "timestamp": pd.date_range(base, periods=80, freq="min"),
            "open": [100.0] * 80,
            "high": [101.0] * 80,
            "low": [99.0] * 80,
            "close": [100.0] * 80,
            "volume": [10.0] * 80,
        })
        frame.attrs["history_mode"] = "test"
        return frame


def test_intraday_confirmation_weights_15m_more_than_5m_and_30s(monkeypatch):
    scores = {"30S": 25.0, "5M": 20.0, "15M": 10.0}

    def fake_brain(candles, available_cash, *, fee_rate, max_deploy_pct):
        timeframe = "30S" if candles["timestamp"].iloc[0].minute == 0 else "5M"
        # Identify 15M via the timestamp seconds to keep the fixture deterministic.
        timeframe = getattr(candles, "test_timeframe", timeframe)
        score = scores[timeframe]
        regime = "bull_trend" if timeframe in {"30S", "5M"} else "range_or_transition"
        return {"quant": {
            "composite_score": score,
            "confidence_pct": 70.0,
            "action": "BUY" if regime == "bull_trend" else "HOLD",
            "regime": regime,
            "risk_gate": "ALLOW_RESEARCH_ONLY",
        }}

    original = FakeClient.get_supporting_candles

    def tagged(self, instrument, timeframe, *, limit):
        frame = original(self, instrument, timeframe, limit=limit)
        frame.attrs["test_timeframe"] = timeframe
        # pandas attrs do not live on the frame itself; score by last open marker.
        frame["open"] = {"30S": 30.0, "5M": 5.0, "15M": 15.0}[timeframe]
        return frame

    def fake_brain_by_marker(candles, available_cash, *, fee_rate, max_deploy_pct):
        timeframe = {30.0: "30S", 5.0: "5M", 15.0: "15M"}[float(candles["open"].iloc[-1])]
        score = scores[timeframe]
        regime = "bull_trend" if timeframe in {"30S", "5M"} else "range_or_transition"
        return {"quant": {
            "composite_score": score,
            "confidence_pct": 70.0,
            "action": "BUY" if regime == "bull_trend" else "HOLD",
            "regime": regime,
            "risk_gate": "ALLOW_RESEARCH_ONLY",
        }}

    monkeypatch.setattr(FakeClient, "get_supporting_candles", tagged)
    monkeypatch.setattr(multi_timeframe, "evaluate_portfolio_brain", fake_brain_by_marker)

    result = multi_timeframe.build_intraday_confirmation(FakeClient(), "BTC-USDT")

    assert result["status"] == "COMPLETE"
    assert result["confirmation"] == "BULLISH_CONFIRMED"
    assert result["bullish_count"] == 2
    assert result["weighted_score"] == 15.75
    assert result["weights"] == {"30S": 0.15, "5M": 0.35, "15M": 0.50}


def test_15m_risk_gate_blocks_intraday_bullish_confirmation(monkeypatch):
    original = FakeClient.get_supporting_candles

    def tagged(self, instrument, timeframe, *, limit):
        frame = original(self, instrument, timeframe, limit=limit)
        frame["open"] = {"30S": 30.0, "5M": 5.0, "15M": 15.0}[timeframe]
        return frame

    def fake_brain(candles, available_cash, *, fee_rate, max_deploy_pct):
        timeframe = {30.0: "30S", 5.0: "5M", 15.0: "15M"}[float(candles["open"].iloc[-1])]
        if timeframe == "15M":
            return {"quant": {
                "composite_score": -45.0,
                "confidence_pct": 85.0,
                "action": "HOLD",
                "regime": "bear_trend",
                "risk_gate": "BLOCK_NEW_ENTRY_DOWNTREND",
            }}
        return {"quant": {
            "composite_score": 35.0,
            "confidence_pct": 80.0,
            "action": "BUY",
            "regime": "bull_trend",
            "risk_gate": "ALLOW_RESEARCH_ONLY",
        }}

    monkeypatch.setattr(FakeClient, "get_supporting_candles", tagged)
    monkeypatch.setattr(multi_timeframe, "evaluate_portfolio_brain", fake_brain)

    result = multi_timeframe.build_intraday_confirmation(FakeClient(), "BTC-USDT")

    assert result["confirmation"] == "BEARISH_OR_RISK_BLOCKED"
    assert result["blocking_timeframes"] == ["15M"]
