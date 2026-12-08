# 本项目后续开发约定

开始开发前阅读 `PROJECT_DEVELOPMENT.md`，再查看本次改动涉及的实现及测试。该文件整理了技术栈、全部功能入口、模块职责、接口、数据和已知限制；代码变化后同步维护。

## 技术栈与入口

- Python 后端，标准库 `ThreadingHTTPServer` 提供本地 Web 服务；运行环境按 Python 3.11+ 准备，具体依赖见 `requirements.txt`。
- 前端是原生 HTML/CSS/JavaScript，页面位于 `xianyu_pipeline/static/workbench.*`；图标使用仓库内 Lucide。沿用现有组件和样式变量。
- 现有项目不需要 Node 前端构建。常规迭代不附带迁移 React/Vue、外部 UI 库或数据库；技术迁移必须属于明确任务范围。
- 主入口 `run_pipeline.py`，工作台 `--web-ui`，Windows 启动器 `start_ui.cmd`，构建 `build_portable.ps1`。

## 模块边界

- `web_ui.py`：请求验证、配置保存与任务编排；`workbench.py`：持久任务与本地预览。
- `adapters.py` + `download_scheduler.py`：Telegram API、媒体下载与并发。
- `channel_sources.py`：统一频道目录；`channel_catalog.py`：每频道消息和封面缓存。
- `quark_api.py` / `quark_cli.py` / `quark_browser.py`：上传方式；`naming.py`：中文命名。
- 工作台使用 `workbench-tasks.json`；传统 `pipeline.py` 使用 `manifest.json`，不能混用两种任务模型。
- Telegram 主入口仅支持 API + 单次运行；仓库中的 Telegram Web 代码属于历史保留实现。

## 业务与兼容约束

- 原文件名参与任务 ID，中文名/云端名不能改变任务身份或擅自重命名本地文件。
- ZIP/RAR 完整性校验、同名保护、取消后非空片段隔离必须保留；不能用模拟进度或界面卡片代替成功依据。
- 下载文件并发 1–2、单文件分块 1–8、共享媒体请求上限 8、队列最多 40；扩展时保留共享客户端和 session 约束。
- `link_pending` 只能核对原上传文件并补取分享，不自动重传；沿用原 provider、target、FID/任务 ID/哈希。
- 中文名生成、草稿与确认应用分开；云端改名当前只走夸克 API，保留扩展名、版本、比例、格式与分卷标识。
- 新配置/字段同步考虑 `PipelineConfig`、两个配置模板、后端验证/输出、前端表单及历史记录默认值。
- 保留旧任务原存储目录、逐频道缓存、迁移和重启恢复。关键 JSON 写入复用锁与临时文件替换。
- API Hash、Cookie、session、浏览器 profile、本机配置、数据、日志和构建产物不能进入提交或分发包。
- 保留 Host/Origin/路径校验、前端文本转义和外链校验；远程部署需要统一认证层与业务 POST 的校验逻辑。
- 不把闲鱼自动发布、持续监听、断点续传、EXE 自解压或多用户管理描述为当前已有功能。

## 界面约定

- 复用 `request()` / `post()`、`escape()`、`safeURL()`、`icons()` 以及现有列表/弹窗渲染函数。
- 轮询按任务 ID 更新，不覆盖未保存表单、选择、滚动及焦点。
- 新交互保留加载、错误、空状态、键盘操作及焦点返回；调整 DOM 时检查浏览器验收脚本的选择器。

## 验证与交付

- `pytest` 未列在运行依赖中，开发环境按需单独安装。执行与改动相符的测试：`.\.venv\Scripts\python.exe -m pytest tests -q`。
- 界面检查使用 `tests/check_workbench_ui.py`、`tests/check_channel_ui.py`、`tests/check_channel_picker_ui.py`；先配置可用浏览器路径。
- `tests/check_live_scan.py` 会访问真实历史网页登录态，不是离线 API 测试。真实下载/上传需要任务授权和可用账号环境。
- 便携包采用 PyInstaller `onedir`，保留完整目录、静态资源、授权声明和 cryptg；不能携带真实配置或浏览器登录态。
- 便携构建 `build_portable.ps1 -Name <名称>` 可指定新版本，默认 v56；桌面构建 `build_desktop.ps1` 使用 v63 后台生成 NSIS 单 EXE 安装包及更新元数据，均拒绝覆盖同名产物。
- 客户云同步使用 HTTPS 数据接口；当前使用一个固定同步密码绑定一个共享空间，所有电脑访问同一份业务数据。服务器只保存加盐密码哈希；设置后旧授权码失效，不回退。所有记录与图片请求都校验密码及空间。客户端默认离线，验证成功后开启；不向客户分发数据库密码或 SSH 密钥。数据库直连只保留为高级兼容入口。
- 同步管理位于 `/admin/`，独立管理员会话和同源 JSON POST 校验；管理员密码与同步密码分开。共享密码哈希及使用记录写入独立 `grants_file`，服务进程不得写数据库配置与管理员凭证文件。首次选择原空间，之后不可通过改密码切换空间；改密码或停用同步保留业务数据与原空间离线队列。旧授权管理只作为尚未切换模式时的兼容入口。
- 安装版配置位于 `%LOCALAPPDATA%/XianYuMaterialDesktop`，更新不得覆盖；首次启动可显式导入旧版 JSON，并保留原数据路径和固定账号目录。自动更新仅空闲、无未保存表单时安装，必须先用私有管道原子预留退出并等待后台保存结束。
- 交付说明写清改动、实际执行的验证及未验证事项；没有运行测试时不能宣称通过。
- 功能、接口、状态或依赖发生变化时同步更新 `PROJECT_DEVELOPMENT.md` 及相关使用文档。
