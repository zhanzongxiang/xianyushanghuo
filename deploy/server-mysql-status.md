# 47.113.126.29 MySQL 恢复记录

操作日期：2026-10-22。此文档不包含密码或私钥。

## 2026-12-08 Docker HTTPS 同步上线

生产同步接口已切换到容器 `xianyu-cloud-gateway`，使用镜像
`xianyu-cloud:20261208-v63`，镜像ID
`sha256:09a1ccf1a1c134204638e599705bfc3b97413f5f53d80dbbff98731ee23692eb`。
原宿主机 `xianyu-cloud.service` 已停止并禁用，旧源码/虚拟环境留作回滚参考。
当前部署目录 `/opt/xianyu-cloud-docker/current` 指向 `releases/20261208-v63`；
通过 `deploy/production.env` 与 `deploy/compose.yaml` 管理。生产环境变量文件仅包含监听地址和镜像标签。

- 客户端地址：`https://47.113.126.29`；管理员后台：`https://47.113.126.29/admin/`。
- 所有电脑使用同一固定同步密码，绑定原 `default` 空间；旧授权码已失效，其他历史空间未合并或删除。
- 管理员账号 `admin`，管理员密码和同步密码独立随机生成。明文只交付到操作电脑当前用户私有维护目录，
  不保留在服务器配置、镜像、仓库或日志中；服务器管理员凭证和同步状态仅存加盐scrypt哈希。
- 原数据库容器、卷、账号和权限保持；连接仍为服务器 `127.0.0.1:3306`、`xianyu`、`xianyu_app`。
  数据库身份仍为 `69b414926f07447580253fd9247dfb8d`，`max_allowed_packet=33554432`。
- 切换前后 `default` 空间均为44个频道、6个游标、1个草稿、800条消息、3条任务、59个话题，合计913条记录，
  644张图片。历史验收空间的1条频道和1张图片也保留。
- 配置与管理员凭证位于 `/etc/xianyu-cloud`，root:10001、目录750/文件640，只读挂载；
  `grants_file=/var/lib/xianyu-cloud/grants.json`，目录10001:10001/700，服务可写。
  原内嵌授权摘要已迁移到独立状态文件，初始化统一密码后不再参与认证。
- 网关使用Linux host网络，监听私有网桥 `172.22.0.1:8781`，通过回环地址连接已有MySQL。
  nginx容器仍为 `web-nginx`（`172.22.0.2`），只在原XIANYU CLOUD区块补充管理路由、透传Origin及Sec-Fetch-Site。
  保留其他HTTP/HTTPS站点、ACME路径及原请求/连接限制。宿主机INPUT链只允许回环和该代理IP连接8781，
  规则由 `xianyu-cloud-docker-firewall.service` 开机恢复；代理容器IP或网桥改变时须同步更新规则与监听地址。
- 容器UID/GID 10001、根文件系统只读、移除capabilities、禁止提权、内存256MiB、CPU1核上限、128个进程，
  自动重启 `unless-stopped`，日志3个5MiB文件；Docker已启用开机启动。
- 公网IP受信证书链由Let's Encrypt YE2签发，SAN为47.113.126.29；本次本机标准TLS验证通过。
  证书有效期为2026-12-06 05:15:29 UTC至2026-12-12 21:15:28 UTC，
  原 `xianyu-cloud-cert-renew.timer` 每日两次检查并在更新后复制证书、校验/重载nginx，保持启用。

切换前备份目录 `/root/xianyu-cloud-docker-20261208-153922`（root专属）：

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `previous-service.tar.gz` | 16844219字节 | `22dd2d3180bb609a7f631556ac10920a184cf46a4db76859430918e9b1f31828` |
| `xianyu.sql.gz` | 19970157字节 | `32dc60c0c15c5dc1ab026e895c1c371e57112c3c73ea04e9c56a12481bd09adf` |

备份包括旧源码、服务配置、nginx配置与原xianyu库一致性逻辑备份；包含旧凭据，不可分发。
后续业务写入仍须另行定期备份，不能以本次静态备份代替。

实际验收：正确/错误密码、无密码、旧授权失效、跨空间拒绝、浏览器Origin拒绝；
管理员登录/退出、Secure/HttpOnly/SameSite Cookie、同源JSON POST；
公网HTTPS读取5990条历史变更及原MySQL预览图，核对图片SHA256；
桌面1360×880、手机390×844、窄屏320×720管理页无脚本错误/横向溢出；
容器重启后密码、原数据库身份和空间不变；配置/凭证不可写、独立状态可写；
非代理容器连接8781被拒绝。实际MySQL隔离临时库通过幂等、冲突、并发事务、1MiB图片和空间隔离，
临时数据库/账号已删除，原业务记录数未改变。
容器中的同步/管理/存储相关回归129项通过，测试环境/tmp的noexec导致的PostgreSQL驱动加载用例
在修正独立测试环境后单独重跑通过（合计130项通过）；未配置独立真实数据库URL的原用例跳过，
真实MySQL由上述独立临时库验收。pytest/Telethon/PostgreSQL驱动只装入一次性验收容器，未进入生产镜像。

日常操作：

```sh
cd /opt/xianyu-cloud-docker/current
docker compose --env-file deploy/production.env -f deploy/compose.yaml ps
docker compose --env-file deploy/production.env -f deploy/compose.yaml logs --tail 50 gateway
docker compose --env-file deploy/production.env -f deploy/compose.yaml restart gateway
```

更新镜像需保留 `/etc/xianyu-cloud`、`/var/lib/xianyu-cloud` 和原MySQL卷。
容器重启已验收，整机重启、下一次实际证书续期和另一台真实客户电脑仍未现场验证。
旧服务不具备新共享密码功能，直接恢复旧配置会恢复旧授权；如需回退须作为明确的认证模式回退处理，
不能在新状态文件上启动旧实现或回滚数据库来解决应用部署问题。

## 恢复方式

- 原数据卷：`wordpress_wordpress_db_data`，恢复时约 498 MiB。
- 从旧二进制日志确认 MySQL 版本为 `8.0.42`。
- 先备份并校验 240 个原文件，再创建副本恢复；原数据卷未挂载到新服务。
- 备份目录：`/root/xianyu-db-recovery-20261022-092846`。
- 压缩备份：该目录下的 `mysql-original.tar.gz`，约 45 MiB。
- 备份 SHA256：`b5c2504c8e3630bea7375ead413cfa4a711db501520ff7d8219f215bce3915bf`。
- 恢复副本卷：`xianyu_mysql_restored_20261022092846`。
- 正式容器：`xianyu-mysql-restored`，镜像固定为 `mysql:8.0.42`。
- 镜像摘要：`sha256:63823b8e2cbe4ae0c558155e02d00beba56130fbc3d147efccbdb328ae2dbb9e`。
- 容器配置 `unless-stopped` 自动启动，内存上限 640 MiB。

原 WordPress 数据库保留，57 张表通过 `CHECK TABLE ... QUICK`。
保留原 root 和 WordPress 账号的认证信息。恢复副本新增本机管理账号 `xianyu_admin`，
凭据仅在上述 root 目录中的 `admin.cnf` 和 `credentials.json`，权限为 600。
临时恢复容器、验收库和验收账号已在验证后移除。

## 应用连接

- 本项目使用独立数据库 `xianyu`、专用账号 `xianyu_app`。
- 应用账号仅有 `xianyu` 库的 SELECT、INSERT、UPDATE、CREATE、INDEX、REFERENCES 权限。
- 数据库容器只发布服务器本机 `127.0.0.1:3306`。
- 此电脑经 SSH 隧道连接本机 `127.0.0.1:13306`，应用设置选择 MySQL 和“本机 SSH 隧道”。
- 应用数据库密码已保存到本机忽略文件 `config/test.local.json`，配置接口仅返回“已配置”。
- SSH 使用单独生成的受限密钥，仅允许连接服务器 `127.0.0.1:3306`，
  已验证不能执行远程命令或转发 SSH 22 端口。服务器 root 登录密码不写入应用配置。
- `%LOCALAPPDATA%\XianYuMaterialPipeline\database-tunnel.json` 记录此电脑的隧道参数，
  私钥位于同目录下的 `ssh` 子目录，仅当前 Windows 用户有读取权限。
- `start_ui.cmd` 自动启动隧道维护进程；运行期间断线后自动重连。
  关闭在线同步后维护进程停止。应用本身和下载上传仍在本机运行。

真实 MySQL 验收覆盖幂等写入、冲突、并发变更游标、1 MiB 图片二进制存储。
验收在独立临时库完成，未向 WordPress 数据库写入业务测试记录。

2026-10-22 本机应用验收：在线同步状态为 `connected`，待同步项和冲突均为 0。
服务器已保存 1 个频道、100 条频道消息、1 个消息游标、1 条任务记录和 88 张预览图。
已主动中断本项目的 SSH 隧道进程，维护进程约 5 秒后重建连接，后续同步成功。

## 日常检查

```sh
docker ps --filter name=xianyu-mysql-restored
docker logs --tail 50 xianyu-mysql-restored
docker exec xianyu-mysql-restored \
  mysql --defaults-extra-file=/run/secrets/xianyu-admin.cnf \
  -e 'SHOW DATABASES; SELECT kind, COUNT(*) FROM xianyu.xy_records GROUP BY kind;'
```

定期通过该管理凭据执行 MySQL 备份；原始恢复备份不会包含后续新增的应用数据。
不要直接替换正在使用的数据目录，也不要让两个容器同时加载恢复卷。

## 2026-11-24 本机连接恢复

本机旧配置仍使用 PostgreSQL `47.113.126.29:5432`，且缺少原电脑的隧道文件。
现场确认现有 `xianyu-mysql-restored` 容器正常运行，版本为 MySQL `8.0.42`，
仍只发布服务器本机 `127.0.0.1:3306`，应用数据库与历史业务记录存在。

- 本机应用已改为 MySQL、`127.0.0.1:13306`、数据库 `xianyu`、用户 `xianyu_app`、
  连接加密“本机 SSH 隧道”；数据库密码保存在忽略文件 `config/test.local.json`。
- 为本机新建独立 SSH 用户 `xianyu-db-tunnel`，仅使用公钥认证，
  仅允许转发到服务器 `127.0.0.1:3306`。已验证其他目标、远程命令及反向转发被拒绝。
- 私钥保存在 `%LOCALAPPDATA%\XianYuMaterialPipeline\ssh\xianyu-db-ed25519`，
  服务器主机密钥保存在同目录 `known_hosts`，私钥目录仅允许当前 Windows 用户访问。
  `%LOCALAPPDATA%\XianYuMaterialPipeline\database-tunnel.json` 保存隧道参数；
  服务器 root 密码不保存在这些文件中。
- 服务器 SSH 用户限制追加在 `/etc/ssh/sshd_config` 的
  `BEGIN XianYu database tunnel account` 区段。修改前的备份位于
  `/root/xianyu-tunnel-setup-20261124-212539/sshd_config`，应用前通过 `sshd -t`。
- 本机修改前的应用配置备份保存在当前用户应用目录的 `.maintenance` 子目录，
  该目录仅允许当前 Windows 用户访问。

实际验证：通过应用数据库驱动执行 `SELECT 1`，确认当前库为 `xianyu`；
工作台 `POST /api/data-check` 返回 HTTP 200。
`start_database_tunnel.ps1` 的维护进程已启动，主动停止本次隧道后约 2.3 秒恢复连接，
恢复后的数据库连接检查再次返回 HTTP 200。既有业务记录的差异交由工作台冲突处理，
连接恢复操作不自动选择覆盖本机或服务器版本。
