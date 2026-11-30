# 闲鱼素材工作台桌面版

完整解压后双击 XianYuMaterialDesktop.exe，直接打开独立桌面窗口。
程序内置 Electron 和 Python 后台，无需安装 Node.js 或 Python；整个目录一起保留。

首次启动使用程序目录中的 test.local.json。需要连接服务器或登录账号时，在设置页配置。
程序不会自动复制源码版配置或素材；同一 Windows 用户的 Telegram 设置恢复规则继续生效。
退出时选择“保存并退出”，等待当前任务停止和保存；窗口关闭后后台服务一同退出。
重复启动桌面版会激活已有窗口。使用旧浏览器版前先退出桌面版，避免并用同一会话。

Telegram 会话、TDLib 数据库和部分账号设置仍保存在 Windows 用户目录，
复制程序目录不能自动迁移这些状态。下载素材和历史记录按配置路径保存。
不要分发使用后含有个人配置的程序目录；原始 ZIP 使用空凭证模板。

夸克扫码登录、网页上传等功能仍使用单独的 Chrome/Edge；RAR 校验需要 7-Zip/UnRAR。
CLI 上传仍需要自行准备 CLI 及其运行环境。数据库同步默认关闭，启用时配置连接和所需隧道。

开发需要 Node.js 22.12+、项目 .venv 及 requirements.txt；在 desktop 目录运行 npm ci，
然后 npm start。默认使用项目 .venv 和 config/test.local.json。
Electron 45.5.0、@electron/packager 20.3.1、playwright-core 1.58.2 已固定在锁文件中。

测试：npm test；npm run check 使用临时离线配置打开真实 Electron 窗口，
验证配置保存、诊断/商品资料 ZIP 导出、剪贴板、单实例和退出清理。
验收已打包程序：

```powershell
node check-desktop.cjs --executable ../outputs/XianYuMaterialDesktop_v58/XianYuMaterialDesktop.exe
```

构建：在项目根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_desktop.ps1
# 官方下载不可用时，显式选择镜像；保留 Electron 包内的校验和验证。
powershell -ExecutionPolicy Bypass -File .\build_desktop.ps1 -ElectronMirror https://npmmirror.com/mirrors/electron/
```

脚本默认先构建 XianYuMaterialPipeline_v58_electron_backend；已有该后台包时可增加
-BackendDir .\outputs\XianYuMaterialPipeline_v58_electron_backend。
-ElectronCustomDir 可覆盖镜像版本目录格式，默认 {{ version }}；未指定镜像时沿用官方地址
或现有 ELECTRON_MIRROR / ELECTRON_CUSTOM_DIR 环境变量，脚本结束后恢复环境变量。
产物位于 outputs/XianYuMaterialDesktop_v58 及同名 ZIP；同名产物存在时拒绝覆盖。
v58 包含频道消息页顶部下拉切换及获取按钮旁的打开、编辑、删除操作。

当前没有托盘、自动更新或安装卸载入口。桌面打包不改变业务功能或下载速度。
