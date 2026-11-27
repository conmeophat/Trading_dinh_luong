from decimal import Decimal

import pytest

from quant_okx.portfolio_store import PortfolioStore, PortfolioStoreError


def test_p2p_deposits_calculate_usdt_and_update_weighted_vnd_cost_basis(tmp_path):
    store = PortfolioStore(tmp_path / "portfolio.json")

    first = store.add_p2p_deposit("5000000", "25000")
    assert Decimal(first["usdt_credited_estimate"]) == Decimal("200")
    assert Decimal(store.summary()["usdt"]) == Decimal("200")
    assert Decimal(store.summary()["usdt_average_cost_vnd_per_usdt"]) == Decimal("25000")

    second = store.add_p2p_deposit("2700000", "27000")
    summary = store.summary()

    assert Decimal(second["usdt_credited_estimate"]) == Decimal("100")
    assert Decimal(summary["usdt"]) == Decimal("300")
    expected_average = Decimal("7700000") / Decimal("300")
    assert abs(Decimal(summary["usdt_average_cost_vnd_per_usdt"]) - expected_average) < Decimal("1e-20")
    assert summary["p2p_deposit_count"] == 2


def test_manual_balance_reconciliation_updates_usdt_and_all_coin_holdings(tmp_path):
    store = PortfolioStore(tmp_path / "portfolio.json")
    store.add_p2p_deposit("2500000", "25000")

    store.set_balances(
        usdt="72.50",
        holdings={
            "BTC": {"quantity": "0.0015", "average_entry_price_usdt": "92000"},
            "ETH": {"quantity": "0.25", "average_entry_price_usdt": "3100"},
            "SOL": {"quantity": "0", "average_entry_price_usdt": "0"},
        },
    )

    summary = store.summary()
    assert summary["usdt"] == "72.5"
    assert summary["holdings"]["BTC"]["quantity"] == "0.0015"
    assert summary["holdings"]["BTC"]["average_entry_price_usdt"] == "92000"
    assert summary["holdings"]["ETH"]["quantity"] == "0.25"
    assert summary["holdings"]["SOL"]["quantity"] == "0"
    assert summary["p2p_deposit_count"] == 1
    assert summary["updated_at"] is not None


def test_balance_reconciliation_rejects_holding_without_average_entry(tmp_path):
    store = PortfolioStore(tmp_path / "portfolio.json")
    with pytest.raises(PortfolioStoreError, match="giá vốn"):
        store.set_balances(
            usdt="100",
            holdings={
                "BTC": {"quantity": "0.01", "average_entry_price_usdt": "0"},
            },
        )


@pytest.mark.parametrize(
    "vnd,rate",
    [
        ("0", "25000"),
        ("-100000", "25000"),
        ("1000000", "0"),
        ("1000000", "NaN"),
    ],
)
def test_p2p_deposit_rejects_invalid_amount_or_exchange_rate(tmp_path, vnd, rate):
    store = PortfolioStore(tmp_path / "portfolio.json")
    with pytest.raises(PortfolioStoreError):
        store.add_p2p_deposit(vnd, rate)
    assert store.summary()["usdt"] == "0"
