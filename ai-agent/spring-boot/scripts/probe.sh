#!/usr/bin/env bash
# ==============================================================================
# 智能客服 Agent · Java 版（Spring Boot）启动探针
#
# 用法：
#   bash ai-agent/spring-boot/scripts/probe.sh                 # 默认 http://127.0.0.1:8093
#   bash ai-agent/spring-boot/scripts/probe.sh http://127.0.0.1:8093
#   ADMIN_TOKEN=<管理员 JWT> bash ai-agent/spring-boot/scripts/probe.sh
#
# 退出码：0 全部通过；1 存在硬失败（启动不完整 / 鉴权失效 / 路由缺失）。
# 每条断言对应一个真实故障模式；仅依赖 curl，无其它外部依赖。
# ==============================================================================
set -uo pipefail

BASE="${1:-http://127.0.0.1:8093}"
BASE="${BASE%/}"
PASS=0
FAIL=0
WARN=0

ok()   { PASS=$((PASS + 1)); echo "  OK   $*"; }
bad()  { FAIL=$((FAIL + 1)); echo "  FAIL $*"; }
warn() { WARN=$((WARN + 1)); echo "  WARN $*"; }

HTTP_CODE="000"
BODY=""

# req <method> <url> [json_body] [bearer_token]
req() {
  local method="$1" url="$2" data="${3:-}" token="${4:-}" out
  local -a args=(-sS --max-time 5 -o - -w '\n%{http_code}' -X "$method")
  [ -n "$token" ] && args+=(-H "Authorization: Bearer $token")
  if [ -n "$data" ]; then
    args+=(-H "Content-Type: application/json" -d "$data")
  fi
  out=$(curl "${args[@]}" "$url" 2>&1) || true
  HTTP_CODE=$(printf '%s' "$out" | tail -n1)
  BODY=$(printf '%s' "$out" | sed '$d')
  case "$HTTP_CODE" in ''|*[!0-9]*) HTTP_CODE="000" ;; esac
}

has_biz_code() {
  printf '%s' "$BODY" | grep -Eq "\"code\"[[:space:]]*:[[:space:]]*($1)"
}

echo "智能客服 Agent（Java 版）启动探针  目标 $BASE"

# ------------------------------------------------------------------ 1. 健康检查
req GET "$BASE/health"
if [ "$HTTP_CODE" = "200" ] && printf '%s' "$BODY" | grep -qi 'ok'; then
  ok "/health 200（服务已启动）"
else
  bad "/health -> HTTP $HTTP_CODE ${BODY:0:120}（服务未启动或端口不对）"
  echo "结论：服务不可达，后续检查已跳过。"
  exit 1
fi

# ------------------------------------------------------------------ 2. 管理端挂载与 fail-closed
req GET "$BASE/agent/api/v1/agent/config"
if has_biz_code '401|403'; then
  ok "/agent/api/v1/agent/config 无 token -> 业务 code=401/403（管理端已挂载且 fail-closed）"
elif [ "$HTTP_CODE" = "404" ]; then
  bad "/agent/api/v1/agent/config 404 —— 管理端 Controller 未挂载（检查 spring-boot 打包与路由前缀）"
elif [ "$HTTP_CODE" = "502" ] || [ "$HTTP_CODE" = "504" ]; then
  bad "/agent/config HTTP $HTTP_CODE —— 经代理时上游不可达"
else
  bad "/agent/api/v1/agent/config 响应异常：HTTP $HTTP_CODE ${BODY:0:160}"
fi

req POST "$BASE/agent/api/v1/agent/bindings/audit" '{}'
if has_biz_code '401|403'; then
  ok "POST /bindings/audit 无 token -> 业务 code=401/403"
else
  bad "POST /bindings/audit 未按预期鉴权：HTTP $HTTP_CODE ${BODY:0:160}"
fi

# ------------------------------------------------------------------ 3. 回调路由与渠道 fail-closed
req GET "$BASE/agent/wecom/callback?msg_signature=x&timestamp=1&nonce=1&echostr=x"
if [ "$HTTP_CODE" = "403" ]; then
  ok "/agent/wecom/callback 无有效渠道 -> 403（路由已挂载，fail-closed）"
elif [ "$HTTP_CODE" = "404" ]; then
  bad "/agent/wecom/callback 404 —— 回调 Controller 未挂载"
else
  warn "/agent/wecom/callback 返回 HTTP $HTTP_CODE（预期 403：无渠道配置或签名不符）"
fi

req GET "$BASE/callback?msg_signature=x&timestamp=1&nonce=1&echostr=x"
if [ "$HTTP_CODE" = "403" ] || [ "$HTTP_CODE" = "400" ]; then
  ok "/callback 别名可用（HTTP $HTTP_CODE，企微回调兼容路径）"
else
  warn "/callback 返回 HTTP $HTTP_CODE（别名路径行为与 /agent/wecom/callback 不一致时请核对）"
fi

# ------------------------------------------------------------------ 4. 带管理员 JWT 验证主库接通（可选）
if [ -n "${ADMIN_TOKEN:-}" ]; then
  req GET "$BASE/agent/api/v1/agent/config" "" "$ADMIN_TOKEN"
  if has_biz_code '200'; then
    ok "/agent/config 带管理员 JWT -> code=200（主库 sys_tenant_agent_config 已接通）"
  elif has_biz_code '503'; then
    warn "/agent/config 带 JWT -> code=503（AGENT_MAIN_DB_ENABLED=false 或主库不可达；管理端暂不可用）"
  elif has_biz_code '401|403'; then
    bad "/agent/config 带 JWT -> code=401/403（ADMIN_JWT_SECRET 与现网 JWT_SECRET 不一致或 token 过期）"
  else
    bad "/agent/config 带 JWT 响应异常：HTTP $HTTP_CODE ${BODY:0:160}"
  fi
else
  warn "未设置 ADMIN_TOKEN：跳过「带 JWT 访问管理端 + 主库接通」检查（可选）"
fi

# ------------------------------------------------------------------ 汇总
echo
echo "结果：$PASS 通过 / $FAIL 失败 / $WARN 提示"
[ "$FAIL" -eq 0 ] || exit 1
