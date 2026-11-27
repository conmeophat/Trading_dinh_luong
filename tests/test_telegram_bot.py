from quant_okx.telegram_bot import (
    format_quant_report,
    looks_like_assessment,
    parse_command,
    split_telegram_text,
)


def test_split_telegram_text_respects_limit_and_preserves_content():
    original = ("line one\n" + "x" * 120 + "\n") * 40
    parts = split_telegram_text(original, limit=200)
    assert len(parts) > 1
    assert all(len(part) <= 200 for part in parts)
    assert "".join(parts).replace(" ", "").replace("\n", "") == (
        original.strip().replace(" ", "").replace("\n", "")
    )


def test_split_telegram_text_handles_empty_and_invalid_limit():
    assert split_telegram_text("   ") == ["(Không có nội dung.)"]
    try:
        split_telegram_text("abc", limit=10)
    except ValueError:
        pass
    else:
        raise AssertionError("A too-small Telegram message limit must be rejected.")


def test_parse_command_supports_bot_username_and_arguments():
    assert parse_command("/report") == ("report", "")
    assert parse_command("/news@MyQuantBot") == ("news", "")
    assert parse_command("/set 4H") == ("set", "4H")
    assert parse_command("hello") == (None, "hello")


def test_assessment_detection_requires_all_three_assets():
    assert looks_like_assessment("BTC=1\nETH=-2\nSOL=3")
    assert not looks_like_assessment("BTC=1\nETH=-2")


def test_format_quant_report_includes_market_signal_and_research_warning():
    message = format_quant_report({
        "assets": [{
            "instrument": "BTC-USDT",
            "bar": "4H",
            "signal": {"raw_strategy_action": "HOLD", "close": 90000, "rsi": 55},
            "backtest": {"return_pct_marked_to_market": 2.5, "max_drawdown_pct": 4.0},
            "news_intelligence": {"score": 25, "status": "fresh"},
        }],
    })
    assert "BTC / 4H" in message
    assert "HOLD" in message
    assert "+25.0/100" in message
    assert "chưa gửi lệnh thật" in message
