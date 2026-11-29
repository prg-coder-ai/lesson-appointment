# -*- coding: utf-8 -*-
"""交互式录制控制台（模块化入口）。

不在此处 import ui：tkinter 只在真正启动窗口时才需要，缺 GUI 环境也能编译/导入。
"""
from __future__ import annotations

__all__ = ["ConsoleApp", "Worker", "run_console"]


def run_console(argv: list[str] | None = None) -> int:
    try:
        from .ui import ConsoleApp
    except Exception as exc:      # 无 GUI 环境（服务器/无 tkinter）时给出可读提示而非堆栈
        print(f"无法启动交互式控制台（{type(exc).__name__}: {exc}）")
        print("请在带桌面的 Windows 环境运行；批量录制仍可用 --roles/--shot 走命令行链路。")
        return 3

    return ConsoleApp(argv=list(argv or [])).run()
