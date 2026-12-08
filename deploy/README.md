# 客户端通过 HTTPS 同步业务数据

客户电脑默认本地运行，通过“设置 → 云端同步 → 连接并开启同步”连接服务器。
所有电脑填写同一个服务地址和固定同步密码，访问同一份业务数据；服务器绑定一个共享空间。
客户无需配置数据库账号、密码或 SSH 密钥。此入口验证成功后才保存并启用同步，
验证失败保留原配置。更换服务地址须重新填写同步密码，避免向新服务发送已有凭证。

```text
客户桌面应用 → HTTPS /v1/* → cloud_gateway.py → 服务器 MySQL
```

服务器新增轻量 Python 数据接口与 HTTPS 反向代理。Telegram 登录、下载、压缩包校验、
夸克上传及商品操作仍在客户电脑执行。服务器仅保存允许的业务字段及预览图片。
部署状态与实际验收见 [服务器状态](server-mysql-status.md)；仅更新源码或安装包不会部署服务器。

## Docker 部署

仓库提供 `deploy/Dockerfile`、专用构建白名单和 `deploy/compose.yaml`。
仅打包 HTTPS 同步模块和管理页，不包含桌面下载上传、真实配置、数据或浏览器状态。
在 Linux 服务器上运行，沿用已有 MySQL 与 HTTPS 代理，不创建或覆盖数据库容器。

首次准备前确认原数据库空间、应用账号、代理网络与受信证书，备份数据库及已有服务配置。
下面的默认配置适用于 MySQL 已发布到服务器 `127.0.0.1:3306`、nginx 可访问服务器回环地址的部署。
容器使用 Linux host 网络访问这个现有私有端口，接口仍只监听 `127.0.0.1:8781`；不发布公网端口。

```sh
cd /opt/xianyu-cloud
docker compose -f deploy/compose.yaml build
sudo install -d -o root -g 10001 -m 750 /etc/xianyu-cloud
sudo install -d -o 10001 -g 10001 -m 700 /var/lib/xianyu-cloud
sudo install -o root -g 10001 -m 640 deploy/gateway.example.json /etc/xianyu-cloud/gateway.json
sudoedit /etc/xianyu-cloud/gateway.json
```

只在首次部署且目标文件不存在时复制模板。填写现有数据库账号与密码、实际 `allowed_hosts`；
`grants_file` 和管理员文件路径沿用模板。升级已有服务时保留原配置、外部状态及管理员凭证。
运行进程为 UID/GID 10001，根文件系统只读、无额外 Linux capabilities；
`/etc/xianyu-cloud` 整个目录只读挂载，`/var/lib/xianyu-cloud` 整个目录可写挂载，支持原子替换。

首次管理员初始化需要单独的一次性容器写入配置目录；正式服务始终只读：

```sh
docker run --rm -it --user 0:0 --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --mount type=bind,src=/etc/xianyu-cloud,dst=/etc/xianyu-cloud \
  xianyu-cloud:local python -m xianyu_pipeline.cloud_gateway \
  --config /etc/xianyu-cloud/gateway.json --init-admin admin
sudo chown root:10001 /etc/xianyu-cloud/admin.json
sudo chmod 640 /etc/xianyu-cloud/admin.json
docker compose -f deploy/compose.yaml run --rm --no-deps gateway \
  python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json --migrate-grants
docker compose -f deploy/compose.yaml run --rm --no-deps gateway \
  python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json \
  --set-sync-password --workspace default
docker compose -f deploy/compose.yaml up -d --no-build
```

上例 `default` 必须核对为原业务空间；初始化命令拒绝覆盖已有文件。密码隐藏输入两次，
管理员密码和同步密码分别设置。已有状态文件时跳过初始化，只在需要改密码时执行对应命令。
可在构建和启动时同时指定 `XIANYU_IMAGE_TAG`、`XIANYU_SOURCE_REVISION`，保留可回滚镜像。

将 `cloud-nginx.conf` 合并到现有 HTTPS 配置并验证、重载。如果现有 nginx 在 Docker 桥接网络中，
需先检查它的网络：将 `XIANYU_BIND_HOST` 设为其可访问的服务器专用网桥地址，
代理 `proxy_pass` 指向该地址的8781端口；用宿主机防火墙限定仅代理容器访问。
不得直接监听公网 `0.0.0.0:8781` 或把数据库的 TLS 校验取消来适配容器名。
保持原站点、证书续期与 ACME 路由；容器代理不能使用自己的 `127.0.0.1` 连接宿主机服务。

```sh
docker compose -f deploy/compose.yaml ps
docker compose -f deploy/compose.yaml logs --tail 50 gateway
docker compose -f deploy/compose.yaml restart gateway
```

健康检查每30秒确认配置/授权状态可读、HTTP服务在线且无密码请求被拒绝，不需要保存明文密码，
也不增加使用统计。它不等同数据库或公网 HTTPS 验收：部署后仍需从客户网络使用正确密码验证
`/v1/health`、原空间同步读取、预览图片和管理后台，并核对重启后数据库身份/授权状态不变。
日志最多保留3个5MiB文件，容器故障或服务器重启自动恢复（Docker自身须开机启动）。
回滚时恢复上一个镜像及对应代理配置，不替换原数据库或回滚正在使用的授权状态文件。

## 服务端部署

准备 Python 3.11+、现有 MySQL，以及实际域名或IP地址对应的受信 HTTPS 证书。
地址和证书应由服务器管理员配置，客户无需安装自签 CA。
已有 MySQL 的 `xy_` 表直接复用，无需导出重建；部署前备份数据库。

以下是**宿主机 nginx** 的示例。先将源码复制到 `/opt/xianyu-cloud`，再创建服务账号及虚拟环境：

```sh
sudo useradd --system --home /opt/xianyu-cloud --shell /usr/sbin/nologin xianyu-cloud
sudo install -d -o root -g xianyu-cloud -m 750 /etc/xianyu-cloud
sudo install -d -o xianyu-cloud -g xianyu-cloud -m 700 /var/lib/xianyu-cloud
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

新增的 `grants_file` 指向 `/var/lib/xianyu-cloud/grants.json`，保存加盐同步密码哈希、绑定空间和使用记录；
`admin.credentials_file` 指向独立管理员凭证文件，`secure_cookie` 在生产环境必须为 `true`。
数据库密码及管理员凭证继续位于只读 `/etc/xianyu-cloud`，服务只可写入自己的状态目录。

首次部署先初始化授权存储和管理员账号。密码通过终端隐藏输入，不放在命令参数或环境变量中：

```sh
cd /opt/xianyu-cloud
sudo -u xianyu-cloud venv/bin/python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json --migrate-grants
sudo venv/bin/python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json --init-admin admin
sudo chown root:xianyu-cloud /etc/xianyu-cloud/admin.json
sudo chmod 640 /etc/xianyu-cloud/admin.json
```

密码至少12个字符，文件只保存 scrypt 哈希。初始化命令拒绝覆盖已有文件。
升级旧服务时先备份原 `gateway.json`，保留原 `grants`，补充上述 `grants_file` 和 `admin` 字段，
再执行一次 `--migrate-grants`：原授权码、绑定空间和启停状态保留。
升级迁移前先 `sudo systemctl stop xianyu-cloud`，迁移期间暂停旧命令行发码/停用，
完成配置、文件权限及 service 模板更新后再启动服务，避免迁移期间旧授权文件发生并发变化。
切换后始终以独立授权文件为准，文件缺失时拒绝启动/访问，不会退回旧授权列表。
不要对现有服务器重新复制空模板或重新初始化已有状态文件。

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

## 设置一个固定同步密码

完成 HTTPS 代理部署后，在浏览器访问实际服务域名的 `/admin/`，例如
`https://sync.example.com/admin/`，使用独立管理员账号登录。
页面“客户端服务地址”显示应交付的地址，客户端不填写 `/admin/`。
示例域名必须换成自己的实际域名；仓库预填 IP 不表示服务已经部署可用。

在“统一同步密码”中：

1. 首次选择原业务数据所在空间。只有一个旧空间时自动建议该空间；没有旧空间时建议 `default`。
   多个旧空间需明确选择一个，不会合并。保存后空间固定，之后不能通过改密码更换空间。
2. 设置并再次输入一个12至256位的固定密码，使用英文字母、数字或符号，不含空格。
   同步密码必须与管理员登录密码不同。
3. 保存后，将同一个服务地址和同步密码填写到所有电脑的“云端同步”中。
   客户无需注册、登录账号或逐台领取授权码。持有密码的电脑均可访问这一个空间的数据。

密码只在输入时掌握，服务器状态文件只保存随机盐和 scrypt 哈希；页面查询不返回明文或哈希。
不要把实际密码放入配置模板、仓库、日志或安装包。客户端沿用本机配置保存凭证，读取接口只显示掩码。
已发布 v62 仍要求输入至少32位；若暂时保留该客户端，可设置32至256位的固定密码并填入原“授权码”框。
12至31位密码和新版“同步密码”提示需要更新客户端。

也可由管理员在服务器终端隐藏输入两次，无需把密码放在命令参数或环境变量中：

```sh
cd /opt/xianyu-cloud
sudo -u xianyu-cloud venv/bin/python -m xianyu_pipeline.cloud_gateway --config /etc/xianyu-cloud/gateway.json --set-sync-password --workspace default
```

首次填写实际原空间；后续改密码省略 `--workspace`，或仍填相同空间。命令不会输出密码。
首次设置后旧授权码立即失效，旧授权记录保留但不再用于认证，也不能再发码。
停用同步同样不会回退到旧授权码。业务记录和图片继续留在原空间，不被删除。
尚未设置统一密码的旧服务可继续使用兼容授权码管理；不再作为新部署的推荐流程。

后台支持更换密码、停用/启用同步和刷新使用状态。更换密码后后续请求立即要求新密码，
各电脑重新填写；原服务/空间的设备 ID、游标、待同步操作与冲突保留。
已开始处理的请求不被中途取消。停用后客户端继续本地使用，恢复启用仍用原密码。
同步密码遗失时直接在后台设置新密码，不能查询原明文。

首次/最近使用和请求数统计成功的健康检查、同步及图片请求；同步时间/次数只统计成功的
`/v1/sync`。最近使用不能表示设备在线。数据为所有使用此密码的电脑合计，当前没有设备在线列表。
统计持久化失败不影响已提交业务请求，本次运行持续显示统计异常提示；重启不补造遗漏次数。
状态文件继续使用跨进程锁、fsync 和原子替换，数据库配置及管理员凭证文件保持只读。

每个服务进程在60秒内最多处理30次错误密码校验；超限返回429及 `Retry-After: 60`。
成功校验只缓存哈希证明5分钟，已验证密码可继续使用；每次请求重读当前哈希和启停状态，
改密码/停用立即阻止后续旧凭证请求。反向代理的原有请求限制仍需保留。

管理会话8小时过期，退出或重启服务后失效；登录限流按后端对端地址计算，15分钟最多5次。
管理写入要求同源 JSON POST，生产 Cookie 使用 HttpOnly、SameSite=Strict、Secure，
不启用 CORS。客户 `/v1/*` 拒绝浏览器 Origin，客户同步密码不能用于管理员登录。
`secure_cookie: false` 只允许回环监听及回环 Host，本地测试配置不可用于远程 HTTP 管理。

管理员密码遗失时，由有服务器权限的管理员备份并移走原凭证文件，重新执行
`--init-admin admin`、恢复文件权限并重启，旧管理会话失效。不要重置授权状态文件或数据库。
删除 `admin` 配置可关闭管理入口，已设置的客户同步仍可运行，密码由服务器 CLI 管理。

## 客户端和离线使用

安装或升级后先在本机使用，需要多端记录时填写服务地址、同步密码并点击连接。
工作空间由服务端授权自动填写，前端只读。客户端请求头和请求体中的空间只是约束检查，
服务端始终按固定密码绑定的空间读写；记录、图片和变更游标均隔离。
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
| `GET /v1/health` | 必须持有效 Bearer 同步密码（旧模式兼容授权码），返回协议、数据库身份及绑定空间；不写入业务记录 |
| `POST /v1/sync` | 校验空间与业务字段，复用原同步协议、事务、冲突和幂等操作 |
| `PUT /v1/assets/<sha256>` | 核对图片格式、大小和摘要，写入授权空间 |
| `GET /v1/assets/<sha256>` | 仅可读取授权空间图片，不存在时返回 404 |
| 本机 `POST /api/data-connect` | 使用 `{url, token}` 验证同步密码后保存空间并开启，字段名保留以兼容原配置 |
| 本机 `POST /api/data-check` | 只检查已保存连接，不主动同步 |
| `GET /admin/`、`GET /admin/login` | 同步管理页面及独立管理员登录 |
| `GET /admin/api/shared-sync` | 查询共享空间、启停及使用统计，不返回密码或哈希 |
| `POST /admin/api/shared-sync` | 设置/更换 `password`、首次选择 `workspace` 或调整布尔 `enabled` |
| `POST /admin/api/login`、`POST /admin/api/logout` | 管理会话登录/退出，要求同源 JSON |
| `GET /admin/api/grants?q=&status=all` | 管理员查询摘要与使用状态，不返回明文授权码或数据库配置 |
| `POST /admin/api/grants` | 旧模式管理员发码；设置统一密码后拒绝发码 |
| `POST /admin/api/grants/<sha256>` | 管理员修改 `label` 或布尔 `enabled`；空间不能改，需重新发码 |
| `POST /admin/api/grants/<sha256>/delete` | 管理员删除授权，JSON 请求体为 `{}`；不删除业务数据 |

原生数据接口拒绝未允许的 Host、浏览器 Origin 和跨站请求，不启用浏览器 CORS。
反向代理必须透传 Authorization、Host、Origin、Sec-Fetch-Site，且不缓存业务数据。
客户端校验 HTTPS 证书、不跟随重定向，不把服务器错误原文或授权码返回给前端。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_cloud_shared.py tests/test_cloud_admin.py tests/test_cloud_gateway.py tests/test_server_sync.py tests/test_database_storage.py -q
.\.venv\Scripts\python.exe tests/check_cloud_admin_ui.py --browser "C:\Program Files\Google\Chrome\Application\chrome.exe"
.\.venv\Scripts\python.exe tests/check_cloud_sync_ui.py --browser "C:\Program Files\Google\Chrome\Application\chrome.exe"
```

离线测试使用独立 SQLite 模拟 SQL 存储及真实本地 HTTP，覆盖固定密码、旧授权兼容、空间约束、图片读写、
两设备共享、离线补传、换密码、启停和权限验证。这些离线脚本不替代生产部署验收；
47.113.126.29的实际Docker/MySQL/HTTPS及重启验证、未验证事项见[服务器状态](server-mysql-status.md)。
`XIANYU_TEST_DATABASE_URL` 只允许指向独立测试库；真实数据库测试会建表及清理临时工作空间。
