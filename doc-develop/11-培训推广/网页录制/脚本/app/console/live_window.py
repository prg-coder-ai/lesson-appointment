# -*- coding: utf-8 -*-
"""常驻浏览器窗口：一次登录、全程复用、逐镜出片（方案 A）。

为什么这样设计（改前现象 → 根因 → 约束）：
1. 旧链路每录一镜就 launch browser → new_context → close（见 legacy_runner.record），
   登录镜 save_session 又是独立开窗。用户要求“除登录外每镜不要再登录和退出、只在指定窗口操作”。
2. Playwright 的 persistent_context 支持 record_video_dir，且每个 page 的 webm 在
   page.close() 后立即 finalize（已实测：关闭后 ffmpeg 可立刻 -i 切段）。
   正在写入的 webm 则 EBML 头未落地，ffmpeg 报 “EBML header parsing failed”，
   所以必须“一镜一 page、page.close() 后再切段”，不能边录边切同一个 page。
3. 因此窗口（context）全程只建一次：登录态由 persistent profile 目录承载，
   镜头之间只新建/关闭 page，window 与登录态都不动；这也是“只在指定窗口操作”的落点。
4. 登录只在首次进入时做一次：profile 里有 token 就直接用，没有才 fill_login 一次。
   绝不把登录当每镜前置步骤（旧代码虽有会话文件复用，但仍每镜开关窗口）。
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Callable

Notify = Callable[..., None]

from playwright.async_api import BrowserContext, Page, async_playwright

from .. import settings as cfg
from ..config_loader import load_raw_shot
from ..legacy_runner import (
    _state_has_credential, ensure_duration, extract_frames, fill_login,
    login_form_visible, mask_account_value, now_iso, persist_state,
    resolve_entry_url, run_timeline, session_file, strip_credentials,
    transcode, write_log,
)
from .models import CredentialState, FailStage, ShotEntry

# persistent profile 目录：登录态（cookie/localStorage）落在这里，窗口重启后仍是登录态
PROFILE_DIR = cfg.DIR_STATE / "edge-profile"
# 每页 webm 的落盘目录（Playwright 自动命名 page@*.webm）
VIDEO_DIR = cfg.DIR_RAW / "persistent"


class LiveWindowError(RuntimeError):
    """常驻窗口不可用（浏览器启动失败等），由调用方回退旧链路。"""


class WindowSession:
    """一个跨镜头长期存活的 Edge 窗口；非线程安全，只在 Worker 线程里用。"""

    def __init__(self):
        self.playwright = None
        self.context: BrowserContext | None = None
        self.base_page: Page | None = None      # 保底页：避免最后一个录屏页关闭导致窗口消失
        self.profile = PROFILE_DIR
        self.video_dir = VIDEO_DIR
        # 每个角色各自记一次“已确认登录”：切角色时 persistent profile 里是上一个角色的
        # 会话，必须让新角色确认一次，否则会停在登录页却没有补登入口。
        self.logged_roles: set[str] = set()
        self.started_at: float = 0.0

    # ---------------- 生命周期 ----------------
    async def start(self, cred: CredentialState, screens: dict,
                    visible: bool | None = None) -> None:
        """启动常驻窗口（幂等）。headless 由全局开关决定，默认可见。

        visible=True 供“手动登录”入口强制可见：登录要人眼看着浏览器操作
        （可能有滑块/短信验证码），即使全局配了 LIVE_HEADLESS 也不能藏起来。
        """
        if self.context is not None:
            # 用户可能手动关掉浏览器窗口：引用还在但底层 context 已死。
            # 轻量探一次活（storage_state 会与 driver 通信），死引用先清掉再重建；
            # persistent profile 里登录态仍在，重建不等于重新登录。
            if await self._context_alive():
                return
            await self.close()
        from ..legacy_runner import _launch_args

        self.profile.mkdir(parents=True, exist_ok=True)
        self.video_dir.mkdir(parents=True, exist_ok=True)
        view_w, view_h = cfg.record_size(screens)
        headless = bool(getattr(cfg, "LIVE_HEADLESS", False)) if visible is None else not visible
        try:
            # persistent_context 直接吃 profile 目录：登录态跨镜头、跨进程保留；
            # record_video_dir 让每个 page 各自录一段 webm，page 关闭即 finalize。
            self.playwright = await async_playwright().start()
            launch = dict(
                user_data_dir=str(self.profile),
                executable_path=_edge_path(),
                headless=headless,
                args=_launch_args(screens),
                viewport={"width": view_w, "height": view_h},
                ignore_https_errors=True,
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                record_video_dir=str(self.video_dir),
                record_video_size={"width": view_w, "height": view_h},
            )
            self.context = await self.playwright.chromium.launch_persistent_context(**launch)
        except Exception as exc:
            await self._cleanup_failed_start()
            raise LiveWindowError(f"常驻窗口启动失败：{type(exc).__name__}: {exc}") from exc

        self.base_page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        # 保底页不录屏内容，先跳空白，避免把 base 页的 webm 误当成镜头素材
        await self.base_page.goto("about:blank")
        self.started_at = time.monotonic()
        del cred                             # 启动参数暂不需要 cred，保留签名以便后续扩展

    async def _context_alive(self) -> bool:
        """确认常驻 context 还活着（storage_state 是一次轻量 driver 往返）。"""
        try:
            await self.context.storage_state()
            return True
        except Exception:
            return False

    async def ensure_login(self, page: Page, cred: CredentialState, role: str,
                           entry_url: str, no_relogin: bool = False) -> bool:
        """窗口首次使用时确认/补登一次；之后镜头直接进目标页，不再碰登录页。

        调用前提：page 已 goto 到 entry_url。这里只在首次检查是否掉到登录页；
        persistent profile 保留 cookie/localStorage，登录态在整个窗口生命周期有效，
        所以后续镜头跳过检查——既满足“每镜不再登录”，也避免 token 刷新窗口期被踢。
        no_relogin=True（动作表 noRelogin）时即便看见登录表单也不自动补登，用于
        注册/登录演示镜。返回是否执行了补登。
        """
        role_key = role or "anonymous"
        # 每镜只做一次 DOM 判断，不做任何登录动作；已登记的角色只要没掉到登录页
        # 就直接放行（满足“每镜不再登录和退出”）。窗口被关后重建、或会话过期被踢回
        # 登录页时，即使已登记过也补登一次，避免一直停在登录页录出废片。
        form_visible = await login_form_visible(page)
        if role_key in self.logged_roles and not form_visible:
            return False
        if not form_visible:
            self.logged_roles.add(role_key)
            return False
        # [noRelogin] 注册/登录演示镜本来就停在登录页，动作表声明 noRelogin 时
        # 绝不能自动 fill_login：否则会先以界面凭证登录再退回登录页，污染镜头与登录态。
        # legacy 链路早已支持该开关，常驻窗口链路此前漏了，导致 S01/S02 出现
        # sessionRelogin=True。这里只登记角色、不做任何登录动作。
        if no_relogin:
            self.logged_roles.add(role_key)
            return False
        # 只有真掉到登录页、且界面填了凭证，才补一次登录
        if not (cred.account and cred.password) or role in ("guest", "shared"):
            self.logged_roles.add(role_key)
            return False
        await fill_login(page, role, cred.account, cred.password, cred.tenant_code)
        self.logged_roles.add(role_key)
        await page.goto(entry_url or cred.url, wait_until="domcontentloaded", timeout=60000)
        return True

    # ---------------- 手动登录（界面显式入口） ----------------
    async def open_login_page(self, cred: CredentialState, screens: dict,
                              notify: Notify) -> dict:
        """打开可见常驻窗口并停在登录页，交由用户人工登录，不自动填表。

        为什么要独立入口、而不是复用 ensure_login 的自动 fill_login：
        真实登录有滑块/短信验证码/企业 SSO 等自动填表过不了的环节；用户明确要求
        “点击按钮→出现浏览器和登录界面→人工完成登录”，所以这里只负责开窗+导航，
        绝不碰登录表单。登录态由 confirm_login 校验后写入 logged_roles，后续镜头
        在 ensure_login 里直接放行，实现“登录一次、全程不再登录/退出”。
        """
        await self.start(cred, screens, visible=True)     # 强制可见，验证码必须人眼可见
        page = self.base_page
        try:
            await page.goto(cred.url, wait_until="domcontentloaded", timeout=60000)
            if await login_form_visible(page):
                notify("stage", text="登录页已打开，请在浏览器窗口完成登录（含验证码），再点“我已完成登录”")
                return {"ok": True, "state": "login_page", "url": cred.url}
            # 已经登录（profile 里残留有效登录态）：直接确认为已登录，省得用户白等
            state = await self.context.storage_state()
            if _state_has_credential(state):
                self.logged_roles.add(cred.role or "anonymous")
                notify("stage", text="检测到窗口已有登录态，可直接录制")
                return {"ok": True, "state": "already_logged", "url": cred.url}
            # 既不在登录页也没有凭据：可能网址不是登录入口，仍返回 login_page 让用户判断
            notify("stage", text="页面已打开但未识别到登录表单，请在浏览器中确认并登录，再点“我已完成登录”")
            return {"ok": True, "state": "unknown_page", "url": cred.url}
        except Exception as exc:
            return self._fail(FailStage.RECORD,
                              f"打开登录页失败：{type(exc).__name__}: {exc}", {}, 0.0)

    async def relogin(self, cred: CredentialState, screens: dict,
                      notify: Notify) -> dict:
        """一键刷新浏览器重新登录：关窗 → 清登录态 → 重开可见窗口停在登录页。

        为什么不能只调 open_login_page：persistent profile 把 cookie/localStorage
        落在磁盘上，单纯开窗会检测到残留 token 直接走 already_logged（复用），
        换账号或会话过期时用户拿不到干净登录页。所以先 close() 让浏览器进程
        退出、磁盘状态落定，再清 cookie + 站点存储并 reload，确保回到登录页。
        清态范围是整个 profile：一个 persistent profile 同时只承载一套会话，
        logged_roles 也要整体清空，否则换角色时 ensure_login 会误判已登录。
        """
        self.logged_roles.clear()
        await self.close()                       # 幂等：窗口没开时也只是把引用置空
        try:
            await self.start(cred, screens, visible=True)   # 重开可见窗口，验证码必须人眼可见
            try:
                await self.context.clear_cookies()
            except Exception:
                pass                              # 部分 Edge 版本不支持也要继续清存储
            page = self.base_page
            await page.goto(cred.url, wait_until="domcontentloaded", timeout=60000)
            try:
                await page.evaluate(
                    "() => { try { localStorage.clear(); } catch (e) {}"
                    " try { sessionStorage.clear(); } catch (e) {} }")
            except Exception:
                pass
            try:
                await page.reload(wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
            if await login_form_visible(page):
                notify("stage", text="浏览器已刷新、旧登录态已清除：请在浏览器重新登录，再点“我已完成登录”")
                return {"ok": True, "state": "login_page", "url": cred.url, "refreshed": True}
            # 清完仍无表单：可能网址不是登录入口，或应用把 token 存在别处（如 IndexedDB）
            notify("stage", text="浏览器已刷新但未识别到登录表单，请在浏览器确认并登录，再点“我已完成登录”")
            return {"ok": True, "state": "unknown_page", "url": cred.url, "refreshed": True}
        except Exception as exc:
            return self._fail(FailStage.RECORD,
                              f"刷新浏览器重新登录失败：{type(exc).__name__}: {exc}", {}, 0.0)

    async def confirm_login(self, cred: CredentialState, notify: Notify) -> dict:
        """用户点“我已完成登录”后调用：校验登录态并登记到 logged_roles。

        判定口径沿用会话文件那套（_state_has_credential）：localStorage/cookie
        里有 token 才算登录成功；只看“登录表单消失”不够——网络慢/中间页都可能
        短暂没有表单，误判后镜头会在未登录状态下开录，全部失败。校验通过时顺手
        把最新会话回写 session 文件，让未走常驻窗口的旧链路也能复用这次登录。
        """
        if self.context is None or self.base_page is None:
            return self._fail(FailStage.RECORD, "浏览器窗口未打开，请先点“打开浏览器并登录”", {}, 0.0)
        try:
            state = await self.context.storage_state()
            if not _state_has_credential(state):
                return self._fail(FailStage.RECORD, "未检测到登录态：请确认已在浏览器完成登录（token 未写入）", {}, 0.0)
            role = cred.role or "anonymous"
            self.logged_roles.add(role)
            if role not in ("guest", "shared"):
                # persist_state 是 async：漏 await 会留一个永不执行的 coroutine，
                # 旧链路就复用不到这次人工登录的会话。
                await persist_state(self.context, session_file(role))
            notify("stage", text=f"{role} 登录态已确认：现在可以逐镜手动录制，不会再登录")
            return {"ok": True, "role": role, "state": "confirmed"}
        except Exception as exc:
            return self._fail(FailStage.RECORD,
                              f"确认登录失败：{type(exc).__name__}: {exc}", {}, 0.0)

    async def close(self) -> None:
        """退出控制台时关窗口；平时绝不主动关。"""
        try:
            if self.context is not None:
                await self.context.close()
        except Exception:
            pass
        try:
            if self.playwright is not None:
                await self.playwright.stop()
        except Exception:
            pass
        self.context, self.base_page, self.playwright = None, None, None

    async def _cleanup_failed_start(self) -> None:
        try:
            if self.context is not None:
                await self.context.close()
        except Exception:
            pass
        try:
            if self.playwright is not None:
                await self.playwright.stop()
        except Exception:
            pass
        self.context, self.base_page, self.playwright = None, None, None

    # ---------------- 单镜录制 ----------------
    async def record_shot(self, entry: ShotEntry, cred: CredentialState, screens: dict,
                          notify: Notify, _retried: bool = False,
                          raw_override: dict | None = None,
                          params_override: dict | None = None) -> dict:
        """在常驻窗口里跑一镜：新页→入口→时间轴→关页 finalize→切段→出片。

        raw_override / params_override 供人工镜复用：_manual_one 会补出 manualMode、
        manualCues、entryUrl 等运行期字段，直接传进来即可共用同一个 persistent
        context 的登录态，不必再退回旧链路去读可能过期的会话文件。
        """
        # 幂等懒启动：worker 只管调 record_shot，窗口在首镜自动建、后续镜头复用。
        # start 失败抛 LiveWindowError，worker 据此回退逐镜旧链路。
        await self.start(cred, screens)
        raw = raw_override if raw_override is not None else load_raw_shot(entry.shot)
        target = float(raw.get("targetSeconds") or entry.target_seconds or 0.0)
        view_w, view_h = cfg.record_size(screens)
        if params_override and params_override.get("entryUrl"):
            entry_url = params_override["entryUrl"]
        else:
            try:
                entry_url = resolve_entry_url(raw.get("entry") or "", base_url=cred.url)
            except Exception:
                entry_url = cred.url     # 动作表没写 entry 时退回界面填的网址（与旧链路一致）

        page: Page | None = None
        checks: dict = {"persistentWindow": True, "viewport": f"{view_w}x{view_h}"}
        state_saved = False
        try:
            # 一镜一 page：page.video 绑定这一页；page.close() 后 webm 才 finalize
            page = await self.context.new_page()
            await page.add_init_script(path=str(cfg.BASE_DIR / "overlay.js"))
            await page.add_init_script(f"window.__SHOT_ID__={json.dumps(entry.shot)};")
            page_t0 = time.monotonic()

            # 先统一进目标页；登录确认/补登只发生在窗口首次使用时（ensure_login 内部）
            try:
                await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                checks["entryFallback"] = True
                await page.goto(cred.url, wait_until="domcontentloaded", timeout=60000)
            relogin = await self.ensure_login(page, cred, entry.role, entry_url,
                                              no_relogin=bool(raw.get("noRelogin")))
            checks["sessionRelogin"] = relogin
            checks["sessionReused"] = not relogin
            ready = raw.get("readySelector")
            if ready:
                await page.wait_for_selector(ready, state="attached", timeout=20000)
            try:
                await page.evaluate("() => (document.fonts ? document.fonts.ready : true)")
            except Exception:
                pass

            if params_override is not None:
                params = dict(params_override)
                checks["manualMode"] = bool(raw.get("manualMode"))
            else:
                narration = cfg.SHOT_ROOT.parent / "音频" / f"{entry.shot}.wav"
                params = {
                    "url": cred.url, "account": cred.account, "password": cred.password,
                    "tenantCode": cred.tenant_code, "checkOnly": False,
                    "screens": screens, "role": entry.role, "entryUrl": entry_url,
                    "narrationWav": str(narration) if (not entry.is_login and narration.exists()) else "",
                }
            t0, final_target, steps, error = await run_timeline(
                page, raw, params, checks, notify, shot=entry.shot)
            offset = max(0.0, t0 - page_t0)
            checks["offsetSeconds"] = round(offset, 3)

            video = page.video
            # 关键：关页才 finalize webm；不关 context，窗口与其他镜头都不受影响
            await page.close()
            page = None
            raw_path = Path(await video.path()) if video is not None else None

            if raw_path is None or not raw_path.exists():
                return self._fail(FailStage.RECORD, "未生成录制文件", checks, target)

            output = cfg.DIR_OUT / f"{entry.shot}.mp4"
            transcode(raw_path, offset, final_target or target, output)
            duration = ensure_duration(output, final_target or target)
            frames = extract_frames(output, entry.shot,
                                    [float(x) for x in raw.get("frameTimes", [1.0, 8.0, 13.5])])
            checks["duration"] = duration
            checks.setdefault("redirectOk", False)
            checks.setdefault("linkage", False)
            expect_redirect = any(s.get("action") == "waitUrl" for s in raw.get("timeline", []))
            expect_linkage = any(s.get("action") == "assertReadonly" for s in raw.get("timeline", []))
            ok = error is None
            if expect_redirect:
                ok = ok and bool(checks.get("redirectOk"))
            if expect_linkage:
                ok = ok and bool(checks.get("linkage"))
            checks["sessionSaved"] = state_saved    # persistent profile 自身即会话载体

            payload = {
                "shot": entry.shot, "role": entry.role, "title": raw.get("title", ""),
                "startedAt": now_iso(), "url": strip_credentials(cred.url),
                "account": mask_account_value(cred.account), "targetSeconds": target,
                "actualTargetSeconds": round(final_target, 3), "durationSeconds": duration,
                "videoRaw": str(raw_path), "videoOut": str(output), "frames": frames,
                "viewport": f"{view_w}x{view_h}", "fps": cfg.FPS,
                "offsetSeconds": round(offset, 3), "screens": screens,
                "steps": steps, "checks": checks, "ok": ok, "error": error,
                "mode": "persistent-window",
            }
            log_path = write_log(payload, entry.shot)
            return {
                "ok": ok, "video": str(output), "log": str(log_path), "frames": frames,
                "checks": checks, "error": error, "target": target,
                "duration": duration, "steps": steps,
            }
        except Exception as exc:
            # 窗口被人工关掉 / 浏览器进程异常退出：persistent profile 里的登录态还在，
            # 重开窗口不算重新登录，整镜重试一次即可，别把这一镜直接判死。
            if not _retried and _is_target_closed(exc):
                if page is not None:
                    try:
                        await page.close()
                    except Exception:
                        pass
                    page = None
                await self.close()
                checks["windowRestarted"] = True
                notify("step", text="浏览器窗口已失效，按原登录态重开窗口并重试本镜…")
                return await self.record_shot(entry, cred, screens, notify, _retried=True,
                                             raw_override=raw, params_override=params)
            return self._fail(FailStage.RECORD, f"{type(exc).__name__}: {exc}", checks, target)
        finally:
            # 异常路径也要关页，否则 webm 不 finalize 且窗口里堆满残留页
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass

    @staticmethod
    def _fail(stage: FailStage, reason: str, checks: dict, target: float) -> dict:
        return {"ok": False, "video": "", "log": "", "frames": [],
                "checks": checks, "error": reason, "target": target,
                "duration": None, "failStage": stage.value}


def _is_target_closed(exc: BaseException) -> bool:
    """Playwright 的“page/context/browser 已关闭”错误（不同版本类名略有差异）。"""
    return type(exc).__name__ == "TargetClosedError" or "has been closed" in str(exc)


def _edge_path() -> str:
    """与 _launch_browser 同款 Edge 定位，失败时交给 Playwright 抛清晰错误。"""
    for candidate in cfg.EDGE_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return ""
