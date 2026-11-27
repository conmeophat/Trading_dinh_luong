"""A transparent baseline trend-pullback strategy for research."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .indicators import add_indicators


@dataclass(frozen=True)
class Signal:
    action: str
    reason: str
    close: float
    rsi: float
    atr: float


def evaluate_signal(candles_with_indicators: pd.DataFrame, in_position: bool = False) -> Signal:
    """Evaluate only the latest completed row supplied by the caller."""
    if len(candles_with_indicators) < 2:
        raise ValueError("Need at least two rows to evaluate a signal.")

    latest = candles_with_indicators.iloc[-1]
    previous = candles_with_indicators.iloc[-2]
    required = ("close", "ema_fast", "ema_slow", "rsi", "atr")
    if any(pd.isna(latest.get(name)) for name in required):
        return Signal("HOLD", "Chưa đủ dữ liệu để tính chỉ báo.", float(latest["close"]), float("nan"), float("nan"))

    close = float(latest["close"])
    ema_fast = float(latest["ema_fast"])
    ema_slow = float(latest["ema_slow"])
    rsi = float(latest["rsi"])
    atr = float(latest["atr"])

    if in_position:
        if close < ema_fast:
            return Signal("SELL", "Giá đóng cửa xuống dưới EMA nhanh.", close, rsi, atr)
        if ema_fast < ema_slow:
            return Signal("SELL", "Xu hướng ngắn hạn suy yếu dưới EMA chậm.", close, rsi, atr)
        if rsi >= 75:
            return Signal("SELL", "RSI đạt vùng quá mua theo quy tắc mô hình.", close, rsi, atr)
        return Signal("HOLD", "Tiếp tục giữ vị thế theo bộ quy tắc.", close, rsi, atr)

    previous_close = float(previous["close"])
    previous_fast = float(previous["ema_fast"])
    crossed_up = previous_close <= previous_fast and close > ema_fast
    trend_ok = ema_fast > ema_slow
    momentum_ok = 50 <= rsi <= 68

    if crossed_up and trend_ok and momentum_ok:
        return Signal("BUY", "Pullback vượt lại EMA nhanh trong xu hướng tăng.", close, rsi, atr)
    return Signal("HOLD", "Chưa đồng thời thỏa điều kiện vào lệnh.", close, rsi, atr)


def latest_signal(candles: pd.DataFrame, in_position: bool = False) -> Signal:
    """Calculate indicators and evaluate a signal from the supplied candles."""
    frame = add_indicators(candles)
    return evaluate_signal(frame, in_position=in_position)
