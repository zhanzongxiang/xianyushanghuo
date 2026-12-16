# 闲鱼素材流水线

Windows 本地素材工作台：从 Telegram 频道读取 ZIP/RAR，下载并校验素材，获取预览图片，上传到夸克并生成分享链接，整理中文名称和商品草稿。程序只负责素材整理与业务记录，不自动发布闲鱼，也不提供持续监听或云端执行队列。

## 当前交付

- **Windows 安装版：v0.66.0**。Telegram 代理支持浏览器 Ghelper 与本地代理并行检测，按 Telegram 实测握手延迟自动选择可用线路。
- **云端同步：固定同步密码 + 一个共享业务空间**。客户默认离线运行，连接成功后同步业务记录和预览图片；下载、Telegram 登录、夸克上传仍在客户电脑执行。
- **服务器：Docker 网关 + 现有 MySQL**。服务器保存数据库和同步密码哈希，不向客户分发数据库密码或 SSH 密钥。
- v0.66.0 修复 Ghelper HTTP/2 代理兼容：解决浏览器能上网、工作台却返回 HTTP 400 的问题，并用于检测、首次登录与下载转发。

已知边界：不支持闲鱼自动发布、持续后台监听、跨引擎断点续传、多用户权限管理或云端代替客户电脑执行 Telegram/夸克任务。

## 安装与更新

[下载最新版 Windows 客户端（v0.66.0）](https://github.com/zhanzongxiang/xianyushanghuo/releases/download/v0.66.0/XianYuMaterialDesktop-Setup-0.66.0.exe)

普通客户只需首次下载这一个 EXE 并完成安装，不需要另装 Python、Node.js 或 Electron。当前安装版适用于
Windows 10/11 64 位；首次启动可全新开始，也可以导入旧版 `test.local.json`，导入会保留旧素材目录和历史记录。

安装后客户端会自动检查 GitHub Releases。发现新版本时，在“版本与更新”中下载并重启安装；更新只在任务空闲且没有未保存表单时执行，配置、账号和业务数据保留。
客户不需要手动下载历史版本、`.blockmap` 或 `latest.yml`，这些文件只供客户端自动更新使用。历史版本仅在
[GitHub Releases](https://github.com/zhanzongxiang/xianyushanghuo/releases) 中保留，出现升级故障时再由管理员指导回退。

不要把使用过的安装目录、Telegram session、浏览器 profile、Cookie 或配置文件打包给客户。

更完整的安装、迁移和更新规则见 [桌面版说明](desktop/README.md)。

## 第一次使用

1. 打开“设置”，填写 Telegram API ID 和 API Hash。
2. 点击“首次登录 Telegram”，使用二维码或手机号、验证码和两步验证完成授权。登录成功后，频道读取和下载会复用本机 session。
3. 在“来源频道”获取账号频道，选择频道后读取消息。
4. 勾选 ZIP/RAR 下载；通过完整性校验后，再从上传页选择夸克 API、CLI/WSL、网页或本地模拟上传。
5. 需要时在“中文命名”中生成候选、保存草稿或确认应用名称；名称确认不会改变原始文件名和任务 ID。

Telegram 会话、API Hash、夸克 Cookie、浏览器 profile、下载文件和日志只保存在本机。二维码一直获取失败时，先同步 Windows 系统时间，再检查代理状态。

## Telegram 代理与首次登录

设置页默认使用“自动选择延迟最低线路”，同时检测：

- **浏览器 Ghelper**：从 Chrome/Edge/Quark 配置发现 HTTPS 节点，通过 TLS 协商 HTTP/2 或 HTTP/1.1 CONNECT；
- **本地代理**：默认 `socks5://127.0.0.1:7890`，也可以填写实际 SOCKS5/HTTP 地址。

检测内容包括代理连接和 Telegram 协议握手，每 15 秒刷新一次。可用线路按 Telegram 实测延迟排序，连接失败会尝试另一条线路；这个延迟代表建立 Telegram 连接的速度，不代表文件下载带宽。FlClash 内部节点仍由 FlClash 的 `url-test` 等策略组选择，工作台只使用它暴露的本地端口，不修改订阅或节点。

排查时注意：

- FlClash 进程或窗口存在，不代表 `127.0.0.1:7890` 正在监听；出现“无法连接本地代理”时，在 FlClash 中启用代理服务并核对混合端口。
- 旧版 Ghelper 检测出现 `HTTP 400` 而浏览器正常时，先升级 v0.66.0：部分节点的 HTTP/1.1 CONNECT 返回 400，但 HTTP/2 CONNECT 正常，新版会协商使用 HTTP/2。新版仍报 400/407 时，再核对插件线路及认证状态。
- “代理已连接，但 Telegram 握手超时/中断”表示代理端口可用，当前节点或分流规则无法到达 Telegram。
- 首次 Telegram 登录使用同一套自动选路。代理恢复后要重新点击“首次登录 Telegram”，让程序重新检测线路。
- TDLib 有独立的“登录 TDLib”入口，由 TDLib 显示自己的连接状态；默认下载引擎仍为 Telethon。

## 云端同步

客户默认在本机离线运行。需要共享业务数据时，在“设置 → 云端同步”填写管理员提供的 **HTTPS 根地址** 和同一份 **同步密码**，点击“连接并开启同步”。客户端地址不要填写 `/admin/`、数据库端口、账号或密码。

部署记录中的服务地址为 `https://47.113.126.29`，管理后台为 `https://47.113.126.29/admin/`；这只是仓库记录，不代表当前证书或公网服务一定可用。如果服务器管理员更换域名、证书或入口，以管理员提供的新地址为准；服务是否可用应以客户端连接检查和服务器 `/v1/health` 为准。

所有电脑使用同一个服务地址和同步密码，访问同一个共享空间。当前模式不需要客户注册账号，也不需要逐台领取授权码：

- 同步内容：频道目录、频道消息、读取游标、下载/上传任务、中文名称、商品草稿及预览图片。
- 保留本机：Telegram session、API ID/Hash、代理、下载目录、压缩包、夸克 Cookie、浏览器登录态和系统设置。
- 下载 Telegram 文件、上传夸克和生成本地预览仍由客户电脑执行；服务器只保存业务记录和预览图片。
- 断网时继续使用本地数据，待同步队列在网络恢复或重启后补传；其他电脑下载的文件不会自动出现在本机。
- 关闭同步后继续本地使用，不删除本地素材、业务记录或服务器数据。

管理员在 `/admin/` 使用独立管理员账号：

- 首次选择要共享的原业务空间并设置固定同步密码；空间确定后不能通过改密码切换空间。
- 更换密码会使旧密码失效，但保留业务数据和离线队列。
- 可以启用/停用同步并查看最近使用记录。历史授权码管理页仅作为旧模式兼容入口，当前客户连接使用固定同步密码。

服务器 Docker 部署、HTTPS 反向代理、初始化管理员和备份要求见 [云端同步部署说明](deploy/README.md)。生产切换记录见 [服务器状态](deploy/server-mysql-status.md)。数据库直连和 SSH 隧道只保留给高级兼容场景，普通客户不应配置。

## 主要功能

- **频道目录与消息**：保存频道、支持超级群组话题，按频道/话题读取 ZIP/RAR 主帖，缓存游标和封面。
- **下载与校验**：真实字节进度、速度和错误；文件并发、分块并发和媒体请求共用限制；ZIP 做 CRC 校验，RAR 调用 7-Zip/UnRAR 检查。
- **图片与素材库**：关联前置图集、按需高清预览、任务详情、历史记录和重启恢复。
- **夸克上传**：支持 API、CLI/WSL、网页和本地模拟；上传结果待确认时只核对原文件并补取分享，不重复发送文件。
- **中文命名**：术语和名称记忆、候选名、草稿与确认分离；保留扩展名、版本、比例、格式和分卷标识。
- **商品草稿**：从已完成的夸克素材生成商品资料和图片，可导出资料 ZIP；千牛仓库保存需要按实际店铺页面核对。
- **诊断与日志**：保存下载诊断 JSONL，可导出 ZIP；日志不记录 API Hash、session 密钥、验证码或文件内容。

原始文件名参与任务身份，不能靠云端改名或中文名改变任务 ID。取消下载后留下的非空片段会隔离为未校验文件；不把模拟进度当作下载成功依据。

## 源码运行（Windows）

开发环境按 Python 3.11+ 准备：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config\test.example.json config\test.local.json
.\.venv\Scripts\python.exe run_pipeline.py --config config\test.local.json --web-ui
```

常用离线检查：

```powershell
.\.venv\Scripts\python.exe run_pipeline.py --download-check
.\.venv\Scripts\python.exe run_pipeline.py --tdlib-check
.\.venv\Scripts\python.exe run_pipeline.py --analyze-downloads <日志目录>
```

RAR 校验需要 7-Zip/UnRAR；夸克网页上传需要可用的 Chromium/Chrome；夸克 CLI/WSL 上传需要自行安装并授权对应 CLI。真实 Telegram 下载和夸克上传必须使用实际账号与网络环境验证。

## 构建与发布

构建 Windows 安装版：

```powershell
.\build_desktop.ps1
```

脚本会先构建 Python 后台，再运行桌面测试和安装包验收，输出目录为 `outputs/XianYuMaterialDesktop_v66_installer/`；同名产物不会覆盖。发布时同时提供 EXE、`.blockmap` 和 `latest.yml`。

构建完整目录式便携版：

```powershell
.\build_portable.ps1 -Name XianYuMaterialPipeline_v66
```

便携包必须整体保留，使用其中的 `start_ui.cmd` 启动。构建和分发白名单会拒绝真实配置、账号 session、Cookie、浏览器 profile、日志和业务数据进入产物。

## 验证与限制

本次 HTTP/2 兼容修复已执行：

- 代理、HTTP/2 转发、Ghelper、Telegram 登录和下载基准测试共 133 项通过。
- 本机同一 Ghelper 节点对 HTTP/1.1 CONNECT 返回 400；HTTP/2 CONNECT 返回 200，Telegram 原生协议握手通过，自动检测正确选中浏览器渠道。
- 覆盖二进制大数据转发、发送/接收流量控制、并发 SOCKS 连接、HTTP 拒绝与敏感响应脱敏、连接重置和超时关闭。
- 分发/迁移/桌面后台测试83项与Electron宿主78项通过；打包后台三次真实握手、三种尺寸代理界面、1778个安装文件及更新元数据检查通过。

本次更新版本为 v0.66.0。安装分发验证、真实 Telegram 下载、夸克上传和另一台客户电脑安装的验证范围见 [发布说明](docs/release-v0.66.0.md)。

## 项目文档

- [项目开发基线](PROJECT_DEVELOPMENT.md)：技术栈、模块职责、接口、数据格式和开发约定。
- [桌面版说明](desktop/README.md)：安装器、迁移、自动更新和桌面验收。
- [云端同步部署说明](deploy/README.md)：Docker、MySQL、HTTPS、管理员初始化和回滚。
- [服务器状态](deploy/server-mysql-status.md)：当前生产切换和恢复记录。
- [测试与故障排查](README_TEST.md)：测试命令、下载诊断和真实环境边界。

贡献代码前请先阅读 [AGENTS.md](AGENTS.md)。不要提交 API Hash、Cookie、Telegram session、浏览器 profile、真实配置、数据库密码、管理员凭证、日志或业务数据。
