#!/usr/bin/env bash
# ==============================================================================
# 本地开发【四服务一键启动】—— frontend + api + message-service + ai-agent
#
# 用法（Git Bash / Linux / macOS）：
#   bash deploy/local/run-stack.sh                 # 启动全部（已运行的跳过）
#   bash deploy/local/run-stack.sh status          # 查看 4 个端口与健康状态
#   bash deploy/local/run-stack.sh stop            # 停止本脚本启动的 4 个服务
#   bash deploy/local/run-stack.sh restart         # 先停再起
#   BUILD=1 bash deploy/local/run-stack.sh         # 缺失 jar 时自动打包再启动
#   bash deploy/local/run-stack.sh start --fg      # 前端前台占当前终端（Ctrl+C 停前端）
#
# 端口拓扑（与 dev-proxy.js / dev-frontend-local-src.js 一致）：
#   frontend          8080  -> /api/v1/* 分流到 8081 / 8090，/agent/* 分流到 8093
#   api (booking-api) 8081  -> lesson_appointment / agent_center / message_center
#   message-service   8090  -> message_center（消息 + SSE）
#   ai-agent (Java)   8093  -> 回调 + Stream/List Worker + 管理端 /agent/api/v1/agent/*
#
# 常用环境变量（均有本地开发默认值，一般无需设置）：
#   DEV_PORT=8080          前端端口；被占用时 AUTO_PORT=1 自动顺延（AUTO_PORT=0 关闭）
#   DEV_TLS=0              默认 HTTP（本机无 certs/dev.crt 时避免 DEV_TLS=1 报错）
#   CLASSROOM_PORT=0       默认关闭课堂路由（本脚本不启 classroom-service）
#   API_PORT / MSG_PORT / AGENT_PORT   后端端口
#   BUILD=0|1              1=先执行 build-backends.sh + agent mvn package（仅打缺失包）
#   AGENT_QUEUE_MODE=auto  auto=探测 Redis 版本：<5.0 用 list，>=5.0 用 stream；也可显式指定
#   AGENT_MAIN_DB_ENABLED  默认 true（本地 MySQL），管理端渠道热生效与坐席名单依赖主库
#   BACKEND_ONLY=1 / FRONTEND_ONLY=1   只起后端 / 只起前端
#   DB_USERNAME=lesson                 业务库账号（lesson_appointment / message_center / classroom，及 Agent 主库只读）
#   DB_PASSWORD=<本地开发密码>          可用环境变量覆盖，避免改脚本；本地默认见文件内 DB_PASSWORD
#   AGENT_DB_USER=agent_app            agent_center 专用账号（仅 agent_center.* DML）
#   AGENT_DB_PASSWORD=<本地开发密码>    可用环境变量覆盖；本地默认见文件内 AGENT_DB_PASSWORD
#   JWT_SECRET / AES_KEY / AGENT_API_HMAC_KEY / ADMIN_JWT_SECRET  显式覆盖本地凭据
#
# 本地密钥对齐（不写死任何生产凭据，仅从 api/src/main/resources/application.properties
# 读取源码内的本地开发默认值，可用环境变量覆盖）：
#   JWT_SECRET             -> api / message-service / ADMIN_JWT_SECRET / MESSAGE_CENTER_JWT_SECRET
#   AES_KEY                -> AGENT_CONTENT_ENCRYPT_KEY（与现网 CryptoUtil 互通）
#   AGENT_API_HMAC_KEY     -> api 与 ai-agent 共用（未设时随机生成一次，仅内存生效）
#
# 变更记录：
#   2026-12-28 初版，补齐既有 run-all.sh 未覆盖的 ai-agent 8093，并统一四服务日志/PID。
# ==============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RUN_DIR="${RUN_DIR:-$ROOT/.local-run}"
LOG_DIR="$RUN_DIR/logs"
PID_DIR="$RUN_DIR/pids"
API_PROPS="$ROOT/api/src/main/resources/application.properties"
AGENT_JAR_DIR="$ROOT/ai-agent/spring-boot/target"
AGENT_PROBE="$ROOT/ai-agent/spring-boot/scripts/probe.sh"

API_PORT="${API_PORT:-8081}"
MSG_PORT="${MSG_PORT:-8090}"
AGENT_PORT="${AGENT_PORT:-8093}"
DEV_PORT="${DEV_PORT:-8080}"
DEV_TLS="${DEV_TLS:-0}"
CLASSROOM_PORT="${CLASSROOM_PORT:-0}"
AUTO_PORT="${AUTO_PORT:-1}"
BUILD="${BUILD:-0}"

ACTION="${1:-start}"
FG=0
[ "${2:-}" = "--fg" ] && FG=1

mkdir -p "$LOG_DIR" "$PID_DIR"

# ------------------------------------------------------------------ 通用工具
is_busy() { netstat -ano 2>/dev/null | grep -E ":$1[[:space:]]" | grep -q 'LISTENING'; }

pid_on_port() {
  netstat -ano 2>/dev/null | tr -d '\r' \
    | grep -E ":$1[[:space:]]" | grep 'LISTENING' | head -1 \
    | awk '{print $NF}' | cut -d/ -f1
}

http_ok() { curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$1${2:-/}"; }

wait_http() {
  local port="$1" label="$2" path="${3:-/}" max="${4:-90}" i=0
  while [ "$i" -lt "$max" ]; do
    if http_ok "$port" "$path"; then
      printf '  ✓ %s :%s 就绪\n' "$label" "$port"
      return 0
    fi
    i=$((i + 1))
    sleep 1
  done
  printf '  ✗ %s :%s 在 %ss 内未就绪 —— 看日志 %s\n' "$label" "$port" "$max" "$LOG_DIR/$label.log"
  return 1
}

# 从 application.properties 提取 "${ENV:默认值}" 中的默认值
prop_default() {
  local key="$1" file="$2" line
  [ -f "$file" ] || return 0
  line="$(grep -E '^'"${key}"'=\$\{[^:]+:' "$file" | head -1 || true)"
  [ -n "$line" ] || return 0
  printf '%s' "$line" | sed -E 's/^[^:]*:([^}]*)\}.*/\1/'
}

# 按优先级选 jar：deploy/docker/target -> deploy/jars -> 模块 target（按 mtime 取最新）
pick_jar() {
  local d f
  for d in "$@"; do
    f="$(ls -t "$d" 2>/dev/null | head -1 || true)"
    if [ -n "$f" ] && [ -f "$f" ]; then printf '%s' "$f"; return 0; fi
  done
  return 1
}

kill_pid_tree() {
  local pid="$1" label="$2"
  [ -n "$pid" ] || return 0
  case "$pid" in ''|*[!0-9]*) return 0 ;; esac
  if kill "$pid" 2>/dev/null; then
    echo "  - 停止 $label (PID $pid)"
  elif command -v taskkill >/dev/null 2>&1 && taskkill //PID "$pid" //F >/dev/null 2>&1; then
    echo "  - 停止 $label (Windows PID $pid)"
  fi
}

# ------------------------------------------------------------------ 状态
do_status() {
  echo "本地四服务状态（端口 LISTENING + HTTP 探活）："
  local p label path
  for pair in "$DEV_PORT:frontend" "$API_PORT:api" "$MSG_PORT:message-service" "$AGENT_PORT:ai-agent"; do
    p="${pair%%:*}"; label="${pair#*:}"
    case "$label" in ai-agent) path="/health" ;; *) path="/" ;; esac
    if is_busy "$p"; then
      if http_ok "$p" "$path"; then
        printf '  ✓ %-16s :%-5s 运行中（HTTP 可达）\n' "$label" "$p"
      else
        printf '  ~ %-16s :%-5s 端口被占用但 HTTP 暂不可达（PID %s）\n' "$label" "$p" "$(pid_on_port "$p")"
      fi
    else
      printf '  - %-16s :%-5s 未启动\n' "$label" "$p"
    fi
  done
  if is_busy 6379; then
    echo "  · Redis 6379 运行中（$(redis-cli INFO server 2>/dev/null | tr -d '\r' | sed -n 's/^redis_version://p' | head -1 || echo 版本未知)）"
  else
    echo "  · Redis 6379 未启动（ai-agent 需要 Redis 才能完整运行）"
  fi
}

# ------------------------------------------------------------------ 停止
do_stop() {
  echo "停止本地四服务："
  local name pid port
  for name in frontend api message-service ai-agent; do
    pid="$(cat "$PID_DIR/$name.pid" 2>/dev/null || true)"
    kill_pid_tree "$pid" "$name"
    rm -f "$PID_DIR/$name.pid"
  done
  for pair in "$DEV_PORT:frontend" "$API_PORT:api" "$MSG_PORT:message-service" "$AGENT_PORT:ai-agent"; do
    port="${pair%%:*}"; name="${pair#*:}"
    if is_busy "$port"; then
      kill_pid_tree "$(pid_on_port "$port")" "$name(:$port)"
    fi
  done
  sleep 1
  echo
  do_status
}

# ------------------------------------------------------------------ 构建（按需）
do_build() {
  echo "构建缺失的后端 jar："
  local bk bk_jar ms msg_jar ag ag_jar
  bk_jar="$(pick_jar "$ROOT/deploy/docker/target/booking-api-"*.jar "$ROOT/deploy/jars/booking-api-"*.jar "$ROOT/api/target/booking-api-"*.jar "$ROOT/api/target/booking_api-"*.jar || true)"
  msg_jar="$(pick_jar "$ROOT/deploy/docker/target/message-service-"*.jar "$ROOT/deploy/jars/message-service-"*.jar "$ROOT/api/message-service/target/message-service-"*.jar || true)"
  ag_jar="$(pick_jar "$AGENT_JAR_DIR/agent-spring-boot-"*.jar || true)"

  if [ -z "$bk_jar" ] || [ -z "$msg_jar" ]; then
    echo "  + 打包 api + message-service（deploy/build-backends.sh --only booking,message）"
    bash "$ROOT/deploy/build-backends.sh" --only booking,message --no-clean || {
      echo "[X] api/message-service 打包失败"; return 1
    }
  fi
  if [ -z "$ag_jar" ]; then
    echo "  + 打包 ai-agent（mvn package -DskipTests）"
    ( cd "$ROOT/ai-agent/spring-boot" && mvn -B package -DskipTests -q ) || {
      echo "[X] ai-agent 打包失败"; return 1
    }
  fi
  echo
}

# ------------------------------------------------------------------ 环境准备
prepare_env() {
  local local_jwt local_aes
  local_jwt="$(prop_default 'jwt\.secret' "$API_PROPS")"
  local_aes="$(prop_default 'crypto\.aes-key' "$API_PROPS")"

  # 业务库与 Agent 主库用 lesson；agent_center 独立用 agent_app（最小权限隔离）
  export DB_USERNAME="${DB_USERNAME:-lesson}"
  export DB_PASSWORD="${DB_PASSWORD:-txLesson@001}"
  export AGENT_DB_USER="${AGENT_DB_USER:-agent_app}"
  export AGENT_DB_PASSWORD="${AGENT_DB_PASSWORD:-ai_tx_agent@001}"

  export JWT_SECRET="${JWT_SECRET:-$local_jwt}"
  export AGENT_CONTENT_ENCRYPT_KEY="${AGENT_CONTENT_ENCRYPT_KEY:-$local_aes}"
  export ADMIN_JWT_SECRET="${ADMIN_JWT_SECRET:-$JWT_SECRET}"
  export MESSAGE_CENTER_JWT_SECRET="${MESSAGE_CENTER_JWT_SECRET:-$JWT_SECRET}"
  export AGENT_API_HMAC_KEY="${AGENT_API_HMAC_KEY:-}"
  if [ -z "$AGENT_API_HMAC_KEY" ]; then
    AGENT_API_HMAC_KEY="$(openssl rand -base64 32 2>/dev/null | tr -d '\n' || true)"
    if [ -z "$AGENT_API_HMAC_KEY" ]; then
      AGENT_API_HMAC_KEY="$(python -c 'import secrets,base64;print(base64.b64encode(secrets.token_bytes(32)).decode())' 2>/dev/null || true)"
    fi
    [ -n "$AGENT_API_HMAC_KEY" ] && echo "  · AGENT_API_HMAC_KEY 未配置，已生成本次会话随机密钥（api 与 ai-agent 共用）"
  fi
  export AGENT_API_HMAC_KEY

  # 本地 MySQL 默认值与 api/application.properties 对齐
  export AGENT_MAIN_DB_ENABLED="${AGENT_MAIN_DB_ENABLED:-true}"
  export AGENT_MAIN_DB_HOST="${AGENT_MAIN_DB_HOST:-${MYSQL_HOST:-127.0.0.1}}"
  export AGENT_MAIN_DB_USER="${AGENT_MAIN_DB_USER:-$DB_USERNAME}"
  export AGENT_MAIN_DB_PASSWORD="${AGENT_MAIN_DB_PASSWORD:-$DB_PASSWORD}"
  export AGENT_MAIN_DB_NAME="${AGENT_MAIN_DB_NAME:-lesson_appointment}"

  export AGENT_DB_ENABLED="${AGENT_DB_ENABLED:-true}"
  export AGENT_DB_HOST="${AGENT_DB_HOST:-${MYSQL_HOST:-127.0.0.1}}"
  export AGENT_DB_NAME="${AGENT_DB_NAME:-agent_center}"

  export JAVA_API_BASE_URL="${JAVA_API_BASE_URL:-http://127.0.0.1:$API_PORT}"
  export MESSAGE_CENTER_BASE_URL="${MESSAGE_CENTER_BASE_URL:-http://127.0.0.1:$MSG_PORT}"
  export APP_PORT="$AGENT_PORT"

  # Redis <5.0 无 XGROUP，本机默认自动选 list 回退；Redis >=5.0 用 stream
  local mode="${AGENT_QUEUE_MODE:-auto}" ver major
  if [ "$mode" = "auto" ]; then
    ver="$(redis-cli INFO server 2>/dev/null | tr -d '\r' | sed -n 's/^redis_version://p' | head -1 || true)"
    major="${ver%%.*}"
    if [ -n "$major" ] && [ "$major" -ge 0 ] 2>/dev/null && [ "$major" -lt 5 ]; then
      mode="list"
      echo "  · 检测到 Redis $ver（无 XGROUP），AGENT_QUEUE_MODE 自动设为 list"
    else
      mode="stream"
      [ -n "$ver" ] && echo "  · 检测到 Redis $ver，AGENT_QUEUE_MODE 自动设为 stream"
    fi
  fi
  export AGENT_QUEUE_MODE="$mode"

  # 渠道表 secret 加密列检测（只读，缺列时打印幂等补丁命令，不自动改库）
  if [ "$AGENT_MAIN_DB_ENABLED" = "true" ] && command -v mysql >/dev/null 2>&1; then
    local has_secret
    has_secret="$(MYSQL_PWD="$AGENT_MAIN_DB_PASSWORD" mysql \
      -h"$AGENT_MAIN_DB_HOST" -P"${AGENT_MAIN_DB_PORT:-3306}" -u"$AGENT_MAIN_DB_USER" \
      -N -e "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='${AGENT_MAIN_DB_NAME}' AND TABLE_NAME='sys_tenant_agent_config' AND COLUMN_NAME='secret'" \
      2>/dev/null || true)"
    if [ "$has_secret" = "0" ]; then
      echo "  ⚠ 主库缺 sys_tenant_agent_config.secret 列，管理端 /channels 会报错；请先执行："
      echo "    mysql -h$AGENT_MAIN_DB_HOST -u$AGENT_MAIN_DB_USER -p < deploy/sql/patch/20261228-0730-agent-channel-secret.sql"
    fi
  fi
}

# ------------------------------------------------------------------ 启动单个 Java
start_java() {
  local name="$1" port="$2" jar="$3"
  local log="$LOG_DIR/$name.log" pidfile="$PID_DIR/$name.pid"
  if is_busy "$port"; then
    echo "  ~ $name :$port 已在运行（PID $(pid_on_port "$port")），跳过"
    return 0
  fi
  nohup java -Dfile.encoding=UTF-8 -Dsun.stdout.encoding=UTF-8 -Dsun.stderr.encoding=UTF-8 \
    -jar "$jar" --server.port="$port" </dev/null > "$log" 2>&1 &
  echo "$!" > "$pidfile"
  disown 2>/dev/null || true
  echo "  + $name :$port 后台启动 → $log"
}

# ------------------------------------------------------------------ 启动
do_start() {
  local dev_port="$DEV_PORT"
  if [ "${BACKEND_ONLY:-0}" != "1" ] && is_busy "$dev_port" && [ "$AUTO_PORT" = "1" ]; then
    local n=0
    while is_busy "$dev_port" && [ "$n" -lt 10 ]; do
      dev_port=$((DEV_PORT + n + 1))
      n=$((n + 1))
    done
    if is_busy "$dev_port"; then
      echo "[X] $DEV_PORT ~ $((DEV_PORT + 10)) 均被占用，请显式指定 DEV_PORT"
      exit 1
    fi
    echo "  · 前端默认端口 $DEV_PORT 已占用，自动顺延到 $dev_port（AUTO_PORT=0 可关闭顺延）"
  fi

  [ "$BUILD" = "1" ] && do_build

  local bk_jar msg_jar ag_jar
  bk_jar="$(pick_jar "$ROOT/deploy/docker/target/booking-api-"*.jar "$ROOT/deploy/jars/booking-api-"*.jar "$ROOT/api/target/booking-api-"*.jar "$ROOT/api/target/booking_api-"*.jar || true)"
  msg_jar="$(pick_jar "$ROOT/deploy/docker/target/message-service-"*.jar "$ROOT/deploy/jars/message-service-"*.jar "$ROOT/api/message-service/target/message-service-"*.jar || true)"
  ag_jar="$(pick_jar "$AGENT_JAR_DIR/agent-spring-boot-"*.jar || true)"

  if [ -z "$bk_jar" ] || [ -z "$msg_jar" ] || [ -z "$ag_jar" ]; then
    echo "[X] 缺少 jar（可用 BUILD=1 自动打包）："
    [ -n "$bk_jar" ] || echo "    - api/booking-api"
    [ -n "$msg_jar" ] || echo "    - api/message-service"
    [ -n "$ag_jar" ] || echo "    - ai-agent/spring-boot"
    exit 1
  fi
  echo "产物："
  echo "  api            <- ${bk_jar#$ROOT/}"
  echo "  message-service<- ${msg_jar#$ROOT/}"
  echo "  ai-agent       <- ${ag_jar#$ROOT/}"

  prepare_env

  echo "启动后端："
  start_java "api"            "$API_PORT" "$bk_jar"
  start_java "message-service" "$MSG_PORT" "$msg_jar"
  start_java "ai-agent"       "$AGENT_PORT" "$ag_jar"

  echo
  echo "等待后端就绪（首次启动约 15–40 秒）："
  wait_http "$API_PORT" "api" "/" 90 || true
  wait_http "$MSG_PORT" "message-service" "/" 90 || true
  wait_http "$AGENT_PORT" "ai-agent" "/health" 90 || true

  if [ -f "$AGENT_PROBE" ] && is_busy "$AGENT_PORT"; then
    echo
    echo "Agent 启动探针："
    bash "$AGENT_PROBE" "http://127.0.0.1:$AGENT_PORT" || true
  fi

  if [ "${BACKEND_ONLY:-0}" = "1" ]; then
    echo
    echo "BACKEND_ONLY=1：只启后端。前端另开：DEV_TLS=0 node doc-develop/90-tools/dev-frontend-local-src.js"
    return 0
  fi

  local front_js="$ROOT/doc-develop/90-tools/dev-frontend-local-src.js"
  [ -f "$front_js" ] || { echo "[X] 找不到 $front_js"; exit 1; }
  echo
  echo "启动前端代理（源码直出，$([ "$DEV_TLS" = "0" ] && echo HTTP || echo HTTPS)）："

  local -a env_args=(
    "DEV_PORT=$dev_port"
    "DEV_TLS=$DEV_TLS"
    "CLASSROOM_PORT=$CLASSROOM_PORT"
    "AGENT_PORT=$AGENT_PORT"
    "BOOKING_PORT=$API_PORT"
    "MSG_PORT=$MSG_PORT"
  )
  if [ "$FG" = "1" ]; then
    echo "  前台模式：Ctrl+C 停前端；后端仍在后台，全停用 bash deploy/local/run-stack.sh stop"
    env "${env_args[@]}" node "$front_js"
    return 0
  fi

  if is_busy "$dev_port"; then
    echo "  ~ frontend :$dev_port 已在运行（PID $(pid_on_port "$dev_port")），跳过"
    return 0
  fi
  (
    export "${env_args[@]}"
    nohup node "$front_js" </dev/null > "$LOG_DIR/frontend.log" 2>&1 &
    echo "$!" > "$PID_DIR/frontend.pid"
    disown 2>/dev/null || true
  )
  echo "  + frontend :$dev_port 后台启动 → $LOG_DIR/frontend.log"

  if ! wait_http "$dev_port" "frontend" "/login.html" 30; then
    echo
    echo "[X] 前端 :$dev_port 未就绪，浏览器会打不开 —— 请查看 $LOG_DIR/frontend.log"
    echo "    常见原因：8080 被占用后自动顺延（看上方实际端口）、node 异常退出、"
    echo "    DEV_TLS=1 却缺 certs/dev.crt（可设 DEV_TLS=0 走 HTTP）。"
    return 1
  fi
  # Windows/Git Bash 下 $! 可能是 MSYS 层 PID，就绪后用实际监听 PID 校正
  local real_pid
  real_pid="$(pid_on_port "$dev_port")"
  [ -n "$real_pid" ] && printf '%s' "$real_pid" > "$PID_DIR/frontend.pid"

  echo
  echo "============================================================"
  echo " 浏览器打开：$([ "$DEV_TLS" = "0" ] && echo http || echo https)://127.0.0.1:$dev_port/login.html"
  echo " 管理端 Agent 页：/agent-ops.html（代理 /agent/ -> :$AGENT_PORT）"
  echo " 日志目录：$LOG_DIR"
  echo " 查看状态：bash deploy/local/run-stack.sh status"
  echo " 全部停止：bash deploy/local/run-stack.sh stop"
  echo "============================================================"
}

case "$ACTION" in
  start)   do_start  ;;
  stop)    do_stop   ;;
  status)  do_status ;;
  restart) do_stop; echo; do_start ;;
  -h|--help|help)
    sed -n '2,40p' "$0"
    ;;
  *)
    echo "用法：bash deploy/local/run-stack.sh [start|stop|status|restart] [--fg]"
    exit 1
    ;;
esac
