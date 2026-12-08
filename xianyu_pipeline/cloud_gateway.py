"""HTTPS reverse-proxy backend with server-bound workspace authorization."""
from __future__ import annotations

import argparse
import copy
import getpass
import hashlib
import hmac
import json
from pathlib import Path
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

from .data_protocol import DIGEST, MAX_ASSET, MAX_JSON, encoded
from .data_server import image_mime
from .database_storage import SQLDatabase, database_engine
from .cloud_grants import GrantStore, load_settings, issue_access, revoke_access
from .cloud_admin import CloudAdmin, initialize_admin, credentials_path
from .admin_auth import verify_password
from .cloud_shared import SharedPasswordVerifier


def create_gateway(address, settings_path: Path, *, engine=None):
    settings_path = Path(settings_path)
    settings = load_settings(settings_path)
    grants = GrantStore(settings_path)
    grants.load()  # Fail closed if the configured authorization file is missing or invalid.
    password_verifier = SharedPasswordVerifier()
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

        def respond(self, status, value, mime="application/json; charset=utf-8", *, headers=None):
            # Drain only small, bounded unread bodies before closing a rejected
            # HTTP/1.0 request. Otherwise Windows may reset the socket before the
            # peer receives its 401/403 response. Never parse or execute them.
            if not getattr(self, "body_read", False) and self.command in {"POST", "PUT"}:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if 0 < length <= 4096 and not self.headers.get("Transfer-Encoding"):
                    self.rfile.read(length)
                self.body_read = True
            if status == 200 and getattr(self, "native_digest", None):
                grants.record_success(self.native_digest, sync=urlsplit(self.path).path == "/v1/sync",
                                      shared=getattr(self, "native_shared", False))
            body = encoded(value).encode() if isinstance(value, dict) else value
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            for key, val in (headers or {}).items():
                self.send_header(key, val)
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
            if (not supplied.startswith("Bearer ") or not 12 <= len(supplied[7:]) <= 256
                    or any(not 33 <= ord(c) <= 126 for c in supplied[7:])):
                self.respond(401, {"message": "同步密码错误或同步已停用"})
                return None
            digest = hashlib.sha256(supplied[7:].encode()).hexdigest()
            try:
                current = grants.authorization()
            except (ValueError, OSError, TypeError):
                self.respond(503, {"message": "授权配置暂时不可用"})
                return None
            self.native_shared = "shared_sync" in current
            if self.native_shared:
                grant = current["shared_sync"]
                status = password_verifier.check(supplied[7:], grant["password_hash"]) if grant["enabled"] else 401
                if status != 200:
                    self.respond(status, {"message": "密码错误次数过多，请稍后重试" if status == 429 else "同步密码错误或同步已停用"},
                                 headers={"Retry-After": "60"} if status == 429 else None)
                    return None
                digest = hashlib.sha256(grant["password_hash"].encode()).hexdigest()
            else:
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
            self.native_digest = digest
            return store

        def read_body(self, limit):
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("Chunked bodies are not accepted")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= limit:
                raise ValueError("Invalid body size")
            self.body_read = True
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete body")
            return body

        def dispatch(self, method):
            self.native_digest = None
            self.body_read = False
            try:
                path = urlsplit(self.path).path
                if path == "/admin" or path.startswith("/admin/"):
                    try:
                        admin.dispatch(self, method)
                    except KeyError:
                        self.respond(404, {"message": "授权记录不存在，请刷新列表"})
                    return
                store = self.authorize()
                if store is None:
                    return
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
    try:
        admin = CloudAdmin(settings_path, grants, server.server_address)
    except Exception:
        server.server_close()
        raise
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
    actions.add_argument("--migrate-grants", action="store_true", help="Create the external grants_file from legacy embedded grants; never overwrite")
    actions.add_argument("--init-admin", metavar="USERNAME", help="Create administrator credentials using an interactive password prompt")
    actions.add_argument("--set-sync-password", action="store_true", help="Set the one shared synchronization password using a hidden prompt")
    parser.add_argument("--workspace", help="Existing business workspace to share on first password setup")
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    if args.workspace is not None and not args.set_sync_password:
        parser.error("--workspace requires --set-sync-password")
    if args.set_sync_password:
        password = getpass.getpass("统一同步密码（至少12位字母、数字或符号）: ")
        if password != getpass.getpass("再次输入同步密码: "):
            raise ValueError("两次密码不一致")
        settings = load_settings(args.config)
        if settings.get("admin"):
            admin_hash = json.loads(credentials_path(args.config).read_text(encoding="utf-8"))["password_hash"]
            if verify_password(password, admin_hash):
                raise ValueError("同步密码必须与管理员登录密码不同")
        result = GrantStore(args.config).configure_shared(password=password, workspace=args.workspace, enabled=True)
        print("Shared synchronization password saved; workspace: " + result["workspace"])
        return
    if args.migrate_grants:
        GrantStore(args.config).migrate()
        print("Grant storage initialized; existing codes preserved")
        return
    if args.init_admin:
        initialize_admin(args.config, args.init_admin)
        print("Administrator created; password is stored as a scrypt hash")
        return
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
