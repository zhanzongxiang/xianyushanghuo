"""HTTPS reverse-proxy backend with server-bound workspace authorization."""
from __future__ import annotations

import argparse
import copy
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

from .data_protocol import DIGEST, MAX_ASSET, MAX_JSON, encoded
from .data_server import image_mime
from .database_storage import SQLDatabase, database_engine


def load_settings(path: Path) -> dict:
    if path.stat().st_size > 512 * 1024:
        raise ValueError("Cloud configuration is too large")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("grants"), dict):
        raise ValueError("Invalid cloud configuration")
    for digest, grant in value["grants"].items():
        if (not re.fullmatch(DIGEST, digest) or not isinstance(grant, dict)
                or not isinstance(grant.get("workspace"), str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", grant["workspace"])
                or type(grant.get("enabled")) is not bool):
            raise ValueError("Invalid cloud grant")
    hosts = value.get("allowed_hosts", [])
    if (not isinstance(hosts, list) or any(not isinstance(host, str)
            or not re.fullmatch(r"[a-zA-Z0-9.\[\]:_-]{1,260}", host) for host in hosts)):
        raise ValueError("Invalid cloud hosts")
    return value


@contextmanager
def settings_lock(path: Path):
    with path.with_suffix(path.suffix + ".lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if not handle.seek(0, os.SEEK_END):
                handle.write(b"\0")
                handle.flush()
            deadline = time.monotonic() + 15
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def update_settings(path: Path, mutate):
    """Serialize grant updates and publish a complete file, preserving its private mode."""
    with settings_lock(path):
        value = load_settings(path)
        result = mutate(value)
        _replace_settings(path, value)
        return result


def _replace_settings(path: Path, value: dict):
    permissions = path.stat()
    contents = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if len(contents.encode("utf-8")) > 512 * 1024:
        raise ValueError("Cloud configuration is too large")
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            os.chmod(temporary, stat.S_IMODE(permissions.st_mode) & 0o640)
            if hasattr(os, "chown"):
                os.chown(temporary, permissions.st_uid, permissions.st_gid)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def issue_access(path: Path, workspace: str, label: str = "") -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", workspace):
        raise ValueError("Invalid workspace")
    token = secrets.token_urlsafe(48)
    def add(value):
        value["grants"][hashlib.sha256(token.encode()).hexdigest()] = {
            "workspace": workspace, "label": label[:128], "enabled": True,
        }
    update_settings(Path(path), add)
    return token


def revoke_access(path: Path, digest: str):
    if not re.fullmatch(DIGEST, digest):
        raise ValueError("Invalid grant digest")
    def revoke(value):
        if digest not in value["grants"]:
            raise ValueError("Unknown grant")
        value["grants"][digest]["enabled"] = False
    update_settings(Path(path), revoke)


def create_gateway(address, settings_path: Path, *, engine=None):
    settings_path = Path(settings_path)
    settings = load_settings(settings_path)
    if engine is None:
        values = settings["database"]
        config = SimpleNamespace(**{
            "data_server_backend": values["backend"],
            "data_server_db_host": values.get("host", "127.0.0.1"),
            "data_server_db_port": values.get("port", 3306),
            "data_server_db_name": values["name"],
            "data_server_db_user": values["user"],
            "data_server_db_password": values["password"],
            "data_server_db_tls": values.get("tls", "disable"),
            "data_server_db_ca": values.get("ca", ""),
        })
        if config.data_server_db_tls == "disable" and config.data_server_db_host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Remote databases require TLS")
        engine = database_engine(config)
    class Handler(BaseHTTPRequestHandler):
        server_version = "XianYuCloud"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, *args):
            pass

        def respond(self, status, value, mime="application/json; charset=utf-8"):
            body = encoded(value).encode() if isinstance(value, dict) else value
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def authorize(self):
            # This API is for native clients; browser-origin requests are not accepted.
            hosts = settings.get("allowed_hosts") or [
                f"{self.server.server_address[0]}:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            ]
            if (self.headers.get("Host") not in hosts or self.headers.get("Origin")
                    or self.headers.get("Sec-Fetch-Site") == "cross-site"):
                self.respond(403, {"message": "请求来源无效"})
                return None
            supplied = self.headers.get("Authorization", "")
            if not supplied.startswith("Bearer ") or not 32 <= len(supplied[7:]) <= 256:
                self.respond(401, {"message": "授权码无效或已停用"})
                return None
            digest = hashlib.sha256(supplied[7:].encode()).hexdigest()
            try:
                current = load_settings(settings_path)
            except (ValueError, OSError, TypeError):
                self.respond(503, {"message": "授权配置暂时不可用"})
                return None
            grant = next((value for key, value in current["grants"].items()
                          if hmac.compare_digest(digest, key)), None)
            if not isinstance(grant, dict) or grant.get("enabled") is not True:
                self.respond(401, {"message": "授权码无效或已停用"})
                return None
            workspace = grant.get("workspace", "")
            if not isinstance(workspace, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", workspace):
                self.respond(503, {"message": "授权配置暂时不可用"})
                return None
            requested = self.headers.get("X-Xianyu-Workspace", "")
            if requested and requested != workspace:
                self.respond(403, {"message": "此授权码无权访问所选工作空间"})
                return None
            # Reuse the initialized schema without acquiring the schema lock per request.
            store = copy.copy(schema)
            store.workspace = workspace
            return store

        def read_body(self, limit):
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("Chunked bodies are not accepted")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= limit:
                raise ValueError("Invalid body size")
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete body")
            return body

        def dispatch(self, method):
            try:
                store = self.authorize()
                if store is None:
                    return
                path = urlsplit(self.path).path
                if method == "GET" and path == "/v1/health":
                    self.respond(200, {**store.health(), "workspace": store.workspace})
                elif method == "POST" and path == "/v1/sync":
                    payload = json.loads(self.read_body(MAX_JSON))
                    if not isinstance(payload, dict) or payload.get("workspace") != store.workspace:
                        self.respond(403, {"message": "此授权码无权访问所选工作空间"})
                        return
                    self.respond(200, store.exchange(payload))
                elif method in {"GET", "PUT"} and re.fullmatch("/v1/assets/" + DIGEST, path):
                    digest = path.rsplit("/", 1)[1]
                    if method == "PUT":
                        store.put_asset(digest, self.read_body(MAX_ASSET))
                        self.respond(200, {"digest": digest})
                    else:
                        try:
                            body = store.get_asset(digest)
                        except ValueError:
                            self.respond(404, {"message": "图片不存在"})
                            return
                        mime = image_mime(body)
                        if not mime:
                            self.respond(404, {"message": "图片不存在"})
                            return
                        self.respond(200, body, mime)
                else:
                    self.respond(404, {"message": "接口不存在"})
            except (ValueError, TypeError, KeyError, UnicodeError):
                self.respond(400, {"message": "请求数据格式无效"})
            except (SQLAlchemyError, OSError):
                self.respond(503, {"message": "云端服务暂时不可用，请稍后重试"})

        def do_GET(self):
            self.dispatch("GET")

        def do_POST(self):
            self.dispatch("POST")

        def do_PUT(self):
            self.dispatch("PUT")

    schema = SQLDatabase(engine, "default")
    server = ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description="Authenticated metadata gateway; downloads remain on the client")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8781)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--issue-workspace")
    actions.add_argument("--revoke-grant", help="SHA256 digest listed in the server grant file")
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    if args.issue_workspace:
        print(issue_access(args.config, args.issue_workspace, args.label))
        return
    if args.revoke_grant:
        revoke_access(args.config, args.revoke_grant)
        print("Grant revoked")
        return
    server = create_gateway((args.host, args.port), args.config)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
