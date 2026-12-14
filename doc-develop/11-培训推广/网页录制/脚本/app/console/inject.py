# -*- coding: utf-8 -*-
"""注入模板加载/校验/执行/日志。

约束（FR-C09 / NFR-C03）：
- 只调用既有 REST 接口，不连数据库、不写业务表之外的东西；
- 模板禁止声明口令、令牌、Cookie 字段（否则 AC-C12 敏感词扫描不通过）；
- 注入会话独立、不设 record_video_dir，失败也要在 finally 关闭浏览器。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from pathlib import Path

from .. import settings
from .models import CredentialState, InjectParam, InjectResult, InjectTemplate

_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_CRED_FIELDS = ("password", "passwd", "token", "cookie", "authorization",
                "accesstoken", "refreshtoken", "secret")
_TOKEN_KEYS = ("token", "accessToken", "access_token", "Authorization")
_PARAM_TYPES = {"text", "number", "date", "enum"}
_NOT_COUNTED = "接口未返回计数"

_FETCH_JS = """
async (a) => {
  const h = Object.assign({'Content-Type': 'application/json'}, a.headers || {});
  if (!h['Authorization']) {
    for (const k of a.tokenKeys) {
      const v = localStorage.getItem(k) || sessionStorage.getItem(k);
      if (v) { h['Authorization'] = v.startsWith('Bearer') ? v : 'Bearer ' + v; break; }
    }
  }
  const r = await fetch(a.path, {method: a.method, headers: h, body: a.body, credentials: 'include'});
  let text = '';
  try { text = await r.text(); } catch (e) { text = ''; }
  return {status: r.status, text: text};
}
"""


# [FR-C09] 模板加载与静态校验
def load_templates(roles: dict) -> tuple[list[InjectTemplate], list[tuple[str, str]]]:
    valid: list[InjectTemplate] = []
    invalid: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    for path in sorted(settings.DIR_INJECT.rglob("*.json")):
        reason = validate_file(path, roles, seen)
        if reason:
            invalid.append((path.name, reason))
            continue
        try:
            valid.append(parse_template(path))
        except Exception as exc:
            invalid.append((path.name, f"模板解析失败：{type(exc).__name__}: {exc}"))
    return valid, invalid


def validate_file(path: Path, roles: dict, seen: dict[str, str] | None = None) -> str | None:
    seen = seen if seen is not None else {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return f"JSON 解析失败：{exc}"
    if not isinstance(raw, dict):
        return "模板根节点必须是对象"

    name = (raw.get("name") or "").strip()
    if not name:
        return "name 必填"
    if len(name) > 20:
        return f"name 超过 20 字（{len(name)}）"
    if name in seen:
        return f"模板名重复：{seen[name]}"
    seen[name] = path.name

    if raw.get("role") not in roles:
        return f"适用角色未登记：{raw.get('role')}"
    if (raw.get("method") or "").upper() not in _METHODS:
        return "method 仅允许 POST/PUT/PATCH/DELETE"
    url_path = raw.get("path") or ""
    if not url_path.startswith("/") or "://" in url_path:
        return "path 必须以 / 开头且不得含主机名"

    params = raw.get("params") or []
    if not isinstance(params, list) or not params:
        return "params 必须是非空数组"
    declared = {(p.get("name") or "").strip() for p in params}
    for p in params:
        pname = (p.get("name") or "").strip()
        if not pname:
            return "params 中存在缺少 name 的字段"
        if pname.lower() in _CRED_FIELDS:
            return f"参数名不得使用凭证字段：{pname}"
        ptype = (p.get("type") or "text")
        if ptype not in _PARAM_TYPES:
            return f"参数类型非法：{pname}={ptype}"
        if ptype == "enum" and not (p.get("options") or []):
            return f"enum 参数缺少 options：{pname}"

    body = raw.get("body") or {}
    if not isinstance(body, dict):
        return "body 必须是对象"
    for key, value in body.items():
        if key.lower() in _CRED_FIELDS:
            return f"body 不得声明凭证字段：{key}"
        if isinstance(value, dict) and "$param" in value:
            if value["$param"] not in declared:
                return f"body 引用了未声明参数：{value['$param']}"

    for key in (raw.get("headers") or {}):
        if key.lower() in _CRED_FIELDS:
            return f"headers 不得含凭证字段：{key}"

    success = raw.get("success")
    if success is not None and not isinstance(success, dict):
        return "success 必须是对象"
    return None


def parse_template(path: Path) -> InjectTemplate:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    return InjectTemplate(
        name=raw["name"].strip(),
        role=raw["role"],
        method=raw["method"].upper(),
        path=raw["path"],
        body=raw.get("body") or {},
        params=[
            InjectParam(
                name=(x.get("name") or "").strip(),
                label=x.get("label", x.get("name", "")),
                type=x.get("type", "text"),
                required=bool(x.get("required", True)),
                default=x.get("default", ""),
                example=x.get("example", ""),
                options=list(x.get("options") or []),
            )
            for x in raw.get("params") or []
        ],
        consumable=bool(raw.get("consumable", False)),
        success=raw.get("success"),
        count_path=raw.get("countPath"),
        precondition=raw.get("precondition", ""),
        notes=raw.get("notes", ""),
        headers=raw.get("headers") or {},
        token_from=raw.get("tokenFrom", "auto"),
        source=path,
    )


def templates_for(valid: list[InjectTemplate], role: str) -> list[InjectTemplate]:
    return [t for t in valid if t.role == role]


def missing_required(tpl: InjectTemplate, values: dict) -> list[str]:
    return [p.label for p in tpl.params if p.required and not str(values.get(p.name, "")).strip()]


# [FR-C08] 注入执行
def execute(tpl: InjectTemplate, values: dict, cred: CredentialState,
            shot: str, confirmed: bool = True) -> InjectResult:
    started = time.monotonic()
    log_path = settings.DIR_INJECT_LOG / (
        f"注入_{cred.role}_{shot}_{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    body = build_body(tpl, values)
    try:
        payload = asyncio.run(_do_fetch(tpl, body, cred))
    except Exception as exc:
        payload = {"status": None, "text": "", "error": f"{type(exc).__name__}: {exc}"}

    duration = int((time.monotonic() - started) * 1000)
    ok, code, rows = judge(tpl, payload)
    result = InjectResult(
        ok=ok,
        template=tpl.name,
        http_status=payload.get("status"),
        code=code,
        affected_rows=rows,
        duration_ms=duration,
        error="" if ok else (payload.get("error") or error_text(payload)),
        masked_params=mask_values(values),
        http_status_note=("" if payload.get("status") is not None
                          else "未取到响应（连接失败或被中断）"),
    )
    result.log_path = str(write_log(log_path, cred, shot, tpl, result, confirmed))
    return result


def build_body(tpl: InjectTemplate, values: dict) -> dict:
    out: dict = {}
    for key, value in tpl.body.items():
        if isinstance(value, dict) and "$param" in value:
            raw = values.get(value["$param"], "")
            out[key] = _coerce(tpl, value["$param"], raw)
        else:
            out[key] = value
    return out


def _coerce(tpl: InjectTemplate, name: str, raw):
    param = next((p for p in tpl.params if p.name == name), None)
    if param is None or param.type == "text":
        return raw
    if param.type == "number":
        text = str(raw).strip()
        if re.fullmatch(r"-?\d+", text):
            return int(text)
        try:
            return float(text)
        except Exception:
            return text
    return raw


async def _do_fetch(tpl: InjectTemplate, body: dict, cred: CredentialState) -> dict:
    from playwright.async_api import async_playwright

    from .. import config_loader
    from .. import settings as cfg
    from ..legacy_runner import (
        _launch_args,
        _launch_browser,
        login_form_visible,
        persist_state,
        session_file,
    )

    async with async_playwright() as pw:
        # 注入不参与录屏，用无头浏览器执行：不在每个镜头前弹出登录页窗口
        browser = await _launch_browser(pw, _launch_args(cfg.pick_screens()), headless=True)
        state = session_file(tpl.role)
        ctx_args = {
            "viewport": {"width": 1280, "height": 800},
            "ignore_https_errors": True,
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
        }
        if state.exists():
            ctx_args["storage_state"] = str(state)
        ctx = await browser.new_context(**ctx_args)      # 不设 record_video_dir
        profile = config_loader.load_roles().get(tpl.role)
        try:
            page = await ctx.new_page()
            await page.goto(cred.url, wait_until="domcontentloaded", timeout=60000)
            # [登录态复用] 只有会话缺失或确实过期才登录；登录完立即回写，
            # 避免每个镜头的注入都重走一遍登录
            logged_in = False
            if not state.exists():
                await _silent_login(page, cred, profile)
                logged_in = True
            elif await login_form_visible(page) and cred.account and cred.password:
                await _silent_login(page, cred, profile)
                logged_in = True
            data = await page.evaluate(_FETCH_JS, {
                "path": tpl.path,
                "method": tpl.method,
                "headers": tpl.headers,
                "body": json.dumps(body, ensure_ascii=False),
                "tokenKeys": [tpl.token_from] if tpl.token_from != "auto" else list(_TOKEN_KEYS),
            })
            if logged_in:
                await persist_state(ctx, state)
            return data
        finally:
            await ctx.close()
            await browser.close()


async def _silent_login(page, cred: CredentialState, profile=None) -> None:
    """注入前补登录：统一走 legacy_runner.fill_login（身份取值来自 roles.json）。"""
    from ..legacy_runner import fill_login

    await fill_login(page, cred.role, cred.account, cred.password, cred.tenant_code)


def judge(tpl: InjectTemplate, payload: dict) -> tuple[bool, str | None, int | str]:
    status = payload.get("status")
    text = payload.get("text") or ""
    try:
        data = json.loads(text) if text else {}
    except Exception:
        data = {}
    code = None
    if isinstance(data, dict) and "code" in data:
        code = str(data["code"])

    if tpl.success:
        if "httpStatus" in tpl.success and status != tpl.success["httpStatus"]:
            return False, code, _NOT_COUNTED
        if "code" in tpl.success and code != str(tpl.success["code"]):
            return False, code, _NOT_COUNTED
    elif status is None or not (200 <= int(status) < 300):
        return False, code, _NOT_COUNTED

    if tpl.count_path:
        rows = _dig(data, tpl.count_path)
        if isinstance(rows, (int, float)) and not isinstance(rows, bool):
            return True, code, int(rows)
        if isinstance(rows, str) and rows.strip().isdigit():
            return True, code, int(rows)
    return True, code, _NOT_COUNTED


def _dig(obj, path: str):
    current = obj
    for part in str(path).split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def mask_values(values: dict) -> dict:
    out: dict = {}
    for key, value in values.items():
        text = str(value)
        if key.lower() in _CRED_FIELDS:
            out[key] = "***"
        elif len(text) > 6:
            out[key] = text[:2] + "***" + text[-2:]
        else:
            out[key] = text
    return out


def write_log(path: Path, cred: CredentialState, shot: str,
              tpl: InjectTemplate, result: InjectResult, confirmed: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "role": cred.role,
        "shot": shot,
        "template": tpl.name,
        "params": result.masked_params,
        "status": "成功" if result.ok else "失败",
        "httpStatus": result.http_status,
        "affectedRows": result.affected_rows,
        "durationMs": result.duration_ms,
        "error": strip_url_secrets(result.error),
        "consumable": tpl.consumable,
        "confirmed": bool(confirmed),
    }
    if result.http_status is None:
        payload["httpStatusNote"] = result.http_status_note or "未取到响应"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def strip_url_secrets(text: str) -> str:
    from ..legacy_runner import strip_credentials

    if not text:
        return ""
    return re.sub(r"https?://[^\s\"']+", lambda m: strip_credentials(m.group(0)), text)


def error_text(payload: dict) -> str:
    text = (payload.get("text") or "")[:200]
    if payload.get("status"):
        return f"HTTP {payload['status']}：{text}"
    return "未取到响应（连接失败或被中断）"
