import json
from datetime import datetime, timezone

import pytest

from quant_okx.forecast_tracking import record_ai_forecast
from quant_okx.ai_forecasts import (
    AIForecastError,
    ai_forecast_consensus,
    parse_ai_forecast,
    build_three_ai_prompts,
    import_ai_forecast,
    parse_ai_forecast,
)


def block(provider="chatgpt"):
    return json.dumps({
        "provider": provider,
        "as_of": "2026-11-27T20:00:00+07:00",
        "forecasts": [{
            "asset": "BTC",
            "bar": "4H",
            "reference_price": 90000,
            "horizon": "7d",
            "probability_up": 0.61,
            "price_p10": 80000,
            "price_median": 90000,
            "price_p90": 100000,
            "confidence_pct": 62,
            "reasoning_summary": "Trend and liquidity context",
            "evidence_urls": ["https://example.com/source"],
        }],
    })


def test_ai_forecast_validates_and_normalizes_timezone():
    parsed = parse_ai_forecast(block())
    assert parsed["provider"] == "chatgpt"
    assert parsed["forecasts"][0]["probability_up"] == 0.61
    assert parsed["forecasts"][0]["probability_down"] == pytest.approx(0.39)
    assert parsed["as_of"].endswith("+00:00")


def test_ai_forecast_rejects_probability_out_of_range():
    with pytest.raises(AIForecastError):
        parse_ai_forecast(block().replace('"probability_up": 0.61', '"probability_up": 1.2'))


def test_ai_forecast_store_and_summary(tmp_path):
    store = tmp_path / "ai.jsonl"
    import_ai_forecast(block("chatgpt"), store)
    import_ai_forecast(block("deepseek"), store)
    summary = ai_forecast_consensus(store)
    assert summary["records"] == 2
    item = summary["consensus"]["BTC_7d"]
    assert item["providers_present"] == 2
    assert item["median_probability_up"] == pytest.approx(0.61)


def test_three_ai_prompts_are_distinct_and_require_all_twelve_forecasts():
    prompts = build_three_ai_prompts({"sample": "report"})
    assert set(prompts) == {"chatgpt", "deepseek", "gemini"}
    assert len({value for value in prompts.values()}) == 3
    assert all("12 dòng forecasts" in value for value in prompts.values())



def test_ai_forecast_reference_price_is_recorded_for_later_scoring(tmp_path):
    parsed = parse_ai_forecast(block("gemini"))
    store = tmp_path / "tracked.jsonl"
    assert record_ai_forecast(parsed, store) == 1
    import json as json_module
    row = json_module.loads(store.read_text(encoding="utf-8"))
    assert row["provider"] == "gemini"
    assert row["reference_price"] == 90000
    assert row["bar"] == "4H"
