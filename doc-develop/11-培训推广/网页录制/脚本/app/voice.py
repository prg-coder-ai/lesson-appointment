# -*- coding: utf-8 -*-
"""配音旁白播放：录制开始时异步播放该镜 wav，录制结束立即停止。

仅 Windows 有效（winsound）；其他平台静默降级，不影响录制主流程。
播放结果通过 last_error() 回传，交给录制链路写进 checks / 界面提示，
不再出现"没声音也不知道为什么"的情况。
"""
from __future__ import annotations

from pathlib import Path

_playing: str = ""
_last_error: str = ""


def play(path: Path | str | None) -> str:
    """异步播放，不阻塞时间轴；返回实际播放的路径，未播放返回空串。"""
    global _playing, _last_error
    _last_error = ""
    if not path:
        _last_error = "本镜未配置旁白"
        return ""
    p = Path(path)
    if not p.exists():
        _last_error = f"旁白文件不存在：{p}"
        return ""
    try:
        import winsound

        # 先停掉上一段，避免两镜旁白叠在一起
        winsound.PlaySound(None, 0)
        winsound.PlaySound(str(p), winsound.SND_FILENAME | winsound.SND_ASYNC)
    except Exception as exc:  # 无音频设备 / 文件不是 PCM wav 等
        _last_error = f"{type(exc).__name__}: {exc}"
        return ""
    _playing = str(p)
    return _playing


def stop() -> None:
    """停止当前播放（切镜/收尾时调用，避免上一镜旁白串到下一镜）。"""
    global _playing
    try:
        import winsound

        winsound.PlaySound(None, 0)
    except Exception:
        pass
    _playing = ""


def current() -> str:
    return _playing


def last_error() -> str:
    return _last_error
