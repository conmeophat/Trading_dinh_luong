import pandas as pd

from quant_okx.event_study import halving_event_study, halving_phase_forward_returns


def make_daily():
    dates = pd.date_range("2024-03-01", "2025-06-01", freq="D", tz="UTC")
    close = [50000 + index * 25 for index in range(len(dates))]
    return pd.DataFrame({
        "timestamp": dates,
        "open": close,
        "high": [value + 100 for value in close],
        "low": [value - 100 for value in close],
        "close": close,
        "volume": [1000 + index for index in range(len(dates))],
    })


def test_event_study_marks_unavailable_history_as_none():
    report = halving_event_study(make_daily())
    assert report["event_count"] == 4
    event_2024 = next(item for item in report["events"] if item["halving_date"] == "2024-04-20")
    assert event_2024["event_close"] is not None
    assert event_2024["post_returns_pct"]["30"] is not None
    assert event_2024["post_returns_pct"]["365"] is None
    event_2020 = next(item for item in report["events"] if item["halving_date"] == "2020-05-11")
    assert event_2020["event_close"] is None


def test_phase_performance_returns_sample_counts():
    report = halving_phase_forward_returns(make_daily(), forward_days=30, sample_every_days=30)
    assert report["forward_days"] == 30
    assert report["by_phase"]
    assert all(item["observations"] > 0 for item in report["by_phase"].values())
