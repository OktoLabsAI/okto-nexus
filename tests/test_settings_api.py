"""Runtime settings: catalogue, validation, persistence, CLI pinning."""

from __future__ import annotations

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from okto_nexus.adapters.inbound.http.app import build_app  # noqa: E402
from okto_nexus.adapters.inbound.mcp.server import bootstrap  # noqa: E402
from okto_nexus.application.settings import SETTING_SPECS  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_inventory(monkeypatch):
    # Settings tests must not probe installed personal harnesses at app startup.
    from types import SimpleNamespace
    from okto_nexus.bootstrap import embedded_inventory
    monkeypatch.setattr(embedded_inventory, "discover_local_candidates",
                        lambda **_: SimpleNamespace(candidates=()))


@pytest.fixture
def loopback_client(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home")])
    app = build_app(deps)
    with TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1") as client:
        yield deps, client


def test_settings_catalogue_lists_only_implemented_specs_with_description(loopback_client):
    _, client = loopback_client
    items = client.get("/api/v1/settings").json()["data"]["items"]
    by_key = {item["key"]: item for item in items}
    assert set(by_key) == {spec.key for spec in SETTING_SPECS if spec.implemented}
    assert 'metrics_retention_days' not in by_key  # No pruning consumer yet.
    for item in items:
        assert item["description"]  # the tooltip text is mandatory
        assert item["source"] == "default"
        assert item["editable"] is True
        assert item["value"] == item["default"]


def test_patch_persists_and_applies_to_live_config(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home")])
    with TestClient(build_app(deps), client=("127.0.0.1", 50000), base_url="http://127.0.0.1") as client:
        response = client.patch(
            "/api/v1/settings", json={"session_stale_ttl_seconds": 120}
        )
        assert response.status_code == 200
        # Applied to the LIVE config object (presence derivation uses it now).
        assert deps.config.session_stale_ttl_seconds == 120
    # Persisted: a fresh bootstrap over the same home picks it up.
    deps2 = bootstrap({}, ["--home", str(deps.config.home_dir)])
    app2 = build_app(deps2)
    with TestClient(app2, client=("127.0.0.1", 50001), base_url="http://127.0.0.1"):
        assert deps2.config.session_stale_ttl_seconds == 120


@pytest.mark.parametrize('source', ['env', 'cli'])
def test_explicit_default_false_remains_pinned_over_stored_true(tmp_path, source):
    home = tmp_path / 'home'
    deps = bootstrap({}, ['--home', str(home)])
    with TestClient(build_app(deps), client=('127.0.0.1', 50000), base_url='http://127.0.0.1') as client:
        assert client.patch('/api/v1/settings', json={'feature_hitl': True}).status_code == 200
    env = {'OKTO_NEXUS_FEATURE_HITL': 'false'} if source == 'env' else {}
    args = ['--home', str(home)] + (['--feature-hitl', 'false'] if source == 'cli' else [])
    pinned = bootstrap(env, args)
    with TestClient(build_app(pinned), client=('127.0.0.1', 50001), base_url='http://127.0.0.1') as client:
        setting = next(item for item in client.get('/api/v1/settings').json()['data']['items'] if item['key'] == 'feature_hitl')
        assert setting['value'] is False and setting['source'] == 'cli/env' and not setting['editable']
        assert client.patch('/api/v1/settings', json={'feature_hitl': True}).status_code == 422
        assert pinned.config.feature_hitl is False


def test_transport_policy_applies_globally_and_persists(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home")])
    with TestClient(build_app(deps), client=("127.0.0.1", 50000), base_url="http://127.0.0.1") as client:
        assert deps.config.transport_security == "http_https"
        assert client.patch("/api/v1/settings", json={"transport_security": "invalid"}).status_code == 422
        assert client.patch("/api/v1/settings", json={"transport_security": "https_only"}).status_code == 200
        assert client.get("/healthz").status_code == 403
        assert client.get("https://127.0.0.1/healthz").status_code == 200
    deps2 = bootstrap({}, ["--home", str(deps.config.home_dir)])
    with TestClient(build_app(deps2), client=("127.0.0.1", 50001), base_url="http://127.0.0.1") as client:
        assert deps2.config.transport_security == "https_only"
        assert client.get("/healthz").status_code == 403
        assert client.patch("https://127.0.0.1/api/v1/settings", json={"transport_security": "http_https"}).status_code == 200
        assert client.get("/healthz").status_code == 200


def test_meta_harness_receipt_display_defaults_inline_and_persists(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home")])
    with TestClient(build_app(deps), client=("127.0.0.1", 50000), base_url="http://127.0.0.1") as client:
        items = client.get("/api/v1/settings").json()["data"]["items"]
        setting = next(
            item for item in items if item["key"] == "meta_harness_receipt_display"
        )
        assert setting == {
            "key": "meta_harness_receipt_display",
            "type": "enum",
            "group": "interface",
            "description": setting["description"],
            "value": "inline",
            "default": "inline",
            "min": None,
            "max": None,
            "choices": ["inline", "timeline"],
            "source": "default",
            "editable": True,
            "requires_restart": False,
        }

        response = client.patch(
            "/api/v1/settings", json={"meta_harness_receipt_display": "timeline"}
        )
        assert response.status_code == 200
        assert deps.config.meta_harness_receipt_display == "timeline"

    deps2 = bootstrap({}, ["--home", str(deps.config.home_dir)])
    app2 = build_app(deps2)
    with TestClient(app2, client=("127.0.0.1", 50003), base_url="http://127.0.0.1"):
        assert deps2.config.meta_harness_receipt_display == "timeline"


def test_patch_rejects_out_of_range_unknown_and_bad_enum(loopback_client):
    _, client = loopback_client
    assert (
        client.patch("/api/v1/settings", json={"session_stale_ttl_seconds": 1})
        .status_code
        == 422
    )
    assert (
        client.patch("/api/v1/settings", json={"nope": 1}).status_code == 422
    )
    assert (
        client.patch("/api/v1/settings", json={"trust_mode": "yolo"}).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/settings",
            json={"meta_harness_receipt_display": "popup"},
        ).status_code
        == 422
    )


def test_cli_pinned_setting_is_read_only(tmp_path):
    deps = bootstrap(
        {}, ["--home", str(tmp_path / "home"), "--session-stale-ttl-seconds", "90"]
    )
    app = build_app(deps)
    with TestClient(app, client=("127.0.0.1", 50002), base_url="http://127.0.0.1") as client:
        items = client.get("/api/v1/settings").json()["data"]["items"]
        pinned = next(i for i in items if i["key"] == "session_stale_ttl_seconds")
        assert pinned["source"] == "cli/env"
        assert pinned["editable"] is False
        assert pinned["value"] == 90
        # And the API refuses to shadow it.
        response = client.patch(
            "/api/v1/settings", json={"session_stale_ttl_seconds": 200}
        )
        assert response.status_code == 422
        assert deps.config.session_stale_ttl_seconds == 90


def test_runtime_update_policy_is_editable_and_cli_pin_is_read_only(
    loopback_client, tmp_path
):
    deps, client = loopback_client
    assert deps.config.runtime_update_policy == "review"
    assert client.patch(
        "/api/v1/settings", json={"runtime_update_policy": "follow"}
    ).status_code == 200
    assert deps.config.runtime_update_policy == "follow"
    assert client.patch(
        "/api/v1/settings", json={"runtime_update_policy": "auto"}
    ).status_code == 422
    pinned = bootstrap(
        {}, ["--home", str(tmp_path / "pin"), "--runtime-update-policy", "follow"]
    )
    with TestClient(build_app(pinned), client=("127.0.0.1", 50003), base_url="http://127.0.0.1") as pc:
        items = pc.get("/api/v1/settings").json()["data"]["items"]
        item = next(i for i in items if i["key"] == "runtime_update_policy")
        assert item["source"] == "cli/env"
        assert item["editable"] is False
        assert item["value"] == "follow"
        assert pc.patch(
            "/api/v1/settings", json={"runtime_update_policy": "review"}
        ).status_code == 422
        assert pinned.config.runtime_update_policy == "follow"


def test_settings_reset_restores_defaults(loopback_client):
    deps, client = loopback_client
    client.patch("/api/v1/settings", json={"presence_ttl_seconds": 900})
    assert deps.config.presence_ttl_seconds == 900
    response = client.post("/api/v1/settings/reset")
    assert response.status_code == 200
    assert deps.config.presence_ttl_seconds == 1800  # default restored
    items = client.get("/api/v1/settings").json()["data"]["items"]
    assert all(item["source"] == "default" for item in items)


def test_remote_machine_policy_defaults_to_manual_and_is_editable(loopback_client):
    deps, client = loopback_client
    assert deps.config.remote_machine_policy == 'manual'
    for value in ('deny', 'auto_replace', 'manual'):
        response = client.patch('/api/v1/settings', json={'remote_machine_policy':value})
        assert response.status_code == 200, response.text
        assert deps.config.remote_machine_policy == value
    assert client.patch('/api/v1/settings', json={'remote_machine_policy':'allow_all'}).status_code == 422


def test_chain_limits_are_listed_and_editable(loopback_client):
    deps, client = loopback_client
    items = client.get("/api/v1/settings").json()["data"]["items"]
    by_key = {item["key"]: item for item in items}
    for key in ("max_relay_depth", "max_generated_messages_per_root", "max_executions_per_root", "root_deadline_seconds"):
        assert by_key[key]["value"] == getattr(deps.config, key)
    response = client.patch("/api/v1/settings", json={"max_executions_per_root": 8})
    assert response.status_code == 200
    assert deps.config.max_executions_per_root == 8
    assert client.patch("/api/v1/settings", json={"root_deadline_seconds": 0}).status_code >= 400
    assert client.patch("/api/v1/settings", json={"max_generated_messages_per_root": 64}).status_code == 200
    assert deps.config.max_generated_messages_per_root == 64
    assert client.patch("/api/v1/settings", json={"max_generated_messages_per_root": 4097}).status_code >= 400
