from datetime import datetime, timezone
import json

import pandas as pd

from quant_okx.continuous_engine import (
    ContinuousForecastEngine,
    load_state,
    save_state,
    summarize_forecast,
)


class FakeClient:
    def __init__(self, timestamps):
        self.timestamps = timestamps

    def get_candles(self, instrument, bar, *, limit, closed_only):
        assert limit == 2
        assert closed_only is True
        return pd.DataFrame({"timestamp": self.timestamps})


def make_report(instrument, bar, as_of):
    return {
        "instrument": instrument,
        "bar": bar,
        "as_of": as_of,
        "current_price": 100.0,
        "horizons": {
            "1d": {
                "ensemble": {
                    "probability_up": 0.61,
                    "expected_net_return_after_entry_and_exit_fees_pct": 1.2,
                    "expected_shortfall_5pct_net_return_pct": -7.5,
                    "path_risk": {
                        "max_drawdown_p95_pct": -4.2,
                        "max_drawdown_worst_pct": -11.0,
                        "probability_net_target_1_5pct_before_gross_adverse_5pct": 0.42,
                    },
                }
            }
        },
        "rust_quant_context": {
            "action": "HOLD",
            "regime": "bull_trend",
            "risk_gate": "ALLOW_RESEARCH_ONLY",
        },
        "scalp_gate": {"status": "WAIT"},
        "calibration": {"status": "NOT_CALIBRATED"},
    }


def test_continuous_engine_forecasts_once_per_new_closed_candle(tmp_path):
    client = FakeClient([
        pd.Timestamp("2026-11-28T07:00:00Z"),
        pd.Timestamp("2026-11-28T08:00:00Z"),
    ])
    calls = []

    def fake_forecast(instrument, *, bar, history_limit, simulations, include_prediction_markets):
        calls.append((instrument, bar, history_limit, simulations, include_prediction_markets))
        return make_report(instrument, bar, "2026-11-28T09:00:00+00:00")

    engine = ContinuousForecastEngine(
        instruments=("BTC-USDT",),
        bars=("1H",),
        poll_seconds=30,
        simulations=1000,
        history_limit=500,
        state_path=tmp_path / "state.json",
        history_path=tmp_path / "history.jsonl",
        client=client,
        forecast_fn=fake_forecast,
    )
    now = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)

    first = engine.run_cycle(now=now)
    second = engine.run_cycle(now=now)

    assert first["successes"] == 1
    assert second["successes"] == 0
    assert second["skipped"] == 1
    assert len(calls) == 1
    assert calls[0] == ("BTC-USDT", "1H", 500, 1000, False)

    state = load_state(tmp_path / "state.json")
    assert state["processed_as_of"]["BTC-USDT|1H"] == "2026-11-28T09:00:00+00:00"
    assert state["latest_forecasts"]["BTC-USDT|1H"]["research_opinion"] == "KỊCH BẢN TĂNG CHIẾM ƯU THẾ"

    history = (tmp_path / "history.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(history) == 1
    assert json.loads(history[0])["instrument"] == "BTC-USDT"


def test_failed_forecast_does_not_advance_cursor(tmp_path):
    client = FakeClient([pd.Timestamp("2026-11-28T08:00:00Z")])

    def fail_forecast(*args, **kwargs):
        raise RuntimeError("simulator unavailable")

    engine = ContinuousForecastEngine(
        instruments=("BTC-USDT",),
        bars=("1H",),
        poll_seconds=30,
        simulations=1000,
        history_limit=500,
        state_path=tmp_path / "state.json",
        history_path=tmp_path / "history.jsonl",
        client=client,
        forecast_fn=fail_forecast,
    )
    result = engine.run_cycle(
        now=datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
    )

    assert result["failures"] == 1
    state = load_state(tmp_path / "state.json")
    assert "BTC-USDT|1H" not in state["processed_as_of"]
    assert state["retry"]["BTC-USDT|1H"]["attempts"] == 1


def test_summarize_forecast_marks_risk_gate_block():
    report = make_report("BTC-USDT", "4H", "2026-11-28T09:00:00+00:00")
    report["rust_quant_context"]["risk_gate"] = "BLOCK_NEW_ENTRY_HIGH_VOLATILITY"
    summary = summarize_forecast(report)
    assert summary["direction_bias_1d"] == "NGHIÊNG TĂNG"
    assert summary["research_opinion"] == "RỦI RO CAO / CHƯA ĐỦ ĐIỀU KIỆN"
    assert summary["calibration_status"] == "NOT_CALIBRATED"


def test_save_state_writes_valid_json_atomically(tmp_path):
    target = tmp_path / "nested" / "state.json"
    save_state({"schema_version": 1, "status": "RUNNING"}, target)
    assert json.loads(target.read_text(encoding="utf-8"))["status"] == "RUNNING"
    assert not list(target.parent.glob("*.tmp"))



def test_stale_feed_is_flagged_even_when_the_candle_cursor_did_not_advance(tmp_path):
    state_path = tmp_path / "state.json"
    state = load_state(state_path)
    state["processed_as_of"]["BTC-USDT|1H"] = "2026-11-28T07:00:00+00:00"
    save_state(state, state_path)

    # Latest confirmed candle ended at 07:00; at 10:00 it is too old for 1H.
    client = FakeClient([pd.Timestamp("2026-11-28T06:00:00Z")])
    engine = ContinuousForecastEngine(
        instruments=("BTC-USDT",),
        bars=("1H",),
        poll_seconds=30,
        simulations=1000,
        history_limit=500,
        state_path=state_path,
        history_path=tmp_path / "history.jsonl",
        client=client,
        forecast_fn=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("A stale feed must never trigger a forecast.")
        ),
        forecast_scoring_fn=lambda **kwargs: {
            "total_predictions": 0,
            "pending_predictions": 0,
            "scored_predictions": 0,
            "newly_scored": 0,
            "groups": [],
        },
    )

    result = engine.run_cycle(
        now=datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
    )

    assert result["failures"] == 1
    saved = load_state(state_path)
    feed = saved["feed_status"]["BTC-USDT|1H"]
    assert feed["status"] == "STALE_DATA_RETRY_SCHEDULED"
    assert "quá cũ" in feed["error"]


def test_worker_scores_matured_forecasts_without_user_command(tmp_path):
    client = FakeClient([pd.Timestamp("2026-11-28T09:00:00Z")])
    scoring_calls = []

    def fake_forecast(instrument, *, bar, history_limit, simulations, include_prediction_markets):
        return make_report(instrument, bar, "2026-11-28T10:00:00+00:00")

    def fake_score(*, now):
        scoring_calls.append(now)
        return {
            "total_predictions": 12,
            "pending_predictions": 8,
            "scored_predictions": 4,
            "newly_scored": 2,
            "groups": [{"asset": "BTC", "sample_size": 4}],
        }

    engine = ContinuousForecastEngine(
        instruments=("BTC-USDT",),
        bars=("1H",),
        poll_seconds=30,
        simulations=1000,
        history_limit=500,
        state_path=tmp_path / "state.json",
        history_path=tmp_path / "history.jsonl",
        client=client,
        forecast_fn=fake_forecast,
        forecast_scoring_fn=fake_score,
        score_interval_seconds=900,
    )
    now = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)

    engine.run_cycle(now=now)
    engine.run_cycle(now=now)

    assert len(scoring_calls) == 1
    saved = load_state(tmp_path / "state.json")
    assert saved["forecast_score_snapshot"]["total_predictions"] == 12
    assert saved["forecast_score_snapshot"]["newly_scored"] == 2



def test_worker_runs_dqn_position_supervision_independently_of_telegram(tmp_path):
    client = FakeClient([pd.Timestamp("2026-11-28T09:00:00Z")])
    monitor_calls = []

    def fake_forecast(instrument, *, bar, history_limit, simulations, include_prediction_markets):
        return make_report(instrument, bar, "2026-11-28T10:00:00+00:00")

    def fake_score(*, now):
        return {
            "total_predictions": 0,
            "pending_predictions": 0,
            "scored_predictions": 0,
            "newly_scored": 0,
            "groups": [],
        }

    def fake_dqn_monitor():
        monitor_calls.append(True)
        return {
            "checked_at_utc": "2026-11-28T10:00:00+00:00",
            "trigger_threshold_pct": -10.0,
            "reset_threshold_pct": -8.0,
            "positions": [{"asset": "BTC", "status": "MONITORING"}],
            "triggered_learning_events": [],
            "active_model_generation": 3,
            "active_model_source": "local",
            "monitor_data_source": "manual_portfolio_ledger_plus_public_OKX_ticker",
        }

    engine = ContinuousForecastEngine(
        instruments=("BTC-USDT",),
        bars=("1H",),
        poll_seconds=30,
        simulations=1000,
        history_limit=500,
        state_path=tmp_path / "state.json",
        history_path=tmp_path / "history.jsonl",
        client=client,
        forecast_fn=fake_forecast,
        forecast_scoring_fn=fake_score,
        dqn_monitor_fn=fake_dqn_monitor,
        dqn_monitor_interval_seconds=300,
    )
    now = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)

    engine.run_cycle(now=now)
    engine.run_cycle(now=now)

    assert len(monitor_calls) == 1
    saved = load_state(tmp_path / "state.json")
    assert saved["dqn_monitor_snapshot"]["active_model_generation"] == 3
    assert saved["dqn_monitor_snapshot"]["positions"][0]["asset"] == "BTC"
