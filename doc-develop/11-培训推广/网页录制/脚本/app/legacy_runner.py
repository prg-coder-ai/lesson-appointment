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
from datetime import datetime
from pathlib import Path

from . import settings as config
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
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error"]
    if offset > 0.05:
        cmd += ["-ss", f"{offset:.3f}"]
    cmd += [
        "-i", str(raw), "-t", f"{target:.3f}", "-r", str(config.FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", str(config.CRF),
        "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(out),
    ]
    run_ffmpeg(cmd)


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


async def execute_step(page, item: dict, params: dict, checks: dict) -> None:
    action = item["action"]
    if action in ("hold", "end"):
        return
    if action == "type":
        value = params.get(item.get("from", ""), "")
        locator = page.locator(item["selector"])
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
        locator = page.locator(item["selector"])
        box = await locator.bounding_box()
        if box:
            await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=25)
        return
    if action == "click":
        await page.locator(item["selector"]).click()
        return
    if action == "waitUrl":
        try:
            await page.wait_for_url(re.compile(item["pattern"]), timeout=int(item.get("timeout", 10000)))
            checks["redirectUrl"] = page.url
            checks["redirectOk"] = True
        except Exception:
            checks["redirectUrl"] = page.url
            checks["redirectOk"] = False
        return
    raise ValueError(f"未知动作：{action}")


async def record(cfg: dict, params: dict, panel: Panel | None) -> dict:
    screens = params["screens"]
    shot = cfg["shot"]
    target = float(cfg["targetSeconds"])
    timeline = cfg["timeline"]
    check_only = bool(params.get("checkOnly"))
    view_w, view_h = config.record_size(screens)
    bx, by, bw, bh = screens["browser"]

    def notify(kind: str, **payload) -> None:
        if panel is not None:
            panel.post(kind, **payload)

    config.ensure_dirs()
    launch_args = [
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

    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(channel="msedge", headless=False, args=launch_args)
        except Exception:
            edge = next((p for p in config.EDGE_CANDIDATES if Path(p).exists()), None)
            if edge is None:
                raise
            browser = await playwright.chromium.launch(executable_path=edge, headless=False, args=launch_args)

        context_args = {
            "viewport": {"width": view_w, "height": view_h},
            "device_scale_factor": 1,
            "ignore_https_errors": True,
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
        }
        if not check_only:
            context_args["record_video_dir"] = str(config.DIR_RAW)
            context_args["record_video_size"] = {"width": view_w, "height": view_h}
        context = await browser.new_context(**context_args)
        page = await context.new_page()
        await page.add_init_script(path=str(config.BASE_DIR / "overlay.js"))
        await page.add_init_script(f"window.__SHOT_ID__={json.dumps(shot)};")

        context_start = time.monotonic()
        notify("step", text="打开远端登录页…")
        await page.goto(params["url"], wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_selector("#login-form", state="visible", timeout=30000)
        try:
            await page.evaluate("() => (document.fonts ? document.fonts.ready : true)")
        except Exception:
            pass
        await asyncio.sleep(0.9)

        if check_only:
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

        t0 = time.monotonic()
        offset = max(0.0, t0 - context_start)
        notify("begin")
        steps: list[dict] = []
        checks: dict = {"viewport": f"{view_w}x{view_h}"}
        error: str | None = None
        try:
            for item in timeline:
                await wait_at(t0, float(item["at"]))
                label = item.get("label") or item["action"]
                notify("step", text=label)
                started = time.monotonic()
                await execute_step(page, item, params, checks)
                if item.get("until") is not None:
                    await wait_at(t0, float(item["until"]))
                steps.append({
                    "label": label,
                    "action": item["action"],
                    "at": round(float(item["at"]), 2),
                    "spent": round(time.monotonic() - started, 3),
                })
            await wait_at(t0, target)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            notify("step", text=f"录制出错：{error}")
            try:
                await page.screenshot(path=str(config.DIR_SHOT / f"{shot}_error.png"))
            except Exception:
                pass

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
                "shot": shot, "startedAt": now_iso(), "url": params["url"], "account": params["account"],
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
        transcode(raw_named, offset, target, output)
        duration = ensure_duration(output, target)

        notify("step", text="抽帧质检…")
        frame_times = [float(x) for x in cfg.get("frameTimes", [1.0, 8.0, 13.5])]
        frames = extract_frames(output, shot, frame_times)

        checks["duration"] = duration
        checks["offsetSeconds"] = round(offset, 3)
        checks["redirectOk"] = bool(checks.get("redirectOk"))
        checks["linkage"] = bool(checks.get("linkage"))
        duration_ok = duration is not None and abs(duration - target) <= 0.5
        ok = error is None and duration_ok and checks["linkage"]

        payload = {
            "shot": shot, "title": cfg.get("title", ""), "startedAt": now_iso(),
            "url": params["url"], "account": params["account"], "targetSeconds": target,
            "durationSeconds": duration, "videoRaw": str(raw_named), "videoOut": str(output),
            "frames": frames, "viewport": f"{view_w}x{view_h}", "fps": config.FPS,
            "offsetSeconds": round(offset, 3), "screens": screens, "steps": steps,
            "checks": checks, "ok": ok, "error": error,
        }
        log_path = write_log(payload, shot)
        notify("done", result={"ok": ok, "video": str(output), "log": str(log_path), "checks": checks, "error": error})
        return {"ok": ok, "video": str(output), "log": str(log_path), "frames": frames, "checks": checks, "error": error}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="单镜头自动录制（Edge + Playwright）")
    parser.add_argument("--shot", default="E02_S01")
    parser.add_argument("--url", default="")
    parser.add_argument("--account", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--no-panel", action="store_true")
    parser.add_argument("--check", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if async_playwright is None:
        print(f"缺少 playwright：{PLAYWRIGHT_IMPORT_ERROR}")
        return 3
    if imageio_ffmpeg is None and not args.check:
        print("缺少 imageio-ffmpeg")
        return 3

    config.ensure_dirs()
    screens = config.pick_screens()
    cfg = load_raw_shot(args.shot)

    if args.no_panel:
        if not (args.url and args.account and args.password):
            print("--no-panel 模式必须同时提供 --url/--account/--password")
            return 2
        params = {
            "url": args.url, "account": args.account, "password": args.password,
            "checkOnly": args.check, "screens": screens,
        }
        result = asyncio.run(record(cfg, params, None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    local = config.load_local()
    panel = Panel(screens["prompt"], args.shot, "自动录制控制台")
    if args.url and args.account and args.password:
        panel.result = {
            "url": args.url, "account": args.account, "password": args.password, "checkOnly": args.check,
        }
        panel.show_progress(args.check)
    else:
        panel.show_form(local)

    outcome: dict = {"code": 1}

    def worker() -> None:
        while panel.result is None and not panel.closed:
            time.sleep(0.1)
        if panel.closed or panel.result is None:
            return
        params = dict(panel.result)
        params["screens"] = screens
        try:
            result = asyncio.run(record(cfg, params, panel))
            outcome["code"] = 0 if result.get("ok") else 1
        except Exception as exc:
            panel.post("fail", text=f"{type(exc).__name__}: {exc}")
            outcome["code"] = 1

    threading.Thread(target=worker, daemon=True).start()
    panel.run()
    return outcome["code"]


if __name__ == "__main__":
    sys.exit(main())