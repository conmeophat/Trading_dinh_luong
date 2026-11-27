from datetime import datetime, timezone

import pytest

from quant_okx.news_intelligence import (
    FACTOR_WEIGHTS,
    NewsScoreError,
    build_news_prompt,
    import_ai_assessment,
    news_context_for_asset,
    parse_ai_assessment,
)


AS_OF = "2026-11-27T20:00:00+07:00"


def basic_block() -> str:
    return f"""BTC=+35
ETH=+18
SOL=-12
AS_OF={AS_OF}
CONFIDENCE_BTC=85
CONFIDENCE_ETH=78
CONFIDENCE_SOL=72
COVERAGE=90
UNVERIFIED_EVENTS=2
TOP_RISK=Fed policy uncertainty
"""


def test_parse_score_block_and_metadata():
    result = parse_ai_assessment(basic_block())
    assert result["scores"]["BTC"]["score"] == 35
    assert result["scores"]["ETH"]["score"] == 18
    assert result["scores"]["SOL"]["score"] == -12
    assert result["scores"]["BTC"]["confidence"] == 85
    assert result["coverage_pct"] == 90
    assert result["as_of_source"] == "ai_as_of"


def test_rejects_out_of_range_or_missing_asset():
    with pytest.raises(NewsScoreError):
        parse_ai_assessment(basic_block().replace("BTC=+35", "BTC=101"))
    with pytest.raises(NewsScoreError):
        parse_ai_assessment(basic_block().replace("SOL=-12\n", ""))


def test_recomputes_total_from_all_nine_weighted_factors():
    lines = ["BTC=+90", "ETH=+90", "SOL=+90", f"AS_OF={AS_OF}"]
    for asset in ("BTC", "ETH", "SOL"):
        for factor in FACTOR_WEIGHTS:
            lines.append(f"{asset}_{factor}=100")
    result = parse_ai_assessment("\n".join(lines))
    assert result["scores"]["BTC"]["computed_from_factors"] == 100.0
    assert result["scores"]["BTC"]["score"] == 100.0
    assert result["scores"]["BTC"]["integrity_ok"] is False


def test_weighted_score_supports_mixed_factor_values():
    lines = ["BTC=0", "ETH=0", "SOL=0", f"AS_OF={AS_OF}"]
    for asset in ("BTC", "ETH", "SOL"):
        for factor in FACTOR_WEIGHTS:
            lines.append(f"{asset}_{factor}={100 if factor == 'MACRO' else 0}")
    result = parse_ai_assessment("\n".join(lines))
    assert result["scores"]["BTC"]["computed_from_factors"] == 15.0


def test_score_only_is_importable_but_not_eligible_without_metadata():
    now = datetime(2026, 11, 27, 13, 5, tzinfo=timezone.utc)
    result = parse_ai_assessment(
        "BTC=10\nETH=20\nSOL=30",
        imported_at=now,
    )
    context = news_context_for_asset(result, "BTC", now=now)
    assert context["score"] == 10
    assert context["status"] == "unverified_timestamp"
    assert context["eligible_as_context"] is False


def test_fresh_complete_assessment_is_eligible():
    now = datetime(2026, 11, 27, 13, 5, tzinfo=timezone.utc)
    result = parse_ai_assessment(basic_block())
    context = news_context_for_asset(result, "BTC", now=now)
    assert context["status"] == "fresh"
    assert context["eligible_as_context"] is True


def test_stale_assessment_is_flagged():
    now = datetime(2026, 11, 28, 3, 0, tzinfo=timezone.utc)
    result = parse_ai_assessment(basic_block())
    context = news_context_for_asset(result, "BTC", now=now, max_age_hours=6)
    assert context["status"] == "stale"
    assert context["eligible_as_context"] is False


def test_jsonl_history_and_incremental_prompt(tmp_path):
    store = tmp_path / "news.jsonl"
    now = datetime(2026, 11, 27, 13, 5, tzinfo=timezone.utc)
    import_ai_assessment(basic_block(), store, imported_at=now)

    prompt = build_news_prompt(store, now=datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc))
    assert AS_OF in prompt
    assert "BTC_MACRO" in prompt
    assert "SOL_CROSS_ASSET" in prompt
    assert "từ 2026-11-27T20:00:00" in prompt


def test_invalid_na_metadata_is_rejected():
    with pytest.raises(NewsScoreError):
        parse_ai_assessment(
            basic_block().replace("CONFIDENCE_BTC=85", "CONFIDENCE_BTC=150")
        )
