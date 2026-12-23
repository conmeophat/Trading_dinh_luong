"""Always-on scheduler for automatic OKX probability forecasts.

The worker polls for newly closed candles and forecasts each asset/timeframe
once per new bar. It does not place orders. State and audit history are written
atomically/append-only so a persistent server volume can survive restarts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import signal
import socket
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import ALLOWED_INSTRUMENTS, load_settings
from .forecast_tracking import evaluate_matured_forecasts
from .okx_client import OKXPublicClient
from .probability_engine import forecast_asset
from .reinforcement_learning import check_positions_and_learn

LOG = logging.getLogger("quant_okx.continuous_engine")

TIMEFRAME_SECONDS = {"1H": 60 * 60, "4H": 4 * 60 * 60, "1D": 24 * 60 * 60}
DEFAULT_BARS = ("1H", "4H", "1D")
DEFAULT_STATE_PATH = Path(os.getenv("CONTINUOUS_ENGINE_STATE_PATH", "data/continuous_engine_state.json"))
DEFAULT_HISTORY_PATH = Path(os.getenv("CONTINUOUS_ENGINE_HISTORY_PATH", "data/continuous_engine_history.jsonl"))
DEFAULT_SCORE_INTERVAL_SECONDS = 900
DEFAULT_DQN_MONITOR_INTERVAL_SECONDS = 300


class ContinuousEngineError(RuntimeError):
    """Raised when the continuous engine cannot safely start or persist state."""


class StaleMarketDataError(ContinuousEngineError):
    """Raised when OKX keeps returning candles older than the freshness budget."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_utc(value: str | datetime) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        raise ValueError("Timestamp phải có múi giờ.")
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _new_state() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "service": "quant_okx_continuous_engine",
        "status": "STARTING",
        "started_at": _iso(_utc_now()),
        "last_heartbeat_at": None,
        "last_cycle_at": None,
        "last_success_at": None,
        "cycles": 0,
        "processed_as_of": {},
        "retry": {},
        "feed_status": {},
        "latest_forecasts": {},
        "last_errors": [],
        "note": (
            "Automatic research forecasts only. NOT calibrated probabilities, "
            "not BUY/SELL orders and not a guarantee of uninterrupted hosting."
        ),
    }


def load_state(path: str | Path = DEFAULT_STATE_PATH) -> dict[str, Any]:
    target = Path(path)
    if not target.exists():
        return _new_state()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # Never discard a damaged cursor file silently: doing so could cause a
        # large duplicate forecast replay after restart.
        raise ContinuousEngineError(
            f"Không đọc được state file {target}; cần kiểm tra/khôi phục file: {exc}"
        ) from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ContinuousEngineError(f"State file {target} không đúng schema.")
    for key in ("processed_as_of", "retry", "feed_status", "latest_forecasts"):
        if not isinstance(payload.get(key), dict):
            raise ContinuousEngineError(f"State file thiếu trường hợp lệ: {key}.")
    return payload


def save_state(state: dict[str, Any], path: str | Path = DEFAULT_STATE_PATH) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def append_history(record: dict[str, Any], path: str | Path = DEFAULT_HISTORY_PATH) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    with target.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class ProcessLock:
    """Portable O_EXCL lock to avoid two workers forecasting the same stream."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.acquired = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        metadata = {
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "started_at": _iso(_utc_now()),
        }
        encoded = json.dumps(metadata).encode("utf-8")
        for _ in range(2):
            try:
                fd = os.open(
                    self.path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
                with os.fdopen(fd, "wb") as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                self.acquired = True
                return
            except FileExistsError:
                try:
                    existing = json.loads(self.path.read_text(encoding="utf-8"))
                    if not isinstance(existing, dict):
                        raise ValueError("Malformed lock metadata")
                    same_host = existing.get("host") == socket.gethostname()
                    pid = int(existing.get("pid", 0))
                    alive = same_host and _pid_is_alive(pid)
                    recent_malformed_lock = (
                        self.path.stat().st_mtime > time.time() - 30
                        and not isinstance(existing, dict)
                    )
                except (OSError, ValueError, TypeError, json.JSONDecodeError):
                    try:
                        recent_malformed_lock = self.path.stat().st_mtime > time.time() - 30
                    except OSError:
                        recent_malformed_lock = False
                    alive = False
                if alive or recent_malformed_lock:
                    raise ContinuousEngineError(
                        "Đã có một tiến trình Quant Engine đang giữ khóa; "
                        "không khởi chạy bản thứ hai."
                    )
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
        raise ContinuousEngineError("Không thể lấy process lock.")

    def release(self) -> None:
        if self.acquired:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            self.acquired = False

    def __enter__(self) -> "ProcessLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def summarize_forecast(report: dict[str, Any]) -> dict[str, Any]:
    """Create a compact, explicit research opinion from the model output."""
    one_day = (report.get("horizons") or {}).get("1d") or {}
    ensemble = one_day.get("ensemble") or {}
    path_risk = ensemble.get("path_risk") or {}
    probability_up = _finite(ensemble.get("probability_up"))
    if probability_up is None:
        raise ContinuousEngineError("Forecast không có probability_up hợp lệ.")

    if probability_up >= 0.55:
        direction = "NGHIÊNG TĂNG"
    elif probability_up <= 0.45:
        direction = "NGHIÊNG GIẢM"
    else:
        direction = "TRUNG TÍNH"

    rust = report.get("rust_quant_context") or {}
    risk_gate = rust.get("risk_gate")
    regime = rust.get("regime")
    action = rust.get("action")
    blocked = (
        not risk_gate
        or risk_gate in {
            "BLOCK_NEW_ENTRY_HIGH_VOLATILITY",
            "BLOCK_NEW_ENTRY_DOWNTREND",
            "INSUFFICIENT_MODEL_COVERAGE",
        }
        or regime in {"high_volatility", "bear_trend"}
    )
    if blocked:
        research_opinion = "RỦI RO CAO / CHƯA ĐỦ ĐIỀU KIỆN"
    elif direction == "NGHIÊNG TĂNG":
        research_opinion = "KỊCH BẢN TĂNG CHIẾM ƯU THẾ"
    elif direction == "NGHIÊNG GIẢM":
        research_opinion = "KỊCH BẢN GIẢM CHIẾM ƯU THẾ"
    else:
        research_opinion = "CHƯA CÓ HƯỚNG CHIẾM ƯU THẾ"

    scalp = report.get("scalp_gate") or {}
    return {
        "instrument": report.get("instrument"),
        "bar": report.get("bar"),
        "as_of": report.get("as_of"),
        "current_price": _finite(report.get("current_price")),
        "direction_bias_1d": direction,
        "probability_up_1d_pct": round(probability_up * 100.0, 3),
        "expected_net_return_1d_pct": _finite(
            ensemble.get("expected_net_return_after_entry_and_exit_fees_pct")
        ),
        "expected_shortfall_5pct_net_return_pct": _finite(
            ensemble.get("expected_shortfall_5pct_net_return_pct")
        ),
        "max_drawdown_p95_pct": _finite(path_risk.get("max_drawdown_p95_pct")),
        "max_drawdown_worst_pct": _finite(path_risk.get("max_drawdown_worst_pct")),
        "probability_net_target_before_adverse_pct": (
            round(
                float(path_risk["probability_net_target_1_5pct_before_gross_adverse_5pct"])
                * 100.0,
                3,
            )
            if _finite(path_risk.get("probability_net_target_1_5pct_before_gross_adverse_5pct")) is not None
            else None
        ),
        "rust_action_context": action,
        "market_regime": regime,
        "risk_gate": risk_gate,
        "scalp_gate_status": scalp.get("status"),
        "research_opinion": research_opinion,
        "calibration_status": (report.get("calibration") or {}).get("status", "UNKNOWN"),
        "role": "RESEARCH_CONTEXT_ONLY_NOT_A_TRADE_ORDER",
    }


def _latest_closed_candle_as_of(
    client: OKXPublicClient,
    instrument: str,
    bar: str,
) -> datetime:
    candles = client.get_candles(instrument, bar, limit=2, closed_only=True)
    if candles.empty:
        raise ContinuousEngineError(f"{instrument} {bar}: OKX chưa trả nến đã đóng.")
    latest_open = _parse_utc(candles.iloc[-1]["timestamp"])
    return latest_open + timedelta(seconds=TIMEFRAME_SECONDS[bar])


def _retry_is_due(state: dict[str, Any], key: str, now: datetime) -> bool:
    retry_at = (state.get("retry") or {}).get(key, {}).get("retry_after")
    if not retry_at:
        return True
    try:
        return now >= _parse_utc(retry_at)
    except (TypeError, ValueError):
        return True


def _set_retry(state: dict[str, Any], key: str, now: datetime, error: str) -> None:
    retries = state.setdefault("retry", {})
    previous = retries.get(key) or {}
    attempts = min(int(previous.get("attempts", 0)) + 1, 10)
    delay_seconds = min(300, 15 * (2 ** min(attempts - 1, 5)))
    retries[key] = {
        "attempts": attempts,
        "retry_after": _iso(now + timedelta(seconds=delay_seconds)),
        "last_error": error[:1000],
    }


def _clear_retry(state: dict[str, Any], key: str) -> None:
    state.setdefault("retry", {}).pop(key, None)


def _telegram_notify(summary: dict[str, Any]) -> None:
    enabled = os.getenv("CONTINUOUS_ENGINE_TELEGRAM_NOTIFY", "true").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_ids = [
        item.strip()
        for item in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").split(",")
        if item.strip()
    ]
    if not token or not chat_ids:
        LOG.info("Chưa cấu hình Telegram; forecast vẫn được lưu tự động trên máy chủ.")
        return

    p_up = summary.get("probability_up_1d_pct")
    expected = summary.get("expected_net_return_1d_pct")
    dd = summary.get("max_drawdown_p95_pct")
    message = (
        "🤖 QUANT ENGINE TỰ ĐỘNG CẬP NHẬT\n"
        f"{summary.get('instrument')} | {summary.get('bar')} | "
        f"{summary.get('as_of')}\n"
        f"Nhận định mô hình: {summary.get('research_opinion')}\n"
        f"P(kịch bản tăng, 1D): {p_up:.2f}%\n"
        f"E[PNL ròng mô phỏng, 1D]: {expected if expected is not None else 'N/A'}%\n"
        f"Max drawdown P95 mô phỏng: {dd if dd is not None else 'N/A'}%\n"
        f"Regime/risk gate: {summary.get('market_regime')} / {summary.get('risk_gate')}\n"
        f"Hiệu chuẩn: {summary.get('calibration_status')}\n"
        "Chỉ là nhận định nghiên cứu; không phải lệnh BUY/SELL."
    )
    endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat_id in chat_ids:
        try:
            response = httpx.post(
                endpoint,
                json={"chat_id": chat_id, "text": message},
                timeout=10.0,
            )
            response.raise_for_status()
            payload = response.json()
            if not payload.get("ok"):
                raise RuntimeError(str(payload.get("description", "Telegram API error")))
        except Exception as exc:
            # Notification failure must not discard a completed forecast.
            LOG.warning("Không gửi được Telegram notification tới %s: %s", chat_id, exc)


def _telegram_notify_dqn(report: dict[str, Any]) -> None:
    """Notify allowlisted users only when the background DQN monitor trains a model."""
    events = report.get("triggered_learning_events") or []
    if not events:
        return
    enabled = os.getenv("CONTINUOUS_ENGINE_TELEGRAM_NOTIFY", "true").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_ids = [
        item.strip()
        for item in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").split(",")
        if item.strip()
    ]
    if not token or not chat_ids:
        LOG.info("DQN monitor produced training events; Telegram credentials are not configured.")
        return

    lines = ["🧠 QUANT ENGINE — DQN BACKGROUND LEARNING"]
    for event in events:
        learning = event.get("learning") or {}
        validation = learning.get("validation") or {}
        lines.append(
            f"{event.get('asset')}: net PnL {event.get('net_return_pct')}% | "
            f"training {learning.get('status', 'UNKNOWN')} | "
            f"{learning.get('reason', '')}"
        )
        if validation:
            lines.append(
                f"Holdout reward {validation.get('mean_reward_pct')}% | "
                f"P05 {validation.get('p05_reward_pct')}% | "
                f"non-block {validation.get('non_block_action_rate')}"
            )
    lines.append(
        "DQN chỉ được promote khi vượt cổng kiểm định; đây không phải giao dịch và không đặt lệnh."
    )
    message = "\\n".join(lines)
    endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat_id in chat_ids:
        try:
            response = httpx.post(
                endpoint,
                json={"chat_id": chat_id, "text": message},
                timeout=10.0,
            )
            response.raise_for_status()
            payload = response.json()
            if not payload.get("ok"):
                raise RuntimeError(str(payload.get("description", "Telegram API error")))
        except Exception as exc:
            LOG.warning("Không gửi được DQN notification tới %s: %s", chat_id, exc)


class ContinuousForecastEngine:
    """Poll OKX continuously and forecast only after a new candle is closed."""

    def __init__(
        self,
        *,
        instruments: tuple[str, ...] = ALLOWED_INSTRUMENTS,
        bars: tuple[str, ...] = DEFAULT_BARS,
        poll_seconds: int = 30,
        simulations: int = 6000,
        history_limit: int = 3000,
        state_path: str | Path = DEFAULT_STATE_PATH,
        history_path: str | Path = DEFAULT_HISTORY_PATH,
        client: Any | None = None,
        forecast_fn: Callable[..., dict[str, Any]] | None = None,
        forecast_scoring_fn: Callable[..., dict[str, Any]] | None = None,
        score_interval_seconds: int = DEFAULT_SCORE_INTERVAL_SECONDS,
        dqn_monitor_fn: Callable[[], dict[str, Any]] | None = None,
        dqn_monitor_interval_seconds: int = DEFAULT_DQN_MONITOR_INTERVAL_SECONDS,
    ):
        if not instruments or set(instruments) - set(ALLOWED_INSTRUMENTS):
            raise ValueError("CONTINUOUS_ENGINE_INSTRUMENTS có cặp không được hỗ trợ.")
        if not bars or set(bars) - set(TIMEFRAME_SECONDS):
            raise ValueError("CONTINUOUS_ENGINE_BARS chỉ nhận 1H, 4H, 1D.")
        if not 10 <= poll_seconds <= 3600:
            raise ValueError("poll_seconds phải từ 10 đến 3600 giây.")
        if not 1000 <= simulations <= 50000:
            raise ValueError("simulations phải từ 1.000 đến 50.000.")
        if not 100 <= history_limit <= 100000:
            raise ValueError("history_limit phải từ 100 đến 100.000.")
        if not 60 <= score_interval_seconds <= 86400:
            raise ValueError("score_interval_seconds phải từ 60 đến 86400.")
        if not 60 <= dqn_monitor_interval_seconds <= 86400:
            raise ValueError("dqn_monitor_interval_seconds phải từ 60 đến 86400.")
        self.instruments = tuple(dict.fromkeys(item.upper() for item in instruments))
        self.bars = tuple(dict.fromkeys(item.upper() for item in bars))
        self.poll_seconds = poll_seconds
        self.simulations = simulations
        self.history_limit = history_limit
        self.score_interval_seconds = score_interval_seconds
        self.dqn_monitor_interval_seconds = dqn_monitor_interval_seconds
        self.state_path = Path(state_path)
        self.history_path = Path(history_path)
        self.client = client or OKXPublicClient(load_settings().base_url)
        self.forecast_fn = forecast_fn or forecast_asset
        self.forecast_scoring_fn = forecast_scoring_fn or evaluate_matured_forecasts
        self.dqn_monitor_fn = dqn_monitor_fn or check_positions_and_learn

    def run_cycle(self, *, now: datetime | None = None) -> dict[str, Any]:
        current = _parse_utc(now or _utc_now())
        state = load_state(self.state_path)
        state["status"] = "RUNNING"
        state["last_heartbeat_at"] = _iso(current)
        state["last_cycle_at"] = _iso(current)
        state["cycles"] = int(state.get("cycles", 0)) + 1
        successes = 0
        skipped = 0
        failures = 0
        errors: list[dict[str, str]] = []

        for instrument in self.instruments:
            for bar in self.bars:
                key = f"{instrument}|{bar}"
                if not _retry_is_due(state, key, current):
                    skipped += 1
                    continue
                try:
                    candidate_as_of = _latest_closed_candle_as_of(
                        self.client, instrument, bar
                    )
                    # Freshness is checked on EVERY poll, even when the candle
                    # cursor has not advanced. Otherwise a frozen OKX feed can
                    # masquerade indefinitely as "waiting for the next candle".
                    max_age = timedelta(
                        seconds=max(15 * 60, TIMEFRAME_SECONDS[bar] * 2)
                    )
                    age = current - candidate_as_of
                    if age > max_age:
                        raise StaleMarketDataError(
                            f"Nến {bar} gần nhất quá cũ ({age}). Feed bị đánh dấu stale."
                        )
                    if candidate_as_of > current + timedelta(minutes=2):
                        raise ContinuousEngineError(
                            "Timestamp nến đóng nằm trong tương lai; dữ liệu bị từ chối."
                        )

                    previous_as_of = (state.get("processed_as_of") or {}).get(key)
                    if previous_as_of and candidate_as_of <= _parse_utc(previous_as_of):
                        state.setdefault("feed_status", {})[key] = {
                            "status": "WAITING_FOR_NEXT_CLOSED_CANDLE",
                            "latest_closed_as_of": _iso(candidate_as_of),
                            "checked_at": _iso(current),
                            "data_age_seconds": max(0.0, age.total_seconds()),
                        }
                        skipped += 1
                        continue

                    LOG.info("Bắt đầu dự báo tự động: %s %s", instrument, bar)
                    report = self.forecast_fn(
                        instrument,
                        bar=bar,
                        history_limit=self.history_limit,
                        simulations=self.simulations,
                        include_prediction_markets=False,
                    )
                    report_as_of = _parse_utc(report["as_of"])
                    if report_as_of < candidate_as_of:
                        raise ContinuousEngineError(
                            "Dữ liệu trong forecast cũ hơn nến đã xác nhận ở bước kiểm tra; "
                            "giữ cursor để thử lại."
                        )
                    summary = summarize_forecast(report)
                    summary["as_of"] = _iso(report_as_of)
                    event_source = "|".join((
                        instrument,
                        bar,
                        summary["as_of"],
                    ))
                    event_id = hashlib.sha256(event_source.encode("utf-8")).hexdigest()[:24]
                    append_history({
                        "event_id": event_id,
                        "created_at": _iso(current),
                        **summary,
                    }, self.history_path)

                    state.setdefault("latest_forecasts", {})[key] = summary
                    state.setdefault("processed_as_of", {})[key] = summary["as_of"]
                    state.setdefault("feed_status", {})[key] = {
                        "status": "OK",
                        "latest_closed_as_of": summary["as_of"],
                        "checked_at": _iso(current),
                    }
                    _clear_retry(state, key)
                    state["last_success_at"] = _iso(current)
                    state["last_errors"] = errors[-20:]
                    save_state(state, self.state_path)
                    _telegram_notify(summary)
                    successes += 1
                    LOG.info(
                        "Đã cập nhật %s %s: %s | P(up,1D)=%.2f%%",
                        instrument,
                        bar,
                        summary["research_opinion"],
                        summary["probability_up_1d_pct"],
                    )
                except Exception as exc:
                    failures += 1
                    message = f"{type(exc).__name__}: {exc}"
                    errors.append({"key": key, "error": message})
                    _set_retry(state, key, current, message)
                    state.setdefault("feed_status", {})[key] = {
                        "status": (
                            "STALE_DATA_RETRY_SCHEDULED"
                            if isinstance(exc, StaleMarketDataError)
                            else "ERROR_RETRY_SCHEDULED"
                        ),
                        "checked_at": _iso(current),
                        "error": message[:1000],
                    }
                    state["last_errors"] = errors[-20:]
                    LOG.exception("Chu kỳ dự báo lỗi tại %s: %s", key, exc)
                    save_state(state, self.state_path)

        # Automatically score matured predictions in the background. This is
        # rate-limited independently from the 30-second market polling loop.
        last_scoring_attempt = state.get("last_forecast_scoring_attempt_at")
        scoring_due = True
        if last_scoring_attempt:
            try:
                scoring_due = (
                    current - _parse_utc(last_scoring_attempt)
                ).total_seconds() >= self.score_interval_seconds
            except (TypeError, ValueError):
                scoring_due = True
        if scoring_due:
            state["last_forecast_scoring_attempt_at"] = _iso(current)
            try:
                score_result = self.forecast_scoring_fn(now=current)
                state["last_forecast_scoring_success_at"] = _iso(current)
                state["forecast_score_snapshot"] = {
                    "total_predictions": score_result.get("total_predictions", 0),
                    "pending_predictions": score_result.get("pending_predictions", 0),
                    "scored_predictions": score_result.get("scored_predictions", 0),
                    "newly_scored": score_result.get("newly_scored", 0),
                    "groups": score_result.get("groups", []),
                }
                state.pop("forecast_scoring_error", None)
            except Exception as exc:
                state["forecast_scoring_error"] = (
                    f"{type(exc).__name__}: {exc}"
                )[:1000]
                LOG.exception("Không chấm được forecast đã đáo hạn; worker sẽ thử lại theo chu kỳ.")

        # DQN position supervision is a separate background task. It does not
        # depend on Telegram long polling and never submits an exchange order.
        last_dqn_attempt = state.get("last_dqn_monitor_attempt_at")
        dqn_due = True
        if last_dqn_attempt:
            try:
                dqn_due = (
                    current - _parse_utc(last_dqn_attempt)
                ).total_seconds() >= self.dqn_monitor_interval_seconds
            except (TypeError, ValueError):
                dqn_due = True
        if dqn_due:
            state["last_dqn_monitor_attempt_at"] = _iso(current)
            try:
                dqn_result = self.dqn_monitor_fn()
                state["last_dqn_monitor_success_at"] = _iso(current)
                state["dqn_monitor_snapshot"] = {
                    "checked_at_utc": dqn_result.get("checked_at_utc"),
                    "trigger_threshold_pct": dqn_result.get("trigger_threshold_pct"),
                    "reset_threshold_pct": dqn_result.get("reset_threshold_pct"),
                    "positions": dqn_result.get("positions", []),
                    "triggered_learning_events": dqn_result.get("triggered_learning_events", []),
                    "active_model_generation": dqn_result.get("active_model_generation"),
                    "active_model_source": dqn_result.get("active_model_source"),
                    "monitor_data_source": dqn_result.get("monitor_data_source"),
                }
                state.pop("dqn_monitor_error", None)
                _telegram_notify_dqn(dqn_result)
            except Exception as exc:
                state["dqn_monitor_error"] = (
                    f"{type(exc).__name__}: {exc}"
                )[:1000]
                LOG.exception("DQN background monitor failed; retry on next monitor interval.")

        state["last_heartbeat_at"] = _iso(_utc_now())
        state["last_cycle_result"] = {
            "successes": successes,
            "skipped": skipped,
            "failures": failures,
        }
        state["last_errors"] = errors[-20:]
        save_state(state, self.state_path)
        return {
            "cycle": state["cycles"],
            "successes": successes,
            "skipped": skipped,
            "failures": failures,
            "errors": errors,
            "state_path": str(self.state_path),
        }

    def run_forever(self, *, once: bool = False) -> None:
        lock_path = self.state_path.with_suffix(self.state_path.suffix + ".lock")
        with ProcessLock(lock_path):
            LOG.info(
                "Continuous Quant Engine started | instruments=%s | bars=%s | poll=%ss",
                ",".join(self.instruments),
                ",".join(self.bars),
                self.poll_seconds,
            )
            while True:
                cycle_started = time.monotonic()
                try:
                    result = self.run_cycle()
                    LOG.info(
                        "Cycle %s completed: success=%s skipped=%s failures=%s",
                        result["cycle"],
                        result["successes"],
                        result["skipped"],
                        result["failures"],
                    )
                except Exception:
                    LOG.exception("Lỗi cấp chu kỳ; tiến trình vẫn tiếp tục và sẽ thử lại.")
                if once:
                    return
                elapsed = time.monotonic() - cycle_started
                time.sleep(max(1.0, self.poll_seconds - elapsed))


def _csv_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    value = os.getenv(name)
    if not value:
        return default
    return tuple(item.strip().upper() for item in value.split(",") if item.strip())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Always-on OKX quant forecast worker (research only; no trading)."
    )
    parser.add_argument("--once", action="store_true", help="Run one polling cycle and exit.")
    parser.add_argument(
        "--poll-seconds",
        type=int,
        default=int(os.getenv("CONTINUOUS_ENGINE_POLL_SECONDS", "30")),
        help="Seconds between closed-candle checks (default: 30).",
    )
    parser.add_argument(
        "--bars",
        default=",".join(_csv_env("CONTINUOUS_ENGINE_BARS", DEFAULT_BARS)),
        help="Comma-separated prediction frames: 1H,4H,1D.",
    )
    parser.add_argument(
        "--instruments",
        default=",".join(_csv_env("CONTINUOUS_ENGINE_INSTRUMENTS", ALLOWED_INSTRUMENTS)),
        help="Comma-separated OKX instruments.",
    )
    parser.add_argument(
        "--simulations",
        type=int,
        default=int(os.getenv("CONTINUOUS_ENGINE_SIMULATIONS", "6000")),
    )
    parser.add_argument(
        "--history-limit",
        type=int,
        default=int(os.getenv("CONTINUOUS_ENGINE_HISTORY_LIMIT", "3000")),
    )
    parser.add_argument(
        "--score-interval-seconds",
        type=int,
        default=int(os.getenv(
            "CONTINUOUS_ENGINE_SCORE_INTERVAL_SECONDS",
            str(DEFAULT_SCORE_INTERVAL_SECONDS),
        )),
        help="Minimum interval between matured forecast scoring runs.",
    )
    parser.add_argument(
        "--dqn-monitor-interval-seconds",
        type=int,
        default=int(os.getenv(
            "CONTINUOUS_ENGINE_DQN_MONITOR_INTERVAL_SECONDS",
            str(DEFAULT_DQN_MONITOR_INTERVAL_SECONDS),
        )),
        help="Minimum interval between manual-ledger DQN position checks.",
    )
    parser.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    parser.add_argument("--history", default=str(DEFAULT_HISTORY_PATH))
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    args = parse_args(argv)
    instruments = tuple(item.strip().upper() for item in args.instruments.split(",") if item.strip())
    bars = tuple(item.strip().upper() for item in args.bars.split(",") if item.strip())
    engine = ContinuousForecastEngine(
        instruments=instruments,
        bars=bars,
        poll_seconds=args.poll_seconds,
        simulations=args.simulations,
        history_limit=args.history_limit,
        score_interval_seconds=args.score_interval_seconds,
        dqn_monitor_interval_seconds=args.dqn_monitor_interval_seconds,
        state_path=args.state,
        history_path=args.history,
    )

    stopping = {"requested": False}

    def request_stop(signum: int, frame: Any) -> None:
        stopping["requested"] = True
        LOG.info("Nhận tín hiệu dừng (%s); hoàn tất chu kỳ hiện tại rồi thoát.", signum)

    for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
        if sig is not None:
            try:
                signal.signal(sig, request_stop)
            except (ValueError, OSError):
                pass

    if args.once:
        engine.run_forever(once=True)
        return

    lock_path = engine.state_path.with_suffix(engine.state_path.suffix + ".lock")
    with ProcessLock(lock_path):
        state = load_state(engine.state_path)
        state["status"] = "RUNNING"
        state["worker_started_at"] = _iso(_utc_now())
        state.pop("stopped_at", None)
        save_state(state, engine.state_path)
        LOG.info(
            "Continuous Quant Engine running | instruments=%s | bars=%s | poll=%ss",
            ",".join(engine.instruments),
            ",".join(engine.bars),
            engine.poll_seconds,
        )
        try:
            while not stopping["requested"]:
                cycle_started = time.monotonic()
                try:
                    result = engine.run_cycle()
                    LOG.info(
                        "Cycle %s: success=%s skipped=%s failures=%s",
                        result["cycle"],
                        result["successes"],
                        result["skipped"],
                        result["failures"],
                    )
                except Exception:
                    LOG.exception("Lỗi cấp chu kỳ; tiến trình vẫn tiếp tục.")
                if stopping["requested"]:
                    break
                elapsed = time.monotonic() - cycle_started
                time.sleep(max(1.0, engine.poll_seconds - elapsed))
        finally:
            try:
                state = load_state(engine.state_path)
                state["status"] = "STOPPED"
                state["stopped_at"] = _iso(_utc_now())
                state["last_heartbeat_at"] = state["stopped_at"]
                save_state(state, engine.state_path)
            except Exception:
                LOG.exception("Không thể ghi trạng thái STOPPED khi thoát.")


if __name__ == "__main__":
    main()
