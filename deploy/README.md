# deploy —— 部署资产单一事实源

本目录放"**服务器上要用的、但不属于 jar 的东西**"：部署模板、systemd 单元、构建/上传脚本，以及
`sql/` 下的三库 DDL。`deploy/upload-to-server.sh` 会把这些文件按约定传到服务器。

> 2026-11-18 目录整合：原 `api/beforeRun/`（env/systemd 模板）与 `api/sql/`（schema/seed/patch）
> 已分别合并到 `deploy/` 与 `deploy/sql/`，旧目录删除。历史文档与守卫里的旧路径已同步更新。

## 一、目录内容

| 文件 | 落到服务器哪里 | 说明 |
|------|----------------|------|
| `booking.env.template` | `/opt/lesson/booking.env.template` → `sudo cp` 成 `/etc/lesson/booking.env` | 主服务 8081。密钥注入**正本**，守卫 `check:secret-env` 校验它 |
| `message.env.template` | 同上 → `/etc/lesson/message.env` | 消息 8090 |
| `classroom.env.template` | 同上 → `/etc/lesson/classroom.env` | 课堂 8092（新增 2026-10-30）。含 Redis / 存储 / RTC 项 |
| `booking.service` | `/etc/systemd/system/booking.service` | |
| `message-service.service` | `/etc/systemd/system/message-service.service` | |
| `classroom.service` | `/etc/systemd/system/classroom-service.service` | 注意**文件名不带 -service**，单元名是 `classroom-service`（新增 2026-10-30） |
| `sql/00-create-databases.sql` | `/opt/lesson/sql/` | 新环境**第 0 步**：建三库 + 建 `lesson` 账号并授权。三个库的 collation 与现网逐库对齐，别统一 |
| `nginx/booking.conf` / `booking-ip.conf` / `booking-https.conf` / `booking-ip-https.conf` / `booking-ip-dual.conf` | `/etc/nginx/sites-available/{booking,booking-ip,booking-https,booking-ip-https,booking-ip-dual}` | 示例域名版 / 纯 IP 版 / **域名 HTTPS 版** / **纯 IP 自签仅 HTTPS** / **纯 IP 自签 HTTP+HTTPS 双栈**。五份**同一时间只启用一份**（`sites-available` 里可全留，只需摘 `sites-enabled` 的链接）；分流 location 逐字一致，`check:proxy` 五份一起校验；启用步骤见维护手册 **3.8** 与《纯IP环境HTTPS自签配置清单》 |
| `nginx/gen-selfsigned-cert.sh` | `/opt/lesson/nginx/` | 纯 IP 环境的自签证书生成（两级 CA + 叶子证书，SAN 写 IP）。`sudo bash gen-selfsigned-cert.sh <公网IP>` |
| `nginx/switch-site.sh` | `/opt/lesson/nginx/` | **安全的形态切换**：`http` / `https-ip` / `dual` / `https-domain`。切换前校验证书存在性与 SAN、拒绝带 `your.domain.com` 占位符的文件，`nginx -t` 失败自动回滚到切换前的状态 |
| `nginx/conf.d/00-limit-req-zone.conf` | `/etc/nginx/conf.d/` | 限流 zone 必须放 `http{}` 上下文；漏传 → `nginx -t` 报 unknown limit_req_zone |
| `nginx/proxy_params` | `/etc/nginx/proxy_params`（**仅当目标不存在时**） | 两份站点配置各 23 处（共 46 处） `include` 它；Debian 由 nginx-common 自带，CentOS/Anolis 没有 → 缺了 `nginx -t` 直接失败 |
| `logrotate/lesson` | `/etc/logrotate.d/lesson` | 接管 systemd `append:` 日志的滚动（含 classroom.log）；漏装则永不滚动，写满撑爆磁盘 |
| `backup.sh` / `healthcheck.sh` | `/opt/lesson/` | 每日备份（**三库 + 课堂文件目录**，库留 14 天 / oss 留 3 天）/ 5 分钟巡检；装完必须配 cron，条目见 `upload-to-server.sh` 末尾提示 |
| `referential-integrity-20261008.sql` | 留档，按需执行 | 外键/引用完整性的一次性脚本，见 `tools/check-cascade-rules.mjs` |
| `docker/` | `/opt/lesson/docker/` | **另一条部署路径**：后端容器化 + 版本切换/回滚。与上面的 systemd 单元**二选一**，不要同时开（抢 8081）。完整说明见 `docker/README.md` |
| `deliver/` | 不上传 | **对外分发的安装包**：桌面绿色 zip、自解压 exe、Android APK 副本，文件名带 `YYYYMMDD-HHmm` 时间戳。2026-11-30 起从仓库根 `deliver/` 迁到这里；已 gitignore |
| `.build/` | 不上传 | **课堂 App 构建中间物**：`desktop/`、`sfx/`（electron-builder 的 `win-unpacked` 等）。纯本地、可随时删，已 gitignore |
| `build-classroom-app.bat` | 不上传 | **课堂 App 三包一键构建**（www → APK / 桌面 zip / 桌面 exe，全部落 `deliver/`）。原 `build-all.bat` 的子集，只想出安装包时用它，省掉 3 后端构建时间。支持 `--list` / `--prune [n]` / `--clean`，详见《课堂App打包与产物收口说明》§4 |
| `scripts/pkg-deliver.cjs` | 不上传 | `deliver/` 维护工具：`stamp`（批次号）/ `list` / `prune --keep n` / `clean`。**排序按文件名批次号而非 mtime**（Windows 下 copyFileSync 会保留源时间，按 mtime 会误删最新批） |
| `MVN跨平台…md` / `Maven…md` | 不上传 | 开发机参考资料 |

## 二、SQL 脚本在哪

DDL 的权威位置是**本目录下的 `sql/`**（`deploy/sql/{schema,seed,patch}/`），由 `deploy/upload-to-server.sh`
上传到服务器的 `/opt/lesson/sql/`；课堂库自带的 `CREATE DATABASE` 脚本仍在 `api/classroom-service/sql/`。

| 目的 | 仓库真实文件 | 服务器落点 |
|------|--------------|-----------|
| 业务库结构 `lesson_appointment` | `deploy/sql/schema/20261013-0400-lesson_appointment-schema.sql` | `/opt/lesson/sql/schema/` |
| 业务库种子（行业/套餐/系统配置/**术语 317 行**） | `deploy/sql/seed/20261008-1527-lesson_appointment-seed-dict-config.sql` | `/opt/lesson/sql/seed/` |
| 消息库结构 `message_center` | `deploy/sql/schema/20261008-1527-message_center-schema.sql` | `/opt/lesson/sql/schema/` |
| 消息库种子（分类/模板/敏感词） | `deploy/sql/seed/20261008-1528-message_center-seed-sys.sql` | `/opt/lesson/sql/seed/` |
| 课堂库结构 `classroom` | `api/classroom-service/sql/classroom-schema.sql` | `/opt/lesson/sql/classroom/` |
| 增量补丁 | `deploy/sql/patch/*.sql`、`api/classroom-service/sql/patch/*.sql` | `/opt/lesson/sql/patch/`、`…/classroom/patch/` |

⚠️ **两个与旧手册不同的关键点**：

1. `deploy/sql/schema/*.sql` 是**从现有库 dump 出来的表结构，不带 `CREATE DATABASE` / `USE`**。
   必须先建库再 `mysql <库名> < 文件`：
   ```bash
   mysql -uroot -p -e "CREATE DATABASE IF NOT EXISTS lesson_appointment DEFAULT CHARACTER SET utf8mb4;"
   mysql -uroot -p lesson_appointment < /opt/lesson/sql/schema/20261013-0400-lesson_appointment-schema.sql
   ```
   （只有 `api/classroom-service/sql/classroom-schema.sql` 自带 `CREATE DATABASE classroom` + `USE classroom`。）
2. 旧手册里的 `lesson_appointment_schema_fixed.sql`、`sys_term_upsert_to_target.sql`、
   `messagecenter-schema.sql` **在当前仓库已不存在**。术语数据已经并进
   `seed/20261008-1527-lesson_appointment-seed-dict-config.sql`，不再需要手工替换 `<目标数据库名>` 占位符。

## 三、改 env 模板时必看

- 密钥变量名必须是 `AES_KEY` / `HMAC_KEY`（不是 `CRYPTO_AESKEY`）。
  机理与对照实验见 `tools/check-secret-env-guard.mjs` 头部注释；
  改完跑 `npm run check:secret-env`（当前覆盖 3 个 properties + 3 个 env 模板）。
- **`JWT_SECRET` / `AES_KEY` / `HMAC_KEY` / `DB_USERNAME` / `DB_PASSWORD` 只在 `keys.env` 定义一份**（密钥 2026-11-21 起；数据库凭据 2026-11-22 起 —— 三服务连同一 MySQL 账号，分散写就是「查库卡 30s / Access denied」的成因，见维护手册 §6.7）。
  三份 `xxx.env` 里这三个键已注释掉，**不要再打开**：systemd 的 `EnvironmentFile` 是
  「后加载覆盖先加载」，而三个 unit 里 `keys.env` 排在各 `xxx.env` 之前，
  任何一处残留都会静默覆盖它，重新变回「三处各自维护」——
  那正是 2026-11-21 message-service 401 事故的形态（登录成功即被踢，booking 却正常）。
- `keys.env`（真实值）**不入库**（`.gitignore` 已排除 `deploy/keys.env`）；入库的只有 `keys.env.template`。
- 模板里只写 `CHANGE_ME`，**不要**写真实密钥（守卫会拦）。
- 三份 env 都必须有 `SERVER_PORT`（与 jar 内 `server.port` 一致）与 `SERVER_ADDRESS=127.0.0.1`：
  前者挡住服务器上残留的 `SERVER_PORT` 环境变量把服务顶到别的端口（表现是 nginx 全站 502、
  日志一句不提端口）；后者避免后端默认监听 `0.0.0.0` 绕过 nginx 直连（限流与安全响应头全部失效）。
  后端与 nginx 不同机时改成内网 IP —— 这一项 2026-11-20 才补齐，此前三份模板都没有。

> 另注：`doc-develop/04-部署与运维/booking.env.template`、`doc-develop/04-部署与运维/message.env.template` 是历史遗留的**同步副本**，
> 正本在本目录。改密钥相关的东西请改这里的正本（守卫只校验正本），两份副本记得一起改。

## 四、MySQL 安全基线（建库前必做）

执行顺序：**账号层 → 监听层 → 网络层**，三层齐了才算「禁止 root 远程登录」。任缺一层，
换机器 / 换镜像 / 后来临时加账号时都会静默失效。

### 1. 账号层：root 只留 localhost

`deploy/sql/00-create-databases.sql` 末尾已含这段（带硬断言），它会：

- `DROP USER IF EXISTS 'root'@'%' / '0.0.0.0' / '::'` —— 只删**远程 host** 的 root；
- `root@localhost` **一行都不碰**（保证本机永远还能用 root 进）；
- 末尾断言 `root@localhost` 必须存在，缺失就让脚本以 `ERROR 1146` 中止，避免在最脆弱的
  状态下继续跑 `schema/*.sql`（那条「表不存在」的报错是**故意设计的信号**，不是脚本 bug）。

⚠️ **接管别人镜像/二手环境时，先看一眼再跑，别直接执行**：

```bash
mysql -uroot -p -e "SELECT user,host FROM mysql.user WHERE user='root'"
```

| 实际输出 | 处置 |
|---|---|
| 有 `root/localhost`（可能还挂着其他远程行） | 直接跑 `00-create-databases.sql`，远程行被删，localhost 保留 |
| **只有** `root/'%'`，**没有** localhost | **先** `RENAME USER 'root'@'%' TO 'root'@'localhost';`（只改 host、密码原样保留）**再**跑脚本 —— 直接删会变成「一个 root 都不剩」，只能进 `--skip-grant-tables` 救援 |

应用账号 `lesson` 必须**成对建两个 host**：`'lesson'@'127.0.0.1'`（三个服务的 JDBC 走 TCP）
+ `'lesson'@'localhost'`（运维手工 `mysql` 客户端走 socket）。只建一个的典型症状是
「服务能连、`mysql -u lesson` 报 Access denied」。以后若要开 `skip_name_resolve=ON`，
`localhost` 账号只对非 TCP 连接生效 —— 成对建的两个 host 正好覆盖两种情况，新加账号照此办理。

### 2. 监听层：只监听回环

`[mysqld]` 段（配置文件位置看服务的 `--defaults-file`，不一定是 `/etc/my.cnf`）：

```ini
bind-address = 127.0.0.1
mysqlx-bind-address = 127.0.0.1   # X Protocol 33060 是独立监听，不写这条它仍对公网开着
```

`bind_address` 不是动态变量，**必须改文件 + 重启**（`SET PERSIST` 对它无效）。

**不要用 `skip-networking`**：三个后端和 nginx 都在本机走 `jdbc:mysql://127.0.0.1:3306`，
关掉 TCP 等于全站 500。

### 3. 网络层

安全组与服务器防火墙都**不放行** 3306 / 33060。需要外部连库时走 SSH 隧道：
`ssh -L 3307:127.0.0.1:3306 user@server`。

### 4. 验证（改完在服务器上跑）

```bash
mysql -uroot -p -e "SELECT user,host FROM mysql.user WHERE user='root';
                    SELECT @@bind_address, @@mysqlx_bind_address;"
ss -lntp | grep -E '3306|33060'          # 应只出现 127.0.0.1
mysql -h<服务器IP> -uroot -p             # 从另一台机执行，预期失败（Host is not allowed / Connection refused）
```

> 数据库与应用**不同机**（例如接了 RDS）时，第 2 层的 `bind-address` 用不上，只能靠安全组
> + 账号网段限定（`'lesson'@'10.0.%'`）；此时对 root 的远程限制**完全依赖网络层**，
> 务必把 `root@'%'` 删干净。

## 五、本地一键启动：`run-all.bat` 的 BUILD / RESTART 开关（2026-11-30）

`run-api / run-msg / run-clas` 三个启动器的选包顺序是 **`deploy/docker/target` → `deploy/jars` → 模块 `target`**，
而这两个收口目录只在手动跑 `build-latest.ps1` / `build-all.bat` / `build-backends.sh` 时才更新。于是
"改代码 → 只 compile → `run-all.bat`" 会用**旧 jar** 起服务：新端点拿到 404，或者更迷惑的
**403**（鉴权规则也在 jar 里，未声明的路径落到 `anyRequest().denyAll()`）。

`run-all.bat` 现在启动前会先跑 `deploy/scripts/build-latest.ps1`，把这段缺口补上：

| 开关 | 默认 | 作用 |
|------|------|------|
| `BUILD=auto` | ✅ | 比较「源码最新修改时间」与「target 里 jar 的时间」，**只有源码更新过才重新打包**，然后收口到 `deploy/docker/target`（主）与 `deploy/jars`（副） |
| `BUILD=always` | | 三个后端无条件重建（依赖有变、怀疑增量构建不干净时用） |
| `BUILD=never` | | 完全信任现有产物，不检查不构建（最快，但可能跑到旧代码） |
| `RESTART=1` | | 启动前先调 `kill-all.bat /y` 释放 8080/8081/8090/8092，避免"端口占用 → 窗口被跳过 → 看起来重启了其实没换代码" |

```bat
rem 改了后端代码，想确保跑的是最新包
set BUILD=auto && set RESTART=1 && deploy\run-all.bat

rem 只想快速起环境，不动构建
set BUILD=never && deploy\run-all.bat
```

脚本另外做两件保护：

1. **校验产物是真 fat jar**（`BOOT-INF/lib` 下至少 10 个依赖）。`package` 失败会留下 thin jar
   （只剩 classes + resources，几十 KB），那种包 `java -jar` 根本起不来。
2. **收口被占用时明确报错**，而不是静默留下旧包：此时先 `kill-all.bat /y`（或 `RESTART=1`）再重跑。

退出码约定：`0` 全部就绪 / `1` 有模块构建失败但产物目录里仍有旧包可用（警告后继续）/
`2` 无法继续（没有可用 jar 或收口失败），`run-all.bat` 据此中止启动。

### 5.1 四服务本地一键启动：`deploy/local/run-stack.{sh,cmd}`（2026-12-28）

需要本地联调**智能客服 Agent**时，用四服务启动器一次拉起 `frontend 8080 + api 8081 + message-service 8090 + ai-agent(Java) 8093`（不含课堂 8092，前端默认关课堂路由）：

```bash
BUILD=1 bash deploy/local/run-stack.sh        # 缺 jar 时自动打包；已构建过可去掉 BUILD=1
bash deploy/local/run-stack.sh status         # 4 个端口 + HTTP 探活 + Redis 版本
bash deploy/local/run-stack.sh stop           # 按 PID 文件 + 端口 PID 停止全部
# Windows Cmd：set BUILD=1 && deploy\local\run-stack.cmd
```

与 `run-all.bat` 的差异：

| 项 | `run-stack.*`（四服务） | `run-all.bat`（三后端 + 课堂） |
|---|---|---|
| 服务 | frontend + api + message + **ai-agent 8093** | frontend + api + message + classroom 8092 |
| 前端协议 | 默认 `DEV_TLS=0` HTTP | 默认自签 HTTPS |
| 构建 | `BUILD=1` 缺包才打（含 Agent） | `BUILD=auto\|always\|never` 按时间戳判断 |
| 密钥 | 自动从 `api/application.properties` 读本地默认 `JWT_SECRET`/`AES_KEY`，对齐 `ADMIN_JWT_SECRET`/`AGENT_CONTENT_ENCRYPT_KEY`，并生成一次性 `AGENT_API_HMAC_KEY` 给 api 与 Agent 共用 | 只依赖三服务 `jwt.secret` 同源 |
| Redis | 强依赖：按版本自动选 `stream`（≥5.0）/ `list`（3.x） | 仅课堂需要（db2） |
| 状态/日志 | `.local-run/logs/*.log` + `status`/`stop` | 按窗口查看；`kill-all.bat /y` 释放端口 |

完整端口拓扑、环境变量、验证与排障见 [`doc-develop/04-部署与运维/000 本地开发启动指南-三服务与前端.md`](../doc-develop/04-部署与运维/000%20本地开发启动指南-三服务与前端.md)，脚本实现与实测见 [`ai-agent/docs/本地四服务一键启动脚本代码说明-20261228-0939-小伴.md`](../ai-agent/docs/本地四服务一键启动脚本代码说明-20261228-0939-小伴.md)。

### 5.2 课堂 App 产物（`deploy/docker/classroom/`）

课堂多端壳（`classroom-app`）的产物同样只认一个落点，由 `classroom-app/scripts/collect-deploy.js` 自动收集：

| 来源 | 命令 | 落点 |
|------|------|------|
| `classroom-app/www/` | `cd classroom-app && node scripts/build.js` | `deploy/docker/classroom/www/` |
| `android/.../apk/debug/*.apk` | `cd classroom-app && npm run native:android` | `deploy/docker/classroom/apk/` |
| 产物清单 | 自动生成 | `deploy/docker/classroom/MANIFEST.json` |

- 只重新收口、不重建：`cd classroom-app && npm run collect`（`node scripts/collect-deploy.js [all|www|apk] [--release]`）
- 暂不动 deploy 目录：`SKIP_DEPLOY_COLLECT=1 node scripts/build.js`
- 收口是**增量镜像**（只覆盖有变化的文件、清掉源里已删的残留），文件被占用（例如本地代理正以
  `--app-www` 指向该目录）时会明确报错并把退出码置 1，不会静默留下旧产物。
- `deploy/docker/classroom/{www,apk}/` 与 `MANIFEST.json` 已加入 `.gitignore`（构建产物，不入库）。
- 构建流水线（7 步）与收口/排障细节见 `doc-develop/08-电子课堂/classroom-app构建过程-20261130-1225.md`。
