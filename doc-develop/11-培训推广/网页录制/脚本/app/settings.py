# -*- coding: utf-8 -*-
"""目录、屏幕、视口与全局录制参数（承接原 config.py 的职责）。"""
from __future__ import annotations

import ctypes
import json
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SHOT_ROOT = BASE_DIR.parent
DIR_RAW = SHOT_ROOT / "原始"
DIR_OUT = SHOT_ROOT / "成品"
DIR_LOG = SHOT_ROOT / "日志"
DIR_SHOT = SHOT_ROOT / "截图"
DIR_TIMELINE = SHOT_ROOT / "镜头轴"
DIR_ACTION = BASE_DIR / "actions"
DIR_CONFIG = BASE_DIR / "config"
DIR_SELECTORS = BASE_DIR / "selectors"
DIR_EPISODES = BASE_DIR / "episodes"
DIR_STATE = BASE_DIR / "state"
DIR_TESTS = BASE_DIR / "tests"
DIR_INJECT = BASE_DIR / "注入模板"
DIR_INJECT_LOG = DIR_LOG / "注入"
LOCAL_CONF = BASE_DIR / "config.local.json"

VIEWPORT_W = 1920
VIEWPORT_H = 1080
FPS = 25
CRF = 20
FONT = "Microsoft YaHei"
# 顺序录制默认只开一个 Edge 窗口：整组连续录、组末按镜区间切段（False 则逐镜开关窗口）
LIVE_WINDOW = True
# 连续窗口默认开可见窗口（录制时能看过程）；自动化冒烟可置 True 走无头
LIVE_HEADLESS = False
# 开录即播该镜 wav 旁白（仅 Windows 用 winsound 外放；关掉则全程静默录制）
NARRATION = True

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


@dataclass(frozen=True)
class Settings:
    """运行设置快照（不可变）。"""

    base_dir: Path = BASE_DIR
    shot_root: Path = SHOT_ROOT
    viewport_w: int = VIEWPORT_W
    viewport_h: int = VIEWPORT_H
    fps: int = FPS
    crf: int = CRF
    font: str = FONT


DEFAULT_SETTINGS = Settings()


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def list_monitors() -> list[dict]:
    monitors: list[dict] = []
    user32 = ctypes.windll.user32
    proc_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM
    )

    def _cb(hmon, hdc, lprc, data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r, w = info.rcMonitor, info.rcWork
            monitors.append(
                {
                    "left": r.left,
                    "top": r.top,
                    "right": r.right,
                    "bottom": r.bottom,
                    "work": [w.left, w.top, w.right, w.bottom],
                    "primary": bool(info.dwFlags & 1),
                    "width": r.right - r.left,
                    "height": r.bottom - r.top,
                }
            )
        return 1

    user32.EnumDisplayMonitors(None, None, proc_type(_cb), 0)
    monitors.sort(key=lambda m: (m["left"], m["top"]))
    return monitors


def pick_screens() -> dict:
    monitors = list_monitors()
    if not monitors:
        return {
            "monitors": [],
            "prompt": (40, 40, 520, 420),
            "browser": (0, 0, VIEWPORT_W, VIEWPORT_H),
        }
    if len(monitors) == 1:
        m = monitors[0]
        prompt = (m["work"][0] + 32, m["work"][1] + 32, 520, 420)
        browser = (m["left"], m["top"], m["width"], m["height"])
    else:
        left, right = monitors[0], monitors[-1]
        prompt = (left["work"][0] + 48, left["work"][1] + 48, 560, 460)
        browser = (right["left"], right["top"], right["width"], right["height"])
    return {"monitors": monitors, "prompt": prompt, "browser": browser}


def record_size(screens: dict) -> tuple[int, int]:
    b = screens["browser"]
    w = min(VIEWPORT_W, int(b[2]))
    h = min(VIEWPORT_H, int(b[3]))
    return w - (w % 2), h - (h % 2)


def ensure_dirs() -> None:
    for d in (DIR_RAW, DIR_OUT, DIR_LOG, DIR_SHOT, DIR_ACTION):
        d.mkdir(parents=True, exist_ok=True)


def load_local() -> dict:
    if not LOCAL_CONF.exists():
        return {}
    try:
        return json.loads(LOCAL_CONF.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_local(data: dict) -> None:
    safe = {"url": data.get("url", ""), "account": data.get("account", "")}
    LOCAL_CONF.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")