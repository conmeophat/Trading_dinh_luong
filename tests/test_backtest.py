import pandas as pd

from quant_okx.backtest import run_backtest


def test_backtest_returns_flat_result_with_too_few_candles():
    close = [100 + index for index in range(30)]
    candles = pd.DataFrame({
        "open": close,
        "high": [value + 1 for value in close],
        "low": [value - 1 for value in close],
        "close": close,
        "volume": [1000] * len(close),
    })
    result = run_backtest(candles, initial_cash=250.0)
    assert result.initial_cash == 250.0
    assert result.final_equity == 250.0
    assert result.closed_trades == 0
