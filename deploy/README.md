# 客户端通过 HTTPS 同步业务数据

客户电脑默认本地运行，通过“设置 → 云端同步 → 验证授权并开启同步”连接服务器。
客户填写服务地址和管理员发放的授权码，服务端返回该授权码绑定的工作空间；
客户无需配置数据库账号、密码或 SSH 密钥。此入口验证成功后才保存并启用同步，
验证失败保留原配置。更换服务地址须重新填写授权码，避免向新服务发送已有凭证。

```text
客户桌面应用 → HTTPS /v1/* → cloud_gateway.py → 服务器 MySQL
```

服务器新增轻量 Python 数据接口与 HTTPS 反向代理。Telegram 登录、下载、压缩包校验、
夸克上传及商品操作仍在客户电脑执行。服务器仅保存允许的业务字段及预览图片。
本轮源码实现及部署模板不代表已完成生产部署，也不代表预填 IP 已有可用 HTTPS 证书。

## 服务端部署

准备 Python 3.11+、现有 MySQL、独立域名和对应的受信 HTTPS 证书。
域名和证书应由服务器管理员配置，客户无需安装自签 CA。
已有 MySQL 的 `xy_` 表直接复用，无需导出重建；部署前备份数据库。

以下是**宿主机 nginx** 的示例。先将源码复制到 `/opt/xianyu-cloud`，再创建服务账号及虚拟环境：

```sh
sudo useradd --system --home /opt/xianyu-cloud --shell /usr/sbin/nologin xianyu-cloud
sudo install -d -o root -g xianyu-cloud -m 750 /etc/xianyu-cloud
sudo python3 -m venv /opt/xianyu-cloud/venv
sudo /opt/xianyu-cloud/venv/bin/pip install -r /opt/xianyu-cloud/deploy/requirements-cloud.txt
sudo install -o root -g xianyu-cloud -m 640 /opt/xianyu-cloud/deploy/gateway.example.json /etc/xianyu-cloud/gateway.json
sudoedit /etc/xianyu-cloud/gateway.json
```

`gateway.json` 只保留在服务器，填写现有应用数据库密码，将 `allowed_hosts` 改为实际
HTTPS 域名（使用非默认端口时包括端口）。`database` 示例连接本机 MySQL，远程数据库
必须启用 TLS；严格验证证书时设置 `tls: "verify-full"` 和服务器 CA 路径。
服务启动时初始化/核对已有 `xy_` 表，服务端数据库账号需要该库的
SELECT、INSERT、UPDATE、CREATE、INDEX、REFERENCES 权限；不能使用 root。
`max_allowed_packet` 至少 32 MiB，以支持最大 12 MiB 的预览图片。

```sh
sudo install -m 644 /opt/xianyu-cloud/deploy/cloud-gateway.service /etc/systemd/system/xianyu-cloud.service
sudo systemctl daemon-reload
sudo systemctl enable --now xianyu-cloud
sudo systemctl status xianyu-cloud
```

服务默认仅监听 `127.0.0.1:8781`。根据 `cloud-nginx.conf` 调整实际域名和证书，合并到
现有 nginx 的 `http` 配置，再执行 `nginx -t` 并重载；保留其他站点及 ACME 路由。
公网仅开放 HTTPS，MySQL 和 8781 保持私有。该代理模板包含请求/连接限制及请求体上限。

如果 nginx 位于容器中，容器的 `127.0.0.1` 无法访问宿主机服务：管理员需显式配置可达的
宿主机网桥地址，同时调整 service 的 `--host` 和 nginx 的 `proxy_pass`，通过防火墙限制
只允许代理容器连接 8781。仓库历史 `cloud-ip-renew.*` 与 `cloud-cert-deploy.sh` 是特定主机
的 IP 证书维护模板，不能直接当作通用部署命令；域名部署使用现有证书续期机制。

## 发放、停用和更换授权码

管理员在服务器交互执行：

```sh
cd /opt/xianyu-cloud
sudo venv/bin/python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json --issue-workspace customer_001 --label 客户一
```

命令只在当前终端输出一次随机授权码。通过既有安全渠道交付给对应客户；不要放入
仓库、安装模板、日志或命令行参数。服务端仅记录 SHA256 摘要、工作空间、标签和启用状态。
不同客户使用不同空间；同一客户的多台电脑可分别发码并绑定同一空间。
已有客户数据位于 `default` 时，给原客户发放绑定 `default` 的码即可读取原数据；
不要把该空间发给其他客户。

授权文件更新复用独占文件锁和临时文件替换，保留私有权限。服务每次请求重新验证授权，
可按文件内的摘要即时停用，无需重启：

```sh
sudo venv/bin/python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json --revoke-grant 授权文件内的64位摘要
```

更换授权码时发放绑定**原空间**的新码，再停用旧码。客户端通过验证按钮重新授权，
保留原服务与空间的设备 ID、游标、待同步操作和冲突；新版本会迁移旧 HTTP 队列。
授权码是持有即可访问的凭证，当前不包含账号密码登录、自助注册、找回、到期计费或后台管理页面。

## 客户端和离线使用

安装或升级后先在本机使用，需要多端记录时填写服务地址、授权码并点击验证。
工作空间由服务端授权自动填写，前端只读。客户端请求头和请求体中的空间只是约束检查，
服务端始终按授权码绑定的空间读写；记录、图片和变更游标均隔离。
授权失败、网络中断时本机继续工作，持久队列恢复连接后补传。关闭同步保留本地素材、账号和队列。

首次连接新的服务/空间会导入本机已有频道、消息和任务；先核对连接目标。
两台电脑同时修改同一记录时，在设置中比较并选择保留本机或服务器版本。
其他设备任务只读，不会触发本机下载、上传或打开其他电脑路径。
数据库身份改变时停止同步，避免使用旧游标；不能把生产数据库直接替换为空库后继续运行。

v62 安装配置迁移仅处理项目旧默认 PostgreSQL 地址与本机 MySQL 隧道配置：
先备份原 JSON 到当前用户专属的 `test.before-v62.*.local.json`，再切换到关闭的 HTTP 同步，
清除活动配置中的数据库密码。素材路径、任务记录、会话路径及其他配置保留。
自定义数据库和显式 `--config` 不自动迁移；历史备份仅保存在该电脑，不能用于分发。
数据库直连、SSH 隧道的历史维护步骤见 [直连兼容说明](direct-database.md)，
旧单令牌 HTTP 服务见 [旧版数据服务](legacy-data-service.md)。

## 接口与验证

| 接口 | 行为 |
| --- | --- |
| `GET /v1/health` | 必须持有效 Bearer 授权码，返回协议、数据库身份及绑定空间；不写入业务记录 |
| `POST /v1/sync` | 校验空间与业务字段，复用原同步协议、事务、冲突和幂等操作 |
| `PUT /v1/assets/<sha256>` | 核对图片格式、大小和摘要，写入授权空间 |
| `GET /v1/assets/<sha256>` | 仅可读取授权空间图片，不存在时返回 404 |
| 本机 `POST /api/data-connect` | 验证授权后保存空间并开启同步，失败保留原配置 |
| 本机 `POST /api/data-check` | 只检查已保存连接，不主动同步 |

服务拒绝未允许的 Host、浏览器 Origin 和跨站请求，不启用浏览器 CORS。
反向代理必须透传 Authorization、Host、Origin、Sec-Fetch-Site，且不缓存业务数据。
客户端校验 HTTPS 证书、不跟随重定向，不把服务器错误原文或授权码返回给前端。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_cloud_gateway.py tests/test_server_sync.py tests/test_database_storage.py -q
.\.venv\Scripts\python.exe tests/check_cloud_sync_ui.py --browser "C:\Program Files\Google\Chrome\Application\chrome.exe"
```

离线测试使用独立 SQLite 模拟 SQL 存储及真实本地 HTTP，覆盖授权、撤销、跨客户读写和图片隔离、
两设备同步、离线补传和换码。生产 MySQL、HTTPS 证书、代理限流、开机恢复及真实客户电脑仍需部署后验收。
`XIANYU_TEST_DATABASE_URL` 只允许指向独立测试库；真实数据库测试会建表及清理临时工作空间。
