# 闲鱼素材工作台桌面版

在 Windows 上按模型浏览 Telegram 频道里的不同版本和分卷，下载并校验压缩包，整理中文名称，上传夸克网盘生成分享链接。可选的云端同步让多台电脑共享业务记录和预览图。

在“商品草稿”中检查重复、套用店铺模板、批量编辑和预览，每批最多推送 20 件到淘宝仓库。商品入仓后保持未上架，由你在千牛手动上架。可按淘宝商品 ID 复制交付内容、筛选临期链接。夸克 API 上传的同模型不同版本可整理成一件商品，核对文件后生成统一链接。详见[整理和交付说明](../README.md#多版本商品批量整理和交付)。

## v69 安装版：模型分卷核对、商品整理和交付

当前构建目标为 v69（0.69.0），安装文件 `XianYuMaterialDesktop-Setup-0.69.0.exe`。
普通客户只需下载这一个 Windows x64 EXE 完成首次安装；`.blockmap` 和 `latest.yml` 由客户端自动更新使用，客户无需手动下载。

频道消息可以在“分包待核对”中确认或拆分疑似分包。新装客户端会优先选择本机 Google Chrome，在“设置 → 上传与存储”可退出夸克账号后重新登录。商品草稿可从已确认的店铺选择复制来源、读取类目，整理多版本统一分享。多版本明细、模板库和分享期限保留在原电脑。

双击根目录 `build_desktop.cmd` 或运行 `build_desktop.ps1`，从当前源码生成 v69 后台和安装包。每轮输出到新的 `outputs/desktop-build-<标识>/XianYuMaterialDesktop_v69_installer/`，拒绝覆盖同名产物。发布时同时提供 EXE、`.blockmap`、`latest.yml`，旧安装版从“版本与更新”升级。
升级保留原本机配置、账号及业务数据目录，继续采用任务空闲且无未保存表单时安装的规则。实际验证范围见 [本次发布说明](../docs/release-v0.69.0.md)。

## v68 安装版：同步安全与更新忙碌状态修复

保留 v67 的 Ghelper HTTP/2 转接兼容，并修复本地频道缓存损坏、头像缓存短暂不可读时误生成同步删除的问题。频道头像明确排除 Telethon 的 `ChatPhotoEmpty`，同步图片和头像采用原子写入。

HTTP/2 隧道按帧与窗口转发原始字节，接收窗口随消费释放，支持并发和取消关闭；保留证书/SNI 校验、固定目标限制和安全错误文案。新增 h2、hpack、hyperframe 及其授权文件随安装包分发。

浏览器 Ghelper 与本地代理仍按 Telegram 实测握手延迟自动选路，每15秒检查，新连接和重连使用最新结果，已有连接继续传输，失败自动尝试另一渠道。FlClash 内部节点仍由其自动测速策略组管理。自动更新现在会等待任务、频道请求、TDLib、夸克登录、千牛店铺识别和云同步空闲。

## v63 安装版：固定密码共享业务数据

构建目标为 v63（0.63.0）。“云端同步”填写同一个 HTTPS 服务地址和固定同步密码，
各电脑共享同一份业务数据；密码支持12至256位英文字母、数字或符号，不含空格。
服务端先部署新版并在 `/admin/` 设置统一密码，管理员密码独立；设置后旧授权码失效，
业务空间固定。更换密码后各电脑重新输入，原服务/空间的离线队列、设备身份和游标保留。
默认离线，下载、上传及账号凭证仍在本机。部署步骤见 [云端接口说明](../deploy/README.md)。

安装文件为 `XianYuMaterialDesktop-Setup-0.63.0.exe`，旧版从“版本与更新”检查、下载并重启安装。
运行 `build_desktop.ps1` 构建，输出为 `outputs/XianYuMaterialDesktop_v63_installer/`，拒绝覆盖同名产物。
此安装包不包含实际同步密码，也不代表生产 HTTPS 服务已经部署。
以下 v62/v61/v60 为既有交付记录。

## v62 安装版：授权码云端同步

构建目标升级为 v62。默认本地使用，“设置 → 云端同步”填写管理员发放的授权码，
验证成功后开启同步，工作空间由服务端自动填写。客户无需配置 MySQL 或 SSH 隧道。
服务端部署见 [云端接口说明](../deploy/README.md)。安装文件为 `XianYuMaterialDesktop-Setup-0.62.0.exe`，
v61 可通过“版本与更新”检查、下载并重启安装。生产 HTTPS 接口尚未部署验收，部署前保持本地使用。

升级时对项目旧默认数据库配置先做当前用户专属的原始 JSON 备份，再切换为关闭的 HTTP 同步；
活动配置移除数据库密码，素材和历史记录路径保留。需要同步时重新验证授权码。
自定义数据库及显式 `--config` 配置继续保留。备份含旧凭证，不能进入分发包。
新构建输出为 `outputs/XianYuMaterialDesktop_v62_installer/`，同名产物仍拒绝覆盖。
以下 v61/v60 内容为既有交付记录。

## v61 安装版与更新

当前交付为单个 `XianYuMaterialDesktop-Setup-0.61.0.exe` Windows x64 安装文件。
双击选择目录完成安装，自动创建桌面和开始菜单快捷方式，支持 Windows 应用列表卸载。
程序仍内置 Electron 和 Python，不需要安装开发环境。旧 v60 ZIP 的说明保留在下文。

首次启动可以全新开始，或选择旧版 `test.local.json` 导入。导入只复制配置并固定旧相对路径，
素材、图片缓存与任务记录继续使用原目录；不要在迁移后删除仍在引用的旧素材目录。
默认配置固定保存在 `%LOCALAPPDATA%/XianYuMaterialDesktop/test.local.json`，
新建下载、工作和输出目录也位于此目录；自定义下载目录继续保留。Telegram 默认会话沿用
`%LOCALAPPDATA%/XianYuMaterialPipeline/telegram_api.session`。卸载保留个人数据。

启动后和每 4 小时检查 GitHub Releases 的稳定版本，发现新版显示更新窗口；
设置页“版本与更新”可手动检查、下载和重启安装。进度来自实际更新下载字节，
完成后经 SHA512 校验。有任务运行、Telegram 登录或设置/草稿/模板尚未保存时延后安装。
更新前后台在控制锁内确认空闲，拒绝新任务并完成关闭；安装完成直接运行新 EXE 自动重启。
普通退出不会自动安装。网络失败不影响原业务，可稍后重试。

更新源为 `zhanzongxiang/xianyushanghuo` 的 GitHub Releases，不使用数据库存储程序包，
客户端不包含 GitHub 发布凭证。未来更新需同时发布 EXE、同名 `.blockmap` 和 `latest.yml`。
本版未配置 Windows 代码签名证书，安装时可能显示未知发布者。

构建安装版：根目录运行 `build_desktop.ps1`；或已准备 v61 后台时，在 `desktop` 中执行
`npm ci`、`npm test`、`npm run installer`。构建包含分发白名单和实际 EXE 离线验收。
输出为 `outputs/XianYuMaterialDesktop_v61_installer/`。同名目录存在时拒绝覆盖。
发布命令为 `python publish_desktop_release.py <构建目录> <发布说明.md> --commit <已推送完整提交号>`，
仅从 Git Credential Manager 获取发布授权，先上传草稿、核对文件大小/哈希，再公开发布。

## v60 便携版说明

完整解压后双击 XianYuMaterialDesktop.exe，直接打开独立桌面窗口。
程序内置 Electron 和 Python 后台，无需安装 Node.js 或 Python；整个目录一起保留。

首次启动使用程序目录中的 test.local.json。需要连接服务器或登录账号时，在设置页配置。
程序不会自动复制源码版配置或素材；同一 Windows 用户的 Telegram 设置恢复规则继续生效。
退出时选择“保存并退出”，等待当前任务停止和保存；窗口关闭后后台服务一同退出。
重复启动桌面版会激活已有窗口。使用旧浏览器版前先退出桌面版，避免并用同一会话。

Telegram 会话、TDLib 数据库和部分账号设置仍保存在 Windows 用户目录，
复制程序目录不能自动迁移这些状态。下载素材和历史记录按配置路径保存。
不要分发使用后含有个人配置的程序目录；原始 ZIP 使用空凭证模板。

当前源码中，夸克扫码、网页上传和千牛使用独立浏览器。“设置 → 浏览器与下载”会自动识别本机
Chrome、Edge 和 Chromium，未配置时优先选择 Google Chrome。可重新检测或选择自定义路径，
保存后生效。浏览器登录目录仍按程序路径隔离。RAR 校验需要 7-Zip/UnRAR。
CLI 上传仍需要自行准备 CLI 及其运行环境。数据库同步默认关闭，启用时配置连接和所需隧道。

夸克登录有误时，待任务结束后在“设置 → 上传与存储”点击“退出夸克账号”并确认，
再扫码或登录夸克网页，重新选择上传目录。仅切换当前工作台的 API 和网页会话，不注销账号或删除文件。

开发需要 Node.js 22.12+、项目 .venv 及 requirements.txt；在 desktop 目录运行 npm ci，
然后 npm start。默认使用项目 .venv 和 config/test.local.json。
Electron 45.5.0、@electron/packager 20.3.1、playwright-core 1.58.2 已固定在锁文件中。

测试：npm test；npm run check 使用临时离线配置打开真实 Electron 窗口，
验证配置保存、诊断/商品资料 ZIP 导出、剪贴板、单实例和退出清理。
验收已打包程序：

```powershell
node check-desktop.cjs --executable ../outputs/XianYuMaterialDesktop_v60/XianYuMaterialDesktop.exe
```

v60 修复 Telegram 二维码受本机时钟偏差影响反复过期的问题，沿用 v59 业务功能。
历史打包入口 `node package.cjs` 使用 `XianYuMaterialPipeline_v60_electron_backend`，
默认输出 `outputs/XianYuMaterialDesktop_v60` 及同名 ZIP，第二个参数可指定输出父目录。

如果旧版一直显示“正在获取二维码”，请先在 Windows“设置 → 时间和语言 → 日期和时间”
开启自动设置时间并点击“立即同步”，然后重新打开登录框。v60 使用 Telegram 校正后的时间
计算二维码有效期，并用单调计时器倒计时。一直停在连接阶段时仍需检查 Telegram 代理是否可用。

v60 便携版没有托盘、自动更新或安装卸载入口。v61 安装版新增更新和卸载；下载业务沿用原实现。

## 当前源码构建

在项目根目录双击 `build_desktop.cmd`，或执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_desktop.ps1
# 官方下载不可用时，显式选择镜像；保留 Electron 包内的校验和验证。
powershell -ExecutionPolicy Bypass -File .\build_desktop.ps1 -ElectronMirror https://npmmirror.com/mirrors/electron/
```

脚本默认每次从当前已保存的源码（含未提交修改）重新构建 Python 后台和桌面壳，
先检查 Python/Node 版本及关键依赖，再执行 npm ci、安全规则测试、后台自检/构建、
实际桌面 EXE 离线验收和分发白名单/空配置/ZIP CRC 检查。不会拉取远程代码。

每轮自动创建新的 outputs/desktop-build-日期时间-随机标识/，内含后台目录/ZIP、
`XianYuMaterialDesktop_v69_installer/` 安装包及更新文件；结束时显示安装器和解包 EXE 路径。
可用 -OutputRoot 指定一个尚不存在的目录；相对路径以项目根目录为基准。
旧包和使用过的配置不移动、不覆盖，失败时保留本轮中间产物便于排查。

高级用法：-BackendDir 可明确选择已有 `XianYuMaterialPipeline_v69_product_workflow_backend`，
此时跳过 Python 重建，所选后台可能不包含当前代码；日常构建不需要此参数。
-ElectronCustomDir 可覆盖镜像版本目录格式，默认 {{ version }}；未指定镜像时沿用官方地址
或现有 ELECTRON_MIRROR / ELECTRON_CUSTOM_DIR 环境变量，脚本结束后恢复环境变量。
通过 build_desktop.cmd 调用时也可传入上述参数，结束后停留窗口并保留退出码。
build_portable.ps1 -OutputRoot 可独立指定后台输出目录；不传时继续使用原 outputs/。
直接调用 `node build-installer.cjs` 时，可用第二个位置参数指定安装包目录，默认仍为 `outputs/XianYuMaterialDesktop_v69_installer/`。
同名产物或显式指定的构建目录存在时拒绝覆盖。
