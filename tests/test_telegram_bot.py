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


def test_parse_brain_arguments_accepts_cash_only_and_position_aware_dca():
    from quant_okx.telegram_bot import parse_brain_arguments

    assert parse_brain_arguments("/brain BTC 500") == (
        "BTC-USDT", 500.0, None, None, 0.0
    )
    assert parse_brain_arguments("ETH-USDT 500 3000 0.5 150") == (
        "ETH-USDT", 500.0, 3000.0, 0.5, 150.0
    )


def test_parse_brain_arguments_rejects_partial_or_unsafe_position_data():
    from quant_okx.telegram_bot import parse_brain_arguments

    for raw in (
        "BTC 500 95000",
        "BTC -50",
        "BTC 500 nan 0.002 100",
        "DOGE 500",
        "BTC 500 95000 0.002 0",
    ):
        try:
            parse_brain_arguments(raw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected invalid hybrid brain input: {raw}")


def test_format_portfolio_brain_message_shows_all_four_layers_and_cash_reserve():
    from quant_okx.telegram_bot import format_portfolio_brain_message

    message = format_portfolio_brain_message({
        "instrument": "BTC-USDT",
        "bar": "4H",
        "last_candle_utc": "2026-11-27T00:00:00Z",
        "current_price": 90000,
        "selected_strategy": "GRID_RANGE_MARKET",
        "overall_gate": "RESEARCH_GRID_ONLY",
        "decision_reason": "Range market.",
        "quant": {"composite_score": 12, "confidence_pct": 80, "regime": "range_or_transition", "risk_gate": "RESEARCH_SIGNAL_ONLY"},
        "darvas": {"status": "INSIDE_DARVAS_BOX", "box_low": 88000, "box_high": 92000, "reason": "Inside box."},
        "grid": {
            "status": "ACTIVE_RESEARCH_GRID", "grid_budget_usdt": 100,
            "spacing_usdt": 500,
            "buy_rungs": [{
                "level": 1, "buy_price": 89500, "take_profit_price": 90000,
                "allocation_usdt": 50, "estimated_net_edge_after_fees_pct": 0.35,
            }],
        },
        "dca": {"execution_gate": "MANUAL_REVIEW_ONLY", "number_of_levels": 1,
                "planned_budget_usdt": 25, "levels": [
                    {"level": 1, "price": 88000, "allocation_usdt": 25,
                     "projected_average_price_including_new_fees": 99000}
                ], "execution_gate_reason": "Manual review."},
        "capital": {
            "available_cash_usdt": 500, "max_deploy_pct": 50,
            "deployment_cap_usdt": 250, "earmarked_budget_usdt": 125,
            "unallocated_reserve_usdt": 375,
        },
    })

    assert "QUANT" in message
    assert "DARVAS" in message
    assert "GRID" in message
    assert "DCA" in message
    assert "375.00 USDT" in message
    assert "không phải lệnh đã đặt" in message


def test_parse_balance_update_requires_all_assets_and_average_prices():
    from quant_okx.telegram_bot import parse_balance_update

    parsed = parse_balance_update(
        "USDT=125.5 BTC=0.001 BTC_AVG=92000 ETH=0.2 ETH_AVG=3100 SOL=0 SOL_AVG=0"
    )
    assert parsed["usdt"] == "125.5"
    assert parsed["holdings"]["BTC"]["quantity"] == "0.001"
    assert parsed["holdings"]["ETH"]["average_entry_price_usdt"] == "3100"
    assert parsed["holdings"]["SOL"]["quantity"] == "0"


def test_parse_balance_update_rejects_missing_duplicate_and_inconsistent_values():
    from quant_okx.telegram_bot import parse_balance_update

    invalid = [
        "USDT=100 BTC=0 BTC_AVG=0 ETH=0 ETH_AVG=0 SOL=0",
        "USDT=100 USDT=120 BTC=0 BTC_AVG=0 ETH=0 ETH_AVG=0 SOL=0 SOL_AVG=0",
        "USDT=-1 BTC=0 BTC_AVG=0 ETH=0 ETH_AVG=0 SOL=0 SOL_AVG=0",
        "USDT=100 BTC=0.1 BTC_AVG=0 ETH=0 ETH_AVG=0 SOL=0 SOL_AVG=0",
    ]
    for raw in invalid:
        try:
            parse_balance_update(raw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected invalid balance message to be rejected: {raw}")


def test_telegram_p2p_flow_records_vnd_and_rate_and_prevents_stale_double_confirmation(
    monkeypatch, tmp_path
):
    from quant_okx.portfolio_store import PortfolioStore
    from quant_okx.telegram_bot import TelegramQuantBot

    store = PortfolioStore(tmp_path / "portfolio.json")
    bot = TelegramQuantBot(
        "123456:fake-token",
        {123},
        news_store=tmp_path / "news.jsonl",
        portfolio_store=store,
    )
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda chat_id, text, **kwargs: sent.append((chat_id, text, kwargs)))
    import quant_okx.telegram_bot as telegram_module
    monkeypatch.setattr(
        telegram_module,
        "analyze_account_portfolio",
        lambda *args, **kwargs: {
            "bar": "4H", "last_candle_utc": "2026-11-27T00:00:00Z",
            "available_usdt": 200, "deployment_cap_usdt": 100,
            "primary_strategy_allocated_usdt": 0, "dca_budget_allocated_usdt": 0,
            "unallocated_usdt_reserve": 200, "recommendations": [],
            "market_errors": [], "market_candidates": [], "notes": [],
            "account_balances": {},
        },
    )
    monkeypatch.setattr(bot, "_call", lambda method, payload=None: {})
    try:
        bot.handle_update({
            "message": {
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 123},
                "text": "/p2p",
            }
        })
        bot.handle_update({
            "message": {
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 123},
                "text": "5000000",
            }
        })
        bot.handle_update({
            "message": {
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 123},
                "text": "25000",
            }
        })
        flow_id = bot.pending_flows[123]["flow_id"]
        callback = {
            "callback_query": {
                "id": "callback-1",
                "from": {"id": 123},
                "message": {"chat": {"id": 123, "type": "private"}},
                "data": f"p2p:confirm:{flow_id}",
            }
        }
        bot.handle_update(callback)
        assert store.summary()["usdt"] == "200"
        assert store.summary()["p2p_deposit_count"] == 1

        # A repeated tap or old Telegram button cannot credit the same deposit twice.
        bot.handle_update(callback)
        assert store.summary()["usdt"] == "200"
        assert store.summary()["p2p_deposit_count"] == 1
    finally:
        bot.close()


def test_telegram_balance_edit_button_workflow_updates_all_asset_balances(
    monkeypatch, tmp_path
):
    from quant_okx.portfolio_store import PortfolioStore
    from quant_okx.telegram_bot import TelegramQuantBot

    store = PortfolioStore(tmp_path / "portfolio.json")
    bot = TelegramQuantBot(
        "123456:fake-token",
        {321},
        news_store=tmp_path / "news.jsonl",
        portfolio_store=store,
    )
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda chat_id, text, **kwargs: sent.append((chat_id, text, kwargs)))
    import quant_okx.telegram_bot as telegram_module
    monkeypatch.setattr(
        telegram_module,
        "analyze_account_portfolio",
        lambda *args, **kwargs: {
            "bar": "4H", "last_candle_utc": "2026-11-27T00:00:00Z",
            "available_usdt": 200, "deployment_cap_usdt": 100,
            "primary_strategy_allocated_usdt": 0, "dca_budget_allocated_usdt": 0,
            "unallocated_usdt_reserve": 200, "recommendations": [],
            "market_errors": [], "market_candidates": [], "notes": [],
            "account_balances": {},
        },
    )
    try:
        bot.handle_update({
            "message": {
                "chat": {"id": 321, "type": "private"},
                "from": {"id": 321},
                "text": "/editbalances",
            }
        })
        bot.handle_update({
            "message": {
                "chat": {"id": 321, "type": "private"},
                "from": {"id": 321},
                "text": "USDT=50 BTC=0.001 BTC_AVG=90000 ETH=0.2 ETH_AVG=3000 SOL=2 SOL_AVG=150",
            }
        })
        summary = store.summary()
        assert summary["usdt"] == "50"
        assert summary["holdings"]["BTC"]["quantity"] == "0.001"
        assert summary["holdings"]["ETH"]["average_entry_price_usdt"] == "3000"
        assert summary["holdings"]["SOL"]["quantity"] == "2"
        assert not bot.pending_flows
    finally:
        bot.close()


def test_account_recommendation_formatter_shows_rust_strategy_and_reference_prices():
    from quant_okx.telegram_bot import format_account_recommendations

    message = format_account_recommendations({
        "bar": "4H",
        "last_candle_utc": "2026-11-27T12:00:00Z",
        "available_usdt": 500,
        "deployment_cap_usdt": 250,
        "primary_strategy_allocated_usdt": 100,
        "dca_budget_allocated_usdt": 25,
        "unallocated_usdt_reserve": 375,
        "recommendations": [{
            "instrument": "BTC-USDT",
            "strategy": "GRID",
            "regime": "range_or_transition",
            "quant_score": 20,
            "confidence_pct": 80,
            "allocation_usdt": 100,
            "entry_reference_price": 90000,
            "estimated_quantity_before_exchange_rounding": 0.0011,
            "risk_gate": "RESEARCH_GRID_ONLY",
            "grid_levels": [{
                "level": 1, "buy_price": 89500, "take_profit_price": 90000,
                "allocation_usdt": 100,
            }],
            "dca_budget_usdt": 25,
            "dca": {
                "execution_gate": "MANUAL_REVIEW_ONLY",
                "number_of_levels": 1,
                "planned_budget_usdt": 25,
                "levels": [{"level": 1, "price": 88000, "allocation_usdt": 25}],
            },
        }],
        "market_errors": [],
    })
    assert "GRID" in message
    assert "90,000.0000 USDT" in message
    assert "89,500.0000" in message
    assert "USDT dự trữ" in message
    assert "không phải lệnh đã đặt" in message



def test_manual_reinforcement_learning_check_reports_to_requesting_user(monkeypatch, tmp_path):
    from quant_okx import telegram_bot

    bot = telegram_bot.TelegramQuantBot(
        "123456:fake-token",
        {777},
        news_store=tmp_path / "news.jsonl",
    )
    sent = []
    checked = []
    monkeypatch.setattr(bot, "send_text", lambda chat_id, text: sent.append((chat_id, text)))
    monkeypatch.setattr(
        telegram_bot,
        "check_positions_and_learn",
        lambda store: (
            checked.append(store)
            or {
                "trigger_threshold_pct": -10.0,
                "reset_threshold_pct": -8.0,
                "positions": [{"asset": "BTC", "status": "PROMOTED", "net_return_pct": -11.2}],
                "triggered_learning_events": [{
                    "asset": "BTC",
                    "net_return_pct": -11.2,
                    "learning": {"status": "PROMOTED"},
                }],
            }
        ),
    )
    try:
        bot._run_reinforcement_learning_check(777)
    finally:
        bot.close()

    assert checked == [bot.portfolio_store]
    assert len(sent) == 1
    assert sent[0][0] == 777
    assert "BTC" in sent[0][1]
    assert "PROMOTED" in sent[0][1]
