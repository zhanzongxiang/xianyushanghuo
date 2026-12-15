# 桌面安装版 0.65.0

v0.65.0 在 v0.64.0 Telegram 自动选路基础上修复代理失败诊断和首次登录提示：

- 自动检测结果区分代理连接阶段、Telegram 协议握手阶段和可用状态。
- 本地代理不可用时显示实际主机端口，并提示在 FlClash 中启用服务或核对混合端口。
- Ghelper HTTPS 节点拒绝 CONNECT 时显示 HTTP 状态码（例如 400/407），不输出节点域名、账号或响应正文。
- Telethon 首次二维码/手机号登录复用自动代理可用性检查；代理恢复后重新打开登录即可重新检测。
- TDLib 登录继续由 TDLib 自己报告代理状态，避免重复预检查。

安装文件为 `XianYuMaterialDesktop-Setup-0.65.0.exe`，Windows x64。Release 同时提供 `.blockmap` 和 `latest.yml`，旧安装版从“版本与更新”检查、下载并重启安装。升级保留本机配置、账号、素材与历史目录。

安装器大小为 194,630,366 字节（185.6 MiB）。SHA256 为 `8f55331c8c8552df50cd4709c606571156cc888e6d475e4b9ee80f536b3971e9`；SHA512 为 `3cd6ba459ded9b38ccda6b72b0d27bbf45cea8f3c295bc13d4f3aafc68d1703f00e5860bc369930f446ee6419ac541fe66a1648c01548d145263a4e71a830173`。

代理专项、Ghelper、Telegram 登录和下载基准测试共 125 项通过；Electron 宿主 78 项通过；代理设置页和 Telegram 登录页在桌面、手机、窄屏检查通过；安装目录 1732 个文件通过清洁分发检查；`git diff --check` 通过。Windows 测试有临时目录清理警告。

未验证事项：可用 Telegram 节点下的真实下载、夸克上传、另一台客户电脑安装及自动更新全流程。发布后仍应使用实际客户网络复核代理和 HTTPS 服务。

