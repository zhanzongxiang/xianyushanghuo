"""Browser-only administrator portal, isolated from customer Bearer authorization."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from .admin_auth import AdminAuth, hash_password, verify_password
from .cloud_grants import GrantStore, configured_path, load_settings, public_grant
from .data_protocol import DIGEST

STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/admin/static/workbench.css": ("workbench.css", "text/css; charset=utf-8"),
    "/admin/static/cloud_admin.css": ("cloud_admin.css", "text/css; charset=utf-8"),
    "/admin/static/cloud_admin.js": ("cloud_admin.js", "text/javascript; charset=utf-8"),
    "/admin/static/lucide.js": ("lucide.js", "text/javascript; charset=utf-8"),
}


def credentials_path(settings_path):
    settings = load_settings(settings_path)
    admin = settings.get("admin")
    if not isinstance(admin, dict):
        raise ValueError("请先配置 admin.credentials_file")
    return configured_path(settings_path, admin.get("credentials_file"))


def initialize_admin(settings_path, username):
    if not isinstance(username, str) or not 1 <= len(username.strip()) <= 128:
        raise ValueError("管理员账号长度必须为1至128个字符")
    path = credentials_path(settings_path)
    if path.exists():
        raise ValueError("管理员凭证文件已存在，拒绝覆盖")
    password = getpass.getpass("管理员密码（至少12个字符）: ")
    confirmation = getpass.getpass("再次输入密码: ")
    if password != confirmation:
        raise ValueError("两次密码不一致")
    data = {"username": username.strip(), "password_hash": hash_password(password)}
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(data, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


class CloudAdmin:
    def __init__(self, settings_path, store: GrantStore, address):
        self.store = store
        settings = load_settings(settings_path)
        admin = settings.get("admin")
        self.auth = None
        if admin is None:
            return  # Never expose an unauthenticated management page.
        if not isinstance(admin, dict) or store.path == store.settings_path:
            raise ValueError("管理员后台需要独立的 grants_file 存储")
        hosts = set(settings.get("allowed_hosts") or [f"{address[0]}:{address[1]}", f"localhost:{address[1]}"])
        secure = admin.get("secure_cookie", True)
        if type(secure) is not bool:
            raise ValueError("Invalid secure_cookie setting")
        if not secure and (address[0] not in {"127.0.0.1", "::1", "localhost"} or any(
                urlsplit("//" + host).hostname not in {"localhost", "127.0.0.1", "::1"} for host in hosts)):
            raise ValueError("HTTP 管理后台仅允许本机测试，远程部署必须使用 HTTPS")
        self.auth = AdminAuth(credentials_path(settings_path), hosts, secure,
                              cookie_name="xianyu_cloud_admin", cookie_path="/admin")

    def dispatch(self, handler, method):
        auth = self.auth
        if auth is None:
            handler.respond(404, {"message": "管理员后台未启用"})
            return
        host = handler.headers.get("Host")
        origin = f"{'https' if auth.secure else 'http'}://{host}"
        supplied_origin = handler.headers.get("Origin")
        if (host not in auth.hosts or handler.headers.get("Sec-Fetch-Site") == "cross-site"
                or supplied_origin and supplied_origin != origin):
            handler.respond(403, {"message": "请求来源无效"})
            return
        if method == "POST" and (supplied_origin != origin or
                handler.headers.get("Content-Type", "").split(";")[0].strip() != "application/json"):
            handler.respond(403, {"message": "请求必须来自管理后台同源页面"})
            return
        path = urlsplit(handler.path).path
        if method == "GET" and path in ASSETS:
            filename, mime = ASSETS[path]
            handler.respond(200, (STATIC / filename).read_bytes(), mime)
            return
        if method == "GET" and path == "/admin/login":
            handler.respond(200, (STATIC / "cloud_admin_login.html").read_bytes(), "text/html; charset=utf-8")
            return
        if method == "POST" and path == "/admin/api/login":
            payload = self.body(handler, 4096)
            token, status = auth.login(payload.get("username"), payload.get("password"), handler.client_address[0])
            headers = {"Set-Cookie": auth.cookie_header(token)} if token else None
            handler.respond(status, {"message": "登录成功" if token else
                "尝试次数过多，请15分钟后重试" if status == 429 else "账号或密码错误"}, headers=headers)
            return
        if not auth.authenticated(handler.headers.get("Cookie", "")):
            if method == "GET" and path in {"/admin", "/admin/"}:
                handler.respond(303, b"", headers={"Location": "/admin/login"})
            else:
                handler.respond(401, {"message": "请先登录管理员账号"})
            return
        if method == "GET" and path in {"/admin", "/admin/"}:
            handler.respond(200, (STATIC / "cloud_admin.html").read_bytes(), "text/html; charset=utf-8")
        elif method == "POST" and path == "/admin/api/logout":
            self.body(handler)
            auth.logout(handler.headers.get("Cookie", ""))
            handler.respond(200, {"message": "已退出"}, headers={"Set-Cookie": auth.cookie_header("", True)})
        elif method == "GET" and path == "/admin/api/grants":
            params = parse_qs(urlsplit(handler.path).query, keep_blank_values=True, max_num_fields=4)
            if set(params) - {"q", "status"} or any(len(v) != 1 for v in params.values()):
                raise ValueError("查询条件无效")
            handler.respond(200, self.store.listing(params.get("q", [""])[0], params.get("status", ["all"])[0]))
        elif method == "GET" and path == "/admin/api/shared-sync":
            handler.respond(200, self.store.shared_status())
        elif method == "POST" and path == "/admin/api/shared-sync":
            payload = self.body(handler)
            if not payload or set(payload) - {"password", "workspace", "enabled"}:
                raise ValueError("同步密码设置参数无效")
            if ("password" in payload and not isinstance(payload["password"], str)
                    or "workspace" in payload and not isinstance(payload["workspace"], str)
                    or "enabled" in payload and type(payload["enabled"]) is not bool):
                raise ValueError("同步密码设置参数类型无效")
            if "password" in payload and verify_password(payload["password"], auth.password_hash):
                handler.respond(400, {"message": "同步密码必须与管理员登录密码不同"})
                return
            handler.respond(200, self.store.configure_shared(**payload))
        elif method == "POST" and path == "/admin/api/grants":
            payload = self.body(handler)
            if set(payload) - {"workspace", "label"}:
                raise ValueError("发码参数无效")
            token = self.store.issue(payload.get("workspace"), payload.get("label", ""))
            digest = hashlib.sha256(token.encode()).hexdigest()
            # Response is the only disclosure of the plaintext authorization code.
            handler.respond(201, {"code": token, "grant": public_grant(digest, self.store.load()[digest])})
        elif method == "POST" and (match := re.fullmatch("/admin/api/grants/(" + DIGEST + r")(/delete)?", path)):
            payload = self.body(handler)
            if match[2]:
                if payload:
                    raise ValueError("删除请求无效")
                self.store.delete(match[1])
                handler.respond(200, {"message": "授权码已删除，客户业务数据保留"})
            else:
                handler.respond(200, {"grant": self.store.change(match[1], payload)})
        else:
            handler.respond(404, {"message": "接口不存在"})

    @staticmethod
    def body(handler, limit=4096):
        value = json.loads(handler.read_body(limit))
        if not isinstance(value, dict):
            raise ValueError("请求必须为对象")
        return value
