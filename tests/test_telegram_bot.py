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



def test_whoami_works_while_allowlist_is_empty(monkeypatch, tmp_path):
    from quant_okx.telegram_bot import TelegramQuantBot

    bot = TelegramQuantBot("123456:fake-token", set(), news_store=tmp_path / "news.jsonl")
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda chat_id, text: sent.append((chat_id, text)))
    try:
        bot.handle_update({
            "message": {
                "chat": {"id": 777, "type": "private"},
                "from": {"id": 777},
                "text": "/whoami",
            }
        })
    finally:
        bot.close()

    assert len(sent) == 1
    assert sent[0][0] == 777
    assert "777" in sent[0][1]


def test_empty_allowlist_blocks_every_command_except_whoami(monkeypatch, tmp_path):
    from quant_okx.telegram_bot import TelegramQuantBot

    bot = TelegramQuantBot("123456:fake-token", set(), news_store=tmp_path / "news.jsonl")
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda chat_id, text: sent.append((chat_id, text)))
    try:
        bot.handle_update({
            "message": {
                "chat": {"id": 888, "type": "private"},
                "from": {"id": 888},
                "text": "/help",
            }
        })
    finally:
        bot.close()

    assert sent == []


def test_non_allowlisted_user_cannot_use_bot_after_setup(monkeypatch, tmp_path):
    from quant_okx.telegram_bot import TelegramQuantBot

    bot = TelegramQuantBot("123456:fake-token", {111}, news_store=tmp_path / "news.jsonl")
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda chat_id, text: sent.append((chat_id, text)))
    try:
        bot.handle_update({
            "message": {
                "chat": {"id": 222, "type": "private"},
                "from": {"id": 222},
                "text": "/help",
            }
        })
    finally:
        bot.close()

    assert sent == []



def test_parse_dca_arguments_accepts_supported_assets_and_values():
    from quant_okx.telegram_bot import parse_dca_arguments

    assert parse_dca_arguments("/dca BTC 95000 0.002 150") == (
        "BTC-USDT", 95000.0, 0.002, 150.0
    )
    assert parse_dca_arguments("ETH-USDT 3000 0.5 250")[0] == "ETH-USDT"
    assert parse_dca_arguments("SOL/USDT 180 2 100")[0] == "SOL-USDT"


def test_parse_dca_arguments_rejects_invalid_or_unsupported_input():
    from quant_okx.telegram_bot import parse_dca_arguments

    for raw in ("BTC 95000 0.01", "DOGE 1 2 100", "BTC -1 2 100", "BTC 1 0 100", "BTC nan 1 100"):
        try:
            parse_dca_arguments(raw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected invalid DCA input to be rejected: {raw}")


def test_format_dca_plan_message_contains_dynamic_levels_and_manual_warning():
    from quant_okx.telegram_bot import format_dca_plan_message

    message = format_dca_plan_message({
        "instrument": "BTC-USDT",
        "bar": "4H",
        "current_market_price": 90000,
        "average_entry_price": 100000,
        "current_quantity": 0.002,
        "budget_usdt": 150,
        "number_of_levels": 2,
        "dynamic_spacing_pct": 1.2,
        "max_planned_depth_pct": 8,
        "atr_pct": 1.4,
        "rsi14": 42,
        "trend_state": "mixed_or_sideways",
        "execution_gate": "MANUAL_REVIEW_ONLY",
        "execution_gate_reason": "Chờ người dùng kiểm tra.",
        "levels": [
            {
                "level": 1, "price": 88000, "allocation_usdt": 60,
                "estimated_quantity": 0.00068, "projected_average_price_including_new_fees": 96000,
                "discount_from_average_entry_pct": 12, "discount_from_current_market_pct": 2.2,
                "price_source": "ATR_volatility_ladder",
            },
            {
                "level": 2, "price": 86000, "allocation_usdt": 90,
                "estimated_quantity": 0.00104, "projected_average_price_including_new_fees": 93000,
                "discount_from_average_entry_pct": 14, "discount_from_current_market_pct": 4.4,
                "price_source": "recent_swing_low",
            },
        ],
        "planned_budget_usdt": 150,
        "projected_average_price_after_all_levels": 93000,
        "warning": "Không phải lệnh OKX.",
    })

    assert "Số tầng được tính động: 2" in message
    assert "Tầng 1:" in message and "Tầng 2:" in message
    assert "Giá vốn bình quân giả định" in message
    assert "không tự đặt lệnh" in message
