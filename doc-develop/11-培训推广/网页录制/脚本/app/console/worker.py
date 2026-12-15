# -*- coding: utf-8 -*-
"""任务编排：前置检查、单镜、顺序、停止、汇总。

线程模型：UI 线程只发起任务与渲染事件；本模块独占一个工作线程，
所有录制 / 注入串行执行（同一时刻只有一个浏览器实例）。
"""
from __future__ import annotations

import asyncio
import json
import queue
import re
import threading
import time
from pathlib import Path

from .. import config_loader
from .. import settings as cfg
from .. import voice
from ..config_loader import load_raw_shot
from ..legacy_runner import record, resolve_entry_url, save_session, session_file
from .catalog import detail
from .inject import execute
from .live_window import LiveWindowError, WindowSession
from .models import (
    CredentialState,
    FailStage,
    InjectResult,
    RunSummary,
    ShotEntry,
    ShotRuntime,
    ShotStatus,
    TEXT,
    fail_text,
)


class _LiveStartError(RuntimeError):
    """连续窗口在启动阶段（playwright/浏览器）失败，可安全回退逐镜。"""


_CUE_SPLIT = re.compile(r"(?<=[。！？；!?;])\s*")


def build_manual_cues(narration: str, srt_lines, base: float,
                      narration_seconds: float, target: float) -> list[tuple[float, str]]:
    """人工镜旁白提词：把旁白拆成带时间点的短句，供录制时逐条播报。

    有旁白全文时按整句拆分（句子可读、节奏按句长分配）；旁白原文缺失时退回字幕行，
    用字幕入点换算到本镜内相对时间。
    """
    cues: list[tuple[float, str]] = []
    text = (narration or "").strip()
    if not text and srt_lines:
        for start, _end, line in srt_lines:
            rel = float(start) - float(base or 0.0)
            if -0.2 <= rel < float(target) - 0.3:
                cues.append((max(0.0, round(rel, 1)), str(line).strip()))
        return cues[:12]

    if not text:
        return []
    parts = [p.strip() for p in _CUE_SPLIT.split(text) if p and p.strip()]
    if not parts:
        return []
    span = min(float(narration_seconds or target * 0.85), max(0.5, float(target) - 0.5))
    weights = [max(1, len("".join(p.split()))) for p in parts]
    total = float(sum(weights))
    t = 0.0
    for part, weight in zip(parts, weights):
        if t >= float(target) - 0.5:
            break
        cues.append((round(t, 1), part))
        t += span * weight / total
    return cues


class ConsoleSink:
    """把内核的 post(begin/step/done) 转成控制台事件，并补阶段耗时（P5）。"""

    def __init__(self, q: queue.Queue, shot: str):
        self.q = q
        self.shot = shot
        self.t0 = time.monotonic()

    def post(self, kind: str, **payload) -> None:
        elapsed = round(time.monotonic() - self.t0, 1)
        if kind in ("step", "begin"):
            text = payload.get("text") or ("录制开始" if kind == "begin" else "")
            self.q.put({"kind": "stage", "shot": self.shot, "text": text, "elapsed": elapsed})
        elif kind == "done":
            self.q.put({"kind": "kernel_done", "shot": self.shot,
                        "result": payload.get("result") or {}, "elapsed": elapsed})


class Worker:
    def __init__(self, q: queue.Queue):
        self.q = q
        self.stop_event = threading.Event()
        self._tasks: queue.Queue = queue.Queue()
        self._roles = config_loader.load_roles()
        # [方案A 常驻窗口] 一个 Worker 线程一个窗口会话，跨镜头复用登录态；
        # 只有 shutdown 才关窗口，避免每镜 launch/close。
        self.window = WindowSession()
        # [常驻窗口的事件循环] 绝不能用 asyncio.run：它每次新建并在结束时关闭 loop，
        # 而 async_playwright().start() 起的 driver 子进程/connection 绑定在启动那次的
        # loop 上，loop 一关浏览器就被拆掉，下个任务再用 self.window.context 必然
        # TargetClosedError: Target page, context or browser has been closed。
        # 整个 Worker 生命周期共用一个 loop，让窗口真正跨任务常驻。
        self._aio_loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    # ---------------- 对外 ----------------
    def post(self, task: dict) -> None:
        self._tasks.put(task)

    def stop_after_current(self) -> None:          # [FR-C06.4]
        self.stop_event.set()

    def shutdown(self) -> None:
        # [方案A 常驻窗口] 任务队列排空后再关窗口；放在 task 里保证与录制串行。
        self._tasks.put({"kind": "_close_window"})
        self._tasks.put(None)

    # ---------------- 循环 ----------------
    def _run(self, coro):
        """在 Worker 唯一的事件循环里跑完协程，绝不关闭 loop。

        所有涉及常驻窗口的异步调用都必须走这里；直接 asyncio.run 会在返回时
        关掉 loop，导致 driver 连接被拆除、下一镜 TargetClosedError。
        """
        if self._aio_loop.is_closed():
            # 兜底：loop 意外关闭时重建；此时浏览器必然已死，窗口会话一并重置
            self._aio_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._aio_loop)
            self.window = WindowSession()
        return self._aio_loop.run_until_complete(coro)

    def _loop(self) -> None:
        asyncio.set_event_loop(self._aio_loop)
        while True:
            task = self._tasks.get()
            if task is None:
                try:
                    if not self._aio_loop.is_closed():
                        self._aio_loop.close()
                except Exception:
                    pass
                return
            try:
                self._dispatch(task)
            except Exception as exc:               # 兜底：单任务异常不拖垮线程
                shot = task.get("entry").shot if task.get("entry") else ""
                self.q.put({"kind": "result", "shot": shot, "ok": False,
                            "failStage": FailStage.RECORD.value,
                            "error": f"{type(exc).__name__}: {exc}", "evidence": ""})

    def _dispatch(self, task: dict) -> None:
        kind = task.get("kind")
        if kind == "_close_window":
            self._run(self.window.close())
            return
        if kind == "record_one":
            self._record_one(task["entry"], task["cred"], task.get("inject"),
                             task.get("persistent", True))
        elif kind == "record_group":
            self._record_group(task["entries"], task["cred"], task.get("policy", "失败继续"),
                               task.get("skip_passed", False), task.get("inject_map") or {},
                               task.get("persistent", True))
        elif kind == "inject_only":
            self._inject(task["entry"], task["cred"], task["template"], task["values"],
                         task.get("confirmed", True))
        elif kind == "manual_run":
            self._manual_one(task["entry"], task["cred"], task.get("persistent", True))
        elif kind == "open_login":                    # [手动登录] 开可见窗口停在登录页，人工操作
            self._open_login(task["cred"])
        elif kind == "confirm_login":                 # [手动登录] 校验登录态并登记，后续录制不再登录
            self._confirm_login(task["cred"])
        elif kind == "relogin":                       # [手动登录] 一键刷新浏览器重新登录
            self._relogin(task["cred"])

    # ---------------- 手动登录（界面显式入口） ----------------
    def _login_notify(self, kind: str, **payload) -> None:
        """登录阶段只往界面送 stage 文本，不套 ConsoleSink（登录没有 shot）。"""
        self.q.put({"kind": kind, **payload, "elapsed": 0.0})

    def _open_login(self, cred: CredentialState) -> None:
        """开可见常驻窗口并停在登录页；不做任何自动填表，登录交给用户。"""
        try:
            outcome = self._run(self.window.open_login_page(
                cred, cfg.pick_screens(), self._login_notify))
        except Exception as exc:
            outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "state": "error"}
        self.q.put({"kind": "login_state", "ok": bool(outcome.get("ok")),
                    "state": outcome.get("state", "error"), "role": cred.role,
                    "error": outcome.get("error", "")})

    def _confirm_login(self, cred: CredentialState) -> None:
        """校验用户已登录，登记到窗口会话；后续逐镜录制直接复用，不再登录。"""
        try:
            outcome = self._run(self.window.confirm_login(cred, self._login_notify))
        except Exception as exc:
            outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self.q.put({"kind": "login_state", "ok": bool(outcome.get("ok")),
                    "state": "confirmed" if outcome.get("ok") else "unconfirmed",
                    "role": cred.role, "error": outcome.get("error", "")})

    def _relogin(self, cred: CredentialState) -> None:
        """一键重登：关窗清态后重开登录页。返回 state 与 open_login 同口径，
        额外带 refreshed=True 让界面把提示改成“已刷新、请重新登录”。"""
        try:
            outcome = self._run(self.window.relogin(
                cred, cfg.pick_screens(), self._login_notify))
        except Exception as exc:
            outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "state": "error"}
        self.q.put({"kind": "login_state", "ok": bool(outcome.get("ok")),
                    "state": outcome.get("state", "error"), "role": cred.role,
                    "refreshed": bool(outcome.get("refreshed")),
                    "error": outcome.get("error", "")})

    # ---------------- 前置检查 ----------------
    def _precheck(self, entry: ShotEntry, cred: CredentialState, profile) -> tuple[str, str] | None:
        """返回 (code, detail)；None 表示通过。任一项不过都不建浏览器。"""
        if entry.is_manual:
            # 人工/合成镜没有动作表，任何情况下都不能进入自动录制链路
            return "MANUAL", TEXT["ERR_MANUAL"].format(kind=entry.mode_text)
        if not cred.url.startswith(("http://", "https://")):
            return "URL", TEXT["ERR_URL"]
        if profile.key != "guest":
            if not cred.account:
                return "ACCOUNT", TEXT["ERR_ACCOUNT"]
            if not cred.password:
                return "PASSWORD", TEXT["ERR_PASSWORD"]
        tenant = profile.tenant_code or {}
        if tenant.get("mode") == "input" and not cred.tenant_code:
            return "TENANT", TEXT["ERR_TENANT_REQUIRED"]

        try:
            raw = load_raw_shot(entry.shot)
        except Exception as exc:
            return "ACTION", f"动作表不可解析：{exc}"
        if not raw.get("timeline"):
            return "ACTION", TEXT["ERR_TIMELINE"]

        # 登录态按“操作者已登录”的约定处理：不再因缺会话文件挡录制，
        # 由录制流程检测登录页并提示人工登录（见 record() / _live_run）
        d = detail(entry, cred.url, self._roles)
        # 登录镜的产物是会话文件，按设计没有旁白 wav；缺 wav 不能当成素材缺失挡住登录
        missing = [] if entry.is_login else [m.path.name for m in d.media if not m.exists]
        if missing:
            return "MEDIA", TEXT["ERR_NO_MEDIA"].format(files="、".join(missing))

        for directory in (cfg.DIR_RAW, cfg.DIR_OUT, cfg.DIR_LOG, cfg.DIR_SHOT):
            try:
                directory.mkdir(parents=True, exist_ok=True)
                probe = directory / ".write_probe"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
            except Exception:
                return "DIR", TEXT["ERR_DIR"].format(path=directory)
        return None

    # ---------------- 单镜 ----------------
    def _record_one(self, entry: ShotEntry, cred: CredentialState,
                    inject_task: dict | None, persistent: bool = True) -> ShotRuntime:
        runtime = ShotRuntime(entry=entry)
        self.q.put({"kind": "shot_status", "shot": entry.shot, "status": ShotStatus.RUNNING.value})
        if entry.is_manual:                      # 公共镜的 role 不在 roles.json，先挡下再取档案
            return self._emit_fail(runtime, FailStage.PRECHECK,
                                   TEXT["ERR_MANUAL"].format(kind=entry.mode_text))
        if entry.is_login:                       # 登录类型不录制，避免产出无旁白的空镜
            return self._emit_fail(runtime, FailStage.PRECHECK, TEXT["ERR_LOGIN_NOT_RECORDED"])
        profile = self._roles[entry.role]

        fail = self._precheck(entry, cred, profile)
        if fail:
            return self._emit_fail(runtime, FailStage.PRECHECK, fail[1])

        inject_ref: str | None = None
        inject_summary: dict | None = None
        if inject_task:
            self.q.put({"kind": "stage", "shot": entry.shot, "text": "注入测试数据…", "elapsed": 0.0})
            result: InjectResult = execute(
                inject_task["template"], inject_task["values"], cred, entry.shot,
                confirmed=inject_task.get("confirmed", True),
            )
            self.q.put({"kind": "inject_result", "shot": entry.shot, **result.__dict__})
            if not result.ok:
                if not inject_task.get("ignore_failure", False):
                    return self._emit_fail(runtime, FailStage.INJECT,
                                           result.error or "注入失败")
                self.q.put({"kind": "stage", "shot": entry.shot,
                            "text": TEXT["STAGE_AFTER_INJECT_FAIL"], "elapsed": 0.0})
            inject_ref = result.log_path
            inject_summary = {                      # [FR-C11.4] 录制日志内联注入清单
                "template": result.template,
                "params": result.masked_params,
                "ok": result.ok,
                "affectedRows": result.affected_rows,
                "httpStatus": result.http_status,
            }

        try:
            raw = load_raw_shot(entry.shot)
            # 动作表未声明 entry（如游客镜 E05_S03）时不能抛错拖垮整次录制，
            # 退回用户在界面填的网址，与 legacy attach_entry_url 的容错一致
            try:
                entry_url = resolve_entry_url(raw.get("entry") or "", base_url=cred.url)
            except Exception:
                entry_url = cred.url
            # 录制一开始就播放本镜配音旁白（wav 缺失则静默跳过）
            narration = cfg.SHOT_ROOT.parent / "音频" / f"{entry.shot}.wav"
            params = {
                "url": cred.url,
                "account": cred.account,
                "password": cred.password,
                "tenantCode": cred.tenant_code,
                "checkOnly": False,
                "screens": cfg.pick_screens(),
                "role": entry.role,
                "entryUrl": entry_url,
                "narrationWav": str(narration) if (not entry.is_login and narration.exists()) else "",
            }
            sink = ConsoleSink(self.q, entry.shot)
            # [方案A 常驻窗口] 登录镜仍走 save_session（独立开窗建立会话文件）；
            # 业务镜优先走常驻窗口：整轮只开一个 Edge、只在首次登录，镜头间不退出。
            # 常驻窗口启动失败时回退旧 record()，保证新方案不把录制链路弄瘫。
            if entry.is_login:
                outcome = self._run(save_session(raw, params, sink))
            elif persistent:
                try:
                    outcome = self._run(self.window.record_shot(
                        entry, cred, cfg.pick_screens(), sink.post))
                except LiveWindowError as exc:
                    self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                                "text": f"常驻窗口不可用，回退逐镜录制：{exc}"})
                    outcome = self._run(record(raw, params, sink))
            else:
                outcome = self._run(record(raw, params, sink))
        except Exception as exc:
            return self._emit_fail(runtime, FailStage.RECORD,
                                   f"{type(exc).__name__}: {exc}")

        return self._apply_outcome(runtime, entry, outcome, raw, inject_ref, inject_summary)

    def _manual_one(self, entry: ShotEntry, cred: CredentialState,
                    persistent: bool = True) -> ShotRuntime:
        """人工镜：开窗 + 播旁白 + 计时录屏，画面由人按节奏操作。

        有角色档案（平台/租户/教师/学生）时走真实录屏；公共合成镜没有对应页面，
        只播旁白做节奏演练，不产出视频。
        """
        runtime = ShotRuntime(entry=entry)
        self.q.put({"kind": "shot_status", "shot": entry.shot, "status": ShotStatus.RUNNING.value})
        if not cred.url.startswith(("http://", "https://")):
            return self._emit_fail(runtime, FailStage.PRECHECK, TEXT["ERR_URL"])

        try:
            raw = load_raw_shot(entry.shot)
        except Exception as exc:
            return self._emit_fail(runtime, FailStage.PRECHECK, f"动作表不可解析：{exc}")
        target = float(raw.get("targetSeconds") or entry.target_seconds or 12.0)
        narration = cfg.SHOT_ROOT.parent / "音频" / f"{entry.shot}.wav"
        # 旁白提词：把这一镜的旁白拆成带时间点的短句，录制时逐条播报
        cues: list[tuple[float, str]] = []
        try:
            d = detail(entry, cred.url, self._roles)
            cues = build_manual_cues(
                d.narration, d.srt_lines,
                (d.srt_from or 0.0) - (d.srt_offset or 0.0),
                float(d.narration_seconds or d.read_seconds or 0.0), target,
            )
        except Exception:
            cues = []
        self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                    "text": TEXT["STAGE_MANUAL_PREPARE"].format(sec=target)})
        if cues:
            self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                        "text": TEXT["STAGE_MANUAL_CUES"].format(n=len(cues))})

        can_record = entry.role != "shared" and entry.role in self._roles

        if not can_record:
            # 合成/公共镜：只演练节奏
            played = voice.play(str(narration) if narration.exists() else "")
            self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                        "text": TEXT["STAGE_MANUAL_PRACTICE"].format(sec=target)})
            started = time.monotonic()
            pending = list(cues)
            while time.monotonic() - started < target:
                elapsed = time.monotonic() - started
                while pending and elapsed >= pending[0][0]:
                    cue_at, cue_text = pending.pop(0)
                    self.q.put({"kind": "stage", "shot": entry.shot,
                                "elapsed": round(elapsed, 1),
                                "text": TEXT["STAGE_MANUAL_CUE"].format(sec=cue_at, text=cue_text)})
                time.sleep(0.2)
            voice.stop()
            runtime.status = ShotStatus.PRACTICED
            runtime.duration = round(time.monotonic() - started, 2)
            self.q.put({"kind": "result", "shot": entry.shot, "role": entry.role, "ok": True,
                        "target": target, "duration": runtime.duration, "delta": 0.0,
                        "tolerance": 0.0, "over": False, "video": "", "log": "", "evidence": "",
                        "practice": True, "narration": played})
            return runtime

        profile = self._roles.get(entry.role)
        entry_name = (raw.get("entry") or getattr(profile, "entry", "") or "").strip()
        try:
            entry_url = resolve_entry_url(entry_name, base_url=cred.url)
        except Exception:
            entry_url = cred.url
        run_cfg = dict(raw)
        run_cfg.update({
            "shot": entry.shot,
            "targetSeconds": target,
            "manualMode": True,
            "session": entry.role,     # 有会话就复用；没有则开登录页等人手动登录
            "frameTimes": [1.0, round(target / 2, 1), max(1.0, round(target - 0.5, 1))],
            "timeline": [{"at": 0.0, "until": target, "action": "hold",
                          "label": "人工操作窗口（旁白同步播放）"}],
        })
        params = {
            "url": cred.url,
            "account": cred.account,
            "password": cred.password,
            "tenantCode": cred.tenant_code,
            "checkOnly": False,
            "screens": cfg.pick_screens(),
            "role": entry.role,
            "entryUrl": entry_url,
            "narrationWav": str(narration) if narration.exists() else "",
            "manualCues": cues,
        }
        self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                    "text": TEXT["STAGE_MANUAL_PLAY"].format(sec=target)})
        sink = ConsoleSink(self.q, entry.shot)
        try:
            if persistent:
                # [免登录] 人工镜同样复用常驻窗口：旧的 record() 会独立开一个
                # new_context 并读 state/sessions/<role>.json，那份会话可能早已过期，
                # 而人工镜分支又不做登录态判断，结果就是录到登录界面还判“通过”。
                # 把 run_cfg/params 传给 record_shot，共用 persistent profile 的登录态。
                try:
                    outcome = self._run(self.window.record_shot(
                        entry, cred, cfg.pick_screens(), sink.post,
                        raw_override=run_cfg, params_override=params))
                except LiveWindowError as exc:
                    self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                                "text": f"常驻窗口不可用，人工镜回退逐镜录制：{exc}"})
                    outcome = self._run(record(run_cfg, params, sink))
            else:
                outcome = self._run(record(run_cfg, params, sink))
        except Exception as exc:
            return self._emit_fail(runtime, FailStage.RECORD, f"{type(exc).__name__}: {exc}")
        return self._apply_outcome(runtime, entry, outcome, run_cfg, None, None)

    def _apply_outcome(self, runtime: ShotRuntime, entry: ShotEntry, outcome: dict,
                       raw: dict, inject_ref: str | None,
                       inject_summary: dict | None) -> ShotRuntime:
        """录制/切段结果统一判定与事件（单镜与连续窗口共用）。"""
        ok = bool(outcome.get("ok"))
        runtime.attempts += 1
        runtime.video = outcome.get("video", "") or outcome.get("session", "") or ""
        runtime.log = outcome.get("log", "") or ""
        runtime.frames = list(outcome.get("frames") or [])
        runtime.inject_ref = inject_ref

        checks = outcome.get("checks") or {}
        duration = None if entry.is_login else checks.get("duration")
        target = None if entry.is_login else float(raw.get("targetSeconds", 0.0) or 0.0)
        delta = None if duration is None else round(float(duration) - target, 3)
        # [FR-C13.1 / NFR-C05.2] 容差来自环境档案，禁止硬编码
        tolerance = float(config_loader.load_environment().tolerances.get("durationSeconds", 0.4))
        over = delta is not None and abs(delta) > tolerance
        evidence = cfg.DIR_SHOT / f"{entry.shot}_error.png"
        evidence_text = str(evidence) if evidence.exists() else ""

        runtime.target, runtime.duration, runtime.delta = target, duration, delta

        if ok and not over:
            runtime.status = ShotStatus.PASSED
            self.q.put({"kind": "result", "shot": entry.shot, "role": entry.role, "ok": True,
                        "target": target, "duration": duration, "delta": delta,
                        "tolerance": tolerance, "over": False,
                        "video": runtime.video, "log": runtime.log, "evidence": ""})
            shown = ShotStatus.PASSED.value
        elif ok and over:
            runtime.status = ShotStatus.FAILED
            runtime.fail_stage = FailStage.POST
            runtime.reason = TEXT["ARIA_OVER"].format(delta=delta, tol=tolerance)
            self.q.put({"kind": "result", "shot": entry.shot, "role": entry.role, "ok": False,
                        "target": target, "duration": duration, "delta": delta,
                        "tolerance": tolerance, "over": True,
                        "video": runtime.video, "log": runtime.log,
                        "evidence": evidence_text,
                        "failStage": FailStage.POST.value, "error": runtime.reason})
            shown = "失败（后处理失败）"
        else:
            runtime.status = ShotStatus.FAILED
            runtime.fail_stage = FailStage.RECORD
            runtime.reason = outcome.get("error") or "录制未通过验收"
            self.q.put({"kind": "result", "shot": entry.shot, "role": entry.role, "ok": False,
                        "target": target, "duration": duration, "delta": delta,
                        "tolerance": tolerance, "over": False,
                        "failStage": FailStage.RECORD.value, "error": runtime.reason,
                        "video": "", "log": runtime.log, "evidence": evidence_text})
            shown = "失败（录制失败）"

        _annotate_log(runtime.log, runtime.fail_stage, runtime.reason, inject_ref, inject_summary)
        self.q.put({"kind": "shot_status", "shot": entry.shot,
                    "status": shown, "reason": runtime.reason})
        return runtime

    def _inject(self, entry: ShotEntry, cred: CredentialState, template,
                values: dict, confirmed: bool = True) -> None:
        self.q.put({"kind": "stage", "shot": entry.shot,
                    "text": f"注入：{template.name}", "elapsed": 0.0})
        result = execute(template, values, cred, entry.shot, confirmed=confirmed)
        self.q.put({"kind": "inject_result", "shot": entry.shot, **result.__dict__})

    # ---------------- 顺序 ----------------
    def _live_enabled(self, entries: list[ShotEntry]) -> bool:
        """连续窗口模式：一次启动一个 Edge 窗口，录完整组再按区间切段。"""
        if not getattr(cfg, "LIVE_WINDOW", True):
            return False
        return sum(1 for e in entries if not e.is_manual and not e.is_login) >= 2

    def _live_group(self, entries: list[ShotEntry], cred: CredentialState, policy: str,
                    skip_passed: bool, inject_map: dict) -> bool:
        """返回 True 表示已在连续窗口内处理完；False 表示未能启动、调用方回退逐镜。"""
        try:
            self._run(self._live_run(entries, cred, policy, skip_passed, inject_map))
            return True
        except _LiveStartError as exc:
            self.q.put({"kind": "stage", "shot": entries[0].shot, "elapsed": 0.0,
                        "text": f"连续窗口启动失败，回退逐镜模式：{exc}"})
            return False
        except Exception as exc:
            self.q.put({"kind": "stage", "shot": entries[0].shot, "elapsed": 0.0,
                        "text": f"连续窗口中断：{type(exc).__name__}: {exc}"})
            self.q.put({"kind": "summary", **RunSummary(
                passed=0, failed=0, cancelled=0, notrun=0, total_ms=0,
                fail_list=[], note="连续窗口中断，请改用单镜或逐镜重录").__dict__})
            return True

    @staticmethod
    async def _login_present(page) -> bool:
        """登录页是否已在 DOM（比可见性判断更早、更稳）。"""
        try:
            return await page.locator("#login-form").count() > 0
        except Exception:
            return False

    async def _live_run(self, entries: list[ShotEntry], cred: CredentialState, policy: str,
                        skip_passed: bool, inject_map: dict) -> None:
        from playwright.async_api import async_playwright

        from ..legacy_runner import (
            _launch_args, _launch_browser, ensure_duration, extract_frames, fill_login,
            mask_account_value, now_iso, persist_state, resolve_entry_url,
            run_timeline, session_file, strip_credentials, transcode, write_log,
        )

        self.stop_event.clear()
        started = time.monotonic()
        screens = cfg.pick_screens()
        view_w, view_h = cfg.record_size(screens)
        role = next((e.role for e in entries if not e.is_manual), entries[0].role)
        state_path = session_file(role) if (role != "guest" and role in self._roles) else None
        video_dir = cfg.DIR_RAW / f"live_{role}"
        video_dir.mkdir(parents=True, exist_ok=True)

        passed = failed = cancelled = notrun = skipped = 0
        fails: list[tuple[str, str]] = []
        plans: list[dict] = []

        async with async_playwright() as pw:
            try:
                browser = await _launch_browser(pw, _launch_args(screens),
                                                headless=bool(getattr(cfg, "LIVE_HEADLESS", False)))
            except Exception as exc:
                raise _LiveStartError(f"{type(exc).__name__}: {exc}") from exc

            ctx_args = {
                "viewport": {"width": view_w, "height": view_h},
                "device_scale_factor": 1,
                "ignore_https_errors": True,
                "locale": "zh-CN",
                "timezone_id": "Asia/Shanghai",
                "record_video_dir": str(video_dir),
                "record_video_size": {"width": view_w, "height": view_h},
            }
            if state_path is not None and state_path.exists():
                ctx_args["storage_state"] = str(state_path)
            context = await browser.new_context(**ctx_args)
            page = await context.new_page()
            await page.add_init_script(path=str(cfg.BASE_DIR / "overlay.js"))
            video_start = time.monotonic()

            for index, entry in enumerate(entries, 1):
                if entry.is_manual:
                    entry.status = ShotStatus.SKIPPED
                    self.q.put({"kind": "shot_status", "shot": entry.shot,
                                "status": TEXT["STATUS_SKIP_MANUAL"]})
                    skipped += 1
                    continue
                if entry.is_login:                 # 登录类型不录制：只录每组 S01 的登录界面
                    entry.status = ShotStatus.SKIPPED
                    self.q.put({"kind": "shot_status", "shot": entry.shot,
                                "status": TEXT["STATUS_SKIP_LOGIN"]})
                    skipped += 1
                    continue
                if self.stop_event.is_set():
                    entry.status = ShotStatus.CANCELLED
                    self.q.put({"kind": "shot_status", "shot": entry.shot,
                                "status": ShotStatus.CANCELLED.value})
                    cancelled += 1
                    continue
                if skip_passed and entry.status is ShotStatus.PASSED:
                    self.q.put({"kind": "shot_status", "shot": entry.shot,
                                "status": ShotStatus.SKIPPED.value})
                    continue

                self.q.put({"kind": "stage", "shot": entry.shot, "index": index,
                            "total": len(entries), "elapsed": 0.0,
                            "text": f"第 {index}/{len(entries)} 镜 {entry.shot}（同一窗口）"})
                runtime = ShotRuntime(entry=entry)
                self.q.put({"kind": "shot_status", "shot": entry.shot,
                            "status": ShotStatus.RUNNING.value})

                fail = self._precheck(entry, cred, self._roles[entry.role])
                if fail:
                    self._emit_fail(runtime, FailStage.PRECHECK, fail[1])
                    entry.status = runtime.status
                    failed += 1
                    fails.append((entry.shot, reason))
                    if policy == "失败即停":
                        rest = entries[index:]
                        for item in rest:
                            item.status = ShotStatus.CANCELLED
                            self.q.put({"kind": "shot_status", "shot": item.shot,
                                        "status": ShotStatus.CANCELLED.value})
                        notrun += len(rest)
                        break
                    continue

                raw = load_raw_shot(entry.shot)
                inject_ref: str | None = None
                inject_summary: dict | None = None
                task = inject_map.get(entry.shot)
                if task:
                    self.q.put({"kind": "stage", "shot": entry.shot,
                                "text": "注入测试数据…", "elapsed": 0.0})
                    # 注入自带无头浏览器，放到线程里跑，避免和本窗口的事件循环打架
                    result = await asyncio.to_thread(
                        execute, task["template"], task["values"], cred, entry.shot,
                        task.get("confirmed", True),
                    )
                    self.q.put({"kind": "inject_result", "shot": entry.shot, **result.__dict__})
                    if not result.ok and not task.get("ignore_failure", False):
                        self._emit_fail(runtime, FailStage.INJECT, result.error or "注入失败")
                        entry.status = runtime.status
                        failed += 1
                        fails.append((entry.shot, runtime.reason or "注入失败"))
                        if policy == "失败即停":
                            rest = entries[index:]
                            for item in rest:
                                item.status = ShotStatus.CANCELLED
                                self.q.put({"kind": "shot_status", "shot": item.shot,
                                            "status": ShotStatus.CANCELLED.value})
                            notrun += len(rest)
                            break
                        continue
                    inject_ref = result.log_path
                    inject_summary = {
                        "template": result.template,
                        "params": result.masked_params,
                        "ok": result.ok,
                        "affectedRows": result.affected_rows,
                        "httpStatus": result.http_status,
                    }

                sink = ConsoleSink(self.q, entry.shot)
                checks: dict = {"viewport": f"{view_w}x{view_h}", "continuousWindow": True}
                try:
                    try:
                        entry_url = resolve_entry_url(raw.get("entry") or "", base_url=cred.url)
                    except Exception:
                        entry_url = cred.url
                    await page.goto(entry_url, wait_until="domcontentloaded", timeout=60000)
                    try:
                        await page.wait_for_load_state("load", timeout=20000)
                    except Exception:
                        pass
                    # 不做登录态前置判断：默认页面已在登录完成状态。
                    # 只有真被踢回登录页、且填了账号口令时，静默续登一次后重进入口。
                    if await self._login_present(page) and not raw.get("noRelogin"):
                        if cred.account and cred.password:
                            self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                                        "text": "页面在登录页，静默续登一次…"})
                            await fill_login(page, entry.role, cred.account,
                                             cred.password, cred.tenant_code)
                            checks["sessionRelogin"] = True
                            await page.goto(entry_url, wait_until="domcontentloaded",
                                            timeout=60000)
                        else:
                            self.q.put({"kind": "stage", "shot": entry.shot, "elapsed": 0.0,
                                        "text": "页面在登录页且无凭证，按“已登录”约定继续"})
                    ready = raw.get("readySelector")
                    if ready:
                        await page.wait_for_selector(ready, state="attached", timeout=20000)
                    try:
                        await page.evaluate("() => (document.fonts ? document.fonts.ready : true)")
                    except Exception:
                        pass
                    await asyncio.sleep(0.6)
                    try:
                        # overlay 在页面脚本前就渲染了角标，这里把镜号改成当前镜
                        await page.evaluate(
                            "(id) => { window.__SHOT_ID__ = id;"
                            " const b = document.getElementById('__shot_badge');"
                            " if (b) b.textContent = id; }",
                            entry.shot,
                        )
                    except Exception:
                        pass

                    narration = cfg.SHOT_ROOT.parent / "音频" / f"{entry.shot}.wav"
                    shot_params = {
                        "url": cred.url, "account": cred.account,
                        "password": cred.password, "tenantCode": cred.tenant_code,
                        "role": entry.role, "entryUrl": entry_url,
                        "narrationWav": str(narration) if narration.exists() else "",
                    }
                    t0, final_target, steps, error = await run_timeline(
                        page, raw, shot_params, checks, sink.post, shot=entry.shot)
                    plans.append({
                        "entry": entry, "runtime": runtime, "raw": raw, "checks": checks,
                        "steps": steps, "error": error, "inject_ref": inject_ref,
                        "inject_summary": inject_summary,
                        "start": max(0.0, t0 - video_start), "target": final_target,
                    })
                    if error and policy == "失败即停":
                        rest = entries[index:]
                        for item in rest:
                            item.status = ShotStatus.CANCELLED
                            self.q.put({"kind": "shot_status", "shot": item.shot,
                                        "status": ShotStatus.CANCELLED.value})
                        notrun += len(rest)
                        break
                except Exception as exc:
                    self._emit_fail(runtime, FailStage.RECORD,
                                    f"{type(exc).__name__}: {exc}")
                    entry.status = runtime.status
                    failed += 1
                    fails.append((entry.shot, runtime.reason or "录制失败"))
                    if policy == "失败即停":
                        rest = entries[index:]
                        for item in rest:
                            item.status = ShotStatus.CANCELLED
                            self.q.put({"kind": "shot_status", "shot": item.shot,
                                        "status": ShotStatus.CANCELLED.value})
                        notrun += len(rest)
                        break

            # 收尾：仍在工作台才回写会话（避免把失效/登录页状态覆盖进凭据文件），不退出登录
            state_saved = False
            if state_path is not None and not await self._login_present(page):
                state_saved = await persist_state(context, state_path)
            video_obj = page.video
            try:
                await context.close()
            finally:
                await browser.close()
            raw_video = ""
            if video_obj is not None:
                try:
                    raw_video = await video_obj.path()
                except Exception:
                    raw_video = ""

        raw_path: Path | None = Path(raw_video) if raw_video else None

        for plan in plans:
            entry = plan["entry"]
            runtime = plan["runtime"]
            checks = plan["checks"]
            checks["sessionSaved"] = state_saved
            if raw_path is None or not raw_path.exists():
                self._emit_fail(runtime, FailStage.RECORD, "未生成录制文件")
                entry.status = runtime.status
                failed += 1
                fails.append((entry.shot, "未生成录制文件"))
                continue
            output = cfg.DIR_OUT / f"{entry.shot}.mp4"
            try:
                transcode(raw_path, plan["start"], plan["target"], output)
                duration = ensure_duration(output, plan["target"])
                frames = extract_frames(
                    output, entry.shot,
                    [float(x) for x in plan["raw"].get("frameTimes", [1.0, 8.0, 13.5])],
                )
            except Exception as exc:
                self._emit_fail(runtime, FailStage.POST, f"{type(exc).__name__}: {exc}")
                entry.status = runtime.status
                failed += 1
                fails.append((entry.shot, runtime.reason or "切段失败"))
                continue

            checks["duration"] = duration
            checks["offsetSeconds"] = round(plan["start"], 3)
            checks.setdefault("redirectOk", False)
            checks.setdefault("linkage", False)
            expect_redirect = any(item.get("action") == "waitUrl" for item in plan["raw"]["timeline"])
            expect_linkage = any(item.get("action") == "assertReadonly" for item in plan["raw"]["timeline"])
            target = float(plan["raw"].get("targetSeconds", 0.0) or 0.0)
            # 时长容差由 _apply_outcome 按环境档案统一判，这里只管时间轴/断言是否通过
            ok = plan["error"] is None
            if expect_redirect:
                ok = ok and bool(checks.get("redirectOk"))
            if expect_linkage:
                ok = ok and bool(checks.get("linkage"))

            log_payload = {
                "shot": entry.shot, "role": entry.role, "title": plan["raw"].get("title", ""),
                "startedAt": now_iso(), "url": strip_credentials(cred.url),
                "account": mask_account_value(cred.account), "targetSeconds": target,
                "actualTargetSeconds": round(plan["target"], 3),
                "durationSeconds": duration, "videoRaw": str(raw_path),
                "videoOut": str(output), "frames": frames,
                "viewport": f"{view_w}x{view_h}", "fps": cfg.FPS,
                "offsetSeconds": round(plan["start"], 3), "screens": screens,
                "steps": plan["steps"], "checks": checks,
                "ok": ok, "error": plan["error"], "mode": "continuous-window",
            }
            log_path = write_log(log_payload, entry.shot)
            outcome = {
                "ok": ok, "video": str(output), "log": str(log_path),
                "frames": frames, "checks": checks, "error": plan["error"],
            }
            runtime = self._apply_outcome(runtime, entry, outcome, plan["raw"],
                                          plan["inject_ref"], plan["inject_summary"])
            entry.status = runtime.status
            if runtime.status is ShotStatus.PASSED:
                passed += 1
            else:
                failed += 1
                fails.append((entry.shot, runtime.reason or "未通过"))

        note = "同一 Edge 窗口连续录制，每镜按区间切段；录完不退出登录"
        if not plans and not fails:
            note = "整组无可自动录制的镜头"
        summary = RunSummary(
            passed=passed, failed=failed, cancelled=cancelled, notrun=notrun,
            total_ms=int((time.monotonic() - started) * 1000),
            fail_list=fails, note=note, skipped=skipped,
        )
        self.q.put({"kind": "summary", **summary.__dict__})

    def _record_group(self, entries: list[ShotEntry], cred: CredentialState, policy: str,
                      skip_passed: bool, inject_map: dict, persistent: bool = True) -> None:
        # [方案A 常驻窗口] 不再走旧的 _live_group（那套每组 launch/close 一个窗口）。
        # 逐镜调 _record_one，后者已在常驻窗口里执行：整组共用一个 Edge 与一份登录态，
        # 镜头间只开关 page，不登录、不退出。策略/跳过/汇总口径完全沿用下面这套。
        self.stop_event.clear()
        started = time.monotonic()
        passed = failed = cancelled = notrun = skipped = 0
        fails: list[tuple[str, str]] = []
        note = ""
        if len(entries) == 1 and entries[0].is_login:      # [FR-C06.10]
            note = TEXT["NO_BUSINESS_SHOT"]
        if entries and all(e.is_manual for e in entries):
            note = TEXT["GROUP_ONLY_MANUAL"]

        for index, entry in enumerate(entries, 1):
            if entry.is_manual:                 # 人工/合成镜只留清单，不阻断其余镜头
                entry.status = ShotStatus.SKIPPED
                self.q.put({"kind": "shot_status", "shot": entry.shot,
                            "status": TEXT["STATUS_SKIP_MANUAL"]})
                skipped += 1
                continue
            if entry.is_login:                  # 登录类型不录制
                entry.status = ShotStatus.SKIPPED
                self.q.put({"kind": "shot_status", "shot": entry.shot,
                            "status": TEXT["STATUS_SKIP_LOGIN"]})
                skipped += 1
                continue
            if self.stop_event.is_set():
                cancelled += 1
                entry.status = ShotStatus.CANCELLED
                self.q.put({"kind": "shot_status", "shot": entry.shot,
                            "status": ShotStatus.CANCELLED.value})
                continue
            if skip_passed and entry.status is ShotStatus.PASSED:
                self.q.put({"kind": "shot_status", "shot": entry.shot,
                            "status": ShotStatus.SKIPPED.value})
                continue
            self.q.put({"kind": "stage", "shot": entry.shot, "index": index,
                        "total": len(entries), "elapsed": 0.0,
                        "text": f"第 {index}/{len(entries)} 镜 {entry.shot}"})
            runtime = self._record_one(entry, cred, inject_map.get(entry.shot), persistent)
            entry.status = runtime.status
            if runtime.status is ShotStatus.PASSED:
                passed += 1
                continue

            failed += 1
            fails.append((entry.shot, runtime.reason or "未通过"))
            if policy == "失败即停":
                rest = [x for x in entries[index:]]
                for item in rest:
                    item.status = ShotStatus.CANCELLED
                    self.q.put({"kind": "shot_status", "shot": item.shot,
                                "status": ShotStatus.CANCELLED.value})
                notrun += len(rest)                         # [P6] 未执行
                break

        summary = RunSummary(passed=passed, failed=failed, cancelled=cancelled,
                             notrun=notrun, total_ms=int((time.monotonic() - started) * 1000),
                             fail_list=fails, note=note, skipped=skipped)
        self.q.put({"kind": "summary", **summary.__dict__})

    def _emit_fail(self, runtime: ShotRuntime, stage: FailStage, reason: str) -> ShotRuntime:
        runtime.status, runtime.fail_stage, runtime.reason = ShotStatus.FAILED, stage, reason
        evidence = cfg.DIR_SHOT / f"{runtime.entry.shot}_error.png"
        # [FR-C05.1 / FR-C07.5] 前置/注入失败也必须落清单状态，否则行会一直停在“录制中”
        self.q.put({"kind": "shot_status", "shot": runtime.entry.shot,
                    "status": fail_text(stage), "reason": reason})
        self.q.put({"kind": "result", "shot": runtime.entry.shot, "role": runtime.entry.role,
                    "ok": False, "failStage": stage.value, "error": reason,
                    "evidence": str(evidence) if evidence.exists() else ""})
        return runtime


# [FR-C11.4 / P10] 内核日志本身没有失败阶段，这里补写，供排障人一眼定位
def _annotate_log(log_path: str, stage: FailStage | None, reason: str,
                  inject_ref: str | None, inject_summary: dict | None = None) -> None:
    if not log_path:
        return
    path = Path(log_path)
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    data["failStage"] = stage.value if stage else None
    data["failReason"] = reason or ""
    data["injectRef"] = inject_ref
    data["injected"] = inject_ref is not None
    data["injectNote"] = "" if inject_ref else "本次未注入"       # [FR-C15.2]
    if inject_summary:
        data["inject"] = inject_summary
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
