from datetime import datetime, timedelta, timezone
import json

import pandas as pd

from quant_okx.forecast_tracking import (
    evaluate_matured_forecasts,
    record_engine_forecast,
    summarize_forecast_scores,
)


def report():
    return {
        "instrument": "BTC-USDT",
        "bar": "4H",
        "as_of": "2026-11-01T00:00:00+00:00",
        "current_price": 100.0,
        "probability_engine": {
            "engine_version": "0.9.0",
            "algorithm": "rust_monte_carlo_ohlc_path_ensemble_v3",
        },
        "horizons": {
            "7d": {
                "horizon_days": 7,
                "ensemble": {
                    "probability_up": 0.7,
                    "expected_return_pct": 2.1,
                    "price_quantiles_usdt": {
                        "p05": 90.0,
                        "p50": 103.0,
                        "p95": 120.0,
                    },
                },
            },
        },
    }


def test_engine_forecasts_are_saved_once_per_unique_prediction(tmp_path):
    path = tmp_path / "predictions.jsonl"
    assert record_engine_forecast(report(), path) == 1
    assert record_engine_forecast(report(), path) == 0
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["model_version"] == "rust_monte_carlo_ohlc_path_ensemble_v3"
    assert rows[0]["forecast_median_price"] == 103.0
    assert rows[0]["forecast_p05_price"] == 90.0
    assert rows[0]["forecast_p95_price"] == 120.0
    assert rows[0]["expected_return_pct"] == 2.1


def test_brier_score_uses_realized_binary_outcomes(tmp_path):
    predictions = tmp_path / "predictions.jsonl"
    outcomes = tmp_path / "outcomes.jsonl"
    record_engine_forecast(report(), predictions)
    p = predictions.read_text(encoding="utf-8")
    import json
    prediction_id = json.loads(p)["prediction_id"]
    outcomes.write_text(
        json.dumps({
            "prediction_id": prediction_id,
            "actual_up": True,
            "outcome_price": 110.0,
        }) + "\n",
        encoding="utf-8",
    )
    result = summarize_forecast_scores(predictions, outcomes)
    score = result["groups"][0]
    assert score["sample_size"] == 1
    assert score["brier_score"] == 0.09
    assert score["directional_accuracy_pct"] == 100.0
    assert score["median_price_mae_usdt"] == 7.0
    assert score["median_price_rmse_usdt"] == 7.0
    assert score["median_price_mae_pct_of_reference"] == 7.0
    assert score["p05_p95_interval_coverage_pct"] == 100.0
    assert score["model_version"] == "rust_monte_carlo_ohlc_path_ensemble_v3"


def test_matured_forecast_resolves_using_first_candle_at_or_after_target(tmp_path):
    predictions = tmp_path / "predictions.jsonl"
    outcomes = tmp_path / "outcomes.jsonl"
    record_engine_forecast(report(), predictions)

    class FakeClient:
        def get_history_candles(self, instrument, bar, *, limit, closed_only):
            assert instrument == "BTC-USDT"
            assert bar == "4H"
            return pd.DataFrame({
                "timestamp": pd.to_datetime([
                    "2026-11-07T20:00:00Z",
                    "2026-11-08T00:00:00Z",
                ], utc=True),
                "close": [101.0, 105.0],
            })

    result = evaluate_matured_forecasts(
        predictions,
        outcomes,
        now=datetime(2026, 11, 10, tzinfo=timezone.utc),
        client=FakeClient(),
    )
    assert result["newly_scored"] == 1
    assert result["scored_predictions"] == 1
    assert result["groups"][0]["brier_score"] == 0.09
    import json
    outcome = json.loads(outcomes.read_text(encoding="utf-8").splitlines()[0])
    assert outcome["outcome_price"] == 101.0
    assert outcome["outcome_time"] == "2026-11-08T00:00:00+00:00"


def test_forecast_not_scored_before_target_date(tmp_path):
    predictions = tmp_path / "predictions.jsonl"
    outcomes = tmp_path / "outcomes.jsonl"
    record_engine_forecast(report(), predictions)

    class NeverCalledClient:
        def get_history_candles(self, *args, **kwargs):
            raise AssertionError("Should not fetch data before the target date.")

    result = evaluate_matured_forecasts(
        predictions,
        outcomes,
        now=datetime(2026, 11, 5, tzinfo=timezone.utc),
        client=NeverCalledClient(),
    )
    assert result["newly_scored"] == 0
    assert result["pending_predictions"] == 1
