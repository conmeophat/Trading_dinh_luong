"""Unauthenticated OKX V5 public market-data client."""

from __future__ import annotations

from typing import Any
import math
import time

import httpx
import pandas as pd


class OKXAPIError(RuntimeError):
    """Raised when OKX returns an API or HTTP error."""


class OKXPublicClient:
    """Small REST client for public Spot candles; no API key is required."""

    def __init__(self, base_url: str = "https://www.okx.com", timeout: float = 15.0):
        if not base_url.startswith("https://"):
            raise ValueError("base_url must use HTTPS.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = httpx.get(
                f"{self.base_url}{path}",
                params=params,
                timeout=self.timeout,
                headers={"User-Agent": "quant-okx-spot/0.1.0"},
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OKXAPIError(f"Không thể đọc dữ liệu OKX: {exc}") from exc

        if payload.get("code") != "0":
            raise OKXAPIError(
                f"OKX API error {payload.get('code')}: {payload.get('msg', 'Unknown error')}"
            )
        return payload

    def get_last_price(self, instrument: str) -> float:
        """Return the latest public Spot ticker price without account credentials."""
        payload = self._get(
            "/api/v5/market/ticker",
            {"instId": instrument},
        )
        rows = payload.get("data", [])
        if not rows or not isinstance(rows[0], dict):
            raise OKXAPIError(f"OKX không trả ticker cho {instrument}.")
        try:
            price = float(rows[0]["last"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OKXAPIError(f"Ticker {instrument} không có giá last hợp lệ.") from exc
        if not math.isfinite(price) or price <= 0:
            raise OKXAPIError(f"Ticker {instrument} có giá last không hợp lệ.")
        return price

    def get_candles(
        self,
        instrument: str,
        bar: str = "4H",
        limit: int = 300,
        closed_only: bool = True,
    ) -> pd.DataFrame:
        """Return candles in ascending timestamp order.

        OKX candle rows contain timestamp, OHLC, volume fields and a confirm
        flag. confirm='1' means the candle is complete.
        """
        if not 1 <= limit <= 300:
            raise ValueError("limit must be between 1 and 300.")

        payload = self._get(
            "/api/v5/market/candles",
            {"instId": instrument, "bar": bar, "limit": str(limit)},
        )

        rows = payload.get("data", [])
        columns = [
            "timestamp", "open", "high", "low", "close",
            "volume", "volume_currency", "volume_quote", "confirm",
        ]
        if not rows:
            return pd.DataFrame(columns=columns)

        normalized = []
        for row in rows:
            if len(row) < 9:
                continue
            if closed_only and str(row[8]) != "1":
                continue
            normalized.append(row[:9])

        frame = pd.DataFrame(normalized, columns=columns)
        if frame.empty:
            return frame

        frame["timestamp"] = pd.to_datetime(
            pd.to_numeric(frame["timestamp"], errors="coerce"),
            unit="ms",
            utc=True,
        )
        numeric_columns = [
            "open", "high", "low", "close", "volume",
            "volume_currency", "volume_quote",
        ]
        for column in numeric_columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")

        frame = frame.dropna(subset=["timestamp", "open", "high", "low", "close"])
        frame = frame.sort_values("timestamp").drop_duplicates("timestamp")
        return frame.reset_index(drop=True)


    def get_history_candles(
        self,
        instrument: str,
        bar: str = "1D",
        limit: int | None = None,
        closed_only: bool = True,
        max_bars: int = 100_000,
    ) -> pd.DataFrame:
        """Paginate historical OHLCV until the oldest available row by default.

        OKX history-candles pages are limited to 100 records. When limit=None,
        this method pages backwards until the endpoint is exhausted, subject to
        a high safety cap. An explicit limit returns the newest requested rows.
        """
        if limit is not None and not 1 <= limit <= max_bars:
            raise ValueError(f"history limit must be between 1 and {max_bars}.")
        if not 100 <= max_bars <= 250_000:
            raise ValueError("max_bars must be between 100 and 250000.")

        target = max_bars if limit is None else limit
        page_size = 100
        columns = [
            "timestamp", "open", "high", "low", "close",
            "volume", "volume_currency", "volume_quote", "confirm",
        ]
        collected: list[list[Any]] = []
        cursor: str | None = None
        last_cursor_ms: int | None = None
        exhausted = False

        while len(collected) < target:
            params: dict[str, Any] = {
                "instId": instrument,
                "bar": bar,
                "limit": str(min(page_size, target - len(collected))),
            }
            if cursor is not None:
                params["after"] = cursor

            payload = self._get("/api/v5/market/history-candles", params)
            rows = payload.get("data", [])
            if not rows:
                exhausted = True
                break

            page_rows = [
                row[:9] for row in rows
                if isinstance(row, (list, tuple)) and len(row) >= 9
            ]
            if closed_only:
                page_rows = [row for row in page_rows if str(row[8]) == "1"]
            collected.extend(page_rows)

            timestamps = []
            for row in rows:
                try:
                    timestamps.append(int(row[0]))
                except (TypeError, ValueError, IndexError):
                    continue
            if not timestamps:
                exhausted = True
                break

            oldest = min(timestamps)
            if last_cursor_ms is not None and oldest >= last_cursor_ms:
                break
            last_cursor_ms = oldest
            cursor = str(oldest)

            if len(rows) < page_size:
                # Do one more page to confirm no older rows exist. Some API
                # pages can contain fewer completed rows after confirm filtering.
                if len(collected) >= target:
                    break

            if len(collected) < target:
                # 20 requests / 2 seconds: 0.11s stays below the documented cap.
                time.sleep(0.11)

        if not collected:
            frame = pd.DataFrame(columns=columns)
            frame.attrs["history_complete"] = exhausted
            frame.attrs["history_safety_cap_reached"] = not exhausted and limit is None
            return frame

        frame = pd.DataFrame(collected, columns=columns)
        frame["timestamp"] = pd.to_datetime(
            pd.to_numeric(frame["timestamp"], errors="coerce"),
            unit="ms",
            utc=True,
        )
        numeric_columns = [
            "open", "high", "low", "close",
            "volume", "volume_currency", "volume_quote",
        ]
        for column in numeric_columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        frame = frame.dropna(subset=["timestamp", "open", "high", "low", "close"])
        frame = frame.sort_values("timestamp").drop_duplicates("timestamp")
        frame = frame.tail(target).reset_index(drop=True)
        frame.attrs["history_complete"] = exhausted
        frame.attrs["history_safety_cap_reached"] = (
            limit is None and not exhausted and len(collected) >= target
        )
        frame.attrs["history_mode"] = "full_to_oldest_available" if limit is None else "capped_limit"

        frame.attrs["history_rows"] = len(frame)
        return frame

    @staticmethod
    def aggregate_1s_to_30s(one_second: pd.DataFrame) -> pd.DataFrame:
        """Build strict, fully populated 30-second candles from confirmed 1s bars."""
        columns = [
            "timestamp", "open", "high", "low", "close",
            "volume", "volume_currency", "volume_quote", "confirm",
        ]
        if one_second.empty:
            return pd.DataFrame(columns=columns)

        frame = one_second.copy()
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
        frame = frame.dropna(subset=["timestamp", "open", "high", "low", "close"])
        frame = frame.sort_values("timestamp").drop_duplicates("timestamp")
        frame = frame[frame["timestamp"].dt.second.notna()]
        if frame.empty:
            return pd.DataFrame(columns=columns)

        frame["bucket"] = frame["timestamp"].dt.floor("30s")
        grouped = frame.groupby("bucket", sort=True)
        result = grouped.agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            volume_currency=("volume_currency", "sum"),
            volume_quote=("volume_quote", "sum"),
            source_count=("timestamp", "count"),
            first_source_time=("timestamp", "min"),
            last_source_time=("timestamp", "max"),
        )
        # Require the complete 30 one-second slots. Do not turn a partial
        # trailing bucket or a data gap into a finished 30-second candle.
        complete = (
            (result["source_count"] == 30)
            & ((result["last_source_time"] - result["first_source_time"]).dt.total_seconds() >= 29)
        )
        result = result.loc[complete].copy()
        if result.empty:
            return pd.DataFrame(columns=columns)
        result = result.reset_index().rename(columns={"bucket": "timestamp"})
        result["confirm"] = "1"
        return result[columns].reset_index(drop=True)

    def get_supporting_candles(
        self,
        instrument: str,
        timeframe: str,
        *,
        limit: int = 300,
        one_second_source_limit: int = 9_000,
    ) -> pd.DataFrame:
        """Load one of the intraday confirmation frames: 30S, 5M or 15M.

        OKX does not expose a native 30-second bar. It is aggregated from
        confirmed 1-second history bars, so this frame only has a short
        lookback and is subject to OKX's 1-second history retention.
        """
        selected = timeframe.upper()
        if selected == "30S":
            if not 1_000 <= one_second_source_limit <= 20_000:
                raise ValueError("one_second_source_limit phải từ 1.000 đến 20.000.")
            source = self.get_history_candles(
                instrument, "1s", limit=one_second_source_limit, closed_only=True,
                max_bars=max(100_000, one_second_source_limit),
            )
            frame = self.aggregate_1s_to_30s(source)
            frame.attrs["history_mode"] = "recent_1s_resampled_30s"
            frame.attrs["source_bar"] = "1s"
            frame.attrs["source_rows"] = len(source)
            frame.attrs["source_oldest_utc"] = (
                str(source.iloc[0]["timestamp"]) if not source.empty else None
            )
            frame.attrs["source_newest_utc"] = (
                str(source.iloc[-1]["timestamp"]) if not source.empty else None
            )
            frame.attrs["history_complete"] = False
            frame.attrs["history_safety_cap_reached"] = False
            frame.attrs["history_rows"] = len(frame)
            return frame.tail(limit).reset_index(drop=True)

        native_bars = {"5M": "5m", "15M": "15m"}
        if selected not in native_bars:
            raise ValueError("Khung hỗ trợ chỉ nhận 30S, 5M hoặc 15M.")
        if not 60 <= limit <= 1_000:
            raise ValueError("limit khung hỗ trợ phải từ 60 đến 1.000 nến.")
        return self.get_history_candles(
            instrument, native_bars[selected], limit=limit, closed_only=True
        )
