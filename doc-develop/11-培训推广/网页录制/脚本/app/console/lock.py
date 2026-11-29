# -*- coding: utf-8 -*-
"""单实例锁、残留识别与浏览器残留探测（Windows）。

锁文件：state/console.lock，内容 {"pid": 1234}。
进程已消失的锁视为残留，启动时自动清理；存活的锁直接拒绝第二次启动。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
from pathlib import Path

from .. import settings

LOCK_FILE: Path = settings.DIR_STATE / "console.lock"
_KERNEL32 = ctypes.windll.kernel32
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    handle = _KERNEL32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    _KERNEL32.CloseHandle(handle)
    return True


def read_pid() -> int:
    if not LOCK_FILE.exists():
        return 0
    try:
        return int(json.loads(LOCK_FILE.read_text(encoding="utf-8")).get("pid", 0))
    except Exception:
        return 0


def acquire() -> tuple[Path | None, str, bool]:
    """返回 (锁文件, 错误信息, 是否曾清理残留)。"""
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    cleaned = False
    if LOCK_FILE.exists():
        pid = read_pid()
        if pid and pid != os.getpid() and _alive(pid):
            return None, f"已有实例在运行（PID {pid}）", False
        LOCK_FILE.unlink(missing_ok=True)
        cleaned = True
    LOCK_FILE.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    return LOCK_FILE, "", cleaned


def release(path: Path | None = None) -> None:
    target = path or LOCK_FILE
    try:
        target.unlink(missing_ok=True)
    except Exception:
        pass


def orphan_edge_count() -> int:
    """统计 msedge.exe 进程数，用于提示上次异常退出遗留。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq msedge.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=10,
        ).stdout or ""
    except Exception:
        return 0
    return sum(1 for line in out.splitlines() if "msedge.exe" in line.lower())
