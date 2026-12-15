# -*- coding: utf-8 -*-
"""legacy 录制执行路径。

在 M2/M3/M4 批次的正规 recorder/media 落地前，保留原单镜录制行为，保证 run.bat
与既有 E02_S01 试点持续可用。后续批次将逐步以 app/recorder.py + app/media.py 取代。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import settings as config
from . import voice
from .config_loader import load_raw_shot
from .panel import Panel

try:
    from playwright.async_api import async_playwright
except Exception as exc:  # pragma: no cover - 依赖缺失在 main 中提示
    async_playwright = None
    PLAYWRIGHT_IMPORT_ERROR = exc
else:
    PLAYWRIGHT_IMPORT_ERROR = None

try:
    import imageio_ffmpeg
except Exception:  # pragma: no cover
    imageio_ffmpeg = None

ROLE_CONFIG: dict[str, str] = {
    "platform_admin": "LOGIN_platform_admin",
    "tenant_admin": "LOGIN_tenant_admin",
    "teacher": "LOGIN_teacher",
    "student": "LOGIN_student",
}
ROLE_ORDER: tuple[str, ...] = ("platform_admin", "tenant_admin", "teacher", "student")
ROLE_ALIAS: dict[str, str] = {
    "平台管理员": "platform_admin",
    "管理员": "tenant_admin",
    "租户管理员": "tenant_admin",
    "教师": "teacher",
    "学生": "student",
}


def normalize_role(value: str) -> str:
    key = (value or "").strip()
    key = ROLE_ALIAS.get(key, key)
    if key not in ROLE_CONFIG:
        raise ValueError(f"未知录制角色：{value}（可选 {', '.join(ROLE_ORDER)}）")
    return key


def expand_roles(value: str) -> list[str]:
    if (value or "").strip() in ("all", "全部"):
        return list(ROLE_ORDER)
    roles: list[str] = []
    for part in (value or "").split(","):
        if part.strip():
            role = normalize_role(part)
            if role not in roles:
                roles.append(role)
    return roles


def role_label(role: str) -> str:
    from .config_loader import load_roles

    profile = load_roles().get(role)
    return profile.label if profile is not None else role


def needs_tenant_code(cfg: dict) -> bool:
    return any(
        item.get("action") == "type" and item.get("from") == "tenantCode"
        for item in cfg.get("timeline", [])
    )


_CREDENTIAL_KEYS = ("tcode", "token", "accesstoken", "refreshtoken", "password")


def mask_account_value(value: str) -> str:
    """[FR-C14.1] 日志里的账号只保留首尾字符。"""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= 2:
        return "**"
    return text[0] + "***" + text[-1]


def strip_credentials(url: str) -> str:
    try:
        parts = urlsplit(url)
    except Exception:
        return url
    if not parts.query:
        return url
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _CREDENTIAL_KEYS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment))


def session_file(role: str) -> Path:
    return config.DIR_STATE / "sessions" / f"{role}.json"


# [FR-C02 登录态复用] 会话文件是唯一登录凭据载体：
# 登录一次后所有镜头复用，录完不退出登录，每次录完把最新 cookie/localStorage 回写。
async def login_form_visible(page) -> bool:
    """页面是否仍停在登录页（存在可见的 #login-form）。"""
    try:
        form = page.locator("#login-form")
        if await form.count() == 0:
            return False
        return await form.first.is_visible()
    except Exception:
        return False


def identity_value(role: str) -> str:
    """roles.json 中该角色的登录身份取值，缺省按角色回退。"""
    try:
        from .config_loader import load_roles

        profile = load_roles().get(role or "")
        value = ((getattr(profile, "identity", None) or {}).get("value") if profile else "") or ""
        if value:
            return value
    except Exception:
        pass
    return "tenant" if role in ("tenant_admin", "teacher", "student") else "platform_admin"


async def fill_login(page, role: str, account: str, password: str, tenant_code: str = "") -> None:
    """用已保存凭证静默登录：只在会话缺失/失效时调用，不作为每镜前置步骤。"""
    await page.wait_for_selector("#login-form", state="visible", timeout=30000)
    await page.select_option("#login-role", identity_value(role))
    await page.locator("#username").fill(account or "")
    await page.locator("#password").fill(password or "")
    if tenant_code:
        await page.locator("#login-tenant-code").fill(tenant_code)
    await page.locator("#login-btn").click()
    await page.wait_for_timeout(900)


def _state_has_credential(state: dict) -> bool:
    """会话里至少要有一个 token/refreshToken（localStorage 或 cookie），否则视为未登录。"""
    for origin in state.get("origins") or []:
        for item in origin.get("localStorage") or []:
            if item.get("name") in ("token", "refreshToken") and str(item.get("value") or "").strip():
                return True
    for cookie in state.get("cookies") or []:
        name = str(cookie.get("name") or "").lower()
        if cookie.get("value") and ("token" in name or "session" in name):
            return True
    return False


async def persist_state(context, path: Path | None) -> bool:
    """把当前上下文的 cookie/localStorage 回写会话文件（录制完成后不退出登录）。"""
    if path is None:
        return False
    try:
        state = await context.storage_state()
        if not _state_has_credential(state):
            # 当前其实没登录（如被踢回登录页），不要把空会话覆盖掉原文件
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def resolve_origin() -> str:
    local = config.load_local()
    parts = urlsplit((local.get("url") or "").strip())
    if not parts.scheme or not parts.netloc:
        raise RuntimeError("config.local.json 缺少可用的录制地址")
    return f"{parts.scheme}://{parts.netloc}"


def _origin_of(url: str) -> str:
    parts = urlsplit((url or "").strip())
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def resolve_entry_url(entry: str, base_url: str | None = None) -> str:
    """入口相对路径 → 绝对地址。

    base_url 由控制台传入（用户在界面里填的网址优先），不传时沿用 config.local.json，
    保证原命令行链路行为不变。
    """
    from .config_loader import load_environment

    path = (load_environment().entrypoints or {}).get(entry)
    if not path:
        raise RuntimeError(f"环境档案缺少入口：{entry}")
    origin = _origin_of(base_url) if base_url else ""
    if not origin:
        origin = resolve_origin()
    return origin + path


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ffmpeg_exe() -> str:
    if imageio_ffmpeg is None:
        raise RuntimeError("缺少 imageio-ffmpeg，请先安装依赖")
    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 失败：{' '.join(args)}\n{proc.stderr[-1200:]}")


def probe_duration(path: Path) -> float | None:
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def transcode(raw: Path, offset: float, target: float, out: Path) -> None:
    """转码到临时文件再原子替换：中途失败不会留下半个成品（NFR-C04）。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".tmp.mp4")
    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error"]
    if offset > 0.05:
        cmd += ["-ss", f"{offset:.3f}"]
    cmd += [
        "-i", str(raw), "-t", f"{target:.3f}", "-r", str(config.FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", str(config.CRF),
        "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(tmp),
    ]
    run_ffmpeg(cmd)
    tmp.replace(out)


def ensure_duration(path: Path, target: float) -> float | None:
    duration = probe_duration(path)
    if duration is None:
        return None
    if duration < target - 0.35:
        pad = target - duration
        tmp = path.with_name(path.stem + ".pad.mp4")
        run_ffmpeg([
            ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
            "-vf", f"tpad=stop_mode=clone:stop_duration={pad:.3f}", "-t", f"{target:.3f}",
            "-r", str(config.FPS), "-c:v", "libx264", "-preset", "medium", "-crf", str(config.CRF),
            "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(tmp),
        ])
        tmp.replace(path)
    elif duration > target + 0.35:
        tmp = path.with_name(path.stem + ".trim.mp4")
        run_ffmpeg([
            ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
            "-t", f"{target:.3f}", "-r", str(config.FPS), "-c:v", "libx264",
            "-preset", "medium", "-crf", str(config.CRF), "-pix_fmt", "yuv420p",
            "-an", "-movflags", "+faststart", str(tmp),
        ])
        tmp.replace(path)
    return probe_duration(path)


def extract_frames(video: Path, shot: str, times: list[float]) -> list[str]:
    frames: list[str] = []
    for index, moment in enumerate(times, 1):
        out = config.DIR_SHOT / f"{shot}_frame_{index:02d}_{moment:.1f}s.png"
        if out.exists():
            out.unlink()
        run_ffmpeg([
            ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{moment:.3f}",
            "-i", str(video), "-frames:v", "1", "-q:v", "2", str(out),
        ])
        frames.append(str(out))
    return frames


def write_log(payload: dict, shot: str) -> Path:
    path = config.DIR_LOG / f"{shot}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


async def wait_at(t0: float, target: float) -> None:
    delay = target - (time.monotonic() - t0)
    if delay > 0:
        await asyncio.sleep(delay)


def _expand_value(value, params: dict) -> str:
    """把动作表里的 {{stamp}}/{{date}} 换成本次运行的值，同一镜内前后一致。"""
    text = "" if value is None else str(value)
    return (text.replace("{{stamp}}", params.get("_stamp", ""))
                .replace("{{date}}", params.get("_date", "")))


def _expand_obj(value, params: dict):
    """递归展开 fetch body/headers 里的占位符。"""
    if isinstance(value, dict):
        return {k: _expand_obj(v, params) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_obj(v, params) for v in value]
    if isinstance(value, str):
        return _expand_value(value, params)
    return value


def _pick(page, item: dict, params: dict | None = None):
    """selector + 可选 text/index：动态表格行、无 id 的内联按钮靠这个定位。"""
    # selector 也允许 {{stamp}}/{{date}}：新增用户后要按本次账号/姓名回到对应行，
    # 不能只展开 text，否则 :has-text("演示教师{{stamp}}") 会带着字面占位符去匹配。
    selector = _expand_value(item["selector"], params or {})
    loc = page.locator(selector)
    if item.get("text"):
        loc = loc.filter(has_text=_expand_value(item["text"], params or {}))
    if item.get("index") is not None:
        loc = loc.nth(int(item["index"]))
    return loc


async def execute_step(page, item: dict, params: dict, checks: dict, notify=None) -> None:
    action = item["action"]
    if action in ("hold", "end"):
        return
    if action == "type":
        if item.get("value") is not None:
            value = _expand_value(item["value"], params)
        else:
            value = params.get(item.get("from", ""), "")
        locator = _pick(page, item, params)
        await locator.click()
        await locator.fill("")
        await locator.press_sequentially(value, delay=int(item.get("delay", 90)))
        return
    if action == "selectOverlay":
        items = item.get("items", [])
        index = int(item.get("index", len(items) - 1))
        await page.evaluate(
            "(a) => window.__shot.showSelect(a.sel, a.items, a.idx)",
            {"sel": item["selector"], "items": items, "idx": index},
        )
        await asyncio.sleep(float(item.get("hold", 1.4)))
        if item.get("selectIndex") is not None:
            await page.select_option(item["selector"], index=int(item["selectIndex"]))
        else:
            await page.select_option(item["selector"], item["value"])
        await asyncio.sleep(float(item.get("settle", 0.35)))
        await page.evaluate("() => window.__shot.hideSelect()")
        return
    if action == "assertReadonly":
        selector = item["selector"]
        value = await page.input_value(selector)
        readonly = await page.evaluate("(s) => document.querySelector(s).readOnly === true", selector)
        await page.evaluate("(s) => window.__shot.markReadonly(s)", selector)
        checks["linkageValue"] = value
        checks["linkageReadonly"] = readonly
        checks["linkage"] = value == str(item.get("expect", "platform")) and readonly
        return
    if action == "hover":
        locator = _pick(page, item, params).first
        box = await locator.bounding_box()
        if box:
            await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=25)
        return
    if action == "click":
        loc = _pick(page, item, params)
        if item.get("optional") and not await loc.count():
            return
        await loc.click(force=bool(item.get("force")))
        return
    if action == "clickFirst":
        loc = _pick(page, item, params).first
        if item.get("optional") and not await loc.count():
            return
        await loc.click(force=bool(item.get("force")))
        return
    if action == "waitVisible":
        await _pick(page, item, params).first.wait_for(
            state=item.get("state", "visible"), timeout=int(item.get("timeout", 15000))
        )
        return
    if action == "waitHidden":
        # 等弹窗/遮罩消失。用于“保存后列表刷新”这类时序：只等列表可见会抢在
        # 旧弹窗关闭前通过，导致下一步点到遮罩后面的元素。
        await _pick(page, item, params).first.wait_for(
            state="hidden", timeout=int(item.get("timeout", 15000))
        )
        return
    if action == "scrollTo":
        await _pick(page, item, params).first.scroll_into_view_if_needed()
        await asyncio.sleep(float(item.get("settle", 0.3)))
        return
    if action == "selectReal":
        loc = page.locator(item["selector"])
        if item.get("selectIndex") is not None:
            await loc.select_option(index=int(item["selectIndex"]))
        else:
            await loc.select_option(_expand_value(item.get("value", ""), params))
        return
    if action == "fetch":
        # 录制前的数据准备：在页面同源上下文发一次请求（如 /user/register 造一个待审核账号）。
        # 只用于“让业务镜头有可点的数据”，不改页面、不出现在画面里；结果写入 checks.fetch 便于追溯。
        payload = _expand_obj(item.get("body") or {}, params)
        result = await page.evaluate(
            """async (a) => {
                const opt = {method: a.method || 'POST', credentials: 'include',
                             headers: Object.assign({'Content-Type': 'application/json'}, a.headers || {})};
                if (a.body !== undefined && a.body !== null) opt.body = JSON.stringify(a.body);
                const r = await fetch(a.url, opt);
                const text = await r.text();
                return {status: r.status, text: text.slice(0, 800)};
            }""",
            {"url": item["url"], "method": item.get("method", "POST"),
             "headers": item.get("headers") or {}, "body": payload},
        )
        checks.setdefault("fetch", []).append(
            {"label": item.get("label", ""), "url": item["url"], "status": result["status"],
             "body": result["text"]}
        )
        expect_status = int(item.get("expectStatus", 200))
        if result["status"] != expect_status:
            raise RuntimeError(f"{item.get('label', 'fetch')} HTTP {result['status']}：{result['text'][:200]}")
        expect_code = item.get("expectCode")
        if expect_code is not None:
            try:
                code = json.loads(result["text"]).get("code")
            except Exception:
                code = None
            if str(code) != str(expect_code):
                raise RuntimeError(f"{item.get('label', 'fetch')} 业务码 {code}：{result['text'][:200]}")
        return
    if action == "waitUrl":
        pattern = re.compile(item["pattern"])
        deadline = time.monotonic() + float(item.get("waitSeconds", 180))
        landed = False
        while time.monotonic() < deadline:
            if pattern.search(page.url):
                landed = True
                break
            if not checks.get("manualChallenge"):
                try:
                    if await page.locator(".lg-mask").count():
                        checks["manualChallenge"] = True
                        if notify is not None:
                            notify("step", text="检测到安全验证：请在右侧浏览器拖动滑块完成验证，完成后自动继续")
                except Exception:
                    pass
            await asyncio.sleep(0.2)
        checks["redirectOk"] = landed
        if not landed:
            message = ""
            try:
                error_tip = page.locator("#login-error")
                if await error_tip.count() and await error_tip.is_visible():
                    message = (await error_tip.inner_text()).strip()
            except Exception:
                message = ""
            if message:
                checks["loginError"] = message
                if notify is not None:
                    notify("step", text=f"登录失败：{message}")
        checks["redirectUrl"] = strip_credentials(page.url)
        return
    if action == "goto":
        target_url = item.get("url") or ""
        if not target_url and item.get("entry"):
            target_url = resolve_entry_url(item["entry"], params.get("url"))
        await page.goto(target_url, wait_until="domcontentloaded",
                        timeout=int(item.get("timeout", 60000)))
        return
    if action == "clickDialog":
        # 点击后等浏览器原生对话框（alert/confirm），默认接受并记录文案
        box: dict = {}
        accept = bool(item.get("accept", True))

        def _on_dialog(dialog):
            box["message"] = dialog.message
            box["task"] = asyncio.ensure_future(dialog.accept() if accept else dialog.dismiss())

        page.once("dialog", _on_dialog)
        loc = _pick(page, item, params)
        if item.get("optional") and not await loc.count():
            return
        await loc.click(force=bool(item.get("force")))
        deadline = time.monotonic() + float(item.get("waitSeconds", 8))
        while time.monotonic() < deadline and "message" not in box:
            await asyncio.sleep(0.05)
        if "task" in box:
            try:
                await asyncio.wait_for(box["task"], timeout=3)
            except Exception:
                pass
        message = box.get("message", "")
        checks.setdefault("dialogs", []).append(message)
        checks["dialogText"] = message
        if item.get("require", True) and not message:
            raise RuntimeError(f"未等到浏览器确认框：{item.get('selector')}")
        return
    if action == "assertText":
        loc = _pick(page, item, params).first
        await loc.wait_for(state=item.get("state", "visible"), timeout=int(item.get("timeout", 15000)))
        text = (await loc.inner_text()).strip()
        expect = _expand_value(item.get("expect", ""), params)
        pattern = item.get("pattern")
        passed = (expect in text) if expect else True
        if pattern:
            passed = passed and bool(re.search(pattern, text))
        checks.setdefault("texts", {})[item.get("name") or item["selector"]] = text
        if not passed:
            raise RuntimeError(f"文案未匹配：期望「{expect or pattern}」，实际「{text[:60]}」")
        return
    raise ValueError(f"未知动作：{action}")


async def run_timeline(page, cfg: dict, params: dict, checks: dict, notify=None,
                       shot: str = "") -> tuple[float, float, list[dict], str | None]:
    """跑一条镜头时间轴（单镜与连续窗口共用）。

    返回 (t0, final_target, steps, error)。t0 是时间轴起点，
    连续窗口模式用它换算出该镜在整段视频里的切段偏移。
    """
    target = float(cfg["targetSeconds"])
    timeline = cfg["timeline"]
    params.setdefault("_stamp", time.strftime("%m%d%H%M%S"))
    params.setdefault("_date", time.strftime("%Y%m%d"))
    field = params.get("stageField") or "shot"
    field_value = params.get(field) or cfg.get(field) or shot

    narration = params.get("narrationWav")
    t0 = time.monotonic()
    played = ""
    if getattr(config, "NARRATION", True):
        played = voice.play(narration)
    checks["narration"] = {
        "path": narration or "",
        "played": bool(played),
        "error": voice.last_error(),
    }
    if notify is not None:
        notify("begin")
        if played:
            notify("step", text=f"▶ 开录即播旁白：{Path(narration).name}")
        elif narration:
            notify("step", text=f"⚠ 旁白未播放：{voice.last_error()}")

    steps: list[dict] = []
    error: str | None = None
    final_target = target
    try:
        # 人工镜提词：按旁白分句的时间点逐条播报，让操作者踩着旁白节奏走
        cues = params.get("manualCues") or []
        if cfg.get("manualMode") and cues:
            for cue_at, cue_text in cues:
                if float(cue_at) >= final_target - 0.3:
                    break
                await wait_at(t0, float(cue_at))
                if notify is not None:
                    notify("step", text=f"⏱ {float(cue_at):.1f}s 「{cue_text}」")
                steps.append({"label": f"cue {float(cue_at):.1f}s", "action": "cue",
                              "at": round(float(cue_at), 2), "spent": 0.0})
        if cfg.get("manualMode") and final_target >= 4.0:
            await wait_at(t0, final_target - 2.0)
            if notify is not None:
                notify("step", text="⏳ 还剩 2 秒，请收尾（不要提前停手，画面会继续录）")
        for item in timeline:
            await wait_at(t0, float(item["at"]))
            label = item.get("label") or item["action"]
            if notify is not None:
                notify("step", text=label)
            started = time.monotonic()
            await execute_step(page, item, params, checks, notify)
            if item.get("until") is not None:
                await wait_at(t0, float(item["until"]))
            steps.append({
                "label": label,
                "action": item["action"],
                "at": round(float(item["at"]), 2),
                "spent": round(time.monotonic() - started, 3),
            })
        if checks.get("manualChallenge"):
            final_target = max(target, (time.monotonic() - t0) + 1.2)
            if notify is not None:
                notify("step", text="安全验证已完成，录制延长至落地页稳定后收尾")
        await wait_at(t0, final_target)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if notify is not None:
            notify("step", text=f"录制出错：{error}")
        try:
            await page.screenshot(path=str(config.DIR_SHOT / f"{shot or field_value}_error.png"))
        except Exception:
            pass
    finally:
        voice.stop()
    return t0, final_target, steps, error


async def _launch_browser(playwright, launch_args: list[str], headless: bool = False):
    try:
        return await playwright.chromium.launch(channel="msedge", headless=headless, args=launch_args)
    except Exception:
        edge = next((p for p in config.EDGE_CANDIDATES if Path(p).exists()), None)
        if edge is None:
            raise
        return await playwright.chromium.launch(executable_path=edge, headless=headless, args=launch_args)


def _launch_args(screens: dict) -> list[str]:
    bx, by, bw, bh = screens["browser"]
    return [
        f"--window-position={bx},{by}",
        f"--window-size={bw},{bh}",
        "--force-device-scale-factor=1",
        "--disable-features=Translate,TranslateUI",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-scrollbars",
        "--disable-infobars",
        "--disable-notifications",
    ]


async def save_session(cfg: dict, params: dict, panel: Panel | None) -> dict:
    screens = params["screens"]
    role = params["role"]
    view_w, view_h = config.record_size(screens)

    def notify(kind: str, **payload) -> None:
        if panel is not None:
            panel.post(kind, **payload)

    config.ensure_dirs()
    checks: dict = {}
    async with async_playwright() as playwright:
        browser = await _launch_browser(playwright, _launch_args(screens))
        context = await browser.new_context(
            viewport={"width": view_w, "height": view_h},
            device_scale_factor=1,
            ignore_https_errors=True,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        page = await context.new_page()
        await page.add_init_script(path=str(config.BASE_DIR / "overlay.js"))
        await page.add_init_script(f"window.__SHOT_ID__={json.dumps(cfg.get('shot', ''))};")
        notify("begin")
        await page.goto(params["url"], wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_selector("#login-form", state="visible", timeout=30000)
        await asyncio.sleep(0.6)
        t0 = time.monotonic()
        for item in cfg["timeline"]:
            await wait_at(t0, float(item["at"]))
            notify("step", text=item.get("label") or item["action"])
            await execute_step(page, item, params, checks, notify)
            if item.get("until") is not None:
                await wait_at(t0, float(item["until"]))
        target = session_file(role)
        target.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(target))
        notify("step", text="登录态已保存，后续镜头直接复用，不做退出登录")
        await context.close()
        await browser.close()
    ok = bool(checks.get("redirectOk")) and target.exists()
    notify("done", result={"ok": ok, "video": str(target), "log": "-", "checks": checks})
    return {"ok": ok, "session": str(target), "checks": checks}


async def record(cfg: dict, params: dict, panel: Panel | None) -> dict:
    screens = params["screens"]
    shot = cfg["shot"]
    target = float(cfg["targetSeconds"])
    timeline = cfg["timeline"]
    check_only = bool(params.get("checkOnly"))
    view_w, view_h = config.record_size(screens)
    bx, by, bw, bh = screens["browser"]
    role_session = cfg.get("session") or params.get("role")
    stored = session_file(role_session) if role_session else None
    use_session = bool(stored and stored.exists())

    def notify(kind: str, **payload) -> None:
        if panel is not None:
            panel.post(kind, **payload)
        elif kind == "step":
            print(payload.get("text", ""), flush=True)

    config.ensure_dirs()
    launch_args = _launch_args(screens)

    async with async_playwright() as playwright:
        browser = await _launch_browser(playwright, launch_args)

        context_args = {
            "viewport": {"width": view_w, "height": view_h},
            "device_scale_factor": 1,
            "ignore_https_errors": True,
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
        }
        if use_session:
            context_args["storage_state"] = str(stored)
        if not check_only:
            context_args["record_video_dir"] = str(config.DIR_RAW)
            context_args["record_video_size"] = {"width": view_w, "height": view_h}
        context = await browser.new_context(**context_args)
        page = await context.new_page()
        await page.add_init_script(path=str(config.BASE_DIR / "overlay.js"))
        await page.add_init_script(f"window.__SHOT_ID__={json.dumps(shot)};")

        context_start = time.monotonic()
        session_reused = False
        session_relogin = False
        if cfg.get("manualMode"):
            # 人工镜：不跑动作表，只负责“开窗 + 播旁白 + 计时 + 录屏”，
            # 具体操作由人按旁白节奏在 Edge 窗口里完成。
            entry_url = params.get("entryUrl") or params["url"]
            notify("step", text=f"人工镜：打开 {entry_url}，可自行操作")
            await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
            # 回退链路（常驻窗口不可用时）读的是会话文件，可能已过期。
            # 人工镜没有动作表、停在登录页也不会自己报错，会把登录界面录进成片，
            # 所以这里只在这种极端情况补一次静默续登，再重进入口页。
            if await login_form_visible(page) and not cfg.get("noRelogin"):
                if params.get("account") and params.get("password"):
                    notify("step", text="人工镜会话过期，用已填凭证静默续登一次…")
                    await fill_login(
                        page, params.get("role") or (role_session or ""),
                        params.get("account", ""), params.get("password", ""),
                        params.get("tenantCode", ""),
                    )
                    session_relogin = True
                    await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
        elif use_session:
            entry_url = params.get("entryUrl") or params["url"]
            notify("step", text="复用已有登录态，直接打开工作台…")
            await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
            # 只有会话真的过期时才补一次静默登录，绝不把登录当成每个镜头的前置步骤
            if await login_form_visible(page) and not cfg.get("noRelogin"):
                if params.get("account") and params.get("password"):
                    notify("step", text="登录态已过期，用已填凭证静默续登一次…")
                    await fill_login(
                        page,
                        params.get("role") or (role_session or ""),
                        params.get("account", ""),
                        params.get("password", ""),
                        params.get("tenantCode", ""),
                    )
                    session_relogin = True
                else:
                    # 无凭证：不判断登录态、不等人登录，按“页面已登录”的约定继续
                    notify("step", text="页面在登录页且无凭证，按“已登录”约定继续")
            else:
                session_reused = True
            ready = cfg.get("readySelector")
            if ready:
                # ready 语义 = 入口页结构已就绪：先等 attached（容器可能暂时零高），再尽力等可见
                await page.wait_for_selector(ready, state="attached", timeout=30000)
                try:
                    await page.wait_for_selector(ready, state="visible", timeout=4000)
                except Exception:
                    notify("step", text=f"入口容器 {ready} 暂无可见高度，按已挂载继续")
        else:
            # 无会话文件：不做登录判断，按“操作者已登录”的约定直接进工作台；
            # 只有真被踢回登录页且有账号口令时，静默续登一次再重进入口
            entry_url = params.get("entryUrl") or params["url"]
            notify("step", text="打开工作台（默认已登录，不做登录判断）…")
            await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
            if await login_form_visible(page) and not cfg.get("noRelogin"):
                if params.get("account") and params.get("password"):
                    notify("step", text="页面在登录页，用已填凭证静默续登一次…")
                    await fill_login(
                        page,
                        params.get("role") or (role_session or ""),
                        params.get("account", ""),
                        params.get("password", ""),
                        params.get("tenantCode", ""),
                    )
                    session_relogin = True
                    await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
                else:
                    notify("step", text="页面在登录页且无凭证，按“已登录”约定继续")
        try:
            await page.evaluate("() => (document.fonts ? document.fonts.ready : true)")
        except Exception:
            pass
        await asyncio.sleep(0.9)

        if check_only and not use_session:
            selector_map = {}
            for selector in ("#username", "#password", "#login-role", "#login-tenant-code", "#login-btn", "#btn-text"):
                selector_map[selector] = await page.locator(selector).count()
            account_value = await page.input_value("#username")
            password_value = await page.input_value("#password")
            info = {
                "ok": all(count > 0 for count in selector_map.values()),
                "shot": shot,
                "url": page.url,
                "title": await page.title(),
                "selectors": selector_map,
                "filled": {"account": account_value, "password": "***" if password_value else ""},
                "viewport": {"width": view_w, "height": view_h},
                "screens": screens,
            }
            await context.close()
            await browser.close()
            return {"ok": info["ok"], "check": info, "shot": shot}

        checks: dict = {"viewport": f"{view_w}x{view_h}"}
        t0, final_target, steps, error = await run_timeline(page, cfg, params, checks, notify, shot=shot)
        offset = max(0.0, t0 - context_start)

        # 录制完成后不退出登录：把本次上下文的最新 cookie/localStorage 回写会话文件，
        # 下一镜据此直接进工作台，也不会因为 token 轮换而退回登录页
        state_saved = await persist_state(context, stored)
        checks["sessionReused"] = session_reused
        checks["sessionRelogin"] = session_relogin
        checks["sessionSaved"] = state_saved

        video = page.video
        try:
            await context.close()
        except Exception:
            pass
        try:
            await browser.close()
        except Exception:
            pass

        raw_path: Path | None = None
        if video is not None:
            try:
                raw_path = Path(await video.path())
            except Exception:
                raw_path = None

        if raw_path is None or not raw_path.exists():
            payload = {
                "shot": shot, "startedAt": now_iso(), "url": strip_credentials(params["url"]),
                "account": mask_account_value(params["account"]),
                "ok": False, "error": error or "未生成录制文件",
            }
            log_path = write_log(payload, shot)
            notify("done", result={"ok": False, "error": payload["error"], "log": str(log_path)})
            return {"ok": False, "error": payload["error"], "log": str(log_path)}

        raw_named = config.DIR_RAW / f"{shot}.webm"
        if raw_named.exists():
            raw_named.unlink()
        raw_path.replace(raw_named)

        notify("step", text="转码并校准时长…")
        output = config.DIR_OUT / f"{shot}.mp4"
        transcode(raw_named, offset, final_target, output)
        duration = ensure_duration(output, final_target)

        notify("step", text="抽帧质检…")
        frame_times = [float(x) for x in cfg.get("frameTimes", [1.0, 8.0, 13.5])]
        frames = extract_frames(output, shot, frame_times)

        checks["duration"] = duration
        checks["offsetSeconds"] = round(offset, 3)
        checks["redirectOk"] = bool(checks.get("redirectOk"))
        checks["linkage"] = bool(checks.get("linkage"))
        checks["overrun"] = final_target > target + 0.05
        expect_linkage = any(item.get("action") == "assertReadonly" for item in timeline)
        expect_redirect = any(item.get("action") == "waitUrl" for item in timeline)
        duration_ok = duration is not None and abs(duration - final_target) <= 0.5
        ok = error is None and duration_ok
        if expect_redirect:
            ok = ok and checks["redirectOk"]
        if expect_linkage:
            ok = ok and checks["linkage"]

        payload = {
            "shot": shot, "role": cfg.get("role"), "title": cfg.get("title", ""), "startedAt": now_iso(),
            "url": strip_credentials(params["url"]), "account": mask_account_value(params["account"]), "targetSeconds": target,
            "actualTargetSeconds": round(final_target, 3), "overrun": checks["overrun"],
            "durationSeconds": duration, "videoRaw": str(raw_named), "videoOut": str(output),
            "frames": frames, "viewport": f"{view_w}x{view_h}", "fps": config.FPS,
            "offsetSeconds": round(offset, 3), "screens": screens, "steps": steps,
            "checks": checks, "ok": ok, "error": error,
        }
        log_path = write_log(payload, shot)
        notify("done", result={"ok": ok, "video": str(output), "log": str(log_path), "checks": checks, "error": error})
        return {"ok": ok, "video": str(output), "log": str(log_path), "frames": frames, "checks": checks, "error": error}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="单镜头/多角色自动录制（Edge + Playwright）")
    parser.add_argument("--shot", default="E02_S01")
    parser.add_argument("--role", default="", help="录制单个角色：platform_admin/tenant_admin/teacher/student")
    parser.add_argument("--roles", default="", help="顺序录制多个角色，逗号分隔或 all")
    parser.add_argument("--url", default="")
    parser.add_argument("--account", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--tenant-code", dest="tenant_code", default="")
    parser.add_argument("--no-panel", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--login-session",
        dest="login_session",
        nargs="?",
        const="all",
        default="",
        help="先人工登录并保存会话：指定角色名或 all",
    )
    return parser.parse_args(argv)


def resolve_roles(args: argparse.Namespace) -> list[str]:
    if args.roles:
        return expand_roles(args.roles)
    if args.role:
        return [normalize_role(args.role)]
    return []


def _run_once(
    cfg: dict,
    shot_label: str,
    role: str | None,
    screens: dict,
    args: argparse.Namespace,
    batch: bool,
    mode: str = "record",
) -> int:
    def attach_entry_url(params: dict) -> dict:
        session_name = cfg.get("session")
        entry = cfg.get("entry")
        if session_name and entry and session_file(session_name).exists():
            try:
                params["entryUrl"] = resolve_entry_url(entry)
            except Exception:
                pass
        if role:
            params["role"] = role
        return params

    session_name = cfg.get("session")
    if cfg.get("guest") and not args.no_panel:
        params = {
            "url": args.url or config.load_local().get("url", ""),
            "account": "",
            "password": "",
            "tenantCode": "",
            "checkOnly": args.check,
            "screens": screens,
        }
        result = asyncio.run(record(cfg, params, None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    if session_name and session_file(session_name).exists() and not args.no_panel:
        params = attach_entry_url({
            "url": args.url or config.load_local().get("url", ""),
            "account": "",
            "password": "",
            "tenantCode": args.tenant_code,
            "checkOnly": args.check,
            "screens": screens,
        })
        result = asyncio.run(record(cfg, params, None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    if args.no_panel:
        if not (args.url and args.account and args.password):
            print("--no-panel 模式必须同时提供 --url/--account/--password")
            return 2
        if needs_tenant_code(cfg) and not args.tenant_code:
            print("--no-panel 模式：该角色需要租户编码，请提供 --tenant-code")
            return 2
        params = attach_entry_url({
            "url": args.url,
            "account": args.account,
            "password": args.password,
            "tenantCode": args.tenant_code,
            "checkOnly": args.check,
            "screens": screens,
        })
        target = save_session if mode == "session" else record
        result = asyncio.run(target(cfg, params, None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    local = config.load_local()
    form_defaults = local if role in (None, "platform_admin") else {"url": local.get("url", "")}
    panel = Panel(screens["prompt"], shot_label, f"自动录制 · {shot_label}")
    if args.url and args.account and args.password and not batch:
        panel.result = {
            "url": args.url,
            "account": args.account,
            "password": args.password,
            "tenantCode": args.tenant_code,
            "checkOnly": args.check,
        }
        panel.show_progress(args.check)
    else:
        panel.show_form(
            local,
            role_label=role_label(role) if role else "平台管理员",
            need_tenant=needs_tenant_code(cfg),
        )
    panel.auto_close_on_done = batch

    outcome: dict = {"code": 1}

    def worker() -> None:
        while panel.result is None and not panel.closed:
            time.sleep(0.1)
        if panel.closed or panel.result is None:
            return
        params = dict(panel.result)
        params["screens"] = screens
        attach_entry_url(params)
        try:
            target = save_session if mode == "session" else record
            result = asyncio.run(target(cfg, params, panel))
            outcome["code"] = 0 if result.get("ok") else 1
        except Exception as exc:
            traceback.print_exc()
            panel.post("fail", text=f"{type(exc).__name__}: {exc}")
            outcome["code"] = 1

    threading.Thread(target=worker, daemon=True).start()
    panel.run()
    return outcome["code"]


def _run_children(roles: list[str], args: argparse.Namespace, mode: str = "record") -> int:
    entry = Path(__file__).resolve().parent.parent / "record.py"
    total = len(roles)
    codes: list[int] = []
    for index, role in enumerate(roles, 1):
        label = role_label(role)
        action = "保存登录会话" if mode == "session" else "开始录制角色"
        print(f"[{index}/{total}] {action}：{label}", flush=True)
        cmd = [sys.executable, str(entry)]
        if mode == "session":
            cmd += ["--login-session", role]
        else:
            cmd += ["--role", role]
        if args.url:
            cmd += ["--url", args.url]
        if args.account:
            cmd += ["--account", args.account]
        if args.password:
            cmd += ["--password", args.password]
        if args.tenant_code:
            cmd += ["--tenant-code", args.tenant_code]
        if args.check:
            cmd.append("--check")
        code = subprocess.call(cmd)
        print(f"[{index}/{total}] {label} 结束，退出码 {code}", flush=True)
        codes.append(code)
    return max(codes) if codes else 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if async_playwright is None:
        print(f"缺少 playwright：{PLAYWRIGHT_IMPORT_ERROR}")
        return 3
    if imageio_ffmpeg is None and not args.check:
        print("缺少 imageio-ffmpeg")
        return 3
    if args.roles and args.no_panel:
        print("批量角色录制不支持 --no-panel，凭证需逐角色在面板填写")
        return 2

    config.ensure_dirs()
    screens = config.pick_screens()

    if args.login_session:
        try:
            session_roles = expand_roles(args.login_session)
        except ValueError as exc:
            print(str(exc))
            return 2
        if len(session_roles) > 1:
            return _run_children(session_roles, args, mode="session")
        role = session_roles[0]
        cfg = load_raw_shot(ROLE_CONFIG[role])
        return _run_once(cfg, role_label(role), role, screens, args, batch=False, mode="session")

    try:
        roles = resolve_roles(args)
    except ValueError as exc:
        print(str(exc))
        return 2

    if not roles:
        cfg = load_raw_shot(args.shot)
        return _run_once(cfg, args.shot, None, screens, args, batch=False)

    batch = len(roles) > 1
    if batch:
        return _run_children(roles, args)
    role = roles[0]
    cfg = load_raw_shot(ROLE_CONFIG[role])
    return _run_once(cfg, role_label(role), role, screens, args, batch=False)


if __name__ == "__main__":
    sys.exit(main())