"""Validated configuration for the OKX Spot research project."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

ALLOWED_INSTRUMENTS = ("BTC-USDT", "ETH-USDT", "SOL-USDT")
ALLOWED_BARS = ("1H", "4H", "1D")


@dataclass(frozen=True)
class Settings:
    base_url: str = "https://www.okx.com"
    instruments: tuple[str, ...] = ALLOWED_INSTRUMENTS
    bar: str = "4H"
    candle_limit: int = 300
    fee_rate: float = 0.001
    initial_cash: float = 1000.0
    risk_per_trade: float = 0.005
    max_allocation: float = 0.25
    atr_sizing_multiple: float = 2.0
    min_net_profit_pct: float = 1.5
    daily_return_target_pct: float = 1.5
    daily_return_target_step_pct: float = 0.5
    weekly_return_target_pct: float = 20.0
    assumed_additional_latency_ms: int = 0

    def validate(self) -> None:
        if not self.base_url.startswith("https://"):
            raise ValueError("OKX_BASE_URL phải bắt đầu bằng https://")
        if not self.instruments:
            raise ValueError("Phải chọn ít nhất một cặp giao dịch.")
        invalid = set(self.instruments) - set(ALLOWED_INSTRUMENTS)
        if invalid:
            raise ValueError(f"Cặp giao dịch chưa được cho phép: {sorted(invalid)}")
        if self.bar not in ALLOWED_BARS:
            raise ValueError(f"Khung nến phải thuộc {ALLOWED_BARS}.")
        if not 1 <= self.candle_limit <= 300:
            raise ValueError("candle_limit phải từ 1 đến 300.")
        if not 0 <= self.fee_rate < 0.1:
            raise ValueError("fee_rate không hợp lệ.")
        if self.initial_cash <= 0:
            raise ValueError("initial_cash phải lớn hơn 0.")
        if not 0 < self.risk_per_trade <= 0.02:
            raise ValueError("risk_per_trade phải trong khoảng (0, 0.02].")
        if not 0 < self.max_allocation <= 1:
            raise ValueError("max_allocation phải trong khoảng (0, 1].")
        if self.atr_sizing_multiple <= 0:
            raise ValueError("atr_sizing_multiple phải lớn hơn 0.")
        if self.min_net_profit_pct < 1.5:
            raise ValueError("MIN_NET_PROFIT_PCT không được thấp hơn 1.5%.")
        if self.daily_return_target_pct < 1.5:
            raise ValueError("DAILY_RETURN_TARGET_PCT không được thấp hơn 1.5%.")
        if not 0 <= self.daily_return_target_step_pct <= 10:
            raise ValueError("DAILY_RETURN_TARGET_STEP_PCT phải trong khoảng [0, 10].")
        if not 0 < self.weekly_return_target_pct <= 100:
            raise ValueError("WEEKLY_RETURN_TARGET_PCT phải trong khoảng (0, 100].")
        if not 0 <= self.assumed_additional_latency_ms <= 60000:
            raise ValueError("ASSUMED_ADDITIONAL_LATENCY_MS phải trong khoảng 0–60000.")


def load_settings() -> Settings:
    """Load configuration from environment variables."""
    instruments = tuple(
        item.strip().upper()
        for item in os.getenv("OKX_INSTRUMENTS", ",".join(ALLOWED_INSTRUMENTS)).split(",")
        if item.strip()
    )
    settings = Settings(
        base_url=os.getenv("OKX_BASE_URL", "https://www.okx.com").rstrip("/"),
        instruments=instruments,
        bar=os.getenv("OKX_BAR", "4H").upper(),
        fee_rate=float(os.getenv("OKX_FEE_RATE", "0.001")),
        initial_cash=float(os.getenv("INITIAL_CASH", "1000")),
        risk_per_trade=float(os.getenv("RISK_PER_TRADE", "0.005")),
        max_allocation=float(os.getenv("MAX_ALLOCATION", "0.25")),
        atr_sizing_multiple=float(os.getenv("ATR_SIZING_MULTIPLE", "2.0")),
        min_net_profit_pct=float(os.getenv("MIN_NET_PROFIT_PCT", "1.5")),
        daily_return_target_pct=float(os.getenv("DAILY_RETURN_TARGET_PCT", "1.5")),
        daily_return_target_step_pct=float(os.getenv("DAILY_RETURN_TARGET_STEP_PCT", "0.5")),
        weekly_return_target_pct=float(os.getenv("WEEKLY_RETURN_TARGET_PCT", "20")),
        assumed_additional_latency_ms=int(os.getenv("ASSUMED_ADDITIONAL_LATENCY_MS", "0")),
    )
    settings.validate()
    return settings
