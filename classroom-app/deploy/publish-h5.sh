#!/usr/bin/env bash
# ==============================================================================
# 课堂独立 App · H5（server 模式）一键发布
# ==============================================================================
# 把 classroom-app/www 作为独立 H5 站点发布到一个新域名：
#   本地构建 → 渲染 nginx 模板 → 静态自检 → （可选）上传静态文件 + 启用站点
#
# 用法（在仓库根或任意目录执行）：
#   # 1) 只构建 + 渲染 + 本地静态自检，不联网（默认，安全）
#   DOMAIN=classroom.example.com bash classroom-app/deploy/publish-h5.sh
#
#   # 2) 同上但只跑自检，连构建都跳过（最快，改完模板验语法用）
#   DOMAIN=classroom.example.com bash classroom-app/deploy/publish-h5.sh --check
#
#   # 3) 构建 + 上传静态文件到服务器（不碰 nginx）
#   SERVER=root@1.2.3.4 DOMAIN=classroom.example.com WEB_ROOT=/var/www/classroom-h5 \
#     bash classroom-app/deploy/publish-h5.sh --upload
#
#   # 4) 全量：上传 + 安装站点配置 + nginx -t 通过才启用 + reload（需证书已签）
#   SERVER=root@1.2.3.4 DOMAIN=classroom.example.com \
#     bash classroom-app/deploy/publish-h5.sh --enable
#
# 环境变量：
#   DOMAIN              必填，站点域名，如 classroom.example.com
#   SERVER              ssh 目标，如 root@1.2.3.4（--upload/--enable 时必填）
#   WEB_ROOT            服务器静态根，默认 /var/www/classroom-h5
#   BOOKING_UPSTREAM    默认 http://127.0.0.1:8081
#   MSG_UPSTREAM        默认 http://127.0.0.1:8090
#   CLASSROOM_UPSTREAM  默认 http://127.0.0.1:8092
#   SSH_PORT            ssh 端口，默认 22
#   SKIP_BUILD=1        跳过本地构建（配合 --upload 只传产物）
#
# ★ 为什么默认不上传/不启用：
#   这是独立域名的新站点，但共用宿主机 nginx。误操作可能覆盖现有 booking 站点。
#   上传、装配置、ln -s 启用都是显式参数，且启用前强制 nginx -t + 证书存在校验。
# ★ 与已有 deploy/upload-to-server.sh 完全独立 —— 脚本只碰 WEB_ROOT 和
#   /etc/nginx/sites-available/classroom-h5，绝不改 frontend/dist 或 booking 站点。
# ==============================================================================
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
APP=$(cd "$HERE/.." && pwd)
REPO=$(cd "$APP/.." && pwd)

TPL="$HERE/nginx/classroom-h5.conf.template"
RENDERED="$HERE/.rendered-classroom-h5.conf"   # gitignore，渲染中间产物

DOMAIN=${DOMAIN:-}
SERVER=${SERVER:-}
WEB_ROOT=${WEB_ROOT:-/var/www/classroom-h5}
BOOKING_UPSTREAM=${BOOKING_UPSTREAM:-http://127.0.0.1:8081}
MSG_UPSTREAM=${MSG_UPSTREAM:-http://127.0.0.1:8090}
CLASSROOM_UPSTREAM=${CLASSROOM_UPSTREAM:-http://127.0.0.1:8092}
SSH_PORT=${SSH_PORT:-22}
SKIP_BUILD=${SKIP_BUILD:-0}

DO_CHECK=1   # 静态自检默认开
DO_UPLOAD=0
DO_ENABLE=0
for arg in "$@"; do
  case "$arg" in
    --check)   DO_CHECK=1; SKIP_BUILD=1 ;;
    --upload)  DO_UPLOAD=1 ;;
    --enable)  DO_UPLOAD=1; DO_ENABLE=1 ;;
    -h|--help) sed -n '2,40p' "$0"; exit 0 ;;
    *) echo "未知参数: $arg（--check / --upload / --enable）" >&2; exit 1 ;;
  esac
done

RED=$'\033[1;31m'; GRN=$'\033[1;32m'; YEL=$'\033[1;33m'; CYN=$'\033[1;36m'; RST=$'\033[0m'
say()  { printf '\n%s==> %s%s\n' "$CYN" "$*" "$RST"; }
ok()   { printf '  %sOK%s %s\n' "$GRN" "$RST" "$*"; }
bad()  { printf '  %sFAIL%s %s\n' "$RED" "$RST" "$*"; FAIL=$((FAIL+1)); }
warn() { printf '  %sWARN%s %s\n' "$YEL" "$RST" "$*"; }
FAIL=0

[ -n "$DOMAIN" ] || { echo "缺少 DOMAIN，例：DOMAIN=classroom.example.com bash $0" >&2; exit 1; }

# CRLF 归一：本机 core.autocrlf=true，Windows 检出的模板可能带 \r，
# nginx 收到 "}\r" 会报 unknown directive。渲染前先 sed 掉。
if grep -q $'\r' "$TPL" 2>/dev/null; then
  warn "模板含 CRLF，已在渲染时归一（建议 git config core.autocrlf true）"
fi

# ------------------------------------------------------------------ 1. 构建
if [ "$SKIP_BUILD" != "1" ]; then
  say "1/4 构建 H5 静态产物（server 模式）"
  (cd "$REPO" && node classroom-app/scripts/build.js)
else
  say "1/4 跳过构建（SKIP_BUILD=1 / --check）"
fi

# ------------------------------------------------------------------ 2. 渲染模板
say "2/4 渲染 nginx 模板 → $RENDERED"
sed -e "s#{{SERVER_NAME}}#$DOMAIN#g" \
    -e "s#{{WEB_ROOT}}#$WEB_ROOT#g" \
    -e "s#{{BOOKING_UPSTREAM}}#$BOOKING_UPSTREAM#g" \
    -e "s#{{MSG_UPSTREAM}}#$MSG_UPSTREAM#g" \
    -e "s#{{CLASSROOM_UPSTREAM}}#$CLASSROOM_UPSTREAM#g" \
    -e 's/\r$//' \
    "$TPL" > "$RENDERED"
echo "    域名=$DOMAIN  静态根=$WEB_ROOT"
echo "    上游 booking=$BOOKING_UPSTREAM  msg=$MSG_UPSTREAM  classroom=$CLASSROOM_UPSTREAM"

# ------------------------------------------------------------------ 3. 静态自检
if [ "$DO_CHECK" = "1" ]; then
  say "3/4 静态自检（无需 nginx / 无需联网）"

  # 产物完整性
  for f in index.html login.html my-classroom.html classroom.html classroom-prep.html \
           verify.html ops.html admin.html platform_admin.html \
           app-config.js app-bridge.js role-router.js \
           app-entry-guard.js app-permissions.js ops-lite.js; do
    [ -f "$APP/www/$f" ] && ok "产物 $f" || bad "产物缺失 $f —— 先跑 node classroom-app/scripts/build.js"
  done

  # 占位符必须全部替换
  if grep -q '{{' "$RENDERED"; then
    grep -n '{{' "$RENDERED" | head -5
    bad "渲染后仍有占位符残留"
  else
    ok "占位符全部替换"
  fi

  # 三条上游分流都在
  grep -q "proxy_pass $BOOKING_UPSTREAM"   "$RENDERED" && ok "booking 分流存在"   || bad "缺 booking 分流"
  grep -q "proxy_pass $MSG_UPSTREAM"       "$RENDERED" && ok "message 分流存在"   || bad "缺 message 分流"
  grep -q "proxy_pass $CLASSROOM_UPSTREAM" "$RENDERED" && ok "classroom 分流存在" || bad "缺 classroom 分流"

  # 关键分流细节（与 dev-proxy.js 对齐）
  grep -q 'location = /api/v1/admin/classrooms ' "$RENDERED" && ok "admin/classrooms 精确匹配（无尾斜杠建课）" || bad "缺 admin/classrooms 精确匹配"
  grep -q 'location \^~ /api/v1/schedules/' "$RENDERED" && ok "复数 schedules → 课堂" || bad "缺 /api/v1/schedules/ 分流"
  grep -q 'location \^~ /api/v1/classroom-callback/' "$RENDERED" && ok "classroom-callback → booking" || bad "缺 classroom-callback 兜底"
  grep -q 'location \^~ /ws/classrooms/' "$RENDERED" && ok "WS /ws/classrooms/ 分流" || bad "缺 WS 分流"
  grep -q 'proxy_set_header Connection "upgrade"' "$RENDERED" && ok "WS Upgrade 头" || bad "缺 WS Upgrade 头"

  # ^~ 与正则的优先级坑：通用 /api/v1/ 兜底不能加 ^~，否则登录限流被绕过
  if grep -q 'location \^~ /api/v1/ {' "$RENDERED"; then
    bad "通用 /api/v1/ 兜底误加 ^~ —— 会让登录限流正则失效"
  else
    ok "通用 /api/v1/ 兜底未加 ^~（限流正则生效）"
  fi
  grep -q 'location ~\* \^/api/v1/(auth/login' "$RENDERED" && ok "登录限流正则存在" || bad "缺登录限流正则"

  # 安全头 + 课堂音视频权限
  grep -q 'Permissions-Policy "geolocation=(), microphone=(self), camera=(self)"' "$RENDERED" && ok "Permissions-Policy camera/microphone=self" || bad "Permissions-Policy 缺失或写成 camera=()"
  grep -q 'X-Frame-Options "SAMEORIGIN"' "$RENDERED" && ok "files/ 内联 SAMEORIGIN（讲稿 iframe）" || bad "缺 files/ SAMEORIGIN"

  [ "$FAIL" -eq 0 ] || { printf '\n%s静态自检未通过（%d 项），终止。%s\n' "$RED" "$FAIL" "$RST" >&2; exit 1; }
  ok "静态自检全部通过"
else
  say "3/4 跳过静态自检"
fi

echo
echo "    渲染结果：$RENDERED"
echo "    人工核对后，可用 --upload / --enable 发布到服务器（见脚本头部用法）"

# ------------------------------------------------------------------ 4. 上传 / 启用
if [ "$DO_UPLOAD" = "1" ]; then
  [ -n "$SERVER" ] || { echo "缺少 SERVER，例：SERVER=root@1.2.3.4" >&2; exit 1; }
  command -v ssh >/dev/null 2>&1 || { echo "需要 ssh/scp/rsync" >&2; exit 1; }
  SSH="ssh -p $SSH_PORT $SERVER"

  say "4/4-a 上传静态文件 → $SERVER:$WEB_ROOT/"
  $SSH "mkdir -p '$WEB_ROOT'"
  if command -v rsync >/dev/null 2>&1; then
    rsync -av --delete -e "ssh -p $SSH_PORT" "$APP/www/" "$SERVER:$WEB_ROOT/"
  else
    echo "  未找到 rsync，退回 scp（不做 --delete，旧文件可能残留）"
    $SSH "rm -rf '$WEB_ROOT'/*"
    scp -P "$SSH_PORT" -r "$APP/www/." "$SERVER:$WEB_ROOT/"
  fi
  $SSH "test -f '$WEB_ROOT/index.html' && test -f '$WEB_ROOT/verify.html'" \
    || { echo "上传后 index.html / verify.html 校验失败" >&2; exit 1; }
  ok "静态文件上传完成"

  say "4/4-b 安装 nginx 站点配置"
  scp -P "$SSH_PORT" "$RENDERED" "$SERVER:/etc/nginx/sites-available/classroom-h5"
  ok "配置已装到 sites-available/classroom-h5（默认未启用）"

  if [ "$DO_ENABLE" = "1" ]; then
    say "4/4-c 证书校验 + nginx -t + 启用"
    $SSH "test -f /etc/letsencrypt/live/$DOMAIN/fullchain.pem && test -f /etc/letsencrypt/live/$DOMAIN/privkey.pem" \
      || { echo "证书不存在：/etc/letsencrypt/live/$DOMAIN/ —— 先 certbot 签发，脚本不启用站点" >&2; exit 1; }
    # 依赖的全局基建（缺一 nginx -t 失败）
    $SSH "test -f /etc/nginx/conf.d/00-limit-req-zone.conf && test -f /etc/nginx/proxy_params" \
      || { echo "缺少 00-limit-req-zone.conf 或 /etc/nginx/proxy_params（见模板头部前提）" >&2; exit 1; }
    $SSH "ln -sfn /etc/nginx/sites-available/classroom-h5 /etc/nginx/sites-enabled/classroom-h5 && nginx -t" \
      || { echo "nginx -t 失败 —— 已建立软链但**未 reload**，线上不受影响；请排查后手动 reload" >&2; exit 1; }
    $SSH "systemctl reload nginx"
    ok "站点已启用并 reload"

    say "4/4-d 远端分流自检"
    $SSH "for p in 'api/v1/system/info:8081 主' 'api/v1/message/system/info:8090 消息' 'api/v1/rtc/providers:8092 课堂'; do url=\${p%%:*}; printf '   %s -> ' \"\$url\"; curl -s -o /dev/null -w '%{http_code}\n' \"https://$DOMAIN/\$url\" || true; done"
    echo
    echo "  最后在本机浏览器打开自检面板：https://$DOMAIN/verify.html （应 38/38 全绿）"
  else
    echo "  未指定 --enable：站点配置已上传但未启用。手动启用："
    echo "    ssh $SERVER 'ln -sf /etc/nginx/sites-available/classroom-h5 /etc/nginx/sites-enabled/classroom-h5 && nginx -t && systemctl reload nginx'"
  fi
fi

printf '\n%s完成。%s\n' "$GRN" "$RST"
