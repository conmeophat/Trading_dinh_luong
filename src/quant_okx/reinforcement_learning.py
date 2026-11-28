"""Drawdown-triggered deep DQN learning with challenger-versus-champion gates.

Training uses public OKX OHLCV only and spans multiple market regimes. The
manual portfolio ledger is consulted solely to detect a net loss threshold;
private balances and position details are never published with model weights.
The policy only gates future research entries and cannot place orders or exits.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

from . import _rust_engine
from .config import ALLOWED_INSTRUMENTS, load_settings
from .okx_client import OKXPublicClient
from .portfolio_store import ASSETS, PortfolioStore

LOG = logging.getLogger("quant_okx.reinforcement")
LOSS_TRIGGER_PCT = -10.0
LOSS_RESET_PCT = -8.0
MIN_EPISODES = 300
MIN_POLICY_CANDLES = 180
HIDDEN_RUST_EPOCHS = 40
FEATURE_NAMES = [
    "market_drawdown_48h_from_recent_peak_scaled",
    "market_drawdown_168h_from_recent_peak_scaled",
    "return_1h_pct",
    "return_4h_pct",
    "return_24h_pct",
    "return_168h_pct",
    "realized_volatility_24h_scaled",
    "realized_volatility_168h_scaled",
    "trend_vs_ema20h_pct",
    "trend_vs_ema120h_pct",
    "ema20h_vs_ema120h_spread_pct",
    "volume_ratio_24h_deviation",
    "average_range_14h_pct",
    "rsi14_centered",
    "macd_histogram_pct",
    "range_position_24h",
]
ACTION_NAMES = [
    "BLOCK_NEW_ENTRY",
    "ALLOW_SMALL_RESEARCH_ENTRY",
    "WAIT_FOR_CONFIRMATION",
]
DEFAULT_GITHUB_REPO = "conmeophat/Trading_dinh_luong"
DEFAULT_GITHUB_MODEL_PATH = "models/reinforcement/active.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Không đọc được trạng thái học tăng cường: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError("Tệp trạng thái học tăng cường không phải JSON object.")
    return value


def _position_key(asset: str, quantity: str, average_entry: str) -> str:
    material = f"{asset}|{quantity}|{average_entry}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:24]


def _feature_matrix(frame: pd.DataFrame) -> np.ndarray:
    """Build 16 causal multi-horizon features from closed 1H OHLCV bars."""
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    high = pd.to_numeric(frame["high"], errors="coerce").astype(float)
    low = pd.to_numeric(frame["low"], errors="coerce").astype(float)
    volume = (
        pd.to_numeric(frame["volume"], errors="coerce").astype(float)
        if "volume" in frame else pd.Series(np.ones(len(frame)), index=frame.index)
    )
    safe_close = close.clip(lower=1e-12)
    log_return = np.log(safe_close / safe_close.shift(1)).replace([np.inf, -np.inf], np.nan).fillna(0.0)

    ema20 = close.ewm(span=20, adjust=False, min_periods=20).mean()
    ema120 = close.ewm(span=120, adjust=False, min_periods=60).mean()
    volume_mean24 = volume.rolling(24, min_periods=6).mean()
    volatility24 = log_return.rolling(24, min_periods=12).std(ddof=1).fillna(0.0)
    volatility168 = log_return.rolling(168, min_periods=48).std(ddof=1).fillna(0.0)

    range_pct = ((high - low) / safe_close * 100.0).replace([np.inf, -np.inf], np.nan)
    average_range14 = range_pct.rolling(14, min_periods=1).mean().fillna(0.0)

    change = close.diff().fillna(0.0)
    average_gain = change.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    average_loss = (-change.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    relative_strength = average_gain / (average_loss + 1e-12)
    rsi14 = 100.0 - (100.0 / (1.0 + relative_strength))

    ema12 = close.ewm(span=12, adjust=False, min_periods=12).mean()
    ema26 = close.ewm(span=26, adjust=False, min_periods=26).mean()
    macd_line = ema12 - ema26
    macd_signal = macd_line.ewm(span=9, adjust=False, min_periods=9).mean()
    macd_histogram_pct = (macd_line - macd_signal) / safe_close * 100.0

    high48 = high.rolling(48, min_periods=1).max()
    high168 = high.rolling(168, min_periods=1).max()
    high24 = high.rolling(24, min_periods=1).max()
    low24 = low.rolling(24, min_periods=1).min()
    range24 = (high24 - low24).clip(lower=1e-12)

    def past_return(bars: int) -> np.ndarray:
        prior = safe_close.shift(bars)
        values = np.log(safe_close / prior) * 100.0
        return values.replace([np.inf, -np.inf], np.nan).fillna(0.0).to_numpy(dtype=np.float64)

    drawdown48 = (safe_close / high48.clip(lower=1e-12) - 1.0) * 10.0
    drawdown168 = (safe_close / high168.clip(lower=1e-12) - 1.0) * 10.0
    trend20 = (safe_close / ema20.clip(lower=1e-12) - 1.0) * 100.0
    trend120 = (safe_close / ema120.clip(lower=1e-12) - 1.0) * 100.0
    ema_spread = (ema20 / ema120.clip(lower=1e-12) - 1.0) * 100.0
    volume_deviation = volume / volume_mean24.clip(lower=1e-12) - 1.0
    rsi_centered = (rsi14 - 50.0) / 50.0
    range_position = 2.0 * (safe_close - low24) / range24 - 1.0

    columns = [
        drawdown48,
        drawdown168,
        pd.Series(past_return(1), index=frame.index),
        pd.Series(past_return(4), index=frame.index),
        pd.Series(past_return(24), index=frame.index),
        pd.Series(past_return(168), index=frame.index),
        volatility24 * 100.0,
        volatility168 * 100.0,
        trend20,
        trend120,
        ema_spread,
        volume_deviation,
        average_range14,
        rsi_centered,
        macd_histogram_pct,
        range_position,
    ]
    matrix = np.column_stack([
        pd.to_numeric(column, errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0).to_numpy(dtype=np.float64)
        for column in columns
    ])
    return np.clip(np.nan_to_num(matrix, nan=0.0, posinf=0.0, neginf=0.0), -10.0, 10.0)

def _net_return_pct(entry: float, exit_price: float, fee_rate: float) -> float:
    return ((exit_price * (1.0 - fee_rate)) / (entry * (1.0 + fee_rate)) - 1.0) * 100.0


def _make_episodes(
    candles_by_asset: dict[str, pd.DataFrame],
    fee_rate: float,
) -> list[dict[str, Any]]:
    episodes: list[dict[str, Any]] = []
    horizon = 6
    wait_bars = 3
    for asset, frame in candles_by_asset.items():
        if len(frame) < 180:
            continue
        close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=np.float64)
        low = pd.to_numeric(frame["low"], errors="coerce").to_numpy(dtype=np.float64)
        features = _feature_matrix(frame)
        timestamps = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
        for index in range(168, len(frame) - horizon - 1, 3):
            # Train across bull, bear, range and volatility regimes. A real
            # portfolio loss triggers a refresh, but must not bias all training
            # examples toward drawdowns only. Training and live state semantics
            # remain identical: market OHLCV features only.
            state = features[index].copy()
            next_index = min(index + horizon, len(frame) - 1)
            next_state = features[next_index].copy()
            entry = float(close[index])
            exit_now = float(close[index + horizon])
            adverse_now = max(0.0, (1.0 - float(np.min(low[index + 1:index + horizon + 1])) / entry) * 100.0)
            allow_reward = _net_return_pct(entry, exit_now, fee_rate) - 0.35 * adverse_now
            allow_reward = float(np.clip(allow_reward, -20.0, 20.0))

            wait_entry_index = index + wait_bars
            wait_exit_index = index + horizon
            wait_confirmed = close[wait_entry_index] > close[index]
            if wait_confirmed:
                wait_entry = float(close[wait_entry_index])
                wait_exit = float(close[wait_exit_index])
                adverse_wait = max(
                    0.0,
                    (1.0 - float(np.min(low[wait_entry_index + 1:wait_exit_index + 1])) / wait_entry) * 100.0,
                )
                wait_reward = _net_return_pct(wait_entry, wait_exit, fee_rate) - 0.25 * adverse_wait
            else:
                wait_reward = -0.05
            wait_reward = float(np.clip(wait_reward, -20.0, 20.0))

            timestamp = timestamps.iloc[index]
            episodes.append({
                "asset": asset,
                "timestamp": timestamp.isoformat() if pd.notna(timestamp) else str(index),
                "state": state.tolist(),
                "next_state": next_state.tolist(),
                "done": next_index + horizon >= len(frame) - 1,
                "rewards": [0.0, allow_reward, wait_reward],
            })
    episodes.sort(key=lambda item: item["timestamp"])
    return episodes


def _rust_experiences(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for episode in episodes:
        for action, reward in enumerate(episode["rewards"]):
            result.append({
                "state": episode["state"],
                "action": action,
                "reward": reward,
                "next_state": episode["next_state"],
                "done": bool(episode.get("done", False)),
            })
    return result



def _policy_rollout(
    model: dict[str, Any],
    episodes: list[dict[str, Any]],
) -> tuple[np.ndarray, np.ndarray]:
    rewards: list[float] = []
    actions: list[int] = []
    for episode in episodes:
        payload = {"model": model, "state": episode["state"]}
        prediction = json.loads(_rust_engine.predict_reinforcement_json(
            json.dumps(payload, separators=(",", ":"), allow_nan=False)
        ))
        action = int(prediction["action_index"])
        actions.append(action)
        rewards.append(float(episode["rewards"][action]))
    return np.asarray(rewards, dtype=np.float64), np.asarray(actions, dtype=np.int64)


def _evaluate_model(model: dict[str, Any], episodes: list[dict[str, Any]]) -> dict[str, Any]:
    values, action_values = _policy_rollout(model, episodes)
    non_block = float(np.mean(action_values != 0)) if len(action_values) else 0.0
    return {
        "episodes": len(episodes),
        "mean_reward_pct": round(float(np.mean(values)), 6) if len(values) else None,
        "p05_reward_pct": round(float(np.quantile(values, 0.05)), 6) if len(values) else None,
        "positive_reward_rate": round(float(np.mean(values > 0.0)), 6) if len(values) else None,
        "non_block_action_rate": round(non_block, 6),
        "action_counts": {
            ACTION_NAMES[index]: int(np.count_nonzero(action_values == index))
            for index in range(len(ACTION_NAMES))
        },
        "baseline_block_reward_pct": 0.0,
    }


def _paired_bootstrap_lower_bound(
    candidate_rewards: np.ndarray,
    champion_rewards: np.ndarray,
    *,
    draws: int = 1000,
    block_size: int = 12,
    seed: int = 20261128,
) -> float | None:
    """One-sided 95% lower bound using circular blocks, not IID rows.

    Historical episodes overlap in time. Resampling short contiguous blocks
    reduces the false precision caused by treating adjacent market samples
    as independent observations.
    """
    if len(candidate_rewards) != len(champion_rewards) or len(candidate_rewards) < 30:
        return None
    differences = np.asarray(candidate_rewards - champion_rewards, dtype=np.float64)
    if not np.isfinite(differences).all():
        return None
    block = min(max(1, block_size), len(differences))
    blocks_per_draw = int(np.ceil(len(differences) / block))
    offsets = np.arange(block, dtype=np.int64)
    rng = np.random.default_rng(seed)
    means = np.empty(draws, dtype=np.float64)
    for index in range(draws):
        starts = rng.integers(0, len(differences), size=blocks_per_draw)
        sampled_indices = np.concatenate([
            (start + offsets) % len(differences) for start in starts
        ])[:len(differences)]
        means[index] = float(np.mean(differences[sampled_indices]))
    return float(np.quantile(means, 0.05))


def _promote_validation(metrics: dict[str, Any]) -> tuple[bool, str]:
    if metrics["episodes"] < 50:
        return False, "VALIDATION_SAMPLE_TOO_SMALL"
    mean_reward = metrics["mean_reward_pct"]
    p05_reward = metrics["p05_reward_pct"]
    non_block_rate = metrics["non_block_action_rate"]
    if mean_reward is None or mean_reward < 0.05:
        return False, "POLICY_DID_NOT_BEAT_BLOCK_NEW_ENTRY_BASELINE"
    if p05_reward is None or p05_reward < -4.0:
        return False, "TAIL_LOSS_LIMIT_FAILED"
    if non_block_rate < 0.05:
        return False, "POLICY_HAS_NO_VALIDATED_ENTRY_COVERAGE"
    if "incremental_mean_reward_pct" in metrics:
        incremental = metrics.get("incremental_mean_reward_pct")
        lower_bound = metrics.get("incremental_reward_ci95_lower_pct")
        if incremental is None or incremental < 0.02:
            return False, "CHALLENGER_DID_NOT_IMPROVE_ENOUGH_VS_CHAMPION"
        if lower_bound is None or lower_bound <= 0.0:
            return False, "CHALLENGER_IMPROVEMENT_NOT_STATISTICALLY_SUPPORTED"
    return True, "WALK_FORWARD_AND_CHAMPION_COMPARISON_PASSED"


def _publish_model_to_github(document: dict[str, Any]) -> str:
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repository = os.getenv("GITHUB_REPOSITORY", DEFAULT_GITHUB_REPO).strip()
    path = os.getenv("RL_GITHUB_MODEL_PATH", DEFAULT_GITHUB_MODEL_PATH).strip().strip("/")
    if not token:
        return "LOCAL_MODEL_ACTIVE_GITHUB_TOKEN_NOT_CONFIGURED"
    if "/" not in repository or not path:
        return "GITHUB_PUBLISH_CONFIGURATION_INVALID"

    url = f"https://api.github.com/repos/{repository}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    raw = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    payload: dict[str, Any] = {
        "message": f"Promote validated DQN model generation {document['model']['generation']}",
        "content": base64.b64encode(raw).decode("ascii"),
        "branch": "main",
    }
    try:
        with httpx.Client(timeout=20.0, headers=headers) as client:
            current = client.get(url)
            if current.status_code == 200:
                payload["sha"] = current.json().get("sha")
            elif current.status_code != 404:
                return f"GITHUB_READ_FAILED_{current.status_code}"
            response = client.put(url, json=payload)
            if response.status_code not in {200, 201}:
                LOG.error("GitHub RL model publish failed with HTTP %s", response.status_code)
                return f"GITHUB_PUBLISH_FAILED_{response.status_code}"
        return "GITHUB_MODEL_PUBLISHED"
    except httpx.HTTPError as exc:
        LOG.warning("GitHub RL publish request failed: %s", exc)
        return "GITHUB_PUBLISH_NETWORK_ERROR"


def repository_model_path() -> Path:
    """Resolve the checkpoint committed by the bot into the current checkout."""
    return Path(__file__).resolve().parents[2] / "models" / "reinforcement" / "active.json"


def has_active_model(local_path: str | Path) -> bool:
    selected = Path(local_path)
    return selected.exists() or repository_model_path().exists()


def _load_active_model(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        model = document.get("model")
        if not isinstance(model, dict):
            return None
        if model.get("schema_version") != 2:
            LOG.warning("Ignoring legacy or incompatible DQN checkpoint; a v2 model is required.")
            return None
        if model.get("action_names") != ACTION_NAMES:
            LOG.warning("Ignoring DQN checkpoint with an incompatible action set.")
            return None
        return model
    except (OSError, json.JSONDecodeError):
        LOG.exception("Could not load local DQN model")
        return None


def _train_and_promote(
    client: OKXPublicClient,
    *,
    model_path: Path,
    fee_rate: float,
) -> dict[str, Any]:
    candles_by_asset: dict[str, pd.DataFrame] = {}
    data_errors: dict[str, str] = {}
    for instrument in ALLOWED_INSTRUMENTS:
        asset = instrument.split("-", 1)[0]
        try:
            candles = client.get_history_candles(
                instrument, "1H", limit=5000, closed_only=True
            )
            if len(candles) >= 300:
                candles_by_asset[asset] = candles
            else:
                data_errors[asset] = f"Chỉ có {len(candles)} nến 1H."
        except Exception as exc:
            data_errors[asset] = str(exc)

    episodes = _make_episodes(candles_by_asset, fee_rate)
    if len(episodes) < MIN_EPISODES:
        return {
            "status": "NOT_PROMOTED_INSUFFICIENT_HISTORY",
            "episodes": len(episodes),
            "minimum_episodes": MIN_EPISODES,
            "data_errors": data_errors,
        }

    split = int(len(episodes) * 0.80)
    split = min(max(split, 180), len(episodes) - 50)
    validation_start = pd.Timestamp(episodes[split]["timestamp"])
    # Remove a six-hour embargo between train and validation so no training
    # reward horizon can overlap the first validation decision.
    training_cutoff = validation_start - pd.Timedelta(hours=6)
    training_episodes = [
        episode for episode in episodes
        if pd.Timestamp(episode["timestamp"]) < training_cutoff
    ]
    validation_episodes = [
        episode for episode in episodes
        if pd.Timestamp(episode["timestamp"]) >= validation_start
    ]
    if len(training_episodes) < 180 or len(validation_episodes) < 50:
        return {
            "status": "NOT_PROMOTED_INSUFFICIENT_WALK_FORWARD_DATA",
            "episodes": len(episodes),
            "training_episodes": len(training_episodes),
            "validation_episodes": len(validation_episodes),
            "data_errors": data_errors,
        }
    training_samples = _rust_experiences(training_episodes)
    if len(training_samples) < 100:
        return {
            "status": "NOT_PROMOTED_INSUFFICIENT_TRAINING_SAMPLES",
            "episodes": len(episodes),
            "training_episodes": len(training_episodes),
            "validation_episodes": len(validation_episodes),
            "training_experiences": len(training_samples),
            "data_errors": data_errors,
        }
    existing_model = _load_active_model(model_path)
    if existing_model is None:
        existing_model = _load_active_model(repository_model_path())
    train_payload = {
        "experiences": training_samples,
        "epochs": HIDDEN_RUST_EPOCHS,
        "seed": 20261128 + len(episodes),
        "initial_model": existing_model,
    }
    trained = json.loads(_rust_engine.train_reinforcement_model_json(
        json.dumps(train_payload, separators=(",", ":"), allow_nan=False)
    ))
    candidate_model = trained["model"]
    validation = _evaluate_model(candidate_model, validation_episodes)
    if existing_model is not None:
        candidate_rewards, _ = _policy_rollout(candidate_model, validation_episodes)
        champion_rewards, champion_actions = _policy_rollout(existing_model, validation_episodes)
        paired_difference = candidate_rewards - champion_rewards
        validation["champion_mean_reward_pct"] = round(float(np.mean(champion_rewards)), 6)
        validation["incremental_mean_reward_pct"] = round(float(np.mean(paired_difference)), 6)
        lower_bound = _paired_bootstrap_lower_bound(candidate_rewards, champion_rewards)
        validation["incremental_reward_ci95_lower_pct"] = (
            round(lower_bound, 6) if lower_bound is not None else None
        )
        validation["champion_action_counts"] = {
            ACTION_NAMES[index]: int(np.count_nonzero(champion_actions == index))
            for index in range(len(ACTION_NAMES))
        }
    promoted, reason = _promote_validation(validation)

    result: dict[str, Any] = {
        "status": "PROMOTED" if promoted else "NOT_PROMOTED_VALIDATION_FAILED",
        "reason": reason,
        "algorithm": "native_rust_dueling_double_dqn_per_v2",
        "training": trained["stats"],
        "validation": validation,
        "validation_policy": {
            "holdout_fraction": 0.20,
            "embargo_hours_between_train_and_validation": 6,
            "minimum_mean_reward_pct": 0.05,
            "minimum_p05_reward_pct": -4.0,
            "minimum_non_block_action_rate": 0.05,
            "minimum_incremental_vs_champion_pct": 0.02,
            "champion_comparison_ci95_lower_bound_must_exceed_pct": 0.0,
        },
        "market_data": {
            "source": "OKX public Spot 1H OHLCV",
            "assets_used": sorted(candles_by_asset),
            "candle_counts": {asset: len(frame) for asset, frame in candles_by_asset.items()},
            "episodes": len(episodes),
            "data_errors": data_errors,
        },
    }
    if not promoted:
        return result

    document = {
        "schema_version": 2,
        "model": candidate_model,
        "algorithm": "native_rust_dueling_double_dqn_per_v2",
        "feature_names": FEATURE_NAMES,
        "action_names": ACTION_NAMES,
        "trained_at_utc": _utc_now(),
        "training_source": "public_okx_ohlcv_only",
        "training_metrics": trained["stats"],
        "walk_forward_validation": validation,
        "promotion_reason": reason,
        "safety": {
            "research_only": True,
            "can_place_orders": False,
            "can_close_positions": False,
            "can_override_min_net_profit_sell_gate": False,
        },
    }
    _atomic_json(model_path, document)
    result["github_sync"] = _publish_model_to_github(document)
    return result


def infer_active_policy(
    candles: pd.DataFrame,
    *,
    model_path: str | Path,
    position_net_return_pct: float | None = None,
) -> dict[str, Any]:
    """Use a promoted DQN checkpoint as a research-only new-entry gate."""
    selected_path = Path(model_path)
    repository_path = repository_model_path()
    active_model = _load_active_model(selected_path)
    if active_model is None and repository_path != selected_path:
        active_model = _load_active_model(repository_path)
        if active_model is not None:
            selected_path = repository_path
    if active_model is None:
        any_checkpoint_exists = selected_path.exists() or repository_path.exists()
        if not any_checkpoint_exists:
            return {"status": "NOT_TRAINED", "action": "NO_LEARNED_GATE"}
        return {
            "status": "INVALID_MODEL_FAIL_CLOSED",
            "action": "BLOCK_NEW_ENTRY",
            "reason": "Không tìm được checkpoint DQN v2 hợp lệ; khóa mua mới cho đến khi có mô hình tương thích.",
        }
    if len(candles) < MIN_POLICY_CANDLES:
        return {
            "status": "INSUFFICIENT_POLICY_CANDLES",
            "action": "BLOCK_NEW_ENTRY",
            "reason": "Cần tối thiểu 180 nến 1H để có đủ lịch sử cho đặc trưng 168 giờ của DQN.",
        }

    features = _feature_matrix(candles)
    if len(features) == 0:
        return {"status": "UNAVAILABLE", "action": "BLOCK_NEW_ENTRY"}
    # The DQN sees the same market-only features used in its training data.
    # The held-position PNL is a separate hard safety gate below.
    state = features[-1].copy()
    prediction = json.loads(_rust_engine.predict_reinforcement_json(
        json.dumps(
            {"model": active_model, "state": state.tolist()},
            separators=(",", ":"),
            allow_nan=False,
        )
    ))
    action = str(prediction["action"])
    if position_net_return_pct is not None and position_net_return_pct <= LOSS_TRIGGER_PCT:
        return {
            "status": "HARD_BLOCK_DURING_DEEP_LOSS",
            "action": "BLOCK_NEW_ENTRY",
            "model_action_before_safety_gate": action,
            "model_generation": prediction["model_generation"],
            "q_values": prediction["q_values"],
            "position_net_return_pct": round(position_net_return_pct, 4),
            "reason": "Vị thế đang lỗ ròng từ 10% trở lên; khóa mọi phân bổ mua/DCA mới cho tài sản này.",
        }
    return {
        "status": "ACTIVE",
        "action": action,
        "model_generation": prediction["model_generation"],
        "q_values": prediction["q_values"],
        "position_net_return_pct": (
            round(position_net_return_pct, 4)
            if position_net_return_pct is not None else None
        ),
        "reason": "DQN chỉ lọc cơ hội mua nghiên cứu mới; không tự gửi lệnh.",
    }


def check_positions_and_learn(
    store: PortfolioStore | None = None,
    *,
    client: OKXPublicClient | None = None,
) -> dict[str, Any]:
    """Detect manual-ledger holdings beyond -10% net loss and launch DQN learning."""
    settings = load_settings()
    ledger = store or PortfolioStore()
    market = client or OKXPublicClient(settings.base_url)
    data_dir = ledger.path.parent
    state_path = data_dir / "reinforcement_learning_state.json"
    model_path = data_dir / "reinforcement_model.json"
    state = _load_json(state_path, {"schema_version": 1, "positions": {}})
    positions_state = state.setdefault("positions", {})
    reports: list[dict[str, Any]] = []
    triggered: list[dict[str, Any]] = []
    shared_learning_result: dict[str, Any] | None = None

    portfolio = ledger.get_state()
    for asset in ASSETS:
        holding = portfolio["balances"].get(asset, {})
        quantity = str(holding.get("quantity", "0"))
        average_entry = str(holding.get("average_entry_price_usdt", "0"))
        try:
            qty = float(quantity)
            entry = float(average_entry)
        except (TypeError, ValueError):
            continue
        if qty <= 0 or entry <= 0:
            positions_state.pop(asset, None)
            continue

        instrument = f"{asset}-USDT"
        try:
            current_price = market.get_last_price(instrument)
        except Exception as exc:
            reports.append({"asset": asset, "status": "PRICE_UNAVAILABLE", "error": str(exc)})
            continue

        net_return = _net_return_pct(entry, current_price, settings.fee_rate)
        fingerprint = _position_key(asset, quantity, average_entry)
        previous = positions_state.get(asset, {})
        if not isinstance(previous, dict) or previous.get("position_key") != fingerprint:
            previous = {
                "position_key": fingerprint,
                "last_attempt_at": None,
                "promoted": False,
                "last_status": "MONITORING",
            }
        if net_return > LOSS_RESET_PCT:
            previous["promoted"] = False
            previous["last_attempt_at"] = None
            previous["last_status"] = "MONITORING"
            previous["recovered_above_reset_level"] = True
            positions_state[asset] = previous
            reports.append({
                "asset": asset,
                "status": "MONITORING",
                "net_return_pct": round(net_return, 3),
            })
            continue

        if net_return <= LOSS_TRIGGER_PCT:
            already_promoted = bool(previous.get("promoted"))
            last_attempt = previous.get("last_attempt_at")
            retry_due = True
            if last_attempt:
                try:
                    elapsed = (
                        datetime.now(timezone.utc) -
                        datetime.fromisoformat(last_attempt.replace("Z", "+00:00"))
                    ).total_seconds()
                    retry_due = elapsed >= 6 * 60 * 60
                except (ValueError, TypeError):
                    retry_due = True

            if already_promoted:
                reports.append({
                    "asset": asset,
                    "status": "MODEL_ALREADY_PROMOTED_FOR_THIS_POSITION",
                    "net_return_pct": round(net_return, 3),
                })
                positions_state[asset] = previous
                continue
            if not retry_due:
                reports.append({
                    "asset": asset,
                    "status": "LEARNING_RETRY_COOLDOWN",
                    "net_return_pct": round(net_return, 3),
                })
                positions_state[asset] = previous
                continue

            previous["last_attempt_at"] = _utc_now()
            previous["last_status"] = "TRAINING"
            positions_state[asset] = previous
            _atomic_json(state_path, state)
            if shared_learning_result is None:
                shared_learning_result = _train_and_promote(
                    market, model_path=model_path, fee_rate=settings.fee_rate
                )
            learning = dict(shared_learning_result)
            if len(triggered) > 0:
                learning["shared_training_cycle"] = True
            previous["last_status"] = learning["status"]
            previous["promoted"] = learning["status"] == "PROMOTED"
            previous["last_training_at"] = _utc_now()
            previous["last_reason"] = learning.get("reason", learning["status"])
            positions_state[asset] = previous
            triggered.append({
                "asset": asset,
                "net_return_pct": round(net_return, 3),
                "current_price": current_price,
                "learning": learning,
            })
            reports.append({
                "asset": asset,
                "status": learning["status"],
                "net_return_pct": round(net_return, 3),
            })
        else:
            reports.append({
                "asset": asset,
                "status": "LOSS_TRIGGER_NOT_REACHED",
                "net_return_pct": round(net_return, 3),
            })
        positions_state[asset] = previous

    state["last_checked_at"] = _utc_now()
    _atomic_json(state_path, state)
    active_document = _load_active_model(model_path)
    active_model_source = "local"
    if active_document is None:
        active_document = _load_active_model(repository_model_path())
        active_model_source = "github_checkout"
    return {
        "checked_at_utc": state["last_checked_at"],
        "trigger_threshold_pct": LOSS_TRIGGER_PCT,
        "reset_threshold_pct": LOSS_RESET_PCT,
        "positions": reports,
        "triggered_learning_events": triggered,
        "local_model_path": str(model_path),
        "active_model_generation": (
            active_document.get("generation") if active_document else None
        ),
        "active_model_source": active_model_source if active_document else "none",
        "monitor_data_source": "manual_portfolio_ledger_plus_public_OKX_ticker",
        "warning": (
            "Sổ vị thế là dữ liệu người dùng đã nhập/đối soát; chưa có private OKX account sync. "
            "Mô hình chỉ ảnh hưởng khuyến nghị nghiên cứu cho lệnh mua mới, không sửa lệnh đang mở."
        ),
    }


def format_learning_status(report: dict[str, Any]) -> str:
    lines = [
        "🧠 REINFORCEMENT LEARNING — GIÁM SÁT VỊ THẾ",
        f"Ngưỡng kích hoạt: PNL ròng <= {report.get('trigger_threshold_pct', LOSS_TRIGGER_PCT):.1f}%",
        f"Ngưỡng đặt lại: PNL ròng > {report.get('reset_threshold_pct', LOSS_RESET_PCT):.1f}%",
        f"DQN đang hoạt động: generation {report.get('active_model_generation', 'chưa có')} "
        f"| nguồn {report.get('active_model_source', 'none')}",
        "",
    ]
    positions = report.get("positions", [])
    if not positions:
        lines.append("Chưa có vị thế BTC/ETH/SOL trong sổ tài sản để giám sát.")
    for item in positions:
        lines.append(
            f"{item.get('asset')}: {item.get('status')} | PNL ròng {item.get('net_return_pct', 'N/A')}%"
        )
    for event in report.get("triggered_learning_events", []):
        learning = event.get("learning", {})
        lines.extend([
            "",
            f"⚠️ {event.get('asset')} đã vượt ngưỡng lỗ 10% ({event.get('net_return_pct')}%).",
            f"Huấn luyện: {learning.get('status')} | {learning.get('reason', '')}",
        ])
        validation = learning.get("validation", {})
        if validation:
            lines.append(
                f"Holdout reward: {validation.get('mean_reward_pct')}% | "
                f"P05: {validation.get('p05_reward_pct')}% | "
                f"Tỷ lệ hành động không block: {validation.get('non_block_action_rate')}"
            )
        if learning.get("github_sync"):
            lines.append(f"GitHub: {learning['github_sync']}")
    lines.extend([
        "",
        "Policy chỉ ảnh hưởng nghiên cứu vào lệnh mới. Không tự DCA, không tự bán và không sửa ngưỡng bán ròng +1,5%.",
        "Giá/vị thế lấy từ sổ thủ công và ticker công khai OKX; chưa phải đồng bộ tài khoản OKX riêng tư.",
    ])
    return "\n".join(lines)
