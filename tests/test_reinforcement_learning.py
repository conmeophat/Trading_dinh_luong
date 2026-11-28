from __future__ import annotations

import json

import numpy as np
import pandas as pd

from quant_okx import _rust_engine
from quant_okx.portfolio_store import PortfolioStore
from quant_okx import reinforcement_learning as rl


class FakeTickerClient:
    def __init__(self, price: float):
        self.price = price

    def get_last_price(self, instrument: str) -> float:
        return self.price


def market_frame(count: int = 600) -> pd.DataFrame:
    index = np.arange(count, dtype=np.float64)
    close = 100.0 * np.exp(-0.0010 * index + 0.05 * np.sin(index / 25.0))
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=count, freq="h", tz="UTC"),
        "open": close * 0.999,
        "high": close * 1.003,
        "low": close * 0.997,
        "close": close,
        "volume": 1000.0 + 150.0 * np.sin(index / 7.0),
    })


def trained_model() -> dict:
    samples = []
    for index in range(120):
        state = [-1.0, -0.6, 0.1, -0.2, 0.3, -0.5, 0.4, 0.2, 0.1, -0.1, 0.2, 0.3, 0.4, -0.2, 0.1, 0.5]
        next_state = [-0.9, -0.5, 0.2, -0.1, 0.4, -0.4, 0.3, 0.1, 0.2, 0.0, 0.3, 0.2, 0.2, -0.1, 0.2, 0.4]
        for action, reward in ((0, 0.0), (1, 0.5), (2, 0.1)):
            samples.append({
                "state": state,
                "action": action,
                "reward": reward,
                "next_state": next_state,
                "done": False,
            })
    result = json.loads(_rust_engine.train_reinforcement_model_json(json.dumps({
        "experiences": samples,
        "epochs": 10,
        "seed": 19,
        "initial_model": None,
    })))
    return result["model"]


def test_feature_matrix_is_bounded_finite_and_has_sixteen_multi_horizon_features():
    features = rl._feature_matrix(market_frame())
    assert features.shape == (600, 16)
    assert np.isfinite(features).all()
    assert np.max(np.abs(features)) <= 10.0



def test_market_features_are_causal_and_do_not_read_future_candles():
    frame = market_frame(600)
    baseline = rl._feature_matrix(frame)

    changed_future = frame.copy()
    changed_future.loc[300:, "close"] *= 1.35
    changed_future.loc[300:, "high"] *= 1.35
    changed_future.loc[300:, "low"] *= 1.35
    changed_future.loc[300:, "volume"] *= 4.0

    revised = rl._feature_matrix(changed_future)
    np.testing.assert_allclose(baseline[:300], revised[:300], rtol=0.0, atol=1e-12)


def test_inference_requires_full_168_hour_feature_history(tmp_path):
    model_path = tmp_path / "reinforcement_model.json"
    rl._atomic_json(model_path, {"model": trained_model()})

    result = rl.infer_active_policy(
        market_frame(100),
        model_path=model_path,
        position_net_return_pct=None,
    )

    assert result["status"] == "INSUFFICIENT_POLICY_CANDLES"
    assert result["action"] == "BLOCK_NEW_ENTRY"


def test_historical_episodes_cover_market_states_and_create_three_action_experiences():
    episodes = rl._make_episodes({"BTC": market_frame()}, fee_rate=0.001)
    assert len(episodes) >= 100
    experiences = rl._rust_experiences(episodes)
    assert len(experiences) == len(episodes) * 3
    assert {item["action"] for item in experiences} == {0, 1, 2}
    assert all(len(item["state"]) == 16 for item in experiences)
    assert all(
        item["done"] is (item["action"] == 0 or episodes[index // 3]["done"])
        for index, item in enumerate(experiences)
    )


def test_validation_gate_rejects_policy_with_negative_holdout_reward():
    passed, reason = rl._promote_validation({
        "episodes": 60,
        "mean_reward_pct": -0.2,
        "p05_reward_pct": -1.0,
        "non_block_action_rate": 0.5,
    })
    assert not passed
    assert reason == "POLICY_DID_NOT_BEAT_BLOCK_NEW_ENTRY_BASELINE"



def test_challenger_must_outperform_champion_with_positive_confidence_bound():
    passed, reason = rl._promote_validation({
        "episodes": 100,
        "mean_reward_pct": 0.30,
        "p05_reward_pct": -2.0,
        "non_block_action_rate": 0.40,
        "incremental_mean_reward_pct": 0.05,
        "incremental_reward_ci95_lower_pct": 0.01,
    })
    assert passed
    assert reason == "WALK_FORWARD_AND_CHAMPION_COMPARISON_PASSED"


def test_challenger_is_rejected_when_incremental_improvement_is_not_supported():
    passed, reason = rl._promote_validation({
        "episodes": 100,
        "mean_reward_pct": 0.30,
        "p05_reward_pct": -2.0,
        "non_block_action_rate": 0.40,
        "incremental_mean_reward_pct": 0.10,
        "incremental_reward_ci95_lower_pct": -0.01,
    })
    assert not passed
    assert reason == "CHALLENGER_IMPROVEMENT_NOT_STATISTICALLY_SUPPORTED"


def test_active_dqn_has_hard_block_when_existing_position_loss_reaches_ten_percent(tmp_path):
    model_path = tmp_path / "reinforcement_model.json"
    document = {"model": trained_model()}
    rl._atomic_json(model_path, document)

    result = rl.infer_active_policy(
        market_frame(100),
        model_path=model_path,
        position_net_return_pct=-10.5,
    )

    assert result["status"] == "HARD_BLOCK_DURING_DEEP_LOSS"
    assert result["action"] == "BLOCK_NEW_ENTRY"
    assert result["model_action_before_safety_gate"] in rl.ACTION_NAMES


def test_loss_trigger_trains_once_per_position_until_recovery(tmp_path, monkeypatch):
    store = PortfolioStore(tmp_path / "portfolio.json")
    store.set_balances(
        usdt="200",
        holdings={
            "BTC": {"quantity": "1", "average_entry_price_usdt": "100"},
            "ETH": {"quantity": "0", "average_entry_price_usdt": "0"},
            "SOL": {"quantity": "0", "average_entry_price_usdt": "0"},
        },
    )
    calls = []

    def fake_train(client, *, model_path, fee_rate):
        calls.append((str(model_path), fee_rate))
        return {
            "status": "PROMOTED",
            "reason": "WALK_FORWARD_VALIDATION_PASSED",
            "validation": {"mean_reward_pct": 0.2},
            "github_sync": "LOCAL_ONLY_GITHUB_TOKEN_NOT_CONFIGURED",
        }

    monkeypatch.setattr(rl, "_train_and_promote", fake_train)
    client = FakeTickerClient(89.0)

    first = rl.check_positions_and_learn(store, client=client)
    second = rl.check_positions_and_learn(store, client=client)

    assert len(calls) == 1
    assert len(first["triggered_learning_events"]) == 1
    assert first["triggered_learning_events"][0]["learning"]["status"] == "PROMOTED"
    assert second["triggered_learning_events"] == []
    assert second["positions"][0]["status"] == "MODEL_ALREADY_PROMOTED_FOR_THIS_POSITION"


def test_loss_trigger_can_run_again_after_position_recovers_above_reset_level(tmp_path, monkeypatch):
    store = PortfolioStore(tmp_path / "portfolio.json")
    store.set_balances(
        usdt="200",
        holdings={
            "BTC": {"quantity": "1", "average_entry_price_usdt": "100"},
            "ETH": {"quantity": "0", "average_entry_price_usdt": "0"},
            "SOL": {"quantity": "0", "average_entry_price_usdt": "0"},
        },
    )
    calls = []

    def fake_train(client, *, model_path, fee_rate):
        calls.append(1)
        return {"status": "PROMOTED", "reason": "ok", "validation": {}}

    monkeypatch.setattr(rl, "_train_and_promote", fake_train)
    client = FakeTickerClient(89.0)
    rl.check_positions_and_learn(store, client=client)
    client.price = 95.0
    recovery = rl.check_positions_and_learn(store, client=client)
    client.price = 89.0
    retrigger = rl.check_positions_and_learn(store, client=client)

    assert recovery["positions"][0]["status"] == "MONITORING"
    assert len(calls) == 2
    assert len(retrigger["triggered_learning_events"]) == 1


def test_github_model_publisher_does_not_claim_sync_without_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    status = rl._publish_model_to_github({"model": {"generation": 1}})
    assert status == "LOCAL_MODEL_ACTIVE_GITHUB_TOKEN_NOT_CONFIGURED"



def test_github_publisher_creates_only_the_configured_model_artifact(monkeypatch):
    class FakeResponse:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload or {}

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __init__(self, timeout, headers):
            self.headers = headers
            self.put_url = None
            self.put_payload = None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def get(self, url):
            self.get_url = url
            return FakeResponse(404)

        def put(self, url, json):
            self.put_url = url
            self.put_payload = json
            assert json["branch"] == "main"
            assert json["sha"] is None if "sha" in json else True
            return FakeResponse(201)

    fake_client = FakeHttpClient(timeout=20.0, headers={})
    monkeypatch.setenv("GITHUB_TOKEN", "test-token-never-real")
    monkeypatch.setenv("GITHUB_REPOSITORY", "conmeophat/Trading_dinh_luong")
    monkeypatch.setenv("RL_GITHUB_MODEL_PATH", "models/reinforcement/active.json")
    monkeypatch.setattr(rl.httpx, "Client", lambda timeout, headers: fake_client)

    result = rl._publish_model_to_github({"model": {"generation": 3}})

    assert result == "GITHUB_MODEL_PUBLISHED"
    assert fake_client.put_url.endswith("/contents/models/reinforcement/active.json")
    assert fake_client.put_payload["message"].endswith("3")



def test_invalid_local_dqn_checkpoint_fails_closed(tmp_path):
    model_path = tmp_path / "reinforcement_model.json"
    model_path.write_text("{not-valid-json", encoding="utf-8")
    result = rl.infer_active_policy(
        market_frame(100),
        model_path=model_path,
        position_net_return_pct=None,
    )
    assert result["status"] == "INVALID_MODEL_FAIL_CLOSED"
    assert result["action"] == "BLOCK_NEW_ENTRY"




def test_legacy_local_checkpoint_falls_back_to_valid_repository_checkpoint(tmp_path, monkeypatch):
    local_model = tmp_path / "data" / "reinforcement_model.json"
    local_model.parent.mkdir(parents=True)
    legacy = trained_model()
    legacy["schema_version"] = 1
    local_model.write_text(json.dumps({"model": legacy}), encoding="utf-8")

    repo_model = tmp_path / "models" / "reinforcement" / "active.json"
    repo_model.parent.mkdir(parents=True)
    repo_model.write_text(json.dumps({"model": trained_model()}), encoding="utf-8")
    monkeypatch.setattr(rl, "repository_model_path", lambda: repo_model)

    result = rl.infer_active_policy(
        market_frame(100),
        model_path=local_model,
        position_net_return_pct=None,
    )

    assert result["status"] == "ACTIVE"
    assert result["model_generation"] == 1


def test_policy_loads_committed_checkpoint_when_local_model_is_missing(tmp_path, monkeypatch):
    repo_model = tmp_path / "models" / "reinforcement" / "active.json"
    repo_model.parent.mkdir(parents=True)
    repo_model.write_text(json.dumps({"model": trained_model()}), encoding="utf-8")
    monkeypatch.setattr(rl, "repository_model_path", lambda: repo_model)

    result = rl.infer_active_policy(
        market_frame(100),
        model_path=tmp_path / "data" / "reinforcement_model.json",
    )

    assert result["status"] == "ACTIVE"
    assert result["model_generation"] == 1
