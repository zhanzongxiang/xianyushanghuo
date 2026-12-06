from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine

from xianyu_pipeline.admin_auth import AdminAuth, hash_password
from xianyu_pipeline.cloud_admin import CloudAdmin, initialize_admin
from xianyu_pipeline.cloud_gateway import create_gateway, issue_access, revoke_access
from xianyu_pipeline.cloud_grants import GrantStore
from xianyu_pipeline.database_storage import SQLDatabase
from test_cloud_gateway import payload
from test_server_sync import operation

# These credentials are fixtures for isolated loopback servers only.
PASSWORD = "fixture-admin-password-1234"


@contextmanager
def running_gateway(tmp_path):
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps({"grants": {}, "grants_file": "grants.json", "admin": {
        "credentials_file": "admin.json", "secure_cookie": False}}), encoding="utf-8")
    credential = tmp_path / "admin.json"
    credential.write_text(json.dumps({"username": "admin", "password_hash": hash_password(PASSWORD)}), encoding="utf-8")
    store = GrantStore(path)
    store.migrate()
    engine = create_engine("sqlite:///" + (tmp_path / "cloud.sqlite3").as_posix(), connect_args={"timeout": 15})
    server = create_gateway(("127.0.0.1", 0), path, engine=engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(path=path, credential=credential, store=store, server=server, engine=engine,
                              url=f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        engine.dispose()


@pytest.fixture
def cloud(tmp_path):
    with running_gateway(tmp_path) as value:
        yield value


@contextmanager
def login(cloud):
    with httpx.Client(base_url=cloud.url, headers={"Origin": cloud.url}, trust_env=False) as client:
        response = client.post("/admin/api/login", json={"username": "admin", "password": PASSWORD})
        assert response.status_code == 200
        yield client


def issue(client, workspace="customer_001", label="客户一"):
    result = client.post("/admin/api/grants", json={"workspace": workspace, "label": label})
    assert result.status_code == 201, result.text
    return result.json()


def test_administrator_and_customer_authentication_are_separate(cloud):
    token = issue_access(cloud.path, "first")
    with httpx.Client(base_url=cloud.url, trust_env=False) as client:
        page = client.get("/admin/")
        assert page.status_code == 303 and page.headers["location"] == "/admin/login"
        assert client.get("/admin/login").status_code == 200
        assert client.get("/admin/api/grants").status_code == 401
        assert client.get("/admin/api/grants", headers={"Authorization": "Bearer " + token}).status_code == 401
        assert client.get("/admin/", headers={"Host": "evil.example"}).status_code == 403
        assert client.get("/admin/login", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        css = client.get("/admin/static/cloud_admin.css")
        assert css.status_code == 200 and "no-store" in css.headers["cache-control"]
        assert "frame-ancestors 'none'" in css.headers["content-security-policy"]
        assert client.get("/admin/static/../cloud_grants.py").status_code != 200
    with login(cloud) as admin:
        assert admin.get("/admin/").status_code == 200
        assert admin.get("/v1/health", headers={"Origin": ""}).status_code == 401
        session = admin.cookies.get("xianyu_cloud_admin")
        assert admin.post("/admin/api/logout", json={}).status_code == 200
        assert admin.get("/admin/api/grants").status_code == 401
        assert admin.get("/admin/api/grants", headers={"Cookie": "xianyu_cloud_admin=" + session}).status_code == 401


def test_login_rate_limits_and_cookie_flags(cloud):
    with httpx.Client(base_url=cloud.url, headers={"Origin": cloud.url}, trust_env=False) as client:
        for _ in range(5):
            assert client.post("/admin/api/login", json={"username": "admin", "password": "wrong-password-1234"}).status_code == 401
        assert client.post("/admin/api/login", json={"username": "admin", "password": PASSWORD}).status_code == 429
    auth = AdminAuth(cloud.credential, {"sync.example.com"}, True, cookie_name="xianyu_cloud_admin", cookie_path="/admin")
    header = auth.cookie_header("fixture")
    assert "Secure" in header and "HttpOnly" in header and "SameSite=Strict" in header and "Path=/admin;" in header
    assert "Max-Age=0" in auth.cookie_header("", True)


@pytest.mark.parametrize("headers", [{"Origin": "https://evil.example"}, {"Origin": ""},
    {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Content-Type": "text/plain"}, {"Host": "evil.example"}])
def test_every_browser_mutation_checks_origin_even_with_session(cloud, headers):
    with login(cloud) as admin:
        for route in ("/admin/api/grants", "/admin/api/grants/" + "a" * 64,
                      "/admin/api/grants/" + "a" * 64 + "/delete", "/admin/api/login", "/admin/api/logout"):
            assert admin.post(route, json={}, headers=headers).status_code == 403
        assert cloud.store.listing()["summary"]["total"] == 0


def test_grant_lifecycle_filters_and_immediate_revocation_preserve_customer_data(cloud):
    config_before = cloud.path.read_bytes()
    with login(cloud) as admin:
        created = issue(admin)
        token, row = created["code"], created["grant"]
        assert len(token) >= 48 and row["id"] == hashlib.sha256(token.encode()).hexdigest()
        assert token not in cloud.store.path.read_text(encoding="utf-8")
        assert token not in admin.get("/admin/api/grants").text
        assert cloud.path.read_bytes() == config_before
        with httpx.Client(base_url=cloud.url, headers={"Authorization": "Bearer " + token}, trust_env=False) as native:
            assert native.post("/v1/sync", json=payload(row["workspace"], [operation("kept")])).status_code == 200
            route = "/admin/api/grants/" + row["id"]
            assert admin.post(route, json={"enabled": False, "label": "办公室"}).status_code == 200
            assert native.get("/v1/health").status_code == 401
            assert native.post("/v1/sync", json=payload(row["workspace"])).status_code == 401
            assert native.get("/v1/assets/" + "a" * 64).status_code == 401
            assert native.put("/v1/assets/" + "a" * 64, content=b"image").status_code == 401
            assert admin.get("/admin/api/grants?q=办公室&status=disabled").json()["grants"][0]["id"] == row["id"]
            assert admin.get("/admin/api/grants?q=missing").json()["grants"] == []
            assert admin.post(route, json={"enabled": True}).status_code == 200
            assert native.get("/v1/health").status_code == 200
            assert admin.post(route + "/delete", json={}).status_code == 200
            assert native.get("/v1/health").status_code == 401
            assert admin.post(route + "/delete", json={}).status_code == 404
        assert cloud.store.listing()["summary"]["total"] == 0
        records = SQLDatabase(cloud.engine, row["workspace"]).exchange(payload(row["workspace"]))["changes"]
        assert records[0]["key"] == "kept"


@pytest.mark.parametrize("values", [{}, {"workspace": "bad space"}, {"workspace": "../other"}, {"workspace": 42},
    {"workspace": "first", "label": 42}, {"workspace": "first", "label": "x" * 129},
    {"workspace": "first", "label": "line\nbreak"}, {"workspace": "first", "enabled": True}])
def test_invalid_issuance_does_not_create_a_code(cloud, values):
    with login(cloud) as admin:
        assert admin.post("/admin/api/grants", json=values).status_code == 400
        assert cloud.store.listing()["summary"]["total"] == 0


def test_invalid_changes_queries_and_body_preserve_grants(cloud):
    with login(cloud) as admin:
        row = issue(admin)["grant"]
        before = cloud.store.path.read_bytes()
        route = "/admin/api/grants/" + row["id"]
        for value in ({}, {"enabled": "false"}, {"workspace": "other"}, {"label": None}):
            assert admin.post(route, json=value).status_code == 400
        for query in ("?status=online", "?q=a&q=b", "?secret=1", "?q=" + "x" * 129):
            assert admin.get("/admin/api/grants" + query).status_code == 400
        assert admin.post(route + "/delete", json={"unexpected": True}).status_code == 400
        assert admin.post(route, content=b"{", headers={"Content-Type": "application/json"}).status_code == 400
        assert admin.post(route, json=[]).status_code == 400
        assert admin.post(route, content=b"x" * 4097, headers={"Content-Type": "application/json"}).status_code == 400
        assert cloud.store.path.read_bytes() == before


def test_successful_use_is_durable_and_failures_are_not_counted(cloud):
    token = issue_access(cloud.path, "first")
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert cloud.store.listing()["grants"][0]["usage_status"] == "unused"
    with httpx.Client(base_url=cloud.url, headers={"Authorization": "Bearer " + token}, trust_env=False) as native:
        assert native.get("/v1/health", headers={"X-Xianyu-Workspace": "other"}).status_code == 403
        assert native.post("/v1/sync", json=payload("other")).status_code == 403
        assert native.post("/v1/sync", json={"workspace": "first"}).status_code == 400
        assert native.get("/v1/assets/" + "a" * 64).status_code == 404
        assert native.get("/v1/missing").status_code == 404
        assert cloud.store.load()[digest].get("request_count", 0) == 0
        assert native.get("/v1/health").status_code == 200
        first_used = cloud.store.load()[digest]["first_used_at"]
        assert native.post("/v1/sync", json=payload("first")).status_code == 200
        body = b"\xff\xd8\xffimage-fixture"
        asset = hashlib.sha256(body).hexdigest()
        assert native.put("/v1/assets/" + asset, content=body).status_code == 200
        assert native.get("/v1/assets/" + asset).status_code == 200
    row = GrantStore(cloud.path).listing()["grants"][0]
    assert row["request_count"] == 4 and row["sync_count"] == 1
    assert row["first_used_at"] == first_used and row["last_used_at"] and row["last_sync_at"]
    assert row["usage_status"] == "used"


def test_legacy_migration_never_overwrites_or_falls_back(tmp_path):
    path = tmp_path / "gateway.json"
    legacy = "legacy-fixture-" + "x" * 48
    digest = hashlib.sha256(legacy.encode()).hexdigest()
    path.write_text(json.dumps({"grants_file": "grants.json", "grants": {
        digest: {"workspace": "old", "label": "历史客户", "enabled": True}}}), encoding="utf-8")
    store = GrantStore(path)
    with pytest.raises(FileNotFoundError):
        store.load()
    store.migrate()
    assert store.listing()["grants"][0]["usage_status"] == "unknown"
    with pytest.raises(FileExistsError):
        store.migrate()
    revoke_access(path, digest)
    assert not store.load()[digest]["enabled"]
    store.delete(digest)
    store.record_success(digest)
    assert not store.load()  # Still present in legacy config, but never resurrected.
    store.path.unlink()
    with pytest.raises(FileNotFoundError):
        store.load()


def test_parallel_issuance_usage_and_cli_mutations_preserve_all_records(cloud):
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda i: issue_access(cloud.path, "customer_" + str(i)), range(8)))
    digest = hashlib.sha256(codes[0].encode()).hexdigest()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: cloud.store.record_success(digest, sync=True), range(12)))
    assert len(cloud.store.load()) == 8
    assert cloud.store.load()[digest]["request_count"] == 12
    assert cloud.store.load()[digest]["sync_count"] == 12
    revoke_access(cloud.path, digest)
    cloud.store.record_success(digest)
    assert cloud.store.load()[digest]["request_count"] == 12


def test_usage_storage_failure_does_not_fail_committed_sync_and_is_visible(cloud, monkeypatch):
    token = issue_access(cloud.path, "first")
    def fail(*args):
        raise PermissionError("fixture private detail")
    monkeypatch.setattr("xianyu_pipeline.cloud_grants._replace_settings", fail)
    with httpx.Client(base_url=cloud.url, headers={"Authorization": "Bearer " + token}, trust_env=False) as native:
        assert native.post("/v1/sync", json=payload("first", [operation("committed")])).status_code == 200
    with login(cloud) as admin:
        result = admin.get("/admin/api/grants")
        assert result.status_code == 200 and result.json()["usage_warning"]
        assert "private detail" not in result.text
    monkeypatch.undo()
    with httpx.Client(base_url=cloud.url, headers={"Authorization": "Bearer " + token}, trust_env=False) as native:
        assert native.get("/v1/health").status_code == 200
    with login(cloud) as admin:
        # Successful later requests cannot repair the missing historical count.
        assert admin.get("/admin/api/grants").json()["usage_warning"]


def test_admin_configuration_requires_separate_storage_and_https(cloud):
    settings = json.loads(cloud.path.read_text(encoding="utf-8"))
    settings["allowed_hosts"] = ["sync.example.com"]
    cloud.path.write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(ValueError, match="HTTPS"):
        CloudAdmin(cloud.path, cloud.store, ("127.0.0.1", 8781))
    settings.pop("grants_file")
    cloud.path.write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(ValueError, match="grants_file"):
        CloudAdmin(cloud.path, GrantStore(cloud.path), ("127.0.0.1", 8781))


def test_admin_setup_uses_private_hash_and_refuses_overwrite(tmp_path, monkeypatch):
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps({"grants": {}, "admin": {"credentials_file": "admin.json"}}), encoding="utf-8")
    monkeypatch.setattr("getpass.getpass", lambda prompt: PASSWORD)
    initialize_admin(path, "owner")
    credential = tmp_path / "admin.json"
    data = json.loads(credential.read_text(encoding="utf-8"))
    assert data["username"] == "owner" and data["password_hash"].startswith("scrypt$")
    assert PASSWORD not in credential.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        initialize_admin(path, "other")
    auth = AdminAuth(credential, {"localhost"})
    token, status = auth.login("owner", PASSWORD, "loopback")
    assert status == 200 and auth.authenticated(auth.cookie_header(token))
    assert auth.cookie_header(token).startswith("workbench_session=")
    assert "Path=/;" in auth.cookie_header(token)
    assert not AdminAuth(credential, {"localhost"}).authenticated(auth.cookie_header(token))
    auth.logout(auth.cookie_header(token))
    assert not auth.authenticated(auth.cookie_header(token))


def test_customer_gateway_does_not_expose_admin_without_configuration(tmp_path):
    path = tmp_path / "gateway.json"
    path.write_text('{"grants": {}}', encoding="utf-8")
    assert CloudAdmin(path, GrantStore(path), ("127.0.0.1", 8781)).auth is None


@pytest.mark.parametrize("field,value", [("request_count", -1), ("sync_count", True),
    ("created_at", "not-a-time"), ("last_used_at", "2026-12-06T12:00:00"), ("label", {})])
def test_corrupt_usage_metadata_fails_closed(cloud, field, value):
    token = issue_access(cloud.path, "first")
    values = json.loads(cloud.store.path.read_text(encoding="utf-8"))
    values["grants"][hashlib.sha256(token.encode()).hexdigest()][field] = value
    cloud.store.path.write_text(json.dumps(values), encoding="utf-8")
    with httpx.Client(base_url=cloud.url, headers={"Authorization": "Bearer " + token}, trust_env=False) as native:
        assert native.get("/v1/health").status_code == 503


def test_atomic_update_failure_keeps_existing_authorizations_and_removes_temporary(cloud, monkeypatch):
    token = issue_access(cloud.path, "first")
    before = cloud.store.path.read_bytes()
    def fail_fsync(*args):
        raise OSError("fixture disk failure")
    monkeypatch.setattr("xianyu_pipeline.cloud_grants.os.fsync", fail_fsync)
    with pytest.raises(OSError):
        issue_access(cloud.path, "second")
    assert cloud.store.path.read_bytes() == before
    assert hashlib.sha256(token.encode()).hexdigest() in cloud.store.load()
    assert not list(cloud.store.path.parent.glob("*.tmp"))
