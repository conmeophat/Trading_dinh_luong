import pytest
from quant_okx.execution_simulator import BookLevel, OrderBookSnapshot, simulate_market_order


def book(*,exchange=1000,received=1010,bids=None,asks=None):
    return OrderBookSnapshot("BTC-USDT",
        bids or [BookLevel(100,2),BookLevel(99,3)],
        asks or [BookLevel(101,1),BookLevel(102,2)],exchange,received)


def test_buy_walks_asks_and_includes_fee():
    r=simulate_market_order(book(),side="BUY",quantity=2,fee_rate=.001,
        now_ms=1100,lot_size=.001,min_notional=5)
    assert r.status=="ESTIMATE_ONLY_FULL_DEPTH"
    assert r.estimated_vwap==pytest.approx(101.5)
    assert r.estimated_fee_quote==pytest.approx(.203)
    assert not r.order_submission_authorized


def test_sell_walks_bid_depth_and_charges_fee():
    r=simulate_market_order(book(),side="SELL",quantity=3,fee_rate=.001,
        now_ms=1100,lot_size=.001,min_notional=5)
    assert r.estimated_vwap==pytest.approx((2*100+99)/3)
    assert r.estimated_market_impact_bps>0
    assert r.estimated_quote_cash_flow<299


def test_stress_slippage_is_adverse_for_both_sides():
    buy=simulate_market_order(book(),side="BUY",quantity=1,fee_rate=.001,
        now_ms=1100,lot_size=.001,min_notional=5,extra_slippage_bps=10)
    sell=simulate_market_order(book(),side="SELL",quantity=1,fee_rate=.001,
        now_ms=1100,lot_size=.001,min_notional=5,extra_slippage_bps=10)
    assert buy.estimated_vwap_after_stress>buy.estimated_vwap
    assert sell.estimated_vwap_after_stress<sell.estimated_vwap


def test_stale_book_fails_closed_without_fill():
    r=simulate_market_order(book(),side="BUY",quantity=1,fee_rate=.001,
        now_ms=3000,lot_size=.001,min_notional=5,max_book_age_ms=500)
    assert r.status=="BLOCK_STALE_ORDER_BOOK"
    assert r.estimated_filled_quantity==0
    assert not r.order_submission_authorized


def test_insufficient_depth_is_not_assumed_to_fill():
    r=simulate_market_order(book(asks=[BookLevel(101,.5)]),side="BUY",
        quantity=1,fee_rate=.001,now_ms=1100,lot_size=.001,min_notional=5)
    assert r.status=="BLOCK_INSUFFICIENT_VISIBLE_DEPTH"
    assert r.estimated_filled_quantity==pytest.approx(.5)
    assert r.estimated_unfilled_quantity==pytest.approx(.5)


def test_rounding_down_respects_lot_size():
    r=simulate_market_order(book(),side="BUY",quantity=.123456,fee_rate=.001,
        now_ms=1100,lot_size=.001,min_notional=5)
    assert r.rounded_quantity==pytest.approx(.123)
    assert r.estimated_unfilled_quantity==pytest.approx(.000456)


def test_rejects_crossed_unsorted_and_below_minimum_books():
    with pytest.raises(ValueError,match="crossed"):
        simulate_market_order(book(bids=[BookLevel(102,1)],asks=[BookLevel(101,1)]),
            side="BUY",quantity=1,fee_rate=.001,now_ms=1100,lot_size=.001,min_notional=5)
    with pytest.raises(ValueError,match="sorted"):
        simulate_market_order(book(asks=[BookLevel(102,1),BookLevel(101,1)]),
            side="BUY",quantity=1,fee_rate=.001,now_ms=1100,lot_size=.001,min_notional=5)
    with pytest.raises(ValueError,match="minimum"):
        simulate_market_order(book(),side="BUY",quantity=.001,fee_rate=.001,
            now_ms=1100,lot_size=.001,min_notional=5)
