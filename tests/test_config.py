import pytest

from quant_okx.config import Settings


def test_minimum_net_profit_and_daily_target_cannot_be_lowered():
    with pytest.raises(ValueError):
        Settings(min_net_profit_pct=1.499).validate()
    with pytest.raises(ValueError):
        Settings(daily_return_target_pct=1.499).validate()


def test_default_targets_are_at_least_one_point_five_percent():
    settings = Settings()
    settings.validate()
    assert settings.min_net_profit_pct == 1.5
    assert settings.daily_return_target_pct == 1.5
