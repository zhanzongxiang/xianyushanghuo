# Electron 桌面版实现与后续范围

更新日期：2026-11-29。第一版已实现并生成 Windows 64 位免安装目录及 ZIP，
产物为 `outputs/XianYuMaterialDesktop_v57` 和同名 ZIP。完整解压后运行
`XianYuMaterialDesktop.exe`，无需目标电脑另装 Python 或 Node.js。

## 当前结构

- Electron 显示现有原生 HTML/CSS/JavaScript 工作台，负责窗口、单实例、
  外部链接、剪贴板权限及文件导出，不引入 React/Vue 或前端编译流程。
- 本地 Python 进程继续处理 Telegram/TDLib、下载校验、夸克、商品资料及数据库同步。
  后台采用 PyInstaller `onedir`，放在 `resources/backend/`，保留 cryptg、TDLib、
  静态资源和第三方声明。
- Electron 通过父子进程管道收到带随机握手 token 的动态端口信息，
  Python 服务只监听 `127.0.0.1`，保留原有 Host、Origin 和路径验证。
  握手 token 用于确认后台就绪，不是 HTTP 认证凭据。
- 窗口启用 `contextIsolation`、`sandbox`，关闭 Node integration 和 webview。
  只在窗口加载本机工作台/登录页；合法 HTTP(S) 外链交给系统浏览器。
  下载白名单支持下载诊断和商品资料 ZIP。
- 服务器仅提供原有数据存储，实际下载上传仍由本机后台执行。

## 已实现的桌面行为

1. 自动启动后台、动态分配端口、等待就绪，启动失败显示提示。
2. 单实例运行，重复启动聚焦已有窗口。
3. 关闭窗口时可取消，或选择“保存并退出”；后台停止当前任务并保存后退出。
   父进程管道关闭也会触发后台停止，保留原有中断恢复逻辑。
4. 复用当前工作台已有 Telegram 二维码/手机号/两步验证交互及 TDLib 登录界面。
5. 保留现有配置、素材目录、缓存和 Windows 用户账号数据存储规则。
6. 从空凭证模板构建，拒绝混入配置变更、session、日志、浏览器 profile 或数据库密钥，
   并在产出 ZIP 前执行真实桌面 EXE 验收。

## 构建与验证

源码启动、依赖版本、镜像参数和详细命令见 [desktop/README.md](../desktop/README.md)。
`build_desktop.ps1` 默认先构建 `XianYuMaterialPipeline_v57_electron_backend`，
也可通过 `-BackendDir` 复用这个后台包；同名输出目录或 ZIP 存在时拒绝覆盖。
`build_portable.ps1 -Name` 可指定符合约束的 Python 包名，但桌面壳当前约定 v57 后台 EXE 名称，
变更时需要同步桌面入口、构建及分发校验。

验证覆盖动态端口、后台生命周期、Host/Origin 校验、分发凭证隔离、窗口进程隔离、
配置保存、诊断/商品资料导出、剪贴板、链接限制、单实例和取消/确认退出。
具体执行记录见 [README_TEST.md](../README_TEST.md)。

## 当前边界

- 没有托盘驻留、系统通知、自动更新或安装卸载程序；关闭窗口进入退出确认。
- 账号 session、TDLib 数据库及部分设置仍在 Windows 用户目录。
  ZIP 为免安装分发包，不代表全部账号状态可随目录跨电脑迁移。
- 夸克扫码/网页上传和千牛仍按原流程使用外部 Chrome/Edge；
  RAR 校验需要 7-Zip/UnRAR，CLI 模式需要独立的运行环境。
- 打包本身不改变下载协议、下载速度或平台接口能力。
- 本机验收使用临时离线配置；未在另一台干净 Windows 电脑验收，
  未执行真实账号登录、Telegram 下载、夸克上传、商品保存或服务器同步。
