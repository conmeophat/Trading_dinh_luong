"""Unauthenticated OKX V5 public market-data client."""

from __future__ import annotations

from typing import Any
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
