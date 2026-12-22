# 闲鱼素材流水线：项目扫描与后续开发基线

扫描日期：2026-11-20（Asia/Shanghai）。代码基线：`b3fe40f`。本文供后续开发、维护与交接沿用；功能变化时同步更新。

**分支提示（2026-11-24）**：第 1–11 节是上述提交的历史扫描，不能直接当作当前
`codex/server-storage` 分支的完整功能清单。当前分支已增加数据库存储、TDLib、
商品草稿等实现；数据库依赖及本机连接恢复说明见第 12 节，夸克扫码登录更新见第 13–14 节，
根目录当前源码构建入口及模型分组见附录 A、B。后续开发还应核对当前代码与测试。

扫描范围：项目入口、全部业务模块、静态页面、配置模板、构建脚本、第三方声明及测试目录。扫描前共有 64 个文件，其中 51 个 Python 文件；包含 22 个 `test_*.py` 模块、6 个 `check_*.py` 脚本。静态统计得到 330 个测试函数定义，**不是实际执行用例数或通过数**。

## 当前代码基线（2026-12-22）

- 当前交付版本为 `0.69.0`，根目录构建入口每次输出到 `outputs/desktop-build-<标识>/XianYuMaterialDesktop_v69_installer/`，后台构建名为 `XianYuMaterialPipeline_v69_product_workflow_backend`；构建脚本拒绝覆盖已有产物。
- 本版新增分包核对、多版本统一分享、店铺模板、批量编辑与淘宝仓库推送、按商品 ID 交付。多版本明细、模板库及分享期限由原电脑管理，旧同步协议只传商品基础记录。
- 频道目录读取失败或包含无效记录时会保留原文件并标记存储降级；云端同步只提交已读记录，不生成频道/话题删除标记。成功的完整扫描或显式频道删除会恢复删除语义。
- 云端同步收集本地头像、消息封面和任务图片时区分“本轮未读取”与“明确无图片”，缓存读失败不会覆盖远端资产；图片摘要流式计算且本地摘要缓存有上限，头像与同步图片采用临时文件、`fsync` 和原子替换。
- 服务端图片按摘要去重并随业务记录引用；当前没有自动删除无主图片的后台回收任务，生产环境仍需通过备份和容量监控管理长期孤立资产。
- 频道头像判断明确排除 Telethon `ChatPhotoEmpty`；头像图片和元数据同时使用临时文件，元数据包含图片摘要用于启动时一致性校验。
- 桌面自动更新的忙碌判断覆盖任务、频道图片/扫描、Telegram API 登录、TDLib 登录或文件传输、夸克登录、千牛店铺识别及云端同步；后台返回阻塞原因后才允许更新原子退出。
- 云端认证失败会暂停自动重试，网络或服务端异常使用有上限的指数退避；修正地址、密码或重新启用同步时会唤醒重试。
- Windows 桌面测试使用显式测试文件列表，避免 PowerShell/Node 对 `tests/*.test.cjs` 通配符的兼容问题。

本版验证范围见 [v0.69.0 发布说明](docs/release-v0.69.0.md)。离线测试不能替代真实账号验收。安装包禁止包含实际配置、账号 session、Cookie、浏览器 profile 或同步密码。本文含多个历史版本说明，发生冲突时应核对当前实现和测试。

### 软件简介（当前源码）

桌面版在“设置 → 版本与更新”显示软件简介和运行版本，入口沿用现有更新窗口
`desktop/update.html`，版本号由 `desktop/update-renderer.js` 读取。安装版与桌面便携包的
应用描述共用 `desktop/package.json` 的 `description`。功能变更时同步核对根目录和桌面版 README
的开头介绍，区分本地商品草稿、千牛草稿箱、淘宝仓库与人工上架。

### 工作台浏览器识别（当前源码）

`browser_profiles.detect_browsers()` 只读查询 Windows 当前用户和系统的 App Paths 注册表项及常见
安装目录，复用路径校验和 EXE 版本读取，按 Google Chrome、Microsoft Edge、Chromium 排序并去重。
识别过程不启动浏览器。`GET /api/config` 附加只读的 `browser_options`（`name`、`path`、`version`），
`browser_executable_path` 返回本次生效的路径。现有非空配置优先，失效时保留供用户修正，避免切换登录目录。
两个配置模板继续用空字符串，不写入开发机路径。工作台在浏览器操作开始前解析空路径，
夸克登录、网页上传、浏览器检查和千牛共用这一选择；不在任务轮询中探测。读取和重新检测不写配置，
保存表单时仍只写 `browser_executable_path`，不保存候选列表。未识别到浏览器时支持手动输入，
仅需 Telegram API 或已有 Cookie 的夸克 API 操作不依赖浏览器。命令行独立入口仍使用配置中的路径。
`launch_browser_context` 不再传入 `--enable-logging` / `--log-file`，避免 Windows 下 Chrome 109
为多个进程分别创建控制台；版本、目录、启动失败及断开事件仍写入程序运行日志。

### 夸克退出和换号（当前源码）

“设置 → 上传与存储”中 API 和网页模式共用退出入口。`POST /api/quark-logout` 只接受
`{"confirm":true}`，沿用同源校验和配置控制锁，任务、登录或桌面退出期间拒绝修改。
显式退出在一次配置替换中清空 `quark_cookie`、`quark_api_folder_path`、`quark_folder_url`，
将 `quark_api_parent_fid` 设为 `0`，并将 `quark_browser_profile` 切到同级的新专用路径。
这样重启或切换浏览器都不会复用旧会话。旧目录留在本机，不删除可能由其他配置引用的目录，
不撤销服务端登录、独立 CLI 授权，也不改历史上传任务与补链目标。普通配置保存仍忽略空 Cookie。
网页模式未填目录时只允许登录打开夸克网盘首页，上传仍要求有效目标地址。
前端退出时清空目录选择缓存并忽略旧轮询响应；保留其他未保存项。`test_quark_login.py` 可用
`BROWSER_TEST_PATH` 在临时环境验证 Cookie 与网页存储隔离；界面验收见 `README_TEST.md`。

离线回归见 `tests/test_browser_profiles.py`、`tests/test_quark_login.py` 和 `tests/check_quark_login_ui.py`。

### 商品整理与交付（2026-12-22）

- `product_delivery.py` 按原任务 ID、文件名、上传方式、原目录、FID、大小和可用哈希核对来源。`product_drafts.py` 为本机记录保存 `members`，单文件历史草稿兼容原 `task_id`；单件优先读取任务当前链接，补链、改名、更新分享同步原绑定草稿。组合使用专属分享，不使用第一个文件的链接。`delivery` 在列表、推送检查、复制和 ZIP 导出时重新推导，已过期、来源移除/变化、删除待确认或未取得统一分享时不输出 URL，`delivery.txt` 仅写原因。
- `share_created_at`、`share_expire_days` 记录实际生成时的策略，未知、旧记录和 CLI 期限不推定为永久。`normal/expiring/expired/invalid/unknown` 分别表示期限内、剩余不超过 3 天、过期、来源异常、待核对。按本机记录推算，不探测公网链接是否被撤销。`GET /api/drafts` 另返回 `versions`、`templates` 和当前 `share_days`。远端商品只读；成员明细、有效期、模板与发布位置绑定保留本地，不向旧版数据协议加字段。跨设备仅能依据同步的主任务和主 FID 判断关联。
- `product_workflow.py` 编排 `POST /api/drafts/review` 与 `/create`。`ids` 1–100 条，`mode=group` 只合并同频道/话题、不同版本、原夸克 API 绑定完整的普通文件，`separate` 为历史接口默认值。复用 `ChannelCatalog.model_index()` 与分包核对决定，不跨话题合并，不把分卷当成不同版本。查重按店铺比对任务、来源消息、文件哈希、FID、模型和版本，并显示已知淘宝商品 ID。自动整理按本次成功上传的文件分组；疑似重复及分包留给人工检查。
- 界面确认时整批提交 `shop` 和 `choices`，重算分组、核对模板修订、跳过未勾选项。可比哈希重复时不合并。新建组合商品时若所有成员均有明确格式标签，`product_format()` 去重生成 `format` 并展开详情中的 `{format}`；手工编辑、历史草稿和已提交商品的公开字段不自动改写。
- `POST /api/drafts/delivery` 按 `id/revision` 复制，`/renew` 在后台互斥任务中核对原文件，支持 `append` 追加同模型其他版本。`QuarkAPIStorageAdapter.share_verified()` 逐个核对原目录和 FID 后一次提交 `fid_list`，不搬动或重新上传；成功回执后再替换交付。追加不更改已保存商品的公开资料或提交状态。`POST /api/drafts/associations` 按任务或任一成员 FID 返回关联资料；存在关联时 `/api/cloud-delete` 必须带回已确认的 `associations`，已保存、保存中或待核对时拒绝删除。原删除任务回执仅复查，丢失任务 ID 也不能重发删除。
- `product_templates.py` 在 `.product-drafts/templates.json` 以锁和临时文件替换管理店铺模板。`POST /api/drafts/templates` 新增/更新/删除模板，只保存默认资料、标题前后缀、推荐条件和发布位置，不复制登录或自动提交开关。`/bulk` 最多 100 件，`fill=true` 只补空白，首次返回变更和 `preview` 摘要；确认时重新校验每条修订、只读状态和变更摘要后一次写入。套用的复制来源须与当前发布位置匹配。仓库类目按本次进程中核实的店铺与复制地址预检，实际提交仍检查页面。
- 手动和自动保存共用 `MAX_BATCH=20`；自动保存按上传请求顺序分批，取消、登录异常或回执不明确中止后续批次。页面交互见 `static/product-drafts.js`，验证见 `tests/test_product_workflow.py`、`tests/test_quark_api.py` 和 `tests/check_product_drafts_ui.py`。

### 千牛商品保存回执（当前源码）

`GET /api/drafts` 的 `template_issues` 与 `validate_adapter` 共用链接和控件检查，不启动浏览器。
界面按实际目标店铺、模板和表单显示下一步；工作台本地保存不要求完整模板。远端草稿归入
“其他设备”且只读。`qianniu_shop` 检测结果超过 15 分钟显示 `expired`，隐藏票据和候选；
确认接口同时校验时效、票据、候选和原店铺。确认或保存含店铺的模板返回 `bound_drafts`，
仅补绑本机符合条件的未绑定记录，保持原 ID、人工编辑和修订保护。若当前未绑定草稿有修改，
前端先保存再绑定。旧草稿空类目须显式采用模板类目，不随轮询批量改写。

仓库模板的“从店铺选择商品”调用 `POST /api/qianniu/products`（`shop`、`page`）；确认店铺且
仓库复制链接为空时自动打开。`qianniu_products.py` 复用专用浏览器及 `ShopDetector`，核对登录店铺，
按页读取卖家商品管理的可见行，拒绝冲突 ID，去重后只公开标题和 ID。请求每页 20 条、页码
1–500，搜索仅筛选当前页。`GET /api/drafts` 的 `qianniu_products` 返回 `task_id`、`stage`
（`reading/waiting/ready/expired/failed/cancelled`）、店铺、页码、`items` 和 `has_more` 或错误。
每次只保留一页内存候选，15 分钟过期；重新登录、确认或更换店铺清空候选。

`POST /api/qianniu/product-template` 接收 `shop`、列表 `task_id`、`item_id`，仅核对当前有效候选。
后端构造淘宝 v2 复制页地址，临时使用仓库模式调用 `read_categories`。两次操作分别返回任务 ID，
复用后台互斥和按任务停止机制。核对结果共用 `qianniu_categories`，另附列表任务 `source`、
`item_id`，核对通过后返回 `url` 和唯一类目。前端校验弹窗、表单快照、列表和核对任务后才允许
“使用此模板”，只回填链接、类目，仍需显式保存。无法识别商品管理页面时保留手动粘贴入口。

`POST /api/qianniu/categories` 接收 `target`、`shop`、`url` 和 `selectors`（仅 `shop`、`category`），
只对本次读取生效，复用千牛浏览器、任务互斥和停止机制。返回 `task_id`；`GET /api/drafts` 的
`qianniu_categories` 提供本次任务阶段 `reading/ready/failed/cancelled`、`items` 和失败说明。
`QianniuDraftAdapter.read_categories` 核对页面店铺；仓库复用复制链接、模板商品 ID 与
`#sell-field-category` 唯一路径校验，自定义草稿箱读取标准 `select` 的可选标签。
不填表、不提交、不保存配置。前端按任务、草稿、店铺和页面参数隔离结果，手动选择“填入”
后才更新表单。读取范围仅限当前页面，真实保存仍按原流程重新检查店铺与类目。

`qianniu_browser.py` 的 `draft` 模式只接受点击后新出现、整段文字明确表示草稿保存成功的提示，
不凭“草稿”和“成功”两个关键词判定。明确失败或超时未确认时抛出 `QianniuSavePending`，
由 `web_ui.py` 记为 `pending`，禁止自动重投。页面地址不一定是独立草稿链接。
`warehouse` 模式由 `qianniu_warehouse.py` 单独校验复制请求、放入仓库状态和新商品 ID 回执。
新建配置由 `config/*.example.json` 明确指定 `warehouse`，自动整理及自动保存关闭。
`PipelineConfig` 缺省值仍是 `draft`，避免旧配置升级后意外创建仓库商品。

手动推送先 `POST /api/drafts/preflight`（1–20 条 `entries: [{id, revision}]`，前端附带
店铺、位置和复制页地址 `destination`），返回每条的 `error` 及摘要；不启动浏览器、不改状态。
确认后 `/api/drafts/publish` 只提交通过项，重新检查目标、修订号和本地交付资料，实际处理前再次检查。
`QianniuDraftAdapter` 在任务线程按批延迟启动一个持久浏览器，每件独立新页，结束后释放 profile。
仓库模式核对复制源 ID，复用当前图片选择页可识别的带摘要图片，拒绝重名图片和不明的商品写入；
提交前先持久化 `warehouse_candidate_id`，只接受对应请求与新商品 ID 匹配的成功回执。
已确认商品 ID 由 `remote_url` 中的编辑链接解析，兼容旧记录及同步协议，附加在草稿列表输出
`warehouse_item_id`。`save_target`、`template_item_id`、候选 ID 及 `manual_retry` 是本机操作信息，
不向旧服务端增加同步字段。多版本交付仍保存为一件单规格商品，`variant` 不生成淘宝 SKU。

登录或账号异常、回执不确定时中止本批；已发送但结果不明、上次 `saving` 中断的记录进入 `pending`。
`/api/drafts/confirm` 对新仓库记录要求 `item_id` 与候选 ID 一致，排除模板 ID 和已关联 ID；
草稿及历史未知目标用原 `remote_url`。`/api/drafts/reopen` 必须提供 `id`、当前 `revision`
和 `confirmed_absent: true`，仅恢复未核实且无成功记录的本机 `pending`，自动流程跳过人工恢复项。
真实店铺页面、类目和图片空间仍需以店铺实际情况验证。

离线验证见 `tests/test_product_drafts.py`、`tests/check_product_drafts_ui.py` 和 `tests/test_qianniu_warehouse.py`。

## 1. 产品定位与整体架构

项目是面向 Windows 的本地素材工作台：从 Telegram 频道筛选 ZIP/RAR，选择下载、校验、查看配图，将素材上传夸克并生成分享链接，可人工确认中文名称。浏览器只是本地服务的界面，业务和文件操作在 Python 进程执行。

主界面有 7 页：频道消息、下载任务、上传任务、素材库、任务记录、来源频道、设置。

```mermaid
flowchart TD
    A[原生 HTML / CSS / JavaScript 工作台] -->|同源 HTTP JSON / 轮询| B[web_ui.py 本地服务与任务调度]
    B --> C[ChannelDirectory 频道目录]
    B --> D[ChannelCatalog 消息与封面缓存]
    B --> E[TelethonTelegramAdapter 下载与媒体请求]
    E --> F[DownloadScheduler 并发控制]
    E --> G[ZIP / RAR 校验]
    G --> H[TransferStore 任务记录与预览]
    B --> H
    B --> I[夸克 API / CLI / 网页 / 本地模拟]
    B --> J[NameTranslator 中文命名]
    B --> K[日志 / 下载诊断]
    L[命令行 run_pipeline] --> M[pipeline.py 素材整理]
    M --> N[manifest.json 待审核候选]
```

需要区分两条链路：

- **当前工作台链路**：直接管理原始 ZIP/RAR，任务写入 `workbench-tasks.json`，下载、上传分开操作，可开启本轮下载完成后自动上传。
- **传统流水线链路**：`run_pipeline.py` 默认执行 `pipeline.run_pipeline()`；读取消息、复制素材、展开 ZIP、拆分图片与交付文件，输出 `manifest.json`。`POST /api/run` 也能进入该链路，当前主界面的扫描按钮使用 `/api/download`。

两套记录没有统一的数据模型或自动双向同步，扩展时不能将它们当成同一份任务数据库。

## 2. 构建语言、技术栈与依赖

| 层次 | 当前采用 | 后续沿用方式 |
| --- | --- | --- |
| 后端与业务 | Python；类型标注、`dataclass(slots=True)`、`pathlib` | 保持现有 Python 模块组织与类型标注 |
| Python 版本 | 仓库未声明 `requires-python`；代码使用 `locale.getencoding()` 等接口 | 开发环境按 Python 3.11+ 准备；这是由代码推导的下限，未完成跨版本验证 |
| HTTP 服务 | 标准库 `ThreadingHTTPServer`、`BaseHTTPRequestHandler` | 沿用现有请求处理、校验及后台任务机制 |
| 并发 | `threading`、`asyncio`、`ThreadPoolExecutor` | Web 控制锁、Telegram 共享客户端及媒体请求上限继续生效 |
| 前端 | HTML5、CSS、原生 JavaScript，自执行函数与 DOM 操作 | 直接修改 `static/workbench.*`，无需前端编译 |
| UI 组件 | 项目自行实现的按钮、列表、筛选器、弹窗、详情栏等 | 复用已有结构、类名、渲染函数和样式变量 |
| 图标 | 本地 `lucide.js`，文件头标注 **v1.8.0** | 使用 `data-lucide` 和统一 `icons()`；保留授权声明 |
| 配置与存储 | JSON、JSONL、文件目录 | 保持现有记录兼容；关键 JSON 采用临时文件替换 |
| 测试 | pytest；Playwright 浏览器验收脚本 | 测试与浏览器验收按改动范围选择 |
| Windows 启动与构建 | CMD、PowerShell、PyInstaller | 继续提供源码启动和完整目录便携包 |

没有发现 React、Vue、TypeScript、Vite、Webpack、Tailwind、Bootstrap、Ant Design、Element Plus、Flask、FastAPI、Django 或业务数据库/ORM。没有 `package.json`、前端依赖安装流程、依赖锁文件、`pyproject.toml` 或仓库 CI 工作流。Node.js 只在可选夸克 CLI 执行链路中作为外部工具使用，不是前端构建要求。

`requirements.txt` 声明的是范围，不能当成当前机器已安装的精确版本：

| 依赖 | 版本范围 | 用途 |
| --- | --- | --- |
| `telethon` | `>=1.36,<2` | Telegram API 登录、频道扫描、文件与图片下载 |
| `cryptg` | `>=0.5,<0.6` | Telegram 原生加解密加速，便携构建要求启用 |
| `python-socks[asyncio]` | `>=2,<3` | Telegram 异步代理支持 |
| `playwright` | `>=1.45,<2` | 夸克网页自动化、历史 Telegram Web 适配和界面验收 |
| `httpx` | `>=0.28,<0.29` | 夸克 API / OSS 请求、MyMemory 翻译 |
| `pyinstaller` | `>=6.0,<7` | Windows 目录式便携包 |

`pytest` 被测试使用，但目前没有列入 `requirements.txt`，开发时需额外安装。RAR 校验依赖外部 7-Zip/UnRAR；夸克网页上传依赖外部 Chromium 浏览器；夸克 CLI 依赖单独安装并授权的 CLI，WSL 模式还需要 WSL/Node 环境。

## 3. 目录与模块职责

| 文件或目录 | 职责 |
| --- | --- |
| `run_pipeline.py` | 命令行总入口、上传/来源适配器选择、启动工作台、登录和诊断 |
| `start_ui.cmd` | 切换到程序目录，寻找便携 EXE 或源码虚拟环境，从 8765 起选择可用端口 |
| `build_portable.ps1` | 加解密自检、PyInstaller 打包、复制模板和启动器、生成分发 ZIP |
| `package_portable.py` | 按白名单打包，检查模板凭证、运行数据和 ZIP 完整性 |
| `config/test.example.json` | 工作台/便携包模板，空凭证，默认 `sample_data/` 目录 |
| `config/pipeline.example.json` | 传统流水线模板，默认 `data/` 目录 |
| `xianyu_pipeline/config.py` | `PipelineConfig` 字段、路径解析、并发参数校验与上传目标 |
| `xianyu_pipeline/models.py` | `SourceMessage`、`ProductCandidate`、UTC 时间和候选序列化 |
| `xianyu_pipeline/web_ui.py` | HTTP 路由、配置保存、校验、任务互斥、媒体入队、上传/命名编排 |
| `xianyu_pipeline/workbench.py` | `TransferStore`、任务身份、持久化、重启恢复、本地素材导入、预览和快照 |
| `xianyu_pipeline/adapters.py` | 来源/云存储协议、Telethon 主实现、本地模拟、历史 Telegram Web 和旧夸克适配 |
| `xianyu_pipeline/download_scheduler.py` | 同一 Telegram 客户端中的文件、分块和后台图片并发限制 |
| `xianyu_pipeline/archive_validation.py` | RAR 格式检查、调用外部测试程序、分类错误 |
| `xianyu_pipeline/channel_sources.py` | `ChannelDirectory`；已保存频道列表、账号频道合并、改名/移除/选择 |
| `xianyu_pipeline/channel_catalog.py` | `ChannelCatalog`；逐频道消息缓存、读取游标、封面及旧缓存迁移 |
| `xianyu_pipeline/quark_api.py` | 哈希、预上传、秒传、OSS 分片、完成回执、远端核对、改名和分享恢复 |
| `xianyu_pipeline/quark_cli.py` | WSL/native 命令构造、CLI 事件解析、停止/超时、上传与补取分享 |
| `xianyu_pipeline/quark_browser.py` | Playwright 上传、文件行定位、生成分享、网页登录与结果确认 |
| `xianyu_pipeline/browser_profiles.py` | 浏览器路径/版本、专用配置目录、锁和目录版本兼容 |
| `xianyu_pipeline/browser_download.py` | 历史 Chromium 下载监控、下载事件、取消及超时异常 |
| `xianyu_pipeline/naming.py` | 中文候选名、内置/自定义术语、在线翻译、名称校验及名称记忆 |
| `xianyu_pipeline/local_settings.py` | 默认本地配置的 Telegram 账号/网络设置备份、恢复与旧配置迁移 |
| `xianyu_pipeline/runtime.py` | 日志轮转、浏览器路径验证、加解密后端识别和离线自检 |
| `xianyu_pipeline/download_diagnostics.py` | 结构化诊断、分块计时、离线分析和 ZIP 导出 |
| `xianyu_pipeline/admin_auth.py` | 可选单管理员登录、会话、限流和认证请求拦截 |
| `xianyu_pipeline/cloud_gateway.py` / `cloud_admin.py` / `cloud_grants.py` / `cloud_shared.py` | 客户 HTTPS 同步、独立管理员同步管理、统一密码校验与使用记录存储 |
| `xianyu_pipeline/pipeline.py` | 传统流水线素材复制、ZIP 展开、图片/交付分类、候选及 manifest |
| `xianyu_pipeline/__init__.py` | 包入口说明 |
| `xianyu_pipeline/static/workbench.html` | 7 页共享页面结构及 3 个原生对话框 |
| `xianyu_pipeline/static/workbench.css` | 全站布局、设计变量、状态、组件和响应式样式 |
| `xianyu_pipeline/static/workbench.js` | 前端状态、同源请求、增量渲染、筛选选择、表单和事件 |
| `xianyu_pipeline/static/lucide.js` / `LUCIDE-LICENSE.txt` | 本地图标资源和授权 |
| `third_party/QuarkPan.LICENSE` | 夸克 API 参考实现的来源、固定修订号及 MIT 声明 |
| `tests/` | 单元/接口测试和独立验收脚本 |

## 4. 现有功能清单

### 4.1 频道与账号

- 首次 Telegram API 登录：从工作台打开独立终端，交互完成授权并复用本地 session。
- 配置 API ID/Hash、代理地址、DC 2 地址；界面显示凭证保存状态，Hash 不通过读取接口返回。
- 获取当前账号已加入的广播频道（包括归档），保存名称、头像、公开用户名或私有频道标识。
- 频道头像下载失败时保留已验证的本地缓存，下一次扫描继续尝试刷新；界面图片请求失败回退为频道首字母或图标，不显示破损图片。
- 账号频道扫描合并去重，保留自定义名称和本轮没有扫描到的已有频道；失败/停止不清空列表。
- 手动添加公开频道、修改显示名称、移除频道、切换当前来源；当前选中频道必须先切换到其他频道才能移除。私有频道要求当前账号已经有访问权限。
- 搜索式频道选择器供频道消息页使用；设置和任务筛选共享已保存频道目录。
- 每个频道独立缓存消息、游标及封面；切换不会删除其他频道缓存或历史任务。

### 4.2 频道消息页

- 通过 API 读取频道主帖中的 ZIP/RAR，不读取评论；默认包含转发帖，可配置排除。
- 显示文件名、文件大小、消息 ID、正文、时间、来源及封面；支持关键词搜索、多选下载和读取更早消息。
- 识别文件系列与分卷信息用于提示；这不是自动合并分卷功能。
- 每轮返回 1–100 条压缩包消息，默认 100；原始消息扫描上限为 `max(telegram_scan_limit, channel_message_limit * 10)`，现有参数上限使其最多 1000。
- 扫描过程中分批更新消息；显示连接、扫描、配图、结束/失败/取消状态及耗时。
- 列表封面缓存与按需高清图分开管理；支持放大缩小、最大尺寸图、失败重试和缓存复用。
- 读取消息列表不会下载压缩包；文件必须经下载操作入队。扫描过程中允许继续提交文件/图片请求。

### 4.3 下载与完整性校验

- 两种入口：下载页“扫描并下载”，或频道消息页勾选后下载；失败/取消/中断任务可重试。
- 默认同时下载 2 个文件，每个至少 8 MiB 的大文件默认 4 路分块；分块请求大小为 512 KiB。
- 所有文件分块和图片共享最多 8 个媒体请求；后台预览平时最多 4 路，有文件任务时新后台配图降至 1 路。
- 同一轮复用 Telegram 客户端与授权，不为并发下载复制 session。
- 下载页显示真实已传字节、速度、剩余时间、校验阶段及错误；进度超过 5 秒没有更新时快照清零速度。
- 下载启动/无进展和传输总时限可控；停止等待写入结束后保留非空片段到 `.unverified`。
- ZIP 使用内容 CRC 校验；RAR 检查签名后调用外部工具测试，区分缺少工具、密码、缺失分卷、损坏和超时。
- 完整性检查失败不作为正常完成文件上传；已有同名文件不直接覆盖。
- 列表队列单文件失败不阻断其他已提交文件；扫描批次失败会结束该批次并取消其他写入。
- 不支持断点续传；重试会重新下载，不会续接隔离的片段。

### 4.4 图片、详情与素材库

- 优先关联压缩包紧邻前一条照片或同组图集，最多 5 张，记录图片来源及消息 ID。
- 遇到文字、文件、视频、链接预览等边界不跨越；“相邻”是自动关联规则，不能作为图片归属证明。
- 图片失败不阻止文件下载，依次尝试附件缩略图及 ZIP 内图片；RAR 不必解压即可使用 Telegram 前置图集。
- ZIP 预览最多 3 张，每张上限 8 MiB、压缩比上限 200，排除加密条目并检查图片实际格式；以自生成文件名写入 `.previews`。
- 右侧详情展示图片切换、文件/来源/本地路径、校验和传输状态，可复制信息、打开来源、打开本地目录或分享链接。
- 素材库基于“已下载完成”的工作台任务筛选，不是独立数据库；可按校验状态及分享状态筛选。
- 启动时自动导入下载目录顶层尚未登记的 ZIP/RAR，并标记待校验；隐藏暂存目录不作为素材导入。

### 4.5 上传与分享

| 上传方式 | 能力及边界 |
| --- | --- |
| `local` | 将文件复制到本地模拟目录，用于离线验收；不产生真实夸克分享 |
| `quark_api` | Cookie/FID 配置检查，MD5/SHA1、预上传、哈希提交/秒传、流式分片、合并、完成回执、核对文件、生成分享；默认 2 文件并发，可设 1–3 |
| `quark_cli` | WSL 或 native 执行外部 CLI，解析上传进度，登录/检查账号，创建或补取分享；文件串行处理 |
| `quark_browser` | 使用专用浏览器目录，通过网页选择器上传和生成分享；只显示可确认的阶段，文件串行处理 |

- 一次选择 1–100 个已下载素材上传，上传前再次校验 ZIP/RAR；本地模拟完成的素材可再选择真实夸克上传方式。
- API 上传同批次同名检测；远端同名仅在内容检查通过时复用，避免只凭名称覆盖/复用。
- API 每个文件按服务器返回分片大小顺序上传分片；失败分片最多重试 2 次。进度区分哈希、核对、上传、合并、改名和分享阶段。
- `link_pending` 表示上传结果或分享待确认，后续调用 `share_existing()`；沿用原上传方式、目标目录、文件名、FID/任务 ID/哈希，不重新发送文件内容。
- API 支持根据原任务完成回执恢复 FID，并处理回执中的 Base64 哈希；没有原任务/FID 的同名文件需要内容验证。
- 可开启本轮下载完成后自动上传，处理该轮完成队列；它不是独立的定时后台监听服务。
- 分享有效期配置为永久、1、7、30 天；API/网页使用 `quark_share_expire_days`，CLI 使用其自身的 `quark_cli_share_expired_type` / `quark_cli_share_url_type`。
- 未完成 API 分片不支持跨重启续传。夸克 API 是网页内部接口适配，依赖接口与账号状态；本次没有验证真实账号。

### 4.6 中文命名

- 上传任务/素材库可打开命名弹窗，最多 100 条；生成候选、对照原名和图片编辑、保存草稿、确认应用。
- 使用已确认名称记忆、自定义术语、内置作品/角色别名和模型术语；可选仅本地或 MyMemory 在线翻译。
- 已匹配术语固定保留，只把其余原文片段发送在线服务；失败或无有效进展的片段保留原文，成功片段可保留。
- 内置作品/角色别名目前主要包含《命运石之门》和牧濑红莉栖相关英文写法，不能视为完整作品数据库。
- 遇到已识别作品/角色旁的单个未知英文标签会保留，提示未识别，不猜测作者/品牌音译。
- 保留 ZIP/RAR 扩展名、版本、比例、模型格式和分卷标识；检查 Windows 非法/保留文件名和 240 字节长度限制。
- 生成候选或保存草稿不改云端；确认后，已通过夸克 API 上传的素材按 FID 在原目录改名并重建分享；待上传素材保存确认名称，后续 API 上传时应用。
- 原始文件名、任务 ID、本地文件及哈希继续保留，云端名称单独记录；冲突不覆盖，失败单独显示可重试。
- 不提供识图、网络检索或自动语义核实；命名记忆按原文件名的不区分大小写键保存。

### 4.7 任务记录、设置与诊断

- 下载/上传/素材库/历史任务支持状态、关键词、来源筛选，多选和统计；任务刷新、重启后保留。
- 重启将活动下载改为 `interrupted`，上传中改为 `link_pending`，进行中的命名改为 `failed`。
- 设置分为来源与获取、浏览器与下载、上传与存储、中文命名；配置保存及主任务启动受控制锁保护。
- 任务运行中不能修改配置或频道；切换下载目录要求绝对路径和可写性，原文件不搬迁，历史任务仍使用原保存目录。
- Hash/Cookie 留空保存保留旧值；前端掩码不能成为新凭证。默认 `test.local.json` 支持当前 Windows 用户的 Telegram 设置恢复。
- 显示磁盘剩余空间、连接/忙碌状态和错误；日志区支持跟随、复制、手动刷新。
- 内存日志最多 500 条；普通日志单文件 5 MiB、5 份备份；下载诊断 JSONL 单文件 5 MiB、3 份备份。
- 下载诊断记录分块排队/等待/写盘、首字节、速度、DC、sender、进度回调等；可导出 ZIP（包含分析文本/JSON），也可命令行离线分析。
- `--download-check` 可离线检查 cryptg/OpenSSL/Python 后端及加解密一致性；不是实际网络速度测试。

### 4.8 可选管理员登录

`admin_auth.py` 已接入工作台，但默认不启用。设置 `WORKBENCH_AUTH_FILE` 后读取包含 `username`、`password_hash` 的凭证文件，使用 scrypt 校验密码，提供 `/login`、`/api/auth/login`、`/api/auth/logout`。

支持内存会话（8 小时）、最多 32 个会话、按来源地址限制登录尝试（15 分钟内最多 5 次）、HttpOnly/SameSite Cookie、同源请求校验及登出。`WORKBENCH_ALLOWED_HOSTS` 和 `WORKBENCH_SECURE_COOKIE` 调整认证层行为；这不是多用户系统。

**已知代码限制**：业务 `do_POST` 仍额外检查本机 host 和 HTTP Origin，没有完全沿用认证层的允许主机/HTTPS 配置。因此不能仅设置上述环境变量就认为远程域名或 HTTPS 写操作已支持；后续做服务器部署时需统一两层校验并补专项测试。

### 4.9 传统流水线与保留代码

- `LocalTelegramAdapter` 从本地 inbox 顶层读取文件并组成一条模拟消息；`pipeline.py` 复制允许类型的附件、展开 ZIP、分离图片与交付文件、生成标题及警告。
- ZIP 展开有路径越界检查。候选 ID 的 `fingerprint()` 基于文件名和大小，**不是文件内容哈希**。
- 只有存在交付文件且没有警告时才调用上传，当前只选第一个交付文件；候选及警告追加到 `manifest.json`。
- `require_manual_review` 和 `make_sfx` 等配置保留，但没有完整人工审批状态流或 EXE 自解压生成实现；不能因配置字段存在而宣称功能已实现。
- `TelegramBrowserAdapter`、相关浏览器下载监控和历史验收脚本仍在仓库中，但当前工作台及命令行主入口要求 Telegram API + 单次模式。
- 旧 `upload_provider="quark"` 的适配器保留兼容/注入接口，不是当前设置页可用的真实上传实现。
- 当前没有闲鱼账号登录、商品自动发布、订单/交易管理、自动定价、定时巡检或自动持续抓取功能。

## 5. 界面组件与交互约定

组件由 `workbench.html`、`workbench.css`、`workbench.js` 共同组成，没有外部完整 UI 组件库。

| 可复用部分 | 现有结构/入口 |
| --- | --- |
| 左侧导航和页面切换 | `views`、`setView()`、`?view=`、`history.pushState` / `popstate` |
| 主按钮/图标按钮/文字按钮 | `.primary`、`.danger-button`、`.icon-button`、`.text-button` |
| 状态筛选、搜索、多选 | `renderFilters()`、`filteredTasks()`、`renderSelection()` |
| 任务列表与统计 | `createRow()`、`updateRow()`、`renderList()`、`renderMetrics()` |
| 右侧详情 | `renderInspector()`、`inspect()`、`closeInspector()` |
| 频道消息、加载阶段 | `renderCatalog()`、`renderChannelLoading()` |
| 可搜索频道选择器 | `renderChannelOptions()`、`openChannelPicker()`，listbox/combobox 语义 |
| 图片放大弹窗 | `channel-preview-dialog`、`openChannelPreview()`、`loadChannelFullImage()` |
| 命名弹窗 | `naming-dialog`、`openNaming()`、`namingAction()` |
| 频道编辑弹窗 | `channel-editor-dialog`、`openChannelEditor()` |
| 表单保存和验证 | `formFields`、`loadConfig()`、`validate()`、`values()`、`saveConfig()` |
| 错误、通知和日志 | `setError()`、`notice()`、`renderLogs()` |
| 通用工具 | `request()`、`post()`、`escape()`、`safeURL()`、`icons()` |

设计变量：主文字 `--ink: #252c2e`、次文字 `--muted: #68777d`、边框 `--line: #e5eaeb`、主绿 `--green: #238267`、浅绿 `--mint: #f1f8f4`、错误 `--red: #b34f4e`、警告 `--amber: #946a22`。字体使用 Segoe UI / Microsoft YaHei；沿用深色侧栏、浅色工作区及现有响应式布局。

前端约定：

1. `state` 中的 `Map` / `Set` 维护任务、DOM 行、选择、筛选、图片及表单状态。按稳定任务 ID 更新行，轮询不能覆盖未保存输入、选择、滚动和焦点。
2. 同源 JSON 请求统一走 `request()` / `post()`；请求超时 15 秒。常规轮询 2 秒、媒体队列活动时 1 秒、页面隐藏时 10 秒；当前不使用 WebSocket/SSE。
3. 可变文本写入 HTML 前使用 `escape()`，外链经过 `safeURL()` / `externalURL()`，图标用 `icons()` 初始化。
4. 保留原生 `dialog`、aria 属性、状态播报、键盘操作、焦点返回、空状态和错误重试。保留既有选择器以兼容界面验收脚本。
5. 新增字段时同时检查前端字段分组、表单验证、后端允许字段、`PipelineConfig`、配置模板与秘密字段回显策略。

## 6. 持久化与状态契约

以下位置相对于配置解析后的目录；不要将它们写死为某台电脑的绝对路径。

| 路径/位置 | 内容与约定 |
| --- | --- |
| 源码 `config/test.local.json` / 便携包 `test.local.json` | 本机配置与凭证，不能提交或分发 |
| `inbox_dir/` | 下载完成的原始压缩包；工作台也可导入顶层历史文件 |
| `inbox_dir/.telegram-api-downloads/` | API 下载暂存 |
| `inbox_dir/.unverified/` | 非空未完成/校验失败片段，不能直接作为已完成素材上传 |
| `inbox_dir/.previews/` | 工作台从 ZIP 生成的有限预览 |
| `output_dir/workbench-tasks.json` | 下载、上传、命名和原存储目录记录 |
| `output_dir/channels.json` | 已保存频道目录 |
| `output_dir/.channel-catalog/<channel-key>.json` | 每频道消息、封面信息和游标 |
| `output_dir/channel-catalog.json` | 旧单文件缓存，访问相应频道时兼容迁移 |
| `output_dir/.channel-previews/` / `.channel-avatars/` | 频道列表封面/高清缓存及账号频道头像 |
| `output_dir/name-memory.json` | 人工确认的名称记忆 |
| `output_dir/logs/pipeline.log` | 普通运行日志及轮转文件 |
| `output_dir/logs/download-diagnostics.jsonl` | 结构化下载诊断及轮转文件 |
| `output_dir/manifest.json` | 传统流水线的商品候选 |
| `output_dir/cloud_fixture/` | 本地模拟上传结果 |
| `work_dir/message_<id>/` | 传统流水线复制/展开素材的工作目录 |
| `%LOCALAPPDATA%/XianYuMaterialPipeline/telegram-settings.json` | 默认配置名下共享的 Telegram API/网络设置，含凭证 |
| `%LOCALAPPDATA%/XianYuMaterialPipeline/telegram_api.session` | 模板默认 session 路径的用户级落点 |
| 配置的浏览器 profile 目录 | 专用浏览器登录状态、版本信息和占用锁 |

`config/` 中配置的相对路径以项目根为基准；其他位置的配置以配置文件父目录为基准。`sample_data/telegram.session` 默认路径在 Windows 上迁移到用户级目录；显式自定义路径继续遵循配置。共享设置恢复仅用于文件名 `test.local.json`，不覆盖已有完整账号配置，也不迁移其他业务设置。

任务身份使用 `sha256(channel_key + ':' + message_id + ':' + original_filename)[:24]`。必须保留原文件名作为身份的一部分；中文名和云端名不能替换该身份。存储字段 `storage_root` 绑定任务原目录，`upload_*` 绑定原上传，避免更换目录后错误读取/重复上传。

| 状态类型 | 现有值 |
| --- | --- |
| 下载 | `queued`、`downloading`、`validating`、`completed`、`failed`、`cancelled`、`interrupted` |
| 上传 | `waiting`、`uploading`、`link_pending`、`completed`、`local`、`failed` |
| 命名 | `idle`、`generating`、`review`、`approved`、`applying`、`completed`、`failed` |
| 校验 | `pending`、`passed`；失败原因主要通过任务状态/错误表达 |

关键 JSON 写入沿用锁、临时文件及替换方式；更新旧记录时给新字段补默认值。注意传统 `manifest.json` 当前为直接写入，不能笼统认为仓库所有文件都有原子保存保护。

## 7. HTTP 接口索引

所有路由位于 `web_ui.py`，认证入口位于 `admin_auth.py`。默认服务为 `127.0.0.1:8765`，启动器可能选择后续端口。

| 方法 | 路由 | 功能/主要参数 |
| --- | --- | --- |
| GET | `/` | 工作台 HTML，`?view=` 由前端解释 |
| GET | `/static/workbench.css`、`/static/workbench.js`、`/static/lucide.js` | 白名单静态资源 |
| GET / POST | `/api/config` | 读取非秘密配置 / 保存允许字段 |
| GET | `/api/workbench` | 任务、磁盘、目标目录及运行状态快照 |
| GET | `/api/logs` | 最近日志与运行状态 |
| GET | `/api/download-diagnostics/export` | 下载诊断 ZIP |
| GET / POST | `/api/channels` | 读取频道列表 / 添加 `{url, name}` |
| POST | `/api/channels/select` | 切换 `{key}` |
| POST | `/api/channels/rename` | 改名 `{key, name}` |
| POST | `/api/channels/remove` | 移除 `{key}` |
| GET | `/api/telegram-channels` | 账号频道扫描状态及统计 |
| POST | `/api/telegram-channels-scan` | 扫描账号频道，空对象参数 |
| POST | `/api/telegram-channels/select` | 保留的频道选择别名，参数 `{key}` |
| GET | `/api/channel-messages` | 当前频道的消息缓存 |
| POST | `/api/channel-scan` | 获取频道消息，`{older: boolean}` |
| POST | `/api/channel-download` | 下载当前缓存消息，`{ids: [message_id]}`，最多 20 个 |
| POST | `/api/channel-cover` | 获取高清/最大图，`{id, original?, prefetch?}` |
| GET | `/api/channel-preview/<message_id>`、`/api/channel-full-preview/<message_id>` | 当前频道封面/高清图 |
| GET | `/api/channel-avatar/<id>` | 保存的频道头像 |
| GET | `/api/preview/<task_id>/<index>` | 任务图片，限制在任务存储目录内 |
| POST | `/api/download` | 按当前配置扫描并下载 |
| POST | `/api/retry` | 重试下载 `{id: task_id}` |
| POST | `/api/upload` | 上传或核对待确认任务 `{ids: [task_id]}`，最多 100 个 |
| POST | `/api/names/generate`、`/api/names/apply` | 生成/确认应用名称，`{ids: [task_id]}`，最多 100 个 |
| POST | `/api/names/save` | 保存草稿 `{entries: [{id, name}]}`，最多 100 条 |
| POST | `/api/open-downloads`、`/api/open-task` | 打开下载目录/任务目录，后者传 `{id}` |
| POST | `/api/stop` | 请求停止当前任务 |
| POST | `/api/telegram-api-login` | 交互登录 Telegram |
| POST | `/api/quark-api-check` | 检查 API Cookie 和目标目录 |
| POST | `/api/quark-cli-login`、`/api/quark-cli-check` | CLI 登录/检查 |
| POST | `/api/quark-login`、`/api/browser-check` | 夸克网页登录/浏览器检查 |
| POST | `/api/quark-logout` | 确认退出本机夸克 API 和网页会话、重置上传目标 |
| POST | `/api/run` | 传统完整流水线 |
| GET | `/login` | 启用认证时的登录页 |
| POST | `/api/auth/login`、`/api/auth/logout` | 启用认证时登录 `{username, password}` / 登出 |

普通 JSON 请求体最大 65536 字节；认证登录请求最大 4096 字节。业务任务通常先返回“任务已启动/加入队列”，最终结果由轮询读取，HTTP 成功不等于下载或上传成功。参数错误通常为 400，任务冲突为 409，主机/同源限制为 403；不存在资源为 404。

主任务通常互斥，唯一受控例外是已打开的频道媒体队列允许追加下载/图片。队列未完成请求上限 40，以 `(kind, message_id)` 去重；主动高清请求优先于后台预取。修改接口时必须保留服务端校验，不能只依赖按钮禁用。

## 8. 主要配置基线

完整字段以 `PipelineConfig` 为准；页面可编辑字段以 `config_payload()`、POST 允许字段和前端 `formFields` 为准，三者并不完全相同。

| 配置 | 默认/范围/用途 |
| --- | --- |
| `telegram_access_mode` / `telegram_run_mode` | 当前入口限定 `api` / `once` |
| `source_channel_url` / `source_chat` / `fetch_mode` / `message_ids` | 工作台保存统一为 URL、空 chat、`recent`、空 ID 列表；CLI/适配器仍保留按 ID 模式 |
| `recent_message_limit` | 默认 20；适配器取 1–100 个有效压缩包消息 |
| `channel_message_limit` / `telegram_scan_limit` | 默认 100 / 200；前者 1–100，后者有效扫描参数 1–1000 |
| `exclude_forwarded_posts` | 默认 false |
| `telegram_api_id` / `telegram_api_hash` | 正整数 ID / 32 位十六进制 Hash；模板为空凭证 |
| `telegram_api_proxy_url` / `telegram_api_dc2_server` | 代理仅接受不带账号密码的 `socks5://主机:端口` 或 `http://主机:端口`；DC 2 地址只接受空值或 `149.154.167.50:443` |
| `telegram_session` | 默认会话路径，可按模板迁移到 Windows 用户目录 |
| `inbox_dir` / `work_dir` / `output_dir` | 下载 / 传统工作目录 / 任务缓存与日志；界面只开放下载目录修改 |
| `download_file_concurrency` / `download_workers` | 默认 2 / 4，范围 1–2 / 1–8 |
| `download_start_timeout_seconds` / `download_transfer_timeout_seconds` | 默认 180 / 3600 秒；Web 校验范围 1–86400 / 1–604800 |
| `archive_test_executable_path` / `archive_test_timeout_seconds` | RAR 测试工具路径 / 默认 600 秒 |
| `upload_provider` / `auto_upload_after_download` | 默认 `local` / false |
| `quark_cookie` / `quark_api_parent_fid` | API 凭证 / 默认根目录 `0` |
| `quark_api_file_concurrency` / `quark_api_timeout_seconds` | 默认 2 / 60；范围 1–3 / 10–600 |
| `quark_share_expire_days` | 类默认及测试模板为 7；流水线模板为 0；允许 0、1、7、30 |
| `quark_folder_url` / `browser_executable_path` | 网页目标文件夹 / 浏览器绝对路径 |
| `quark_browser_profile` / `quark_headless` / `quark_timeout_seconds` | 浏览器专用目录 / 类默认 true、测试模板 false / 默认 180 秒 |
| `quark_*_selector` | 网页上传、文件行、分享创建、链接及目录就绪选择器，依赖实际页面 |
| `quark_cli_mode` / `quark_cli_executable_path` | 默认 `wsl` / `wsl.exe`，可选 `native` |
| `quark_cli_wsl_distribution` / `quark_cli_node_command` / `quark_cli_script_path` | 外部 CLI 运行环境 |
| `quark_cli_parent_fid` / `quark_cli_timeout_seconds` | 空值使用 CLI 默认目录 / 默认 3600 秒 |
| `quark_cli_share_expired_type` / `quark_cli_share_url_type` | CLI 分享参数，均默认 1 |
| `rename_translation_provider` / `rename_glossary` | 默认 `mymemory`，可选 `local`；术语每行 `英文=中文` |
| `cloud_folder` / `allowed_file_extensions` | 传统流水线/本地模拟参数，不等于工作台 ZIP/RAR 范围 |
| `telegram_browser_*`、`telegram_*_selector`、`download_start_grace_seconds` | 历史 Web 下载配置，保留兼容，不代表主入口支持 Web 抓取 |
| `make_sfx` / `allow_executable` / `require_manual_review` | 默认 false / false / true；实现边界见 4.9 |

模板值与类默认值有差异，新增字段必须逐个检查两个模板，不能只修改其中一处。

## 9. 启动、测试与构建

以下命令在项目根目录的 PowerShell 执行。需要先安装可用的 Python 3.11+；若没有 `py` 启动器，可用实际 Python 路径替代第一条命令。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install pytest
if (-not (Test-Path config\test.local.json)) {
    Copy-Item config\test.example.json config\test.local.json
}
.\.venv\Scripts\python.exe run_pipeline.py --config config\test.local.json --web-ui
```

日常可执行 `start_ui.cmd`；源码分支要求 `.venv` 已准备好。首次账号配置通过界面完成，空凭证模板不具备在线扫描能力。

入口支持：`--config`、`--web-ui`、`--web-port`、`--no-open-browser`、`--telegram-api-login`、`--quark-login`、`--quark-api-check`、`--browser-check`、`--download-check`、`--analyze-downloads LOG_DIR`。当前没有命令行 `--host` 参数。

```powershell
# 离线加解密自检
.\.venv\Scripts\python.exe run_pipeline.py --download-check
# 测试；某些浏览器/外部工具相关用例按环境跳过
.\.venv\Scripts\python.exe -m pytest tests -q
# 浏览器验收：按本机实际安装位置设置
$env:BROWSER_TEST_PATH = "C:\Program Files\Google\Chrome\Application\chrome.exe"
.\.venv\Scripts\python.exe tests\check_workbench_ui.py
.\.venv\Scripts\python.exe tests\check_channel_ui.py
.\.venv\Scripts\python.exe tests\check_channel_picker_ui.py
# 离线分析现有下载诊断
.\.venv\Scripts\python.exe run_pipeline.py --analyze-downloads sample_data\output\logs
# 便携构建
.\build_portable.ps1
```

测试覆盖按模块分组如下：

| 测试 | 关注范围 |
| --- | --- |
| `test_pipeline.py` | 素材流水线及历史适配行为 |
| `test_telegram_api.py`、`test_download_acceleration.py`、`test_transfer_events.py` | API 下载、分块并发、取消、事件和进度 |
| `test_downloads.py`、`test_browser_profiles.py` | 下载校验、历史浏览器监控、profile 兼容 |
| `test_telegram_previews.py` | 相邻照片/图集关联及回退 |
| `test_channel_catalog.py`、`test_channel_loading.py`、`test_channel_media.py` | 缓存、渐进加载、高清图及媒体队列 |
| `test_channel_sources.py`、`test_joined_channels.py` | 来源列表、账号频道合并与保存 |
| `test_workbench.py`、`test_workbench_actions.py`、`test_web_api.py` | 任务记录、操作编排、API 校验与设置 |
| `test_quark_api.py`、`test_quark_cli.py`、`test_quark_stages.py` | 三种夸克实现及上传恢复 |
| `test_naming.py` | 术语、翻译、名称保护与记忆 |
| `test_download_diagnostics.py` | 日志、耗时分析及导出 |
| `test_local_settings.py`、`test_package_portable.py` | 本机配置恢复与分发包 |

独立脚本：`check_workbench_ui.py` 验收综合界面；`check_channel_ui.py` 验收频道页；`check_channel_picker_ui.py` 验收频道选择器；`check_ui_browser.py` 是综合界面检查的兼容入口；`check_portable.py` 检查已构建 EXE；`check_live_scan.py` 是访问真实历史 Telegram Web 登录态的诊断脚本，不应作为当前 API 主链路的离线测试。

当前测试目录没有独立的管理员认证测试文件；后续调整认证或远程部署行为时需要补充对应验证。

构建脚本当前版本名固定为 `XianYuMaterialPipeline_v55_download_acceleration`，产物在 `outputs/`。使用 `--onedir`，必须保留 EXE 与 `_internal` 整个目录。构建收集 Playwright、cryptg、httpx、静态资源及第三方声明，但不打包 Chromium、夸克 CLI、账号会话或真实凭证。已有同名输出/ZIP 时构建主动拒绝覆盖，发新版需更新版本名。源码发生新功能变化不代表该版本名已同步更新。

## 10. 后续开发必须保留的约定

1. 默认延续 Python + 标准库 HTTP + 原生前端 + Lucide 的架构。常规功能迭代不顺带引入新的前端框架、UI 库或数据库；确需迁移时先说明数据及打包影响。
2. 复用来源、频道目录/缓存、任务存储、上传适配器和命名模块的职责，不把业务堆进前端或复制一套独立状态。
3. 下载成功必须以文件完成和校验通过为依据；未知速度/进度诚实显示未知。失败残片不升级为正常素材，不覆盖同名已有文件。
4. 保留下载总请求上限、文件并发、队列去重、停止/取消和共享 session 约束；不能只提高单个并发数而忽略全局限制。
5. `link_pending` 必须核对原上传并补取分享，不能自动重传。保存并沿用原 provider、target、FID、任务 ID、哈希与文件名。
6. 生成中文名、保存草稿、确认应用继续分开；中文名不改变原任务身份/本地文件，云端改名后需要核对并更新分享。
7. 新字段同时处理旧记录默认值、配置模板、前后端校验与接口输出；保留频道缓存和本机设置迁移能力。
8. API Hash、Cookie、session、登录 profile、本机配置、运行数据和构建目录不提交、不进入示例与分发包。新增凭证字段同步调整返回值、日志和打包检查。
9. 本地服务路径/主机/同源验证继续存在；预览必须限定在记录所属目录内。界面新增内容使用现有转义与链接验证函数。
10. 测试按变化范围选择；界面改动补浏览器验收，网络适配改动覆盖超时、取消、失败及恢复。记录真实执行结果、跳过项和未做的账号验证。
11. UI 仅维护单一工作台状态，轮询不能破坏用户编辑。继续提供错误、空状态、键盘操作和焦点返回。
12. 更新功能时同步本文、相关 README/测试说明与 `AGENTS.md`。历史版本描述需显式标注，不能当成当前能力。

## 11. 常见需求从哪里改

| 需求 | 优先位置 | 联动检查 |
| --- | --- | --- |
| 页面/组件样式 | `static/workbench.html/css/js` | 选择器、响应式、键盘及浏览器验收 |
| 新增设置 | `config.py`、`web_ui.py`、两个配置模板、前端字段分组 | 默认值、范围、密钥回显、旧配置恢复 |
| Telegram 下载/加速 | `adapters.py`、`download_scheduler.py` | 全局并发、取消、隔离、校验与诊断 |
| 频道管理/读取 | `channel_sources.py`、`channel_catalog.py`、`web_ui.py` | 去重、自定义名、频道隔离、缓存迁移 |
| 上传/分享恢复 | 对应 `quark_*.py`、`web_ui.py`、`workbench.py` | 原目标、重复上传、状态持久化和本地文件变化 |
| 中文命名 | `naming.py`、`quark_api.py`、前端命名弹窗 | 原名身份、保护标记、冲突、草稿/确认边界 |
| 历史任务/文件路径 | `workbench.py` | 旧记录兼容、换目录、路径限制 |
| 日志/性能定位 | `runtime.py`、`download_diagnostics.py`、下载事件 | 脱敏、轮转及离线导出 |
| 登录/远程访问 | `admin_auth.py`、`web_ui.py` | 两层 Host/Origin 策略一致性，新增专项测试 |
| 打包/跨版本升级 | `build_portable.ps1`、`package_portable.py`、`local_settings.py` | 空模板、全部静态资源/声明、原生扩展及旧数据保留 |

本次交付仅新增开发基线和后续开发入口说明，没有修改上述业务行为。

## 12. 2026-11-24 当前分支与本机数据库环境补充

当前分支为 `codex/server-storage`。此前源码虚拟环境缺少该分支新增的依赖，
导致导入 `web_ui.py` 时出现 `ModuleNotFoundError: sqlalchemy`；
已按当前 `requirements.txt` 补齐依赖并验证工作台启动。当前运行依赖还包括
`tdjson==1.8.69`、`qrcode[pil]`、`SQLAlchemy`、`psycopg[binary]` 与 `PyMySQL[rsa]`，
精确约束以当前依赖文件为准。数据库功能已有实现，第 2 节“没有业务数据库/ORM”
仅描述旧扫描提交。

`database_storage.py` 使用 SQLAlchemy 连接 PostgreSQL 或 MySQL，
`server_sync.py` 管理本机缓存、持久同步队列及冲突；
`deploy/README.md` 说明连接方式，`deploy/server-mysql-status.md` 记录实际服务器环境。
`POST /api/data-check` 仅执行连接检查，成功不代表待同步项及冲突已经清空；
`GET /api/data-sync` 提供实际同步状态、最后成功时间与冲突信息。

此电脑已配置 MySQL `127.0.0.1:13306`，由专用 SSH 用户通过密钥转发到
服务器 `127.0.0.1:3306`。`start_ui.cmd` 调用 `start_database_tunnel.ps1`
启动并维护隧道。配置和密钥位于当前 Windows 用户的本地应用目录，
不应复制到仓库、示例模板或分发包。重新克隆仓库不会恢复这些电脑专属文件。
服务器 root 密码仅用于本次配置，不作为应用运行凭据保存。

本次连接验证包括真实数据库 `SELECT 1`、工作台连接检查以及隧道中断后的自动恢复，
未运行 pytest，也未执行 Telegram 下载、夸克上传或商品发布。

## 13. 2026-11-25 夸克扫码登录更新

当前分支已从 `21b4060` 更新到远程提交 `a7433f1`，新增
`quark_login.py`，通过专用浏览器会话获取适用于夸克 API 的 Cookie。
`POST /api/quark-login` 现在同时支持 `quark_api` 与 `quark_browser`；
API 模式会打开官方登录窗口，等待扫码，并在根目录读取验证成功后保存到本机配置，
已有有效会话可直接复用。网页上传模式保留原登录流程。

API 设置允许先保存空 Cookie；实际上传、目录读取和账号检查仍要求有效凭证。
前端通过 `/api/workbench` 的 `quark_login` 字段显示打开、等待、验证、完成、
取消或失败状态。等待上限约 5 分钟，关闭窗口或停止任务会取消；
失败、取消或验证后停止均保留原 Cookie。凭证不通过配置读取接口或状态返回。
此次更新未改变运行依赖。

本次实际验证：

- 在项目虚拟环境补装 pytest，执行 `test_quark_login.py`、`test_quark_api.py`、
  `test_quark_folders.py`、`test_web_api.py` 与 `test_workbench_actions.py`：
  270 项通过、1 项因未设置 `BROWSER_TEST_PATH` 跳过；指定本机 Edge 路径后单独补跑
  `test_real_browser_check_api_without_channel` 通过，合计 271 项通过。
- 使用本机 Edge 执行 `check_quark_login_ui.py` 与 `check_quark_folders_ui.py`，
  桌面、手机及 320px 窄屏检查均通过；使用临时配置及模拟账号接口。
- 未运行全量 pytest、其余界面验收或便携包构建；未执行真实账号扫码、
  Telegram 下载、夸克上传或商品发布。

## 14. 2026-11-25 夸克登录窗口与反馈修复

当前分支已从 `a7433f1` 快进更新到远程提交 `3bf0dc7`。
登录前会激活夸克页面，并尝试恢复已最小化的浏览器窗口；
窗口恢复异常仅记录错误类型，继续尝试激活页面，不输出凭证。
点击“夸克扫码登录”后立即显示请求状态，浏览器路径、表单校验和接口错误
同步显示在登录按钮旁。配置未修改时直接使用已保存设置，不再重复保存整份配置；
有未保存改动时仍先校验和保存。此次更新未改变运行依赖。

本次实际验证：

- 指定本机 Edge 路径，执行 `test_quark_login.py`、`test_quark_api.py`、
  `test_quark_folders.py`、`test_web_api.py` 与 `test_workbench_actions.py`：
  275 项通过，无跳过。
- 使用本机 Edge 执行 `check_quark_login_ui.py` 与 `check_quark_folders_ui.py`，
  桌面（1360×880）、手机（390×844）及窄屏（320×720）均通过；
  使用临时配置及模拟账号接口。
- 未运行全量 pytest、其余界面验收或便携包构建；未执行真实账号扫码、
  Telegram 下载、夸克上传或商品发布。

## 15. 2026-11-30 任务历史图片恢复

下载、上传、素材库与任务记录共用 `TransferStore` 的 `image_paths`，经
`GET /api/workbench` 输出图片地址，再由 `/api/preview/<task_id>/<index>` 提供图片。
本地自动导入 ZIP/RAR 的来源为 `local-inbox`、消息 ID 为 0；旧版启动补图跳过了
这些记录，RAR 又不走 ZIP 图片提取，因此即使频道缓存有图片，四个页面仍无图片。

`ChannelCatalog.task_previews()` 集中查找已缓存图片：有消息 ID 的任务按原频道、
话题和消息 ID 定位；本地导入任务按原文件名（忽略大小写）及正整数字节大小匹配
全部有效频道缓存，只有唯一一条匹配时才关联，多条匹配不猜测。逐频道文件优先于
旧版单文件缓存，图片仍须属于 `.channel-previews` 并通过现有图片格式检查。
优先使用已缓存图集/高清图，再回退到中图，最多 5 张。

`TransferStore.recover_catalog_previews()` 修复缺图或本地图片失效的记录，跳过已移除、
其他设备以及已有有效预览的任务；把图片复制到该任务原 `storage_root` 下的
`.previews/<task_id>`，保留任务 ID、来源、校验及上传绑定，只更新图片元数据和更新时间。
启动、设置保存（含下载目录导入）、频道扫描成功与按需图片加载成功后执行恢复；
新入队任务也复用同一图片查找规则。普通状态轮询不触发补图或 Telegram 网络请求。

任务图片地址带已有 `image_version()` 计算的 `v` 参数，恢复或替换文件后地址随版本变化，
使前端放弃旧的加载失败状态。预览接口继续支持旧无版本地址，并复用已有文件版本缓存响应。

文件名与大小的关联仅用于展示，不能当作内容哈希、下载校验或上传核对依据。
没有唯一匹配或可用缓存的 RAR 不会被自动解压或发起新下载，仍显示文件图标。
本次无需新配置、运行依赖或任务记录迁移。回归覆盖见
`tests/test_task_previews.py` 与 `tests/test_image_recovery.py`。

实际验证：相关 7 个测试模块曾完整通过 265 项；最终复测为 264 项通过、1 项既有
`test_catalog_writers_use_valid_unique_atomic_files` 在 Windows 锁文件初始化 `flush()`
处偶发 `PermissionError`，该用例随后单独复测通过。本次未修改该锁实现，不能把复测通过
当作已排除并发写入风险。没有运行全量测试或构建便携包。

使用三条真实历史记录和已有照片的独立副本启动测试服务，经 Chrome 检查下载、上传、
素材库和任务记录：1360×900 桌面及 390×844 手机共 8 个视图，所有缩略图和详情图
均成功解码，无页面脚本异常。验收截图和结果位于本机忽略目录
`outputs/task-image-verification-20261130/`。测试不读取账号凭证，不执行真实下载、上传或发布。
自动审批策略拒绝停止原服务，原服务尚未重启；重新启动后才会应用这次源码修复并补齐实际记录。

## 16. 2026-11-30 Windows 桌面包

桌面入口在 `desktop/main.cjs`，复用原生前端与 Python 业务。`Backend` 启动独立
子进程，通过私有标准输入/输出管道接收 `desktop-ready` 动态端口和退出指令；
`run_pipeline.py --desktop --web-ui --no-open-browser --web-port 0` 接入
`DesktopHost`。端口绑定后更新 Host/Origin 校验，退出期间拒绝新增业务任务。
窗口关闭经“保存并退出”确认，设置停止标记并等待运行任务保存后关闭后台；
父进程管道关闭也触发清理。浏览器版入口继续可用。

Electron 渲染器关闭 Node 集成、开启上下文隔离与沙箱；窗口仅加载自身本地工作台，
外链由系统浏览器打开，文件导出限于已有诊断和商品资料接口。提供单实例，暂不含
托盘、安装器或自动更新。配置、账号状态与下载路径沿用当前项目规则，未统一迁移。

`build_portable.ps1` 新增 `-Name` 供桌面后台构建使用，保留原默认版本及禁止覆盖规则。
`build_desktop.ps1` 生成 `XianYuMaterialDesktop_v57` 及同名 ZIP，包含 Electron 45.5.0、
PyInstaller 目录式后台、TDLib、cryptg、静态资源和第三方声明。无需用户安装 Python
或 Node.js；夸克网页相关功能仍需系统 Chrome/Edge，RAR 校验仍需 7-Zip/UnRAR。
构建阶段用异步目录复制避免本机 Node 24 在中文源路径递归 `cpSync` 时异常退出。
官方 Electron 下载缓慢时可显式指定镜像，仍按锁定版本包内校验和验证二进制。

本次开发态与打包后实际 EXE 的 Electron 离线验收均通过：窗口加载、渲染隔离、
设置保存、诊断与商品资料导出、剪贴板、外链限制、单实例、取消退出、确认退出与后台清理。
Python 桌面生命周期与图片恢复相关 3 个测试模块共 24 项通过，Node 安全测试 3 项通过；
构建前后 cryptg 与 TDLib 自检通过。没有执行真实账号下载、上传或商品发布。

分发检查 `package_desktop.py` 使用 Electron 文件、后台依赖包及静态资源白名单，
拒绝本机配置、历史任务、会话、profile 等运行数据；程序根 `test.local.json` 和
内嵌 `resources/test.example.json` 必须同时存在且与空凭证模板完全一致。
扩展依赖、Electron 文件结构或后台版本时同步调整白名单与测试。
相关桌面/便携包测试合计 39 项通过。Web API 与桌面生命周期组合测试 13 项通过、
1 项缺少浏览器路径跳过；指定本机 Chrome 后已补跑该用例通过。
最终 ZIP 已重新生成并通过 CRC，解压到独立中文路径后的实际 EXE 再次完成同一套验收。

## 17. 2026-11-30 频道消息顶部操作

将原有搜索式频道选择器移至页面顶部，桌面与手机均直接显示；选择后复用
`/api/channels/select` 切换缓存范围，不自动扫描或下载。论坛话题继续通过独立的话题
下拉框选择。打开、编辑、删除图标紧邻“获取频道消息”，始终使用当前已保存频道；
没有公开链接时禁用打开。当前频道仍禁止直接移除，先切换到其他频道后在来源频道管理
中删除原频道。管理入口保留添加频道、获取账号频道和管理其他频道的功能。

顶部频道选择、操作按钮使用现有键盘、搜索、错误与忙碌状态；保存当前频道名称后
将焦点返回编辑按钮。获取按钮与三个图标作为整体换行，避免窄屏将它们拆开。
旧服务持有旧 HTML 时，前端初始化将原选择器移动到顶部并补充按钮，无需迁移记录。
不新增配置、依赖或后端接口。既有 v57 桌面分发包未重建。

离线验收入口 `tests/check_channel_header_ui.py` 使用临时服务和模拟账号接口，覆盖
搜索、即时切换、失败保留当前频道、编辑、焦点返回、忙碌与空列表、删除保护，以及
1360/1024/768/390/320 像素布局。话题验收改为核对独立话题选择框和频道下拉框说明。

实际验证：顶部操作与旧 HTML 兼容验收、论坛话题验收均通过，覆盖桌面、手机及
320 像素窄屏；频道目录与论坛相关单元测试 29 项通过。额外运行 `check_channel_ui.py`
时，宽屏和桌面流程完成，手机流程在素材库移除记录后的横向溢出断言失败，尚未修复，
不能将整套频道界面验收记为通过。本轮未执行真实账号操作或重新构建桌面包。

## 18. 2026-11-30 v58 桌面交付

`build_desktop.ps1`、Electron 主进程、构建脚本、包版本及分发白名单同步升级为 v58。
新后台名为 `XianYuMaterialPipeline_v58_electron_backend`，桌面目录与压缩包名为
`XianYuMaterialDesktop_v58`，保留既有 v57 产物且拒绝覆盖同名版本。
运行方式、配置路径和登录状态规则沿用第 16 节；依赖版本没有变化。

v58 包含第 17 节频道顶部下拉选择和相邻操作，以及第 15 节任务历史图片恢复。
`desktop/check-desktop.cjs` 增加实际窗口中的频道新增、下拉搜索、切换、编辑、焦点返回
及按钮位置检查，使用临时目录和虚构频道，仅调用本地目录接口，不登录账号或读取远端消息。

实际验证：桌面生命周期与两种分发包测试共 42 项通过，Node 安全测试 3 项通过。
构建前 cryptg 与 TDLib 自检、构建后的 TDLib 自检通过。实际 v58 EXE 以及最终 ZIP
解压到独立中文路径后的 EXE 均通过完整 Electron 离线验收，涵盖设置保存、频道操作、
诊断和商品资料导出、剪贴板、外链限制、单实例、取消/确认退出及后台清理。
官方 Electron 下载请求失败后使用脚本支持的镜像获取同一固定版本，保留校验和验证。

最终 ZIP 为 261216662 字节（249.1 MiB），1728 个文件；CRC、分发白名单及空凭证模板
检查通过，包内 `workbench.html/js/css` 与当前源码逐字节一致。SHA256：
`8FFB4DC1257737EE7BA02CB7950915B88C94F96BC7969D0645C5245AB96CCB0A`。
未执行真实 Telegram 下载、夸克上传或千牛发布。第 17 节记录的素材库手机横向溢出
仍未修复，不能以本次桌面验收替代全部业务或手机界面测试。

## 19. 2026-12-05 v59 根目录桌面包

桌面构建名称、Electron 包版本、后台 EXE、分发白名单及相关测试同步更新为 v59，
重新构建当前源码，保留旧版产物。构建输出仍位于 `outputs/XianYuMaterialDesktop_v59`；
本次交付的完整 ZIP 另外放到项目根目录 `XianYuMaterialDesktop_v59.zip`。
根目录桌面 ZIP 已加入 Git 忽略规则，不携带账号配置、会话或历史数据。
业务功能、依赖和外部工具要求沿用第 16–18 节，本次不改变下载或上传流程。

实际验证：桌面生命周期及桌面/便携分发包测试 42 项通过（167 条测试环境警告），
Node 安全测试 3 项通过；构建前 cryptg 与 TDLib 自检、打包后台 TDLib 自检通过。
构建后的 EXE 以及根目录 ZIP 解压到独立中文路径后的 EXE 均通过 Electron 离线验收，
覆盖配置保存、频道下拉切换/搜索/编辑、导出、剪贴板、外链限制、单实例及退出清理。
ZIP 已通过 CRC 和分发白名单检查，两个配置模板均为空凭证且与源码模板一致；
解压后的 `workbench.html/js/css` 与当前源码逐字节一致。
最终包包含 1728 个文件，261216588 字节（249.1 MiB），SHA256 为
`604EF260B40B45FFDDA8D67CF6E3A4895A3E9FAB60905B97B3E5B7A71406B3D5`。
未在另一台干净 Windows 电脑验收，未执行真实账号下载、上传或发布；
第 17 节记录的素材库手机横向溢出未在本轮修复。

## 20. 2026-12-05 Telegram 二维码时钟偏差修复与 v60

本机使用隔离的未授权会话复现 v59 一直显示 `qr_pending`。真实登录令牌的到期时间
按 Telegram 服务器 UTC 返回，而本机时间快约 304 秒；旧图片接口和 Telethon 默认
`QRLogin.wait()` 都按本机时间计算到期，导致新令牌立即过期并反复请求，不是二维码
图片依赖缺失。此次未调整系统时间，未扫描或授权账号，也未修改已有 Telegram 会话。

`telegram_login.py` 按 Telethon 当前连接的 `time_offset` 校正令牌有效期，显式传入
`qr.wait(timeout=...)`，图片读取和状态倒计时统一使用单调时钟。仍保留到期刷新、
取消、手机号和两步验证流程；日志只记录有效期和时间偏差，不包含令牌或二维码内容。
旧版可在 Windows 日期和时间设置中开启自动设置时间、点击“立即同步”后重试；
连接阶段的代理失败仍需单独排查。桌面构建、后台名称及分发检查同步升级为 v60，
保留旧版产物，业务下载上传流程与依赖版本不变。

实际验证：登录、代理、桌面生命周期及两种分发包相关测试 115 项通过（170 条环境警告），
覆盖正负时钟偏差、生成后系统时间调整、二维码刷新、取消和两步验证。修复后源码真实
连接约 10 秒生成可解码 PNG（450×450，有效期约 29 秒），随后取消并清理隔离会话。
登录 UI 离线验收完成桌面流程，但在 390 像素手机视口的页面横向溢出检查失败，
不能将整套登录 UI 验收记为通过；本轮不扩展到手机设置页布局调整。

v60 构建前 cryptg 与 TDLib 自检、构建后 TDLib 自检通过，Node 安全测试 3 项通过。
实际桌面 EXE 完成 Electron 离线验收，并用独立临时配置及未授权会话真实连接 Telegram，
约 11 秒在窗口显示 450×450 二维码，持续显示与有效期倒计时正常，取消后清理会话。
真实测试沿用本机浏览器 Ghelper 线路，没有扫描或完成账号授权，未执行下载、上传或发布。
未在另一台干净 Windows 电脑验证。包内配置保持空凭证，已有本机会话与代理配置未改动。

完整分发包为根目录 `XianYuMaterialDesktop_v60.zip`，另保留 `outputs/` 构建产物。
ZIP 通过 CRC、文件白名单与两个配置模板检查，静态资源与源码逐字节一致；
包含 1728 个文件、261217583 字节（249.1 MiB）。SHA256：
`F00AC88F5734261F23DEF9239B578701D66284BAC35411FC9CE28FCC06A6712C`。

## 21. 2026-12-05 v61 安装版与自动更新

`build_desktop.ps1` 构建 v61 Python 后台，`desktop/build-installer.cjs` 使用
electron-builder 26.18.0 生成 Windows x64 NSIS 离线安装器。产物为单个
`XianYuMaterialDesktop-Setup-0.61.0.exe`，支持选择目录、桌面/开始菜单快捷方式与卸载。
后台在安装目录使用固定名称 `resources/backend/XianYuMaterialPipeline.exe`，
Electron 仍为 45.5.0，无需安装 Python 或 Node.js。原便携版构建入口继续保留。

安装目录只放程序，配置固定到 `%LOCALAPPDATA%/XianYuMaterialDesktop/test.local.json`，
新建素材、缓存与记录也位于该用户目录。`app-paths.cjs` 通过独占临时文件及原子发布
初始化配置，不覆盖已有配置；首次启动可显式导入旧 JSON。导入保留原绝对路径，并按
原加载规则解析相对路径，素材和任务记录继续使用原目录。Telegram 默认会话继续沿用
`%LOCALAPPDATA%/XianYuMaterialPipeline/telegram_api.session`，卸载保留个人数据。

electron-updater 6.8.11 使用 `zhanzongxiang/xianyushanghuo` 的公开 GitHub Releases。
启动 10 秒后及每 4 小时检查稳定版本，发现新版显示隔离的更新窗口；设置中的
“版本与更新”和应用菜单可手动检查。用户点击下载后显示真实进度并校验 SHA512，
点击重启才安装，普通退出不自动安装。检查更新需要能访问 GitHub 的网络，和业务代理分别工作。
更新桥接仅接受对应窗口、主框架和来源，渲染器不暴露 Node 或发布凭证。

安装前先检查任务、Telegram 登录和未保存的配置/商品草稿/模板，随后通过私有管道
`prepare-update` 在后台控制锁内复核并设置关闭标志，拒绝新 POST，等待后台退出。
NSIS 仅在静默更新请求下直接拉起安装后的 EXE，避免依赖 Explorer 快捷方式重启。
安装器启动失败会显示错误并退出已停止后台的窗口，个人数据保留供下次启动。

`package_desktop.py --validate-installer` 检查安装版资源白名单、空凭证模板、更新配置
和禁止携带的运行数据；`publish_desktop_release.py` 只发布 EXE、blockmap 与 latest.yml，
先建草稿，核对上传大小与可用哈希后公开，绑定指定的已推送完整提交号。
尚未配置 Windows 代码签名证书，系统可能显示未知发布者；本版不含托盘功能。

实际验证：相关 Python 测试 121 项通过（175 条环境警告），Node 测试 58 项通过；
构建前 cryptg/TDLib 自检及构建后 TDLib 自检通过。最终包白名单检查通过（1728 文件），
实际 EXE 离线验收覆盖界面、配置、频道切换、导出、隔离、单实例和退出清理。
在本机实际静默安装后验证用户目录配置、设置保存及更新窗口；本地更新源使用最终
安装器，模拟旧版本，完成真实下载与 SHA512 校验、未保存表单阻止更新、后台关闭、
静默替换、自动重启及配置保留。该测试未发布虚构版本，不等同于真实两版本的远程升级。
尚未在另一台干净 Windows 电脑验收，未执行真实账号授权、下载、上传或商品发布。

最终安装文件为 194614304 字节（约 185.6 MiB），复制到项目根目录交付；SHA256：
`10A3BF54579B80C313365149504886871C5073896ACAD6A8A274B55E76AF1CBB`。

## 22. 2026-12-06 v62：HTTPS 授权同步

客户同步链路改为桌面应用 → HTTPS 数据接口 → MySQL，默认本地使用。
`cloud_gateway.py` 复用 `SQLDatabase` 和原 `/v1/health`、`/v1/sync`、`/v1/assets/<sha256>`
协议。数据库密码留在服务端 `gateway.json`，授权码随机生成，仅保存 SHA256 摘要；
每次请求重新核对启用状态及绑定空间。记录、图片、操作、变更游标都按服务器授权空间访问，
客户端空间不能授予权限。可用 CLI 发码、按摘要停用，并发修改使用文件锁及原子替换。
服务拒绝非允许 Host、浏览器 Origin 和跨站请求；部署模板配置 HTTPS 代理、请求体与速率限制。

新增本机 `POST /api/data-connect`，只接收服务地址和授权码，验证后保存服务端返回的空间并
开启同步。验证失败不写入配置；网络请求期间释放控制锁，保存前复核配置、任务和退出状态。
更换服务地址必须重新输入授权码，配置保存入口同样校验，避免把已保存码发到其他服务。
原 `POST /api/data-check` 同时支持 HTTP 健康检查与高级数据库连接检查，不写业务记录。

设置页提供“验证授权并开启同步”和“关闭云端同步”，工作空间自动填写且只读，
数据库配置置于高级兼容入口。云端操作不覆盖其他未保存表单；轮询复用已有状态刷新。
修复设置视图手机侧栏被后置 CSS 宽度覆盖及设置操作区不能换行导致的横向溢出。
源码默认 HTTP 同步关闭；两份分发模板无授权码、数据库密码和会话。
`PipelineConfig` 的旧自动选择在已有数据库密码、无 HTTP 地址时保留 PostgreSQL 兼容。

HTTP 队列目标改按服务地址及空间绑定，换码保留设备 ID、游标、冲突和待同步操作；
自动迁移旧版包含授权码的 HTTP 目标，不清理其他目标的历史队列。
数据库直连切换 HTTP 属于新目标，首次连接会重新核对/导入本机缓存；迁移前应先处理
原数据库同步目标的未提交删除与冲突，不能把旧目标队列的保留理解为已完成自动跨协议迁移。
下载、校验、夸克上传、分享恢复、任务身份和本机素材目录沿用原实现。

桌面版本及安装器目标升级为 0.62.0。安装配置迁移仅处理项目旧默认 PostgreSQL
或 `127.0.0.1:13306` MySQL 配置：先保存原始 JSON 的当前用户私有备份，
再切换关闭的 HTTP 同步并移除活动数据库密码；路径、任务及账号配置保留。
自定义数据库与显式 `--config` 不自动改写。分发检查拒绝携带该私有备份。
`deploy/README.md` 改为 HTTPS 部署、发码、停用和验证说明，原直连维护说明保留到
`deploy/direct-database.md`。新增服务端最小 MySQL 依赖清单，客户端运行依赖不变。

本轮实际验证：同步、数据库、Web API、任务操作、桌面生命周期及分发相关测试
265 项通过、2 项跳过；指定 Chrome 后，补跑原跳过的真实浏览器连接检查 1 项通过。
Node 桌面测试最终 78 项通过；开发态 Electron 离线验收通过，包括窗口隔离、配置保存、频道操作、
导出、剪贴板、链接、单实例和退出清理。`check_cloud_sync_ui.py` 在 1360×880、390×844、
320×720 下通过，覆盖错误授权、授权后空间只读、关闭同步和未保存表单保留。
最终核心同步回归 59 项通过、1 项因未设置独立真实数据库 URL 跳过；
补充任务忙碌/服务协议校验后，Web 与核心业务回归 211 项通过、2 项跳过
（真实 MySQL URL、未配置浏览器环境变量；浏览器用例此前已指定 Chrome 补跑通过）。
配置迁移补充相同地址端口下自定义库名/账号保护，相关 Node 回归已包含在上述 78 项中。
测试有 Windows 临时目录清理环境警告。
完整 `check_channel_picker_ui.py` 在进入云同步检查前因既有已移除 `.nav-item[data-view=channels]`
选择器超时，不能记为整套通过。本轮不修改该历史频道流程。

发布前再次执行同步、数据库、Web API、任务操作、桌面生命周期和分发相关 Python 回归：
269 项通过、2 项跳过（真实数据库与未配置浏览器环境），Node 测试 78 项通过。
v62 后台 cryptg 与 TDLib 构建前自检、打包后 TDLib 自检通过；安装包白名单检查通过
（1728 文件），实际打包 EXE 的 Electron 离线验收通过。包内三个工作台静态文件与源码
逐字节一致，模板关闭同步且不含账号、授权码或数据库密码，更新元数据 SHA512 与安装器一致。
本机 npm 未补齐 Electron 运行文件时，构建显式执行固定版本安装及校验；官方网络请求失败后
使用构建脚本支持的 HTTPS 镜像，保留内置校验和验证。首次缺少运行文件的失败构建留在
`.cache`，最终安装器为 `outputs/XianYuMaterialDesktop_v62_installer/XianYuMaterialDesktop-Setup-0.62.0.exe`，
194617867 字节（185.6 MiB），SHA256：
`6FE2A97C72F42940E6E6138C055B4EC90F946147A11685C77EDEDCEE2CBB2A5E`。

指定 Chrome 后补跑原跳过的浏览器连接检查 1 项通过。
未进行生产 MySQL/HTTPS 部署、真实账号下载上传、全量 pytest 或干净客户电脑验收。
模板预填的 IP 不代表生产 HTTPS 已通过验证；启用云同步前需配置实际证书、服务端账号及客户授权。
旧 v61 安装器仍是原有数据库直连实现，v62 默认本地使用并提供新的授权入口。

v0.62.0 已发布到 GitHub Releases，绑定已推送的源码提交
`03802e848544627d5ae98d49fa3b74c5df542bdc`；EXE、blockmap 和 latest.yml 均核对上传大小及
GitHub SHA256，正式最新版本为 v0.62.0。本机此前没有安装版，先显式导入现有开发配置
（原 JSON 保持不变，保留原素材/记录目录并沿用固定账号目录），安装真实 v61 后，
通过它的正式 GitHub 更新源发现、下载并安装 v62。直连 GitHub 失败后，验收进程复用
本机已有浏览器网络线路，未改写应用更新源或伪造版本；下载后的 SHA512、SHA256 与发布包一致。
更新完成后实际安装清单和 EXE 为 0.62.0，`--updated` 进程自动重启，后台正常，
4 条原任务记录保留，完整配置与导入结果一致，HTTP 同步保持关闭。
升级脚本第一次重启断言受 ASAR 旧目录缓存影响误报；修正缓存读取后，独立进程重读安装包、
核对重启进程、后台接口和完整配置的最终验收通过。Windows 原生窗口控制工具不可用，
未额外执行重启后窗口的人工式视觉检查；本次不代表另一台干净客户电脑已经更新。

## 23. 2026-12-06：服务器授权码管理

新增服务器 `/admin/` 页面，提供独立管理员登录、生成授权码、按客户备注/空间/摘要搜索、
按启用与使用状态筛选、启停和二次确认删除。沿用原生 HTML/CSS/JavaScript、本地 Lucide、
工作台组件样式与变量；不引入前端构建。静态页面为 `static/cloud_admin*.html/css/js`。
生成结果弹窗一次显示完整码及服务地址，可复制交付信息，关闭后清空明文；列表只提供摘要标识。
发码表单不因刷新、失败或列表操作被覆盖；保留错误/空/加载状态、键盘关闭和焦点返回。

`cloud_admin.py` 复用 `AdminAuth` 的 scrypt、8小时内存会话、登录限流及退出逻辑，
使用独立 Cookie `xianyu_cloud_admin`（Path=/admin、HttpOnly、SameSite=Strict、生产 Secure）。
原工作台默认 Cookie 名称与行为保留。后台缺省不开放，启用时必须配置独立管理员凭证
及授权状态文件；`--init-admin <账号>` 隐藏交互录入密码，不覆盖已有凭证。
管理入口验证 Host、Origin、Sec-Fetch-Site，所有写入要求同源 JSON POST；返回 no-store、
nosniff、frame/referrer/CSP 防护。客户 Bearer 不能管理授权，管理员 Cookie 不能替代客户 Bearer。
生产必须经 HTTPS，HTTP 管理仅接受回环监听及回环 Host。管理会话在服务重启后失效。
登录限流按后端对端地址计算，不信任任意转发头；单代理部署时管理登录共享15分钟5次上限。

管理接口：`POST /admin/api/login`、`POST /admin/api/logout`、
`GET /admin/api/grants?q=&status=all`、`POST /admin/api/grants`（workspace/label），
`POST /admin/api/grants/<sha256>`（label/enabled）、
`POST /admin/api/grants/<sha256>/delete`（空对象）。查询按白名单返回元数据，
不输出明文码、数据库配置或管理员哈希；发码只在201响应中返回完整码。
工作空间不可原地修改，需重新发码。停用/删除后后续请求立即失效，保留空间中的所有业务数据。
已开始执行的请求不会被中途取消。

授权文件锁与原子替换抽到 `cloud_grants.py`，网页和原发码/停用 CLI 共用 `GrantStore`。
可兼容原内嵌 `grants`；新部署使用 `grants_file=/var/lib/xianyu-cloud/grants.json`，
`--migrate-grants` 一次原子迁移已有摘要、绑定空间和启停状态，不覆盖已有外部文件。
选择外部存储后文件缺失/损坏即拒绝授权，永不退回旧内嵌授权，避免撤销/删除后旧码复活。
升级迁移先停止旧服务及旧 CLI 写入；配置路径与管理员凭证改变后重启服务。
文件保持512 KiB上限，写入超限时拒绝变更并保留原授权文件。关键写入复用跨进程锁、fsync、
临时文件替换并保持私有权限；新凭证/授权文件不进入提交或客户包。

新码记录发放时间；成功的原生健康检查/同步/图片请求记录首次与最近使用及成功请求次数，
同步另记最近时间与次数。失败请求不计使用，最近连接不代表在线，健康检查不代表同步完成。
旧码不补造历史时间或次数，未观察到使用前展示“无历史使用记录”。统计原子写入、重启后保留；
记录写入失败不影响已提交业务请求，管理页面在本次服务运行期间持续显示统计异常提示，
重启清除提示但不补造漏记次数。并发停用/删除不会被统计写入恢复。
本轮未增加设备绑定、客户账号登录、到期计费或在线心跳。

部署模板同步增加独立可写 systemd StateDirectory；`/etc/xianyu-cloud` 内数据库与管理员
凭证仍只读。nginx 仅转发 `/v1/*` 与 `/admin` 路径，透传原 Host/Origin/Authorization，
沿用请求/连接限制和无缓存。完整初始化、旧授权迁移、管理入口与密码重置步骤见 `deploy/README.md`。
现有 v62 客户使用原协议，此后台功能无需客户安装更新；生产服务尚未上线验收。

本轮实际验证：授权管理、客户网关、同步与数据库回归94项通过、1项因未设置独立真实数据库URL跳过；
Web API、便携包与桌面包检查62项通过、1项未配置真实浏览器环境变量而跳过。
`check_cloud_admin_ui.py` 使用真实本地HTTP/SQLite和Chrome，在1360×880、390×844、320×720
均通过，覆盖错误/正确登录、生成失败保留输入、仅一次显示/复制、文本转义、搜索/筛选、使用统计、
启停后实际客户请求权限变化、删除取消/确认、刷新失败保留列表/表单、焦点返回及退出失效。
已检查桌面和窄屏截图；`node --check static/cloud_admin.js` 语法检查通过。
测试出现Windows临时目录清理警告；未进行生产MySQL/HTTPS/nginx/systemd部署验收，
未构建新客户端安装包、未运行全量pytest、未执行真实账号下载上传。


## 24. 2026-12-08：一个固定同步密码、同一份业务数据

本节替代第21/23节的新部署授权码流程。按当前需求，所有电脑使用同一个同步密码，
共享同一份业务数据，无需客户账号或逐台发码。客户端仍默认离线，连接验证成功才开启同步。
下载、上传、Telegram/夸克账号与磁盘路径仍保留本机；其他设备任务继续只读。

`cloud_shared.py` 校验12至256位可见ASCII密码（无空格），随机16字节盐，
scrypt N=16384/r=8/p=5；服务端仅存 `scrypt-sync$盐$哈希`。
一次只执行一个昂贵校验，成功证明仅以密码摘要+当前哈希缓存5分钟、最多128条；
60秒30次错误后返回429与Retry-After:60。每个服务进程共享失败预算，不信任代理转发IP。
已成功验证的密码可继续使用；每请求重读当前哈希/启停，改密码和停用后旧凭证后续请求立即失效。
已开始的业务请求不被中途取消。管理员会话与同步密码完全独立，网页和CLI拒绝复用管理员密码。

`GrantStore` 在原独立 `grants_file` 中增加 `shared_sync`（workspace/password_hash/enabled、
创建/更新时间及成功使用统计）。使用既有跨进程锁、fsync、临时文件原子替换；
数据库配置与管理员凭证仍只读，不将任何真实密码写入模板/仓库/安装包。
首次自动建议唯一旧空间，没有旧空间建议default，存在多个空间必须明确选择一个；不合并数据。
首次绑定后空间固定，改密码不改空间，保留原记录、图片与计数。迁移外部状态文件也保留shared_sync。
配置shared_sync后旧grants不再参与认证（包括停用统一同步时），发码接口及CLI拒绝继续发码；
旧记录保留用于兼容历史管理，文件缺失/损坏不回退到旧授权。尚未切换的旧服务继续原授权逻辑。
成功请求按当前密码哈希核对后记统计，并发改密/停用不会被旧请求恢复或覆盖。

`/admin/` 改为同步管理页，主区设置/更换密码、固定空间、展示客户端服务地址、刷新使用状态、
停用/启用同步。密码两次输入，失败保留输入，成功清空；刷新不覆盖未保存的密码或首次空间选择。
旧授权管理仅在尚未配置统一密码时显示。沿用独立管理员Cookie、同源JSON POST和Host/Origin校验。
新增 `GET /admin/api/shared-sync` 只返回公开状态/统计，不返回明文或哈希；
`POST /admin/api/shared-sync` 只接受password/workspace/enabled，严格拒绝null/错误类型与未知字段。
服务器CLI `--set-sync-password [--workspace 原空间]` 隐藏输入两次，不输出密码。

客户端配置字段名 `data_server_token` 与本机连接接口 `{url, token}` 保留，校验下限32降为12。
两个配置模板无需新增字段，仍为空密码且关闭同步。设置页、连接结果及后台断线错误统一使用“同步密码”。
`ServerSync` 沿用服务+空间的同步目标，不以密码区分；更换密码保留设备ID、游标、离线待传和冲突。
旧v62支持至少32位，统一密码设置为32至256位时可填原授权码框；12至31位需更新客户端。
安装版构建升级为0.63.0/v63，保留用户配置迁移和空闲安装机制，不覆盖既有v62产物。

本轮实际验证：相关Python测试192项通过、2项因缺少独立真实数据库/浏览器环境跳过；
桌面宿主78项通过，JS语法与git diff检查通过。管理页/客户端设置在1360×880、390×844、320×720
通过，检查桌面及窄屏截图；打包Python后台同样通过这三种尺寸的连接界面检查。
两个实际打包客户端经真实回环HTTP/SQLite验证12位密码共享频道、改密后旧密码失效、离线编辑、
重新连接补传并保留设备ID。安装分发检查1732个文件通过，实际Electron窗口、隔离渲染、配置保存、
频道交互、导出/剪贴板/单实例/退出清理通过。安装器194628338字节，SHA512与latest.yml一致。
首次Electron直连下载失败，按已有镜像配置完成构建；初次后台漏改断线提示，完成补正后用新后台目录
重新构建，保留旧产物。最终安装输出 `outputs/XianYuMaterialDesktop_v63_installer/`。
测试出现Windows临时目录清理警告；未运行全量pytest、生产MySQL、HTTPS/nginx/systemd部署验收、
真实账号下载上传或另一台客户电脑自动升级。安装包与源码更新不会自动部署服务或设置生产密码。

## 25. 2026-12-08：Docker 同步接口部署

新增 `deploy/Dockerfile`、专用 `Dockerfile.dockerignore`、`compose.yaml` 与容器进程探针。
构建上下文采用源码/静态资源白名单，只复制同步网关依赖与管理页（保留Lucide授权），
不带桌面下载上传依赖、真实配置、数据、日志或安装产物。基础镜像为Python3.11 Debian slim。

Linux host网络复用现有127.0.0.1:3306 MySQL，不新建数据库或改动原卷，默认网关仅监听
127.0.0.1:8781。Docker桥接nginx需先检查实际网桥，选择私有监听地址并限制代理访问；
公网仍只经现有受信HTTPS。容器以10001:10001运行，根文件系统及/etc/xianyu-cloud只读，
独立/var/lib/xianyu-cloud目录可写，保留授权锁与临时文件原子替换；禁用capabilities、
设置资源限制、自动重启及日志轮转。管理员首次初始化使用独立一次性容器，正式进程无写凭证权限。

30秒探针读取配置和授权状态，检查无密码的健康请求返回401；不保存/使用明文密码，不写使用统计。
进程探针不替代认证后数据库、公网HTTPS、原业务数据与重启持久化验收。
具体部署、初始化及回滚见deploy/README.md。实际生产状态与验收另记deploy/server-mysql-status.md。

已部署47.113.126.29：镜像xianyu-cloud:20261208-v63，私有监听172.22.0.1:8781，
沿用web-nginx与IP受信证书；公网地址https://47.113.126.29，管理/admin/。
原宿主机网关停用，旧内嵌授权迁移到独立状态后启用统一密码，绑定原default空间。
部署前完成原库/旧服务备份；数据库身份及913条业务记录、644张图片保持。
公网正确/错误密码、旧授权失效、空间/Origin校验、管理会话/同源POST、原数据分页和图片摘要通过；
桌面/手机/窄屏实际HTTPS管理页和容器重启持久化通过；配置及凭证不可写、私有端口限制通过。
真实MySQL独立临时库通过幂等、冲突、并发、1MiB图片及隔离，临时库/账号已清理。
容器中相关测试129项通过、1项因测试依赖所在/tmp为noexec而失败、1项未配置真实数据库URL跳过；
补齐独立测试环境后单独重跑失败项通过（合计130项通过），测试依赖未加入生产镜像。
本机Windows同范围首轮106通过、1跳过、并发授权文件锁初始化1项偶发PermissionError，单独重跑该项通过；
生产容器使用Linux文件锁，本轮未修改同步业务实现或客户端。
未进行整机重启、下一次证书实际续期、真实账号下载上传或另一台客户电脑同步验收。

## 26. 2026-12-14：按 Telegram 实测延迟自动选路

`telegram_proxy.py` 将浏览器固定优先改为在握手验证通过的浏览器 Ghelper 与本地代理之间，
按 `elapsed_ms` 升序选择；延迟相同保留浏览器优先，失败探测不参与排序。
设置页检测结果与实际连接复用同一排序逻辑，文案显示“延迟最低优先”。
延迟包含代理建连和 Telegram 协议握手，不是 ping 或文件下载带宽。
沿用15秒健康检查、并发探测合并、连接失败回退与稳定本机SOCKS入口；
新连接/重连使用最新排序，已有下载和媒体连接不会因测速被断开。

本地代理只提供单个出口，FlClash内部节点选择仍由其 `url-test` 等策略组管理；
本次不新增代理管理接口或配置字段，不修改本机订阅、代理模式或节点设置。

实际验证：`test_telegram_proxy.py`、`test_ghelper_proxy.py`、`test_download_benchmark.py`
合计85项通过；出现204条Windows临时目录清理警告。`check_ghelper_proxy_ui.py`
桌面、手机、320px窄屏检查通过，并检查桌面和窄屏截图；`git diff --check`通过。
未进行真实Telegram下载/上传、FlClash节点切换、安装包构建或客户端自动更新。

### v64安装分发

桌面版本及锁文件升级为0.64.0；`build_desktop.ps1`、`desktop/build-installer.cjs`
使用新v64后台和安装输出目录，保留所有旧产物。安装器为
`outputs/XianYuMaterialDesktop_v64_installer/XianYuMaterialDesktop-Setup-0.64.0.exe`，
194627573字节（185.6 MiB），同时生成`.blockmap`与`latest.yml`。
更新元数据中的版本、文件名、大小与两处SHA512均与安装器一致。

本轮安装分发实际验证：分发/配置迁移/桌面后台相关Python测试58项通过，
桌面宿主测试78项通过；Python环境出现205条Windows临时目录清理警告。
新后台EXE的TDLib自检通过；打包后台在1360×880、390×844、320×720的代理界面检查通过，
并检查桌面及窄屏截图。安装分发1732个文件通过空凭证与白名单检查；
实际打包Electron窗口、隔离渲染、配置保存、频道操作、导出、剪贴板、单实例、退出清理通过。
未执行真实Telegram下载上传、另一台电脑安装或原用户环境的自动安装。

已将源码提交`d28309696bd83ad7d1d6a86e8a7654eb0a4cfdfb`推送到
`codex/server-storage`，公开发布GitHub稳定版`v0.64.0`并设为最新版本。
发布包含EXE、blockmap、latest.yml，公开版本/标签指向该提交，三个服务端SHA256与本地一致，
公网latest.yml字节与本地完全一致。隔离启动原0.63.0客户端，真实GitHub检查已发现0.64.0。
本机系统代理下完整更新下载停滞；隔离直连复查亦遇网络错误，未完成全包下载与自动安装验收。
未修改实际用户的FlClash配置或正在运行的工作台。安装器可从上述本地产物直接交付。

## 27. 2026-12-15：代理检测失败原因

修正 `telegram_proxy.py` 对所有异常统一显示“代理未启动或 Telegram 握手失败”的诊断问题。
`/api/telegram-proxy-check` 的每条线路新增 `stage`：`proxy_connect`、`telegram_handshake`
或 `ready`。本地代理连接失败显示经配置验证的主机及端口；区分代理连接超时、代理拒绝转接、
Telegram 握手超时或响应中断，并保留 Ghelper 未启用、未找到或存在多个配置等具体原因。
`ghelper_proxy.py` 保留最后一次安全的连接失败原因，HTTP CONNECT 被拒绝时仅显示数字状态码；
DNS、TLS、socket 原始异常及 HTTP 响应头/正文均不返回，避免泄露节点和账户信息。

实际本机排查确认：FlClash 进程存在，但默认 `127.0.0.1:7890` 未监听；浏览器 Ghelper 节点
对 HTTP CONNECT 返回 400，尚未进入 Telegram 协议握手。因此当时两渠道失败有真实依据，
旧提示掩盖了各自的失败阶段。本次未修改 FlClash 或浏览器配置。
探测仍使用原固定 Telegram DC 地址 `149.154.167.51:443`，不代表全部 DC 的可达性。
源码修复尚未构建或发布新的安装包，已发布 v64 不包含此次改进。

实际验证：`test_telegram_proxy.py`、`test_ghelper_proxy.py`、`test_download_benchmark.py`
合计99项通过（212条环境警告，主要为Windows临时目录清理）。另运行代理登录、工作台动作
相关测试230项通过（211条环境警告）。
`check_ghelper_proxy_ui.py` 的桌面、手机、320px窄屏检查通过，新增HTTP拒绝和本地端口
失败文案的展示及布局验收，已查看桌面和窄屏截图；`git diff --check`通过。
真实环境只验证连接失败阶段，未完成可用节点下的Telegram握手成功、下载或上传验收。

首次登录 Telegram（二维码和手机号）沿用同一个自动代理转接入口。代理节点不可用时，
登录仍会被阻止，但会优先显示自动选路记录的具体原因；代理恢复后重新打开登录即可重新检测。
TDLib 登录继续由 TDLib 状态显示其自身的代理错误。

## 28. 2026-12-15：v0.65.0 代理诊断与首次登录修复

本次源码修复发布版本提升为 `0.65.0`。桌面版本号、`desktop/package-lock.json`、安装构建路径、便携后台名称及更新文档统一使用 v65；不覆盖 v64 产物。

`telegram_proxy.py` 对自动选路结果区分代理连接、Telegram 协议握手和可用状态；本地代理错误显示经配置验证的主机端口，Ghelper 错误保留安全的固定文案或 HTTP 数字状态，不返回节点域名、账号、TLS/DNS/socket 原始错误或响应正文。Telethon 首次二维码/手机号登录在自动代理模式下先复用线路可用性检查，失败时显示对应线路诊断；TDLib 登录继续由 TDLib 自己报告状态。

实际验证：代理、Ghelper、Telegram 登录和下载基准测试共125项通过；`check_ghelper_proxy_ui.py` 与 `check_telegram_login_ui.py` 在桌面、手机和窄屏检查通过；`git diff --check` 通过。Windows 测试出现临时目录清理警告。真实可用 Telegram 节点下的下载、夸克上传、另一台客户电脑安装和自动更新全流程仍未验证。v0.65.0 安装器已构建，清洁分发和 Electron 宿主验收通过；发布说明见 `docs/release-v0.65.0.md`。


## 29. 2026-12-16：Ghelper HTTP/2 CONNECT 兼容修复与 v0.66.0

修正第27节及旧 README 将 Ghelper HTTP 400 归结为插件线路问题的判断：本机同一个节点，
HTTP/1.1 CONNECT 到 Google 域名或 Telegram DC 均返回400；ALPN协商HTTP/2后，
同一Telegram DC CONNECT返回200，原生req_pq握手及nonce校验通过。
原实现强制HTTP/1.1，未覆盖浏览器实际支持的HTTP/2代理协议，是本次兼容缺陷根因。

`ghelper_proxy.py` TLS ALPN依次提供h2/http/1.1，协商h2时通过新增`http2_proxy.py`
建立单流CONNECT，未协商h2时保留HTTP/1.1。继续验证证书、原节点SNI和公网DNS，
不执行PAC、不降级为直连；客户端目标仍受既有Telegram IP校验限制。
新模块对外提供read/readexactly/write/drain/close/wait_closed接口，按帧大小及连接/流窗口
发送，接收信用随下游消费释放（默认窗口65535字节），处理重置、关闭、超时取消和接收任务回收。
所有诊断仅含固定文案及数字HTTP状态，不返回节点域名、认证信息或响应正文。
检测、首次登录、频道读取、图片和下载共用同一个转接入口。

新增运行依赖h2>=4.3,<5（传递依赖hpack/hyperframe），构建收集三个包及授权metadata，
安装分发白名单相应增加三个包。无新配置字段；接口和默认本地代理地址不变。
桌面版本、锁文件、构建路径统一提升0.66.0/v66，保留所有v65及更早产物。

实际源码验证：HTTP/2、代理、Ghelper、Telegram登录、下载基准共133项通过；
Windows环境有215条临时目录清理警告。本机修复后的自动探测已选中浏览器渠道，
完成真实Telegram DC协议握手（无账号授权或业务读写）。安装分发与发布验证另见本次发布说明。
未验证真实账号下载、夸克上传或另一台客户电脑更新全流程。

安装分发实际验证：配置迁移/桌面后台/分发测试83项通过（216条环境警告），Electron宿主78项通过。
打包后台经当前Ghelper连续三次Telegram握手成功（1139–1267ms）；首次另遇4秒连接超时，重试恢复。
代理设置页在桌面/手机/窄屏检查通过，并检查桌面及窄屏截图。安装目录1778个文件通过清洁分发检查，
新增三个依赖及各自授权文件均存在；Electron真实窗口与隔离、配置、频道、导出、剪贴板、单实例、退出清理通过。
安装器194900361字节，latest.yml的版本、名称、大小及两处SHA512匹配，pip依赖检查通过。
产物位于outputs/XianYuMaterialDesktop_v66_installer，未覆盖旧安装器。

公开分发入口按单安装包设计：普通客户只下载当前版本的 Windows x64 EXE，安装后由客户端检查并安装后续版本；
`.blockmap` 与 `latest.yml` 仅供自动更新使用，历史版本保留在 GitHub Releases，不作为普通客户的下载选项。

## 30. 2026-12-16：频道头像缓存与失败回退修复与 v0.67.0

修复来源频道/频道选择器中的频道头像在刷新或加载失败时显示异常的问题。Telegram 临时无法下载新头像时，服务端保留已有的已验证本地头像缓存，并在后续扫描继续尝试刷新；只有明确确认频道没有头像时才清空旧缓存。

前端头像请求失败后立即回退为频道首字母或 `radio-tower` 图标，并同步刷新频道选择器、侧边栏和频道管理列表，避免侧边栏继续显示破损图片。头像地址仍经过既有路径校验，不接受外部图片地址。

新增频道目录和账号频道扫描回归测试；更新频道选择器浏览器验收脚本使用当前“来源频道”管理入口。相关头像单元测试29项通过；`git diff --check`通过。浏览器选择器脚本的后续云同步 fixture 与当前界面不一致，未将该脚本的云同步断言失败归因于头像功能。

桌面版本、锁文件、构建路径统一提升为0.67.0/v67，保留v0.66.0及更早安装产物。发布时提供新的EXE、`.blockmap`和`latest.yml`，客户可由已安装客户端自动更新。

## 31. v0.68.0 本地整合与回归修复

基于 `codex/server-storage` 的 `a559ed7` 合入本地桌面构建和模型分组功能。`channel_storage.py`
共用原锁文件路径，频道目录、消息缓存、启动恢复和云端写入均先取得写锁再读取、合并、原子替换。
Windows 锁文件不再每次追加一个字节。保留唯一临时文件、`fsync`、短暂共享冲突重试和每频道缓存上限。
`SyncJournal.capture()` 只处理明确的频道/话题移除记录；完整重扫没有返回的手工频道不视为删除。
目录降级时暂停生成删除操作，其他图片缺失不阻断有效目录的明确移除。既有云端数据和离线队列不做迁移。

设置页按字段记录未保存状态，连接成功只清除已写入的云端字段，断开只刷新开关。
频道管理展开时，停止按钮对应账号频道/话题任务；返回消息列表恢复消息任务的操作。
扫描请求在状态回读期间仍保持忙碌；窄屏任务页面恢复紧凑侧栏。
相关回归：`test_channel_sources.py`、`test_channel_catalog.py`、`test_server_sync.py`、
`check_workbench_ui.py`、`check_channel_ui.py`、`check_channel_picker_ui.py`、`check_cloud_sync_ui.py`。

本地验收：Python 1343 项通过，1 项因无隔离 PostgreSQL/MySQL 测试库跳过；桌面 77 项通过，
1 项因 Windows 符号链接权限跳过。上述四个浏览器脚本及模型分组、资源布局脚本均通过。
四个独立进程同时写入临时目录，64 个频道和 64 条消息均保留。打包后台从旧缓存读取 6 个文件并正确
分为 2 个模型，模拟接口仅收到选中分卷。v0.68.0 本地安装包通过分发检查、解包版 Electron EXE
离线验收及 `latest.yml` 大小与 SHA-512 核对。未执行系统安装、跨电脑更新、生产同步或真实账号传输。

## 附录 A. 本地源码构建入口（适配 v0.69.0）

新增 `build_desktop.cmd`，双击后调用同目录 `build_desktop.ps1`，转发参数、保留
成功/失败退出码并停留终端显示结果。从其他工作目录启动也使用项目根路径。
构建脚本显式按 UTF-8 读取 `desktop/package.json`，避免 Windows PowerShell 按系统编码误读中文简介。
构建前检查 Node.js 22.12+、npm、Python 3.11+ 的 `.venv` 及关键构建依赖；
依赖准备方式仍为安装 `requirements.txt`，不自动修改账号配置或创建新的 Python 环境。

桌面构建默认每次按当前已保存源码（含未提交改动）重建 Python 后台和 Electron 壳，
不拉取远程仓库。每轮自动创建 `outputs/desktop-build-日期时间-随机标识/`，
内含 v69 后台目录/ZIP 以及 `XianYuMaterialDesktop_v69_installer/`，后者包含
NSIS 安装器、`.blockmap`、`latest.yml` 和 `win-unpacked/`，本地构建不会发布。
避免固定版本目录已存在时阻止日常重建，既有产物不移动、不覆盖。
`-OutputRoot` 可显式指定新的父目录，目录已存在时立即拒绝。
`-BackendDir` 保留为高级选项，只有明确传入时才复用已构建后台，此模式不保证后台为当前源码。

`build_portable.ps1` 增加 `-OutputRoot` 指定后台输出父目录，默认仍为原 `outputs/`；
`desktop/build-installer.cjs` 第二个位置参数接收安装包输出目录；直接调用未指定时
仍为 `outputs/XianYuMaterialDesktop_v69_installer/`。旧 v60 便携入口
`desktop/package.cjs` 第二个位置参数接收桌面输出父目录。
构建继续执行 cryptg/TDLib 自检、npm 安全测试、真实桌面 EXE 离线验收、
空配置/运行数据隔离和 ZIP CRC 检查。官方 Electron 下载不可达时仍须显式选择镜像。

## 附录 B. 2026-12-03 模型、版本与分卷下载列表

频道消息默认按模型合并，保留“逐个文件”切换；使用既有资源详情面板展示
模型 → 版本 → 原文件。模型卡片选取组内已有封面，显示版本数、文件数和汇总状态；
详情可按版本选择、下载一个版本、下载所选/下载并上传或仅下载单个文件，
多版本不默认选择，只有一个版本时自动选中本机可下载文件。
版本与文件 DOM 按 ID 增量更新，普通轮询保留选择、滚动及焦点；错误同步显示在面板内。

`model_grouping.py` 从 ZIP/RAR 名称推导展示字段，区分 `Presupported`/`Pre-supported`/
`Supported`（预支撑）与 `Unsupported`/`No supports`（无支撑）、比例和 `partN`。
`model_group_total` 现在表示版本数，`model_group_file_total` 表示文件数；
新增 `model_variant_key`（保留支撑、比例、归档格式及其他版本标识）和 `model_part_index`。
只有去掉明确支撑、比例及分卷标记后名称一致才合并，v1/v2、Bust 等不做模糊删除或匹配。
`ChannelCatalog.snapshot()` 在排除转发后重新推导字段，旧缓存无需迁移、重扫或重写；
范围只限当前频道/话题，没有新增配置、依赖、接口、数据库表或任务模型。

下载继续提交 `/api/channel-download` 的原消息 ID，保留原文件名、任务身份、目录、
压缩包校验、并发与队列约束。相关文件自动扩展只覆盖同版本分卷，不再扩展所有模型版本；
整包用消息 ID 区分，包括同名重发；只有明确标记分卷的同名同格式文件才作为一个版本。
列表勾选或全选时即补齐匹配版本的已知分卷，计数和大小包含这些文件，跳过已下载、已转存和本机正在处理的文件；
提交时仅取仍符合条件的已选 ID，不再隐式扩展。工作台在刷新频道快照时建立模型索引，供筛选和详情共用。
详情中的单文件按钮精确提交一个文件。已完成本机文件不重复入队，其他设备完成文件仍可手动本机下载。
不解压、不合并分卷、不自动查找未缓存消息；缺 part1 或编号有间隔时提示不齐，
编号连续只提示核对原消息总卷数，不能当作完整性依据。
已有 v58 桌面分发包未在本轮重建，需使用根目录构建入口生成含此功能的新产物。

离线回归入口：`tests/test_model_grouping.py`、`tests/check_model_groups_ui.py`；
原资源布局验收在缺少本机历史图片 fixture 时回退生成 PNG，使脚本可在干净工作区运行。

实际验证：模型分组、频道缓存/图集/加载及论坛话题测试 65 项通过；
Telegram API、频道媒体和工作台动作测试 213 项通过（Telethon 事件循环弃用警告 1 条）。
新增模型列表验收和原资源布局验收在 1360/390/320 像素下均通过，
覆盖版本/单文件下载请求、分卷缺失、单卷取消选择禁用下载、错误显示及轮询保留状态。
频道顶部操作与旧 HTML 兼容验收也在上述三种宽度下通过；JS 语法与 diff 空白检查通过。
额外运行原 `check_channel_picker_ui.py` 时，在已不存在的
`.nav-item[data-view='channels']` 导航选择器处超时，未将该整套脚本记为通过。
未执行全量测试、真实 Telegram 下载/夸克上传或桌面包重建。

### B.1 格式与合并版名称识别

补充末尾格式标记 `STL`、`OBJ`、`3MF` 及其 `Merge`/`Merged` 前缀识别。
例如 `Rubim Figure - Marciana supported.zip`、`... Marciana STL.zip`、
`... Marciana Merge STL.zip` 现在归到 `Rubim Figure - Marciana`，展示
预支撑、STL、STL · 合并版三个版本。STL 只是格式，不能据此推断无支撑；
原版本键仍保留原始规格文字、归档扩展名和分卷关系，不改变下载身份或下载扩展范围。
格式只在名称末尾匹配，保留 `STL Studio`、`Merge Dragon` 等名称中的文字，
版本号及 Bust 等模型区分也继续保留。现有频道缓存读取时重新推导，无需重新扫描。

实际验证：模型识别、Telegram API 与频道缓存测试 110 项通过（既有 Telethon 弃用警告 1 条）；
新增三包同组、版本标签与精确下载请求在 1360/390/320 像素的界面验收通过。
包含旧缓存字段重新推导、分卷/比例/支撑组合和避免误删名称的回归；diff 空白检查通过。
本次没有执行真实账号传输或重建桌面 EXE。

### B.2 频道分包核对与同名重发

`model_grouping.archive_parts()` 识别 ZIP/RAR 最外层的 `partN`、`Part N of M`、`第N卷`、`分卷N`，
保留内层章节、版本、支撑、比例与格式。扫描按待发布页和最终列表推导，频道缓存合并及过滤转发后的
快照按实际可见范围重算；旧 `series_*` 与 `model_variant_key` 共用分组。消息 ID 间距超过 12 或时间
间隔超过 6 小时拆为不同发布批次。冲突卷号分开选择；`model_part_total` 为声明值，`series_total` 是
缓存计数，`model_part_missing` 最多列出 8 个缺号。`model_part_state` 区分普通文件 `single`、仅首卷
`first_only`、有缺号 `missing`、冲突 `conflict`、声明编号齐 `numbered`、总数未知 `unknown`、
未知总数且多卷等大（至少 1000 MiB）`check_tail`，均不代替实际校验。

同名且相邻的消息（间隔不超过 120 秒）出现固定整 MiB 的大包和不大于前包的末包，或相同前后缀与
扩展名的 `pt`、`vol`、`pack`、中间 `part`、末尾数字从 1 连续编号（间隔不超过 6 条、30 分钟），
只提示 `candidate`，不推断卷号、不自动联选。旧缓存时间缺失时仍要求消息 ID 间隔满足条件。
“分包待核对”按文件筛选。详情可对照原消息，选择同组 `confirmed`、独立 `separate` 或恢复自动。
明确编号也可手动拆开。分卷、疑似和确认分包均跳过逐文件自动上传；下载和重试仍按原任务和校验执行。
未增加物理分卷联合测试、拼接、自动改名或跨频道匹配。

`POST /api/channel-parts` 接收 `{channel, key, decision}`；`decision` 为 `together/separate/auto`。
同源与活动来源检查后，在 `ChannelCatalog.edit()` 内复核可见候选，按判断依据和有序的消息 ID、
原名、大小计算 `model_review_key`，不同文件集不复用。每个来源缓存顶层 `model_reviews` 最多保留
1000 条本机判断，原子替换保存，快照只返回推导字段；不扩展云端同步白名单。离线回归入口见
`tests/test_model_grouping.py`、`tests/test_workbench_actions.py`、`tests/test_naming.py` 及 `tests/check_model_groups_ui.py`。

本轮相关测试 481 项通过。模型详情离线验收覆盖 1360、390、320 像素，核对同名三包、恢复自动后
标为独立、按重发批次选择、缺号及等大尾卷提示。工作台、频道页、频道选择器离线验收通过。
未连接真实账号下载或上传，未对真实同名分包做联合解压验证。

## 附录 C. 2026-12-04 Gemini 本地源码 MCP（开发环境）

本机通过项目目录外的 `F:\ai-tools\gemini-local-mcp` 服务，向已授权的 Gemini
提供当前工作区的白名单源码、测试及文档。它属于本机开发辅助设施，不加入业务运行依赖、
Python Web 接口或桌面分发包。启停与连接说明见该服务目录的 `README.md`。

原有四个工具为 `list_project_files`、`search_project_files`、`read_project_file`
和 `get_git_diff`。重新授权并明确勾选 `project:write` 后，额外提供
`write_project_file`（创建/整文件替换）和 `edit_project_file`（精确文本替换）。
旧只读授权继续只读，刷新令牌不能提升权限；仅修改连接显示名称不会获得写入能力。

写入直接保存到本工作区。已有文件必须带上最近读取返回的 `version`，版本过期时重新读取；
精确替换的原文必须唯一匹配，保留换行、BOM 和现有未提交修改。整文件内容限 48 KiB，
精确修改可处理 2 MiB 内文件；读取结果带行号并可能截断，不能原样当作完整文件回写。
每次有效修改在服务目录 `state/<项目标识>/backups/<备份ID>/` 保留修改前后内容与操作记录，
与项目源码分开放置。备份不构成 Git 提交；恢复时应先核对之后的本机修改。

写入范围排除真实配置、凭据、session、浏览器 profile、业务数据、日志及构建产物，
原源码工具也禁止路径越界、链接文件和远程改写 `AGENTS.md` 等受保护文件。
这些限制仅适用于原源码工具；附录 C.2 的完全控制入口按用户授权提供更广泛能力。
Git 提交及推送由下述独立授权的专用工具提供。
常见凭据格式会被识别，但不能依赖它识别所有秘密。

让 Gemini 改业务代码前，应要求它读取 `AGENTS.md`、本文和相关实现，明确修改目标，
使用版本校验的写入工具保存后回读并检查差异，同步相关文档。测试、程序重启和重新构建
按本项目原流程执行；完全控制工具可以运行命令及测试，但仅修改源码不会自动更新已有桌面 EXE。
本连接本身不提供 Codex 向 Gemini 自动派发对话或获取模型回复的接口。

### C.1 Git 提交与推送权限

MCP 0.3.0 增加 `get_publish_status`、`prepare_project_commit`、
`commit_project_changes` 和 `push_project_changes`。重新授权并明确勾选
`project:commit` / `project:push` 才开放相应工具；推送权限包含写入及提交，
旧读写授权刷新不能扩权。推送目标由服务本机配置固定为既有远程仓库及分支，
工具不能指定任意地址、删除分支或强制推送，认证复用本机 Git 凭据管理器。

提交前以文件清单及最新版本生成完整差异预览，15 分钟内携带 `planId` 和说明创建提交；
HEAD 或文件版本改变、存在暂存修改、合并/rebase、敏感文本或自定义内容过滤器时拒绝。
每个选择文件的全部现有未提交修改都会包含在预览及提交中，不能把文件选择当作逐行归属隔离。
未选择文件保持原样；同一文件中其他工作必须先人工核对。工具不运行 hooks、测试或签名。

推送使用准确提交编号，只允许上传本服务按预览生成且有审计记录的快进提交；
已有本机未推送提交或远程分叉需先在本机处理。`dryRun` 不改变远程，实际推送后查询远程 HEAD；
只有返回 `verified: true` 才表示观测到一致。网络超时后先检查远程，不能盲目重试或改为强推。
审计记录在项目外 `state/<项目标识>/publishing/`，不能进入提交或分发包。

### C.2 本机完全控制与测试

MCP 0.4.0 按用户明确要求提供 `local:control`：重新授权并勾选后，完整配置共 19 个工具。
新增任意目录列表、原样文件读取、版本校验的写入/删除、目录创建、PowerShell 命令、
pytest 测试及后台任务查询/停止。覆盖当前 Windows 用户可访问的全部本机路径，包含真实配置、
运行时数据、凭据、Cookie、登录态和私钥；结果不脱敏。此权限不是操作系统提权，
但可以通过命令绕过原源码白名单、固定 Git 推送目标和自动备份约束，不能描述为项目隔离。

文件工具在修改/删除前保存项目外 `local-control/<备份ID>/` 备份，命令修改不自动备份。
原文件工具支持 16 MiB 内普通文件、48 KiB 写入；命令可操作更大文件及目录。
只访问任务必要凭据，不将真实配置/凭据加入提交、分发包或普通交付说明。
源码仍优先使用已有版本写入工具。受跟踪源码删除后，可在提交预览文件清单传 `version: null`，
文件重新出现则必须重新预览，未选择文件的修改继续保留。

命令及测试异步返回 jobId，通过 `get_local_job` 轮询实际输出和退出码；
最多同时两个任务，最长两小时，服务停止尝试终止任务树。输出按流保留最多 64 KiB，
重启后不保留，完成状态记录持久化。`run_project_tests` 使用本项目 `.venv` 的 Python，
支持 tests 内路径/用例和关键字筛选；其他构建/浏览器验收可通过 PowerShell 执行。
启动任务不代表测试通过，须以终态及实际输出验收；真实账号下载/上传继续按任务授权执行。


### C.3 本地编程任务调度与开发工具

MCP 0.5.0 在 local:control 内增加十个入口，当前完整配置为 29 个入口工具：
七个编程任务管理工具（列代理、启动、查询、继续、取消、差异审查和历史列表），
以及三个开发工具入口（列服务、列实际工具/参数、调用）。
Serena 2.1.0 提供 Python/JavaScript 代码符号、引用和编辑；
Playwright MCP 0.0.86 提供独立临时 Edge 网页验证和截图，转发保留图片内容。
依赖、Serena 配置/缓存及任务记录均在项目外 MCP 目录，不加入本项目运行依赖或分发包。

任务默认使用 codex/mcp-* 独立工作区，带入当前白名单源码/测试/文档的未提交改动，
以任务前快照审查差异；忽略的 .venv、真实配置和运行时数据不复制，已提交树仍跟随 HEAD。
主工作区分支、HEAD、暂存区与业务文件保持原样。工作区不是权限隔离，代理仍有
当前 Windows 用户全部权限。最多两个任务，current 模式直接改项目且限制一个写入任务；
默认指令禁止代理自行提交/推送、递归调度，不构成操作系统强制限制。

通过 get_coding_task 轮询实际退出码、事件和最终答复，send_task_input 复用保存会话，
cancel_coding_task 保留部分结果。任务状态跨服务重启保留，运行中记录改为 interrupted。
review_task_changes 比较任务前快照，未跟踪文件内容另行读取。独立结果不自动合并；
主控审查并核对主项目最新版本后，可用已有版本文件工具落回。不得覆盖并发产生的新改动。

真实代理认证验证：Codex CLI 可取得模型回复；Gemini CLI 限时请求无结果，尚未确认可用；
Antigravity CLI 要求独立登录。Gemini 网页家庭组和浏览器登录态不自动认证 CLI。
本机可用项目外 client.mjs 调用同一公网入口，复用现有本机 OAuth 凭据建立短期会话并撤销，
无需把密码、Cookie 或令牌写入对话。WorkBuddy 尚未集成。


### C.4 等待编程任务状态变化

2026-12-05，MCP 0.6.0 增加 wait_coding_task，当前完整配置共 30 个入口。
仅向已有 local:control 且属于同一 OAuth 客户端的任务开放，无需扩大原权限。
默认 waitFor=completion，等到任务结束；change 模式可在状态、会话、日志或结果变化时返回。
waitMs 默认 20000、最大 25000 毫秒，0 立即返回。get/wait 返回不透明 revision；
后续传 afterRevision，避免漏掉两次调用间变化，并在未变化时省略重复日志和答复。

返回 wakeReason=terminal/changed/timeout、terminal、waitTimedOut、changed、revision；
waitTimedOut 只表示本次等待结束，不停止任务，任务自身超时仍看 timedOut。
终态立即返回；任务未结束时复用 revision 继续等待，减少网页重复调用。
完整日志分页仍用 get_coding_task 的 offset/maxChars，outputLength 是当前轮输出字符数，
nextOffset 非空时继续读取；新一轮 offset 归零。服务端内部每 250 毫秒检查元数据，
客户端断开释放等待但保留任务；全服务最多两个等待，每客户端/任务最多一个，
普通查询和取消仍可用。终态记录在工作进程刷出日志后保存，保证结束后可取回完整结果。
等待工具不会在 Gemini 网页结束回答后自动唤醒对话，持续调用仍由客户端或本地主控负责。

实际验证：30 项 MCP 自动测试及语法检查通过，公网发现 30 个工具；模拟任务完整
25 秒等待（含网络约 25.14 秒）、进展变化、结束返回和重复输出省略通过。
此次未调用真实模型、修改业务逻辑、运行项目 pytest 或创建/推送业务提交。
