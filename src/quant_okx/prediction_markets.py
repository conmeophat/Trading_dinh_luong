"""Read-only public prediction-market context from Polymarket and Kalshi.

No credentials, account endpoints, order placement or trading are used.
Market prices are indicative probabilities for the market's exact wording,
not automatically the probability of a BTC price move over a matching horizon.
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

POLYMARKET_BASE = "https://gamma-api.polymarket.com"
KALSHI_BASE = "https://external-api.kalshi.com/trade-api/v2"
TIMEOUT = 12.0


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if 0.0 <= result <= 1.0 else None


def _parse_json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _matches_asset(text: str, asset: str) -> bool:
    value = text.lower()
    if asset == "BTC":
        return bool(re.search(r"\b(bitcoin|btc)\b", value))
    if asset == "ETH":
        return bool(re.search(r"\b(ethereum|ether|eth)\b", value))
    if asset == "SOL":
        return bool(re.search(r"\b(solana|sol)\b", value))
    return False


def _fetch_polymarket(asset: str, limit: int = 500) -> dict[str, Any]:
    response = httpx.get(
        f"{POLYMARKET_BASE}/markets",
        params={
            "active": "true",
            "closed": "false",
            "limit": str(limit),
            "order": "volume",
            "ascending": "false",
        },
        timeout=TIMEOUT,
        headers={"User-Agent": "quant-okx-spot/0.6.0"},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError("Polymarket Gamma API response is not a market list.")

    markets = []
    for item in payload:
        question = str(item.get("question") or item.get("title") or "")
        if not _matches_asset(question + " " + str(item.get("description") or ""), asset):
            continue
        outcomes = _parse_json_list(item.get("outcomes"))
        prices = _parse_json_list(item.get("outcomePrices"))
        yes_index = next(
            (i for i, outcome in enumerate(outcomes) if str(outcome).lower() in {"yes", "true"}),
            0,
        )
        probability = _number(prices[yes_index]) if yes_index < len(prices) else None
        if probability is None:
            continue
        markets.append({
            "platform": "Polymarket",
            "question": question,
            "yes_probability": round(probability, 6),
            "volume_usd": _safe_float(item.get("volume")),
            "liquidity_usd": _safe_float(item.get("liquidity")),
            "end_date": item.get("endDate"),
            "market_url": (
                "https://polymarket.com/market/" + str(item.get("slug"))
                if item.get("slug") else None
            ),
            "price_field": "Gamma outcomePrices snapshot",
        })
    markets.sort(
        key=lambda row: (row["liquidity_usd"] or 0.0, row["volume_usd"] or 0.0),
        reverse=True,
    )
    return {"status": "ok", "markets": markets[:25], "markets_scanned": len(payload)}


def _safe_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0.0 else None


def _fetch_kalshi(asset: str, limit: int = 200) -> dict[str, Any]:
    response = httpx.get(
        f"{KALSHI_BASE}/markets",
        params={"status": "open", "limit": str(limit)},
        timeout=TIMEOUT,
        headers={"User-Agent": "quant-okx-spot/0.6.0"},
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("markets", []) if isinstance(payload, dict) else []
    markets = []
    for item in rows:
        title = str(item.get("title") or item.get("subtitle") or "")
        ticker = str(item.get("ticker") or "")
        if not _matches_asset(title + " " + ticker, asset):
            continue
        bid = _number(item.get("yes_bid_dollars"))
        ask = _number(item.get("yes_ask_dollars"))
        last = _number(item.get("last_price_dollars"))
        probability = (
            (bid + ask) / 2.0 if bid is not None and ask is not None and ask >= bid
            else last
        )
        if probability is None:
            continue
        markets.append({
            "platform": "Kalshi",
            "ticker": ticker,
            "question": title,
            "yes_probability": round(probability, 6),
            "yes_bid": bid,
            "yes_ask": ask,
            "volume": _safe_float(item.get("volume_fp") or item.get("volume")),
            "open_interest": _safe_float(item.get("open_interest_fp") or item.get("open_interest")),
            "end_date": item.get("expiration_time"),
            "market_url": "https://kalshi.com/markets/" + ticker if ticker else None,
            "price_field": "mid(YES bid, YES ask), fallback last trade",
        })
    markets.sort(
        key=lambda row: (row["open_interest"] or 0.0, row["volume"] or 0.0),
        reverse=True,
    )
    return {"status": "ok", "markets": markets[:25], "markets_scanned": len(rows)}


def fetch_prediction_market_context(asset: str) -> dict[str, Any]:
    """Fetch and normalize active markets; preserve provider errors independently."""
    symbol = asset.upper()
    if symbol not in {"BTC", "ETH", "SOL"}:
        raise ValueError("Only BTC, ETH and SOL are supported.")
    result: dict[str, Any] = {"asset": symbol, "sources": {}, "as_of": None}
    for name, fetcher in (
        ("polymarket", _fetch_polymarket),
        ("kalshi", _fetch_kalshi),
    ):
        try:
            result["sources"][name] = fetcher(symbol)
        except Exception as exc:
            result["sources"][name] = {
                "status": "unavailable",
                "markets": [],
                "error": str(exc),
            }
    result["as_of"] = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).isoformat()
    result["warning"] = (
        "Giá YES chỉ phản ánh câu hỏi/điều kiện thanh toán cụ thể. "
        "Không gộp các câu hỏi khác hạn, khác ngưỡng hoặc khác quy tắc thành xác suất giá chung. "
        "Cần điều chỉnh spread, phí, thanh khoản, thời gian hết hạn và khả năng thao túng."
    )
    return result
