from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine

from xianyu_pipeline.cloud_gateway import create_gateway, issue_access, revoke_access
from xianyu_pipeline.config import PipelineConfig
from xianyu_pipeline.database_storage import SQLDatabase
from xianyu_pipeline.server_sync import HTTPDataClient, ServerSync
from xianyu_pipeline.server_sync import SyncJournal
from xianyu_pipeline.data_protocol import encoded
from test_server_sync import desktop, operation, settled
from test_workbench_actions import app


@pytest.fixture
def gateway(tmp_path):
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps({"grants": {}}), encoding="utf-8")
    first = issue_access(path, "first", "First customer")
    second = issue_access(path, "second", "Second customer")
    engine = create_engine("sqlite:///" + (tmp_path / "remote.sqlite3").as_posix(), connect_args={"timeout": 15})
    server = create_gateway(("127.0.0.1", 0), path, engine=engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    value = SimpleNamespace(path=path, first=first, second=second, engine=engine,
                            url=f"http://127.0.0.1:{server.server_port}")
    try:
        yield value
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        engine.dispose()


def client(gateway, token, workspace):
    return httpx.Client(base_url=gateway.url, headers={"Authorization": "Bearer " + token,
                        "X-Xianyu-Workspace": workspace}, trust_env=False)


def payload(workspace, operations=()):
    return {"workspace": workspace, "device_id": "a" * 32, "cursor": 0, "operations": list(operations)}


def test_grants_are_hashed_and_workspace_checked_on_all_routes(gateway):
    content = gateway.path.read_text(encoding="utf-8")
    assert gateway.first not in content and gateway.second not in content
    assert hashlib.sha256(gateway.first.encode()).hexdigest() in content
    with client(gateway, gateway.first, "first") as authorized:
        health = authorized.get("/v1/health")
        assert health.status_code == 200 and health.json()["workspace"] == "first"
        assert gateway.first not in health.text
        assert authorized.post("/v1/sync", json=payload("second")).status_code == 403
    for token, workspace, expected in ((gateway.first, "second", 403), ("x" * 48, "first", 401)):
        with client(gateway, token, workspace) as wrong:
            assert wrong.get("/v1/health").status_code == expected
            assert wrong.post("/v1/sync", json=payload(workspace)).status_code == expected
            assert wrong.get("/v1/assets/" + "a" * 64).status_code == expected
            assert wrong.put("/v1/assets/" + "a" * 64, content=b"image").status_code == expected


def test_sync_and_image_content_are_isolated_and_existing_records_preserved(gateway):
    store = SQLDatabase(gateway.engine, "first")
    store.exchange(payload("first", [operation("existing")]))
    with client(gateway, gateway.first, "first") as first, client(gateway, gateway.second, "second") as second:
        data = first.post("/v1/sync", json=payload("first")).json()
        assert data["changes"][0]["key"] == "existing"
        assert second.post("/v1/sync", json=payload("second")).json()["changes"] == []
        message = payload("first", [operation("newmodel")])
        initial = first.post("/v1/sync", json=message).json()
        assert first.post("/v1/sync", json=message).json() == initial
        body = b"\xff\xd8\xffcloud-fixture"
        digest = hashlib.sha256(body).hexdigest()
        assert first.put("/v1/assets/" + digest, content=body).status_code == 200
        assert first.get("/v1/assets/" + digest).content == body
        assert second.get("/v1/assets/" + digest).status_code == 404
        assert first.put("/v1/assets/" + "f" * 64, content=body).status_code == 400


def test_revocation_takes_effect_without_restarting_service(gateway):
    config = PipelineConfig(data_server_backend="http", data_server_url=gateway.url,
                            data_server_token=gateway.first, data_server_workspace="first")
    transport = HTTPDataClient(config)
    try:
        assert transport.health()["workspace"] == "first"
        values = json.loads(gateway.path.read_text(encoding="utf-8"))
        values["grants"][hashlib.sha256(gateway.first.encode()).hexdigest()]["enabled"] = False
        gateway.path.write_text(json.dumps(values), encoding="utf-8")
        with pytest.raises(httpx.HTTPStatusError) as error:
            transport.health()
        assert error.value.response.status_code == 401
    finally:
        transport.close()


def test_cloud_connection_check_is_readonly_and_hides_authorization(app, gateway):
    original = json.loads(app.config_path.read_text(encoding="utf-8"))
    original.update(data_server_backend="http", data_server_url=gateway.url,
                    data_server_token=gateway.first, data_server_workspace="first")
    app.config_path.write_text(json.dumps(original), encoding="utf-8")
    assert app.post("/api/data-check") == (200, {"message": "云端连接成功，共享空间已验证"})
    with gateway.engine.connect() as db:
        assert db.exec_driver_sql("SELECT count(*) FROM xy_records").scalar_one() == 0
    original["data_server_workspace"] = "second"
    app.config_path.write_text(json.dumps(original), encoding="utf-8")
    status, result = app.post("/api/data-check")
    assert status == 400 and "空间" in result["message"] and gateway.first not in result["message"]
    assert app.post("/api/data-check", {"unexpected": 1})[0] == 400


def test_health_discovers_server_bound_workspace_and_rejects_browser_origins(gateway):
    with httpx.Client(base_url=gateway.url, headers={"Authorization": "Bearer " + gateway.first}, trust_env=False) as api:
        assert api.get("/v1/health").json()["workspace"] == "first"
        assert api.post("/v1/sync", json=payload("second")).status_code == 403
        assert api.get("/v1/health", headers={"Host": "untrusted.example"}).status_code == 403
        assert api.get("/v1/health", headers={"Origin": "https://untrusted.example"}).status_code == 403
        assert api.get("/v1/health", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_connect_verifies_code_before_saving_and_uses_authorized_workspace(app, gateway, monkeypatch):
    monkeypatch.setattr(ServerSync, "start", lambda self: None)
    identity = app.task("kept.zip")
    before_task = app.store.get(identity)
    before = app.config_path.read_bytes()
    status, result = app.post("/api/data-connect", {"url": gateway.url, "token": "x" * 48})
    assert status == 400 and "同步密码" in result["message"]
    assert app.config_path.read_bytes() == before
    status, result = app.post("/api/data-connect", {"url": gateway.url, "token": gateway.first})
    assert status == 200 and result["workspace"] == "first"
    config = PipelineConfig.from_json(app.config_path)
    assert config.data_server_enabled and config.data_server_backend == "http"
    assert config.data_server_workspace == "first" and config.data_server_token == gateway.first
    assert app.store.get(identity) == before_task
    assert gateway.first not in json.dumps(app.get("/api/config")[1])
    assert app.post("/api/data-connect")[0] == 200
    assert app.post("/api/config", {"data_server_enabled": False})[0] == 200
    assert not PipelineConfig.from_json(app.config_path).data_server_enabled
    assert app.store.local_file(identity).is_file()
    with gateway.engine.connect() as db:
        assert db.exec_driver_sql("SELECT count(*) FROM xy_records").scalar_one() == 0


def test_connect_does_not_forward_saved_code_to_new_endpoint(app, gateway, monkeypatch):
    monkeypatch.setattr(ServerSync, "start", lambda self: None)
    assert app.post("/api/data-connect", {"url": gateway.url, "token": gateway.first})[0] == 200
    before = app.config_path.read_bytes()
    requests = []
    monkeypatch.setattr(HTTPDataClient, "health", lambda self: requests.append(True))
    for values in ({"url": "https://other.example"}, {"token": 42}, {"url": "http://remote.example", "token": gateway.first},
                   {"token": gateway.first, "workspace": "second"}):
        assert app.post("/api/data-connect", values)[0] == 400
    assert not requests and app.config_path.read_bytes() == before
    assert app.post("/api/config", {"data_server_url": "https://other.example"})[0] == 400
    assert app.config_path.read_bytes() == before


def test_connect_does_not_overwrite_configuration_changed_during_verification(app, gateway, monkeypatch):
    before = json.loads(app.config_path.read_text(encoding="utf-8"))
    updated = {**before, "channel_message_limit": 12}
    original = HTTPDataClient.health
    def health(client):
        result = original(client)
        app.config_path.write_text(json.dumps(updated), encoding="utf-8")
        return result
    monkeypatch.setattr(HTTPDataClient, "health", health)
    assert app.post("/api/data-connect", {"url": gateway.url, "token": gateway.first})[0] == 409
    assert json.loads(app.config_path.read_text(encoding="utf-8")) == updated


def test_revocation_cli_and_broken_grant_configuration_fail_closed(gateway):
    revoke_access(gateway.path, hashlib.sha256(gateway.first.encode()).hexdigest())
    with client(gateway, gateway.first, "first") as first, client(gateway, gateway.second, "second") as second:
        assert first.get("/v1/health").status_code == 401
        assert second.get("/v1/health").status_code == 200
        gateway.path.write_text("{broken", encoding="utf-8")
        response = second.get("/v1/health")
        assert response.status_code == 503 and gateway.second not in response.text


def test_gateway_syncs_two_devices_and_retains_offline_queue_after_code_rotation(tmp_path, gateway):
    first = desktop(tmp_path / "first", SimpleNamespace(url=gateway.url))
    second = desktop(tmp_path / "second", SimpleNamespace(url=gateway.url))
    first.sync.configure(replace(first.config, data_server_token=gateway.first, data_server_workspace="first"))
    second.sync.configure(replace(second.config, data_server_token=gateway.first, data_server_workspace="first"))
    try:
        first.channels.add("models", "客户一")
        settled(first)
        settled(second)
        assert second.channels.get("models")["name"] == "客户一"
        old_cursor = first.sync.journal.meta("cursor")
        revoke_access(gateway.path, hashlib.sha256(gateway.first.encode()).hexdigest())
        first.channels.rename("models", "离线修改")
        offline = first.sync.sync_once()
        assert offline["stage"] == "offline" and offline["pending"] == 1
        new_token = issue_access(gateway.path, "first")
        first.sync.configure(replace(first.sync.config, data_server_token=new_token))
        assert first.sync.journal.meta("cursor") == old_cursor
        assert first.sync.journal.counts()["pending"] == 1
        settled(first)
        second.sync.configure(replace(second.sync.config, data_server_token=new_token))
        settled(second)
        assert second.channels.get("models")["name"] == "离线修改"
        with client(gateway, gateway.second, "second") as isolated:
            assert isolated.post("/v1/sync", json=payload("second")).json()["changes"] == []
    finally:
        first.sync.close()
        second.sync.close()


def test_default_configuration_runs_locally_and_keeps_authorization_private():
    config = PipelineConfig()
    assert config.data_server_backend == "http" and not config.data_server_enabled
    assert PipelineConfig(data_server_db_password="legacy-database-password").data_server_backend == "postgresql"
    assert "private-access-code" not in repr(replace(config, data_server_token="private-access-code-" + "a" * 32))


def test_legacy_http_journal_migration_preserves_operations_conflicts_assets_and_cursor(tmp_path):
    old = encoded(["https://sync.example.com", "first", "fixture-code-" + "x" * 48])
    new = encoded(["http", "https://sync.example.com", "first"])
    journal = SyncJournal(tmp_path, old)
    record = operation()["value"]
    journal.capture({("channels", "models"): record})
    pending = journal.operations()
    journal.meta("cursor", 27)
    journal.meta("server_id", "existing-database")
    journal.asset_uploaded("a" * 64, mark=True)
    with journal.connect() as db:
        db.execute("UPDATE entries SET conflict=1 WHERE target=? AND kind='channels' AND key='models'", (journal.target,))
    counts = journal.counts()
    pending = journal.operations()
    migrated = SyncJournal(tmp_path, new, legacy_target=old)
    assert migrated.operations() == pending
    assert migrated.meta("cursor") == "27" and migrated.meta("server_id") == "existing-database"
    assert migrated.device_id == journal.device_id and migrated.asset_uploaded("a" * 64)
    assert migrated.counts() == counts and counts["conflicts"] == 1
    assert SyncJournal(tmp_path, new, legacy_target=old).operations() == pending


def test_parallel_code_issuance_keeps_all_grants(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps({"grants": {}}), encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda index: issue_access(path, f"customer_{index}"), range(8)))
    grants = json.loads(path.read_text(encoding="utf-8"))["grants"]
    assert len(grants) == 8
    assert all(hashlib.sha256(code.encode()).hexdigest() in grants for code in codes)


def test_connect_refuses_active_tasks_before_contacting_server(app, gateway, monkeypatch):
    before = app.config_path.read_bytes()
    calls = []
    monkeypatch.setattr(HTTPDataClient, "health", lambda client: calls.append(True))
    app.state.running = True
    try:
        assert app.post("/api/data-connect", {"url": gateway.url, "token": gateway.first})[0] == 409
        assert not calls and app.config_path.read_bytes() == before
    finally:
        app.state.running = False


@pytest.mark.parametrize("body", [{"protocol": 999, "server_id": "fixture", "workspace": "first"},
                                  {"protocol": 1, "server_id": "fixture"}, {"protocol": 1, "server_id": "", "workspace": "first"}])
def test_connect_rejects_incompatible_service_without_saving(app, gateway, monkeypatch, body):
    before = app.config_path.read_bytes()
    monkeypatch.setattr(httpx.Client, "get", lambda client, *args, **kwargs:
                        httpx.Response(200, json=body, request=httpx.Request("GET", gateway.url + "/v1/health")))
    assert app.post("/api/data-connect", {"url": gateway.url, "token": gateway.first})[0] == 400
    assert app.config_path.read_bytes() == before
