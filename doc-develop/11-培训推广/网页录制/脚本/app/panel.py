# -*- coding: utf-8 -*-
"""Tk 图形控制台（从原 record.py 迁移，保留原交互）。"""
from __future__ import annotations

import queue
import time
import tkinter as tk

from .settings import FONT


class Panel:
    def __init__(self, rect: tuple[int, int, int, int], shot: str, title: str):
        self.shot = shot
        self.queue: queue.Queue = queue.Queue()
        self.result: dict | None = None
        self.closed = False
        self.auto_close_on_done = False
        self.t_start: float | None = None
        self.root = tk.Tk()
        x, y, w, h = rect
        self.root.title(title)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#0f172a")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.body = tk.Frame(self.root, bg="#0f172a")
        self.body.pack(fill="both", expand=True, padx=18, pady=16)
        self.step_label: tk.Label | None = None
        self.timer_label: tk.Label | None = None
        self.root.after(80, self._poll)

    def _on_close(self) -> None:
        self.closed = True
        self.root.destroy()

    def _clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

    def _label(self, text: str, size: int, color: str, bold: bool = False, wrap: int = 480) -> tk.Label:
        label = tk.Label(
            self.body,
            text=text,
            fg=color,
            bg="#0f172a",
            font=(FONT, size, "bold" if bold else "normal"),
            wraplength=wrap,
            justify="left",
            anchor="w",
        )
        label.pack(fill="x", pady=(0, 8))
        return label

    def show_form(
        self,
        defaults: dict,
        *,
        role_label: str = "平台管理员",
        need_tenant: bool = False,
    ) -> None:
        self._clear()
        self._label(f"{self.shot} 自动录制", 16, "#e2e8f0", True)
        self._label(f"录制角色：{role_label}", 11, "#38bdf8", True)
        self._label("浏览器将打开在右侧屏幕，本窗口保留在左侧。录制期间请勿操作键鼠。", 10, "#94a3b8")

        def row(title: str, value: str, secret: bool = False) -> tk.StringVar:
            tk.Label(self.body, text=title, fg="#cbd5e1", bg="#0f172a", font=(FONT, 10), anchor="w").pack(
                fill="x", pady=(6, 2)
            )
            var = tk.StringVar(value=value)
            entry = tk.Entry(
                self.body,
                textvariable=var,
                show="*" if secret else "",
                bg="#1e293b",
                fg="#f8fafc",
                insertbackground="#f8fafc",
                relief="flat",
                font=(FONT, 10),
            )
            entry.pack(fill="x", ipady=4)
            return var

        self.var_url = row("远端登录页地址", defaults.get("url", ""))
        self.var_account = row(f"{role_label}账号", defaults.get("account", ""))
        self.var_password = row("密码", "", secret=True)
        self.var_tenant = row("租户编码", defaults.get("tenantCode", "")) if need_tenant else None
        self.role_label = role_label
        self.need_tenant = need_tenant
        self.form_tip = tk.Label(
            self.body,
            text="密码只用于本次自动填写，不写入日志与本地配置。",
            fg="#64748b",
            bg="#0f172a",
            font=(FONT, 9),
            anchor="w",
            justify="left",
            wraplength=480,
        )
        self.form_tip.pack(fill="x", pady=(8, 10))

        buttons = tk.Frame(self.body, bg="#0f172a")
        buttons.pack(fill="x")
        tk.Button(
            buttons,
            text="开始录制",
            command=lambda: self._submit(False),
            bg="#2563eb",
            fg="#ffffff",
            relief="flat",
            font=(FONT, 11, "bold"),
            padx=18,
            pady=6,
        ).pack(side="left")
        tk.Button(
            buttons,
            text="仅自检",
            command=lambda: self._submit(True),
            bg="#334155",
            fg="#e2e8f0",
            relief="flat",
            font=(FONT, 10),
            padx=14,
            pady=6,
        ).pack(side="left", padx=(10, 0))

    def _submit(self, check_only: bool) -> None:
        from .settings import save_local

        url = self.var_url.get().strip()
        account = self.var_account.get().strip()
        password = self.var_password.get()
        if not url.startswith(("http://", "https://")):
            self.form_tip.config(text="请填写完整的远端地址（以 http:// 或 https:// 开头）", fg="#f87171")
            return
        if not account or not password:
            self.form_tip.config(text="账号与密码不能为空", fg="#f87171")
            return
        tenant_code = ""
        if getattr(self, "need_tenant", False):
            tenant_code = (self.var_tenant.get() if self.var_tenant else "").strip()
            if not tenant_code:
                self.form_tip.config(text="租户端登录必须填写机构租户编码", fg="#f87171")
                return
        save_local({"url": url, "account": account})
        self.result = {
            "url": url,
            "account": account,
            "password": password,
            "tenantCode": tenant_code,
            "role": getattr(self, "role_label", "平台管理员"),
            "checkOnly": check_only,
        }
        self.show_progress(check_only)

    def show_progress(self, check_only: bool) -> None:
        self._clear()
        self._label(f"{self.shot} 自动录制", 16, "#e2e8f0", True)
        self.step_label = self._label("准备中…", 13, "#38bdf8", True)
        self.timer_label = self._label("0.0s", 28, "#f8fafc", True)
        self._label("录制期间请勿触碰键盘和鼠标。", 10, "#94a3b8")
        if check_only:
            self.step_label.config(text="自检模式：只检查页面与控件，不录制")

    def post(self, kind: str, **payload) -> None:
        self.queue.put((kind, payload))

    def _apply(self, kind: str, payload: dict) -> None:
        if kind == "begin":
            self.t_start = time.monotonic()
        elif kind == "step" and self.step_label is not None:
            self.step_label.config(text=payload.get("text", ""))
        elif kind == "done":
            result = payload.get("result") or {}
            ok = bool(result.get("ok"))
            self.step_label.config(text="完成：验收通过" if ok else "完成：存在未通过项", fg="#22c55e" if ok else "#f59e0b")
            detail = [
                f"视频：{result.get('video', '-')}",
                f"日志：{result.get('log', '-')}",
                f"时长：{result.get('checks', {}).get('duration', '-')}s",
                f"跳转：{result.get('checks', {}).get('redirectUrl', '-')}",
            ]
            if result.get("error"):
                detail.append(f"错误：{result['error']}")
            self._label("\n".join(detail), 9, "#cbd5e1")
            if self.auto_close_on_done:
                self.root.after(2500, self._on_close)
        elif kind == "fail":
            self.step_label.config(text="录制失败", fg="#f87171")
            self._label(payload.get("text", ""), 9, "#fca5a5")

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                self._apply(kind, payload)
        except queue.Empty:
            pass
        if self.t_start is not None and self.timer_label is not None:
            elapsed = time.monotonic() - self.t_start
            self.timer_label.config(text=f"{elapsed:4.1f}s")
        self.root.after(80, self._poll)

    def run(self) -> dict | None:
        self.root.mainloop()
        return self.result