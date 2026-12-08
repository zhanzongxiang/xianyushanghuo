from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import re

import httpx
import pytest

from xianyu_pipeline.cloud_gateway import main
from xianyu_pipeline.cloud_grants import GrantStore, load_settings
from xianyu_pipeline.cloud_shared import PASSWORD_HASH, SharedPasswordVerifier, hash_sync_password, validate_sync_password
from xianyu_pipeline.config import PipelineConfig
from xianyu_pipeline.database_storage import SQLDatabase
from xianyu_pipeline.server_sync import ServerSync
from test_cloud_admin import PASSWORD, cloud, login
from test_cloud_gateway import payload
from test_server_sync import desktop, operation, settled
from test_workbench_actions import app

# Isolated fixtures; never deployed as service credentials.
SYNC_PASSWORD = "Fixture123!ab"
NEW_PASSWORD = "Changed456!cd"


def native(cloud, password=SYNC_PASSWORD, **headers):
    return httpx.Client(base_url=cloud.url, trust_env=False,
                        headers={"Authorization": "Bearer " + password, **headers})


@pytest.mark.parametrize("password", [None, 1, {}, "", "short", "a" * 257, "has space1234", "含中文的密码123456", "newline12345\n", "tab12345678\t"])
def test_sync_password_validation(password):
    with pytest.raises(ValueError):
        validate_sync_password(password)


def test_salted_password_hash_cache_rotation_and_rate_limit(monkeypatch):
    first = hash_sync_password(SYNC_PASSWORD)
    second = hash_sync_password(SYNC_PASSWORD)
    assert first != second and re.fullmatch(PASSWORD_HASH, first)
    assert SYNC_PASSWORD not in first
    verifier = SharedPasswordVerifier()
    clock = [1000.0]
    monkeypatch.setattr("xianyu_pipeline.cloud_shared.time.monotonic", lambda: clock[0])
    assert verifier.check(SYNC_PASSWORD, first) == 200
    rotated = hash_sync_password(NEW_PASSWORD)
    assert verifier.check(SYNC_PASSWORD, rotated) == 401
    assert verifier.check(NEW_PASSWORD, rotated) == 200
    # Fill the shared failure budget without repeating an expensive hash 30 times.
    verifier.failures.extend([clock[0]] * 29)
    assert verifier.check("Wrong12345!ab", rotated) == 429
    assert verifier.check(NEW_PASSWORD, rotated) == 200  # previously verified devices continue
    clock[0] += 61
    assert verifier.check("Wrong12345!ab", rotated) == 401
    assert all(SYNC_PASSWORD not in repr(key) and NEW_PASSWORD not in repr(key) for key in verifier.proofs)
    # Recheck after successful proof expires; restarting the verifier also works.
    clock[0] += 300
    assert verifier.check(NEW_PASSWORD, rotated) == 200
    assert SharedPasswordVerifier().check(NEW_PASSWORD, rotated) == 200
    with pytest.raises(ValueError):
        verifier.check(SYNC_PASSWORD, "broken-hash")


def test_shared_setup_reuses_space_hides_secrets_and_disables_legacy_codes(cloud):
    old_code = cloud.store.issue("existing")
    SQLDatabase(cloud.engine, "existing").exchange(payload("existing", [operation("kept")]))
    config_before, admin_before = cloud.path.read_bytes(), cloud.credential.read_bytes()
    with login(cloud) as admin:
        status = admin.get("/admin/api/shared-sync").json()
        assert not status["configured"] and status["workspace"] == "existing"
        response = admin.post("/admin/api/shared-sync", json={"password": SYNC_PASSWORD})
        assert response.status_code == 200, response.text
        assert response.json()["workspace"] == "existing"
        assert SYNC_PASSWORD not in response.text and "password_hash" not in response.text
        assert admin.post("/admin/api/grants", json={"workspace": "another"}).status_code == 400
        assert "password_hash" not in admin.get("/admin/api/shared-sync").text
    state = load_settings(cloud.store.path)
    encoded = state["shared_sync"]["password_hash"]
    assert SYNC_PASSWORD not in cloud.store.path.read_text(encoding="utf-8")
    assert re.fullmatch(PASSWORD_HASH, encoded)
    assert cloud.path.read_bytes() == config_before and cloud.credential.read_bytes() == admin_before
    with native(cloud) as first, native(cloud) as second, native(cloud, old_code) as legacy:
        assert legacy.get("/v1/health").status_code == 401
        assert first.get("/v1/health").json()["workspace"] == "existing"
        assert second.post("/v1/sync", json=payload("existing")).json()["changes"][0]["key"] == "kept"
        image = b"\xff\xd8\xffshared-fixture"
        digest = hashlib.sha256(image).hexdigest()
        assert first.put("/v1/assets/" + digest, content=image).status_code == 200
        assert second.get("/v1/assets/" + digest).content == image
        assert first.post("/v1/sync", json=payload("elsewhere")).status_code == 403
        assert first.get("/v1/health", headers={"Origin": cloud.url}).status_code == 403
        assert first.get("/v1/health", headers={"Host": "evil.example"}).status_code == 403
        assert first.get("/admin/api/shared-sync").status_code == 401
    for password, workspace, expected in ((SYNC_PASSWORD, "elsewhere", 403), (NEW_PASSWORD, "existing", 401)):
        with native(cloud, password, **{"X-Xianyu-Workspace": workspace}) as wrong:
            assert wrong.get("/v1/health").status_code == expected
            assert wrong.post("/v1/sync", json=payload(workspace)).status_code == expected
            assert wrong.get("/v1/assets/" + digest).status_code == expected
            assert wrong.put("/v1/assets/" + digest, content=image).status_code == expected
    assert GrantStore(cloud.path).shared_status()["request_count"] == 4
    assert cloud.store.shared_status()["sync_count"] == 1


def test_shared_rotation_toggle_preserve_space_assets_and_usage(cloud):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    with native(cloud) as old, native(cloud, NEW_PASSWORD) as new, login(cloud) as admin:
        assert old.post("/v1/sync", json=payload("default", [operation("kept")])).status_code == 200
        assert old.get("/v1/health").status_code == 200  # cache successful proof
        image = b"\xff\xd8\xffpreserved"
        digest = hashlib.sha256(image).hexdigest()
        assert old.put("/v1/assets/" + digest, content=image).status_code == 200
        before = cloud.store.shared_status()
        response = admin.post("/admin/api/shared-sync", json={"password": NEW_PASSWORD})
        assert response.status_code == 200
        assert response.json()["first_used_at"] == before["first_used_at"]
        assert response.json()["request_count"] == before["request_count"]
        assert old.get("/v1/health").status_code == 401
        assert new.get("/v1/health").status_code == 200
        assert new.get("/v1/assets/" + digest).content == image
        assert new.post("/v1/sync", json=payload("default")).json()["changes"][0]["key"] == "kept"
        assert admin.post("/admin/api/shared-sync", json={"enabled": False}).status_code == 200
        assert old.get("/v1/health").status_code == 401
        assert new.get("/v1/health").status_code == 401
        assert admin.post("/admin/api/shared-sync", json={"enabled": True}).status_code == 200
        assert new.get("/v1/health").status_code == 200
        assert admin.post("/admin/api/shared-sync", json={"workspace": "other"}).status_code == 400
        assert cloud.store.shared_status()["workspace"] == "default"


@pytest.mark.parametrize("body", [{}, {"password": None}, {"password": 1}, {"password": "short"},
    {"password": PASSWORD}, {"password": SYNC_PASSWORD, "workspace": None}, {"workspace": ""},
    {"enabled": None}, {"enabled": 1}, {"enabled": "true"}, {"unknown": True}, {"password_hash": "spoofed"}])
def test_invalid_shared_settings_preserve_previous_state(cloud, body):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    before = cloud.store.path.read_bytes()
    with login(cloud) as admin:
        assert admin.post("/admin/api/shared-sync", json=body).status_code == 400
    assert cloud.store.path.read_bytes() == before


def test_shared_settings_require_admin_and_same_origin(cloud):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    before = cloud.store.path.read_bytes()
    with native(cloud) as customer:
        assert customer.post("/admin/api/shared-sync", headers={"Origin": cloud.url}, json={"enabled": False}).status_code == 401
    with login(cloud) as admin:
        for headers in ({"Origin": ""}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Content-Type": "text/plain"}, {"Host": "evil.example"}):
            assert admin.post("/admin/api/shared-sync", headers=headers, json={"enabled": False}).status_code == 403
    assert cloud.store.path.read_bytes() == before


def test_multiple_old_spaces_require_explicit_selection_and_never_merge(cloud):
    cloud.store.issue("first")
    cloud.store.issue("second")
    assert cloud.store.shared_status()["workspace"] == ""
    with pytest.raises(ValueError, match="多个空间"):
        cloud.store.configure_shared(password=SYNC_PASSWORD)
    cloud.store.configure_shared(password=SYNC_PASSWORD, workspace="second")
    assert GrantStore(cloud.path).shared_status()["workspace"] == "second"


def test_shared_two_devices_offline_queue_password_rotation_and_restart(cloud, tmp_path):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    first, second = desktop(tmp_path / "first", cloud), desktop(tmp_path / "second", cloud)
    for device in (first, second):
        device.sync.configure(replace(device.config, data_server_token=SYNC_PASSWORD))
    restarted = None
    try:
        first.channels.add("models", "共享数据")
        settled(first)
        settled(second)
        assert second.channels.get("models")["name"] == "共享数据"
        cursor = first.sync.journal.meta("cursor")
        identity = first.sync.journal.device_id
        cloud.store.configure_shared(password=NEW_PASSWORD)
        first.channels.rename("models", "离线修改")
        offline = first.sync.sync_once()
        assert offline["stage"] == "offline" and "同步密码" in offline["error"]
        assert first.sync.journal.counts()["pending"] == 1
        first.sync.configure(replace(first.sync.config, data_server_token=NEW_PASSWORD))
        assert first.sync.journal.meta("cursor") == cursor
        assert first.sync.journal.device_id == identity
        assert first.sync.journal.counts()["pending"] == 1
        settled(first)
        second.sync.configure(replace(second.sync.config, data_server_token=NEW_PASSWORD))
        settled(second)
        assert second.channels.get("models")["name"] == "离线修改"
        first.sync.close()
        restarted = desktop(tmp_path / "first", cloud)
        restarted.sync.configure(replace(restarted.config, data_server_token=NEW_PASSWORD))
        assert restarted.sync.journal.device_id == identity
        settled(restarted)
        assert restarted.channels.get("models")["name"] == "离线修改"
    finally:
        first.sync.close()
        second.sync.close()
        if restarted:
            restarted.sync.close()


def test_client_connects_with_twelve_character_shared_password(app, cloud, monkeypatch):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    monkeypatch.setattr(ServerSync, "start", lambda self: None)
    assert app.post("/api/data-connect", {"url": cloud.url, "token": SYNC_PASSWORD})[0] == 200
    config = PipelineConfig.from_json(app.config_path)
    assert config.data_server_enabled and config.data_server_workspace == "default"
    assert config.data_server_token == SYNC_PASSWORD
    assert SYNC_PASSWORD not in json.dumps(app.get("/api/config")[1])
    assert "同步密码" in app.post("/api/data-connect", {"token": NEW_PASSWORD})[1]["message"]
    assert PipelineConfig.from_json(app.config_path).data_server_token == SYNC_PASSWORD


def test_shared_rate_limit_is_returned_with_retry_header(cloud, monkeypatch):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    monkeypatch.setattr(SharedPasswordVerifier, "check", lambda *args: 429)
    with native(cloud) as client:
        response = client.get("/v1/health")
        assert response.status_code == 429 and response.headers["Retry-After"] == "60"
        assert cloud.store.shared_status()["request_count"] == 0


@pytest.mark.parametrize("field,value", [("password_hash", "broken"), ("workspace", "../escape"),
    ("enabled", 1), ("updated_at", "invalid")])
def test_corrupt_shared_state_fails_closed(cloud, field, value):
    old_code = cloud.store.issue("default")
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    contents = load_settings(cloud.store.path)
    contents["shared_sync"][field] = value
    cloud.store.path.write_text(json.dumps(contents), encoding="utf-8")
    with native(cloud) as shared, native(cloud, old_code) as legacy:
        assert shared.get("/v1/health").status_code == 503
        assert legacy.get("/v1/health").status_code == 503


def test_shared_atomic_failure_preserves_previous_password(cloud, monkeypatch):
    cloud.store.configure_shared(password=SYNC_PASSWORD)
    before = cloud.store.path.read_bytes()
    def fail(*args):
        raise OSError("fixture failure")
    monkeypatch.setattr("xianyu_pipeline.cloud_grants.os.fsync", fail)
    with pytest.raises(OSError):
        cloud.store.configure_shared(password=NEW_PASSWORD)
    assert cloud.store.path.read_bytes() == before
    assert not list(cloud.store.path.parent.glob("*.tmp"))


def test_shared_cli_hidden_prompt_refuses_admin_password_and_rotates(cloud, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["gateway", "--config", str(cloud.path), "--set-sync-password"])
    monkeypatch.setattr("getpass.getpass", lambda prompt: PASSWORD)
    with pytest.raises(ValueError, match="管理员"):
        main()
    monkeypatch.setattr("getpass.getpass", lambda prompt: SYNC_PASSWORD)
    main()
    assert cloud.store.shared_status()["workspace"] == "default"
    monkeypatch.setattr("getpass.getpass", lambda prompt: NEW_PASSWORD)
    main()
    output = capsys.readouterr().out
    assert SYNC_PASSWORD not in output and NEW_PASSWORD not in output and "default" in output
    assert SharedPasswordVerifier().check(NEW_PASSWORD, cloud.store.authorization()["shared_sync"]["password_hash"]) == 200
