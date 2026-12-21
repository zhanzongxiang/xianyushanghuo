from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class PipelineConfig:
    """流水线配置；默认仅生成待审核结果，不直接发布闲鱼。"""

    source_chat: str = ""
    source_channel_url: str = "https://t.me/free_3d_models_download"
    source_topic_id: int = 0
    fetch_mode: str = "message_ids"
    recent_message_limit: int = 20
    channel_message_limit: int = 100
    telegram_run_mode: str = "once"
    telegram_scan_limit: int = 200
    message_ids: list[int] = field(default_factory=list)
    inbox_dir: Path = Path("data/inbox")
    work_dir: Path = Path("data/work")
    output_dir: Path = Path("data/output")
    data_server_enabled: bool = False
    data_server_backend: str = "auto"
    data_server_db_host: str = "47.113.126.29"
    data_server_db_port: int = 5432
    data_server_db_name: str = "xianyu"
    data_server_db_user: str = "xianyu_app"
    data_server_db_password: str = field(default="", repr=False)
    data_server_db_tls: str = "require"
    data_server_db_ca: str = ""
    data_server_url: str = ""
    data_server_token: str = field(default="", repr=False)
    data_server_workspace: str = "default"
    data_server_interval_seconds: int = 10
    cloud_folder: str = ""
    upload_provider: str = "local"
    auto_upload_after_download: bool = False
    qianniu_shop_name: str = ""
    qianniu_publish_url: str = ""
    # Existing configurations without this field must never switch to creating items.
    qianniu_save_target: str = "draft"
    qianniu_browser_profile: Path = Path("data/qianniu_browser_profile")
    qianniu_auto_create_draft: bool = False
    qianniu_auto_save_draft: bool = False
    qianniu_default_price: str = ""
    qianniu_default_stock: int = 1
    qianniu_default_category: str = ""
    qianniu_default_format: str = ""
    qianniu_default_variant: str = ""
    qianniu_default_description: str = "【模型名称】{title}\n【文件格式】{format}\n【交付内容】{filename}\n【交付方式】数字文件"
    qianniu_form_selectors: dict[str, str] = field(default_factory=dict)
    rename_translation_provider: str = "mymemory"
    rename_glossary: str = ""
    telegram_access_mode: str = "api"
    exclude_forwarded_posts: bool = False
    telegram_api_id: int = 0
    telegram_api_hash: str = ""
    telegram_api_proxy_url: str = ""
    telegram_proxy_mode: str = "auto"
    telegram_ghelper_profile: str = ""
    telegram_api_dc2_server: str = ""
    telegram_session: str = "data/telegram.session"
    telegram_browser_profile: Path = Path("data/telegram_browser_profile")
    browser_executable_path: str = ""
    telegram_browser_headless: bool = False
    telegram_browser_timeout_seconds: int = 180
    download_start_timeout_seconds: int = 180
    download_start_grace_seconds: int = 30
    download_transfer_timeout_seconds: int = 3600
    download_workers: int = 4
    download_file_concurrency: int = 2
    telegram_download_engine: str = "telethon"
    archive_test_executable_path: str = ""
    archive_test_timeout_seconds: int = 600
    telegram_message_selector: str = ""
    telegram_attachment_selector: str = ""
    quark_cookie: str = ""
    quark_api_parent_fid: str = "0"
    quark_api_folder_path: str = ""
    quark_api_timeout_seconds: int = 60
    quark_api_file_concurrency: int = 2
    quark_share_expire_days: int = 7
    quark_folder_url: str = ""
    quark_browser_profile: Path = Path("data/quark_browser_profile")
    quark_headless: bool = True
    quark_timeout_seconds: int = 180
    quark_upload_input_selector: str = ""
    quark_file_row_selector: str = ""
    quark_share_button_selector: str = ""
    quark_share_link_selector: str = ""
    quark_share_create_button_selector: str = ""
    quark_folder_ready_selector: str = ""
    quark_cli_mode: str = "wsl"
    quark_cli_executable_path: str = "wsl.exe"
    quark_cli_wsl_distribution: str = ""
    quark_cli_node_command: str = "node"
    quark_cli_script_path: str = ""
    quark_cli_parent_fid: str = ""
    quark_cli_timeout_seconds: int = 3600
    quark_cli_share_expired_type: int = 1
    quark_cli_share_url_type: int = 1
    make_sfx: bool = False
    allow_executable: bool = False
    require_manual_review: bool = True
    allowed_file_extensions: tuple[str, ...] = (
        ".zip",
        ".7z",
        ".rar",
        ".pdf",
        ".doc",
        ".docx",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
    )

    def __post_init__(self) -> None:
        from .product_drafts import price_value, validate_qianniu_url
        validate_qianniu_url(self.qianniu_publish_url)
        if self.qianniu_save_target not in {"draft", "warehouse"}:
            raise ValueError("千牛保存位置须为草稿或仓库")
        self.qianniu_default_price = price_value(self.qianniu_default_price)
        for name, limit in (("qianniu_shop_name", 100), ("qianniu_default_category", 200),
                            ("qianniu_default_format", 80), ("qianniu_default_variant", 200),
                            ("qianniu_default_description", 12000)):
            value = getattr(self, name)
            if not isinstance(value, str) or len(value) > limit or "\x00" in value:
                raise ValueError("千牛发布模板格式无效：" + name)
        for name in ("qianniu_auto_create_draft", "qianniu_auto_save_draft"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(name + " 必须为布尔值")
        if self.qianniu_auto_save_draft and not self.qianniu_auto_create_draft:
            raise ValueError("自动保存千牛草稿前须启用自动整理资料")
        if type(self.qianniu_default_stock) is not int or not 1 <= self.qianniu_default_stock <= 999999999:
            raise ValueError("千牛默认库存须为 1 至 999999999 的整数")
        if (not isinstance(self.qianniu_form_selectors, dict)
                or set(self.qianniu_form_selectors) - {"shop", "title", "price", "stock", "category", "description", "images", "save", "success"}
                or any(not isinstance(v, str) or not 1 <= len(v) <= 1000 for v in self.qianniu_form_selectors.values())):
            raise ValueError("千牛页面适配配置无效")
        from .ghelper_proxy import validate_settings
        validate_settings(self.telegram_proxy_mode, self.telegram_ghelper_profile)
        self.telegram_proxy_mode = "auto"
        from .data_protocol import validate_endpoint
        import re
        if type(self.source_topic_id) is not int or not 0 <= self.source_topic_id <= 2147483647:
            raise ValueError("来源话题 ID 无效")
        if type(self.data_server_enabled) is not bool:
            raise ValueError("data_server_enabled 必须为布尔值")
        if self.data_server_backend == "auto":
            # Old configurations with database credentials retain direct database access.
            self.data_server_backend = "postgresql" if self.data_server_db_password and not self.data_server_url else "http"
        if self.data_server_backend not in {"postgresql", "mysql", "http"}:
            raise ValueError("同步方式须为云端服务、PostgreSQL 或 MySQL")
        if (not isinstance(self.data_server_db_host, str) or
                not re.fullmatch(r"[a-zA-Z0-9_.:\-]{1,253}", self.data_server_db_host)):
            raise ValueError("数据库主机无效，请填写 IP 或主机名")
        if type(self.data_server_db_port) is not int or not 1 <= self.data_server_db_port <= 65535:
            raise ValueError("数据库端口须为 1 至 65535 的整数")
        for value, label in ((self.data_server_db_name, "数据库名"), (self.data_server_db_user, "数据库用户")):
            if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.\-]{1,64}", value):
                raise ValueError(label + "须为 1 至 64 位字母、数字、点、下划线或连字符")
        if not isinstance(self.data_server_db_password, str) or "\x00" in self.data_server_db_password:
            raise ValueError("数据库密码格式无效")
        if self.data_server_db_tls not in {"require", "verify-full", "disable"}:
            raise ValueError("数据库 TLS 选项无效")
        if not isinstance(self.data_server_db_ca, str) or "\x00" in self.data_server_db_ca:
            raise ValueError("数据库 CA 证书路径无效")
        self.data_server_url = validate_endpoint(self.data_server_url)
        if (not isinstance(self.data_server_token, str) or
                (self.data_server_token and (not 12 <= len(self.data_server_token) <= 256
                 or any(not 33 <= ord(char) <= 126 for char in self.data_server_token)))):
            raise ValueError("同步密码须为 12 至 256 位英文字母、数字或符号，不含空格")
        if not isinstance(self.data_server_workspace, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", self.data_server_workspace):
            raise ValueError("工作空间须为 1 至 64 位字母、数字、下划线或连字符")
        if type(self.data_server_interval_seconds) is not int or not 5 <= self.data_server_interval_seconds <= 300:
            raise ValueError("同步间隔须为 5 至 300 秒")
        if self.data_server_enabled:
            if self.data_server_backend == "http":
                if not self.data_server_url or not self.data_server_token:
                    raise ValueError("启用服务器同步时必须填写数据服务地址和同步密码")
            else:
                if not self.data_server_db_password:
                    raise ValueError("启用数据库存储时必须填写数据库密码")
                if self.data_server_db_tls == "disable" and self.data_server_db_host not in {"127.0.0.1", "localhost", "::1"}:
                    raise ValueError("远程数据库必须使用 TLS；SSH 隧道可连接 127.0.0.1")
        if type(self.download_workers) is not int or not 1 <= self.download_workers <= 8:
            raise ValueError("download_workers 必须为 1 到 8 的整数")
        if type(self.download_file_concurrency) is not int or not 1 <= self.download_file_concurrency <= 2:
            raise ValueError("download_file_concurrency 必须为 1 到 2 的整数")
        if not isinstance(self.telegram_download_engine, str) or self.telegram_download_engine not in {"telethon", "tdlib"}:
            raise ValueError("Telegram 下载引擎必须为 telethon 或 tdlib")
        if type(self.quark_api_file_concurrency) is not int or not 1 <= self.quark_api_file_concurrency <= 3:
            raise ValueError("quark_api_file_concurrency 必须为 1 到 3 的整数")
        if type(self.quark_api_timeout_seconds) is not int or not 10 <= self.quark_api_timeout_seconds <= 600:
            raise ValueError("quark_api_timeout_seconds 必须为 10 到 600 的整数秒")

    @classmethod
    def from_json(cls, path: str | Path) -> "PipelineConfig":
        config_path = Path(path).resolve()
        payload: dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8"))
        # 源码配置通常位于项目 config/；便携包配置位于程序根目录。
        base_dir = config_path.parent.parent if config_path.parent.name == "config" else config_path.parent
        for key in ("inbox_dir", "work_dir", "output_dir", "telegram_session", "telegram_browser_profile", "quark_browser_profile", "qianniu_browser_profile"):
            if key in payload:
                value = Path(payload[key])
                payload[key] = value if value.is_absolute() else base_dir / value
        # 配置随便携包升级，但网页登录态应留在当前 Windows 用户的固定目录。
        # 只迁移默认相对路径；显式自定义或绝对路径继续遵循用户配置。
        if payload.get("telegram_browser_profile") == base_dir / "sample_data/telegram_browser_profile":
            app_data = os.environ.get("LOCALAPPDATA")
            if app_data:
                payload["telegram_browser_profile"] = Path(app_data) / "XianYuMaterialPipeline" / "telegram_browser_profile"
        if payload.get("telegram_session") == base_dir / "sample_data/telegram.session":
            app_data = os.environ.get("LOCALAPPDATA")
            if app_data:
                payload["telegram_session"] = str(Path(app_data) / "XianYuMaterialPipeline" / "telegram_api.session")
        if "allowed_file_extensions" in payload:
            payload["allowed_file_extensions"] = tuple(payload["allowed_file_extensions"])
        if "qianniu_browser_profile" not in payload:
            app_data = os.environ.get("LOCALAPPDATA")
            payload["qianniu_browser_profile"] = (
                Path(app_data) / "XianYuMaterialPipeline" / "qianniu_browser_profile"
                if app_data else base_dir / "data/qianniu_browser_profile")
        return cls(**payload)

    def ensure_directories(self) -> None:
        for directory in (self.inbox_dir, self.work_dir, self.output_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def browser_download_options(self) -> dict[str, Any]:
        return {
            "browser_executable_path": self.browser_executable_path,
            "start_timeout_seconds": self.download_start_timeout_seconds,
            "start_grace_seconds": self.download_start_grace_seconds,
            "transfer_timeout_seconds": self.download_transfer_timeout_seconds,
            "archive_test_executable_path": self.archive_test_executable_path,
            "archive_test_timeout_seconds": self.archive_test_timeout_seconds,
        }

    def cloud_upload_target(self) -> str:
        if self.upload_provider == "quark_api":
            return self.quark_api_parent_fid
        if self.upload_provider == "quark_browser":
            return self.quark_folder_url
        if self.upload_provider == "quark_cli":
            return self.quark_cli_parent_fid
        return self.cloud_folder
