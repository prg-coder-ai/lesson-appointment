# -*- coding: utf-8 -*-
"""唯一主窗口。全进程只创建一次 tk.Tk()，内容按分区放置，绝不重建根窗口。

分区：① 角色与凭证 ② 镜头清单 ③ 镜头详情 ④ 测试数据注入 ⑤ 结果区
底部：操作栏（录制 / 顺序录制 / 停止后续 / 进度 / 阶段文本）
"""
from __future__ import annotations

import queue
import re
import tkinter as tk
import time
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace

from .. import config_loader
from .. import settings as cfg
from . import catalog, inject, lock, progress
from .models import CredentialState, SHARED_LABEL, SHARED_ROLE, ShotEntry, TEXT
from ..legacy_runner import session_file
from .worker import Worker, build_manual_cues


class ConsoleApp:
    def __init__(self, argv: list[str] | None = None):
        self.argv = list(argv or [])
        self.q: queue.Queue = queue.Queue()
        self.cred_key = "platform_admin"
        self.cred = CredentialState(role=self.cred_key)
        self.catalog = None
        self.entries: list = []
        self.shot_iid: dict[str, str] = {}
        self.role_profiles = config_loader.load_roles()
        # [进度台账] 一次性扫全角色清单：既有日志回填历史完成情况，再补齐未录镜头。
        # 必须在 _reload_list（按当前角色重扫）之前做，否则台账只认得当前角色。
        all_catalog = catalog.scan(self.role_profiles)
        self.all_entries: list[ShotEntry] = all_catalog.entries
        # [进度台账] 变量名不能叫 self.progress：那是底部 ttk.Progressbar，
        # 在 _build_actions 里赋值，同名会被覆盖成控件导致台账方法全部失效。
        self.tracker = progress.ProgressStore()
        self.tracker.seed_from_logs(self.all_entries)
        self.tracker.sync_entries(self.all_entries)
        self.worker = Worker(self.q)
        self.lock_path: Path | None = None
        self.recording = False
        self.group_mode = False
        self.templates, self.bad_templates = [], []
        self.param_vars: dict[str, tk.StringVar] = {}
        self.last_inject: dict[str, dict] = {}
        self.last_result: dict[str, dict] = {}
        # [手动登录] 记录哪些角色已在可见窗口完成人工登录（按角色，避免串号）。
        # 只作界面提示；真正的“是否已登录”真相源是 worker 里 WindowSession.logged_roles，
        # 录制时由 ensure_login 直接放行，不依赖界面这份镜像。
        self.logged_roles: set[str] = set()
        self._closing = False

        # [FR-C01.2] 全进程唯一根窗口
        self.root = tk.Tk()
        self.root.title("培训演示视频 · 交互式录制控制台")
        self.root.geometry("1280x820+60+40")
        self.root.minsize(1100, 720)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build()
        self._apply_role_widgets()
        self._reload_list()
        self._reload_templates()
        if not self.argv:                                   # [P9]
            self.stage.config(text="已进入交互式控制台（带参调用仍走原命令行链路）")
            self.tip.config(text=TEXT["TIP_DEFAULT_ENTRY"] + "｜" + TEXT["TIP_LOGIN_FLOW"])
        self.root.after(120, self._pump)

    # ---------------- 构建 ----------------
    def _build(self) -> None:
        self._build_cred()
        middle = ttk.Frame(self.root)
        middle.pack(fill="both", expand=True, padx=10, pady=6)
        self._build_list(middle)
        right = ttk.Frame(middle)
        right.pack(side="left", fill="both", expand=True)
        self._build_detail(right)
        self._build_inject(right)
        self._build_results(right)
        self._build_actions()

    def _build_cred(self) -> None:
        box = ttk.LabelFrame(self.root, text="① 角色与凭证")
        box.pack(fill="x", padx=10, pady=(10, 0))
        grid = ttk.Frame(box)
        grid.pack(fill="x", padx=8, pady=6)

        ttk.Label(grid, text="角色").grid(row=0, column=0, sticky="w")
        self.var_role = tk.StringVar(value=self.role_profiles[self.cred_key].label)
        self.cb_role = ttk.Combobox(
            grid, textvariable=self.var_role, state="readonly", width=20,
            # 公共镜为虚拟角色（片头/合成类），不属于 roles.json 的登录角色
            values=[p.label for p in self.role_profiles.values()] + [SHARED_LABEL],
        )
        self.cb_role.grid(row=0, column=1, padx=(4, 16), sticky="w")
        self.cb_role.bind("<<ComboboxSelected>>", self._on_role)

        self.lbl_url = ttk.Label(grid, text="网址")
        self.lbl_url.grid(row=0, column=2, sticky="w")
        self.var_url = tk.StringVar(value=cfg.load_local().get("url", ""))
        self.ent_url = ttk.Entry(grid, textvariable=self.var_url, width=42)
        self.ent_url.grid(row=0, column=3, columnspan=3, padx=(4, 8), sticky="we")

        self.lbl_account = ttk.Label(grid, text="账号")
        self.lbl_account.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.var_account = tk.StringVar(value=cfg.load_local().get("account", ""))   # [P2]
        self.ent_account = ttk.Entry(grid, textvariable=self.var_account, width=24)
        self.ent_account.grid(row=1, column=1, padx=(4, 16), pady=(6, 0), sticky="w")

        self.lbl_password = ttk.Label(grid, text="口令")
        self.lbl_password.grid(row=1, column=2, sticky="w", pady=(6, 0))
        self.var_password = tk.StringVar()
        self.ent_password = ttk.Entry(grid, textvariable=self.var_password, width=24, show="*")
        self.ent_password.grid(row=1, column=3, padx=(4, 8), pady=(6, 0), sticky="w")

        self.lbl_tenant = ttk.Label(grid, text="租户编码")
        self.lbl_tenant.grid(row=1, column=4, sticky="w", pady=(6, 0))
        self.var_tenant = tk.StringVar()
        self.ent_tenant = ttk.Entry(grid, textvariable=self.var_tenant, width=16)
        self.ent_tenant.grid(row=1, column=5, padx=(4, 8), pady=(6, 0), sticky="w")

        ttk.Button(grid, text="刷新清单", command=self._reload_list).grid(
            row=0, column=6, padx=(4, 0), sticky="e")
        grid.columnconfigure(5, weight=1)

        # [手动登录] 显式两步入口：开可见浏览器人工登录 → 确认登录态。
        # 放在凭证区而不是操作栏：登录是角色级动作，与网址/账号同属①区，语义更近。
        login_bar = ttk.Frame(box)
        login_bar.pack(fill="x", padx=8, pady=(4, 2))
        self.btn_open_login = ttk.Button(
            login_bar, text="打开浏览器并登录", command=self._do_open_login)
        self.btn_open_login.pack(side="left")
        self.btn_confirm_login = ttk.Button(
            login_bar, text="我已完成登录", command=self._do_confirm_login, state="disabled")
        self.btn_confirm_login.pack(side="left", padx=6)
        # [一键重登] 换账号 / 登录态失效时，关窗清态再开干净登录页，避免残留 token 被直接复用
        self.btn_relogin = ttk.Button(
            login_bar, text="刷新浏览器重新登录", command=self._do_relogin)
        self.btn_relogin.pack(side="left", padx=6)
        self.lbl_login = ttk.Label(login_bar, text="未登录", foreground="#64748b")
        self.lbl_login.pack(side="left", padx=10)

        self.tip = ttk.Label(box, text=TEXT["TIP_NORMAL"], foreground="#64748b")
        self.tip.pack(fill="x", padx=10, pady=(0, 8))

    def _build_list(self, parent) -> None:
        box = ttk.LabelFrame(parent, text="② 镜头清单")
        box.pack(side="left", fill="both", expand=True, padx=(0, 6))
        top = ttk.Frame(box)
        top.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(top, text="镜头").pack(side="left")
        self.cb_shot = ttk.Combobox(top, state="readonly", width=40)
        self.cb_shot.pack(side="left", padx=6, fill="x", expand=True)
        self.cb_shot.bind("<<ComboboxSelected>>", self._on_shot_combo)

        # [进度台账] 两个页签：按角色（录制操作）与全部完成情况（跨角色核对）。
        # 分开页签而不是并排塞进窗口：57 个镜头 × 6 角色需要足够列宽显示状态与失败原因。
        self.notebook = ttk.Notebook(box)
        self.notebook.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.list_tab = ttk.Frame(self.notebook)
        self.overview_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.list_tab, text="按角色录制")
        self.notebook.add(self.overview_tab, text="全部完成情况")

        columns = ("order", "kind", "episode", "shot", "title", "target", "status")
        self.tree = ttk.Treeview(self.list_tab, columns=columns, show="headings", height=18)
        for name, width, title in (
            ("order", 42, "序"), ("kind", 52, "类型"), ("episode", 74, "集号"),
            ("shot", 92, "镜号"), ("title", 196, "标题"),
            ("target", 62, "目标"), ("status", 126, "状态"),
        ):
            self.tree.heading(name, text=title)
            anchor = "w" if name == "title" else "center"
            self.tree.column(name, width=width, anchor=anchor)
        self.tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        for tag, color in (("ok", "#22c55e"), ("fail", "#f87171"),
                           ("run", "#38bdf8"), ("cxl", "#94a3b8"),
                           ("dup", "#ef4444")):
            self.tree.tag_configure(tag, foreground=color)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self._build_overview()

    # ---------------- 全部完成情况（进度台账视图） ----------------
    def _build_overview(self) -> None:
        tab = self.overview_tab
        head = ttk.Frame(tab)
        head.pack(fill="x", padx=8, pady=(8, 4))
        self.lbl_overview = ttk.Label(head, text="统计：加载中…", foreground="#334155")
        self.lbl_overview.pack(side="left", fill="x", expand=True)
        ttk.Button(head, text="刷新台账", command=self._refresh_overview).pack(side="left", padx=4)
        ttk.Button(head, text="标记通过", command=self._mark_selected_passed).pack(side="left", padx=4)
        ttk.Button(head, text="重置未录制", command=self._mark_selected_pending).pack(side="left", padx=4)

        columns = ("role", "episode", "shot", "title", "mode", "status", "updated", "reason")
        self.overview = ttk.Treeview(tab, columns=columns, show="headings", height=16)
        for name, width, title in (
            ("role", 92, "角色"), ("episode", 58, "集"), ("shot", 92, "镜号"),
            ("title", 166, "标题"), ("mode", 54, "方式"), ("status", 118, "状态"),
            ("updated", 112, "更新时间"), ("reason", 210, "失败原因/备注"),
        ):
            self.overview.heading(name, text=title)
            self.overview.column(name, width=width,
                                 anchor="w" if name in ("title", "reason") else "center")
        self.overview.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        for tag, color in (("ok", "#22c55e"), ("fail", "#f87171"),
                           ("run", "#38bdf8"), ("cxl", "#94a3b8"),
                           ("dup", "#ef4444")):
            self.overview.tag_configure(tag, foreground=color)
        self.overview.bind("<<TreeviewSelect>>", self._on_overview_select)
        self.overview.bind("<Double-1>", self._on_overview_double)

    def _refresh_overview(self) -> None:
        """从台账重建总览；失败原因透出，便于逐镜核对而不必进结果区翻日志。"""
        if not hasattr(self, "overview"):
            return
        self.overview.delete(*self.overview.get_children())
        entries = list(self.all_entries)
        entries.sort(key=lambda e: (
            list(self.role_profiles).index(e.role) if e.role in self.role_profiles else 99,
            e.episode or 0, e.shot, e.uid,
        ))
        for entry in entries:
            record = self.tracker.get(entry.role, entry.shot, entry)
            status = record.get("status") or progress.PENDING
            reason = record.get("reason") or ""
            if entry.error:
                status = f"配置错误：{entry.error}"
            self.overview.insert("", "end", iid=entry.uid, values=(
                self._role_label(entry.role),
                "登录片段" if entry.is_login else str(entry.episode or "—"),
                entry.shot, entry.title, entry.mode_text, status,
                record.get("updatedAt") or "—", reason[:60],
            ), tags=(self._status_tag(status),))
        counts = self.tracker.summary(entries)
        self.lbl_overview.config(
            text=(f"共 {counts['total']} 镜：通过/演练 {counts['done']} ｜ 未录制 {counts[progress.PENDING]} "
                  f"｜ 失败 {counts[progress.FAILED]} ｜ 跳过 {counts['跳过']} ｜ 已取消 {counts['已取消']}"))

    def _overview_selected(self) -> ShotEntry | None:
        selection = self.overview.selection()
        if not selection:
            return None
        uid = selection[0]
        return next((e for e in self.all_entries if e.uid == uid), None)

    def _on_overview_select(self, _event=None) -> None:
        """在总览选中镜头时同步详情区，方便对着失败原因看素材与画面要点。"""
        entry = self._overview_selected()
        if entry is not None:
            self._show_detail(entry)

    def _on_overview_double(self, _event=None) -> None:
        """双击跳到该镜头所属角色的录制页，省去手动切角色再找镜号。"""
        entry = self._overview_selected()
        if entry is None:
            return
        if entry.role == SHARED_ROLE:                 # 公共镜无登录角色，不切凭证
            return
        profile = self.role_profiles.get(entry.role)
        if profile is None:
            return
        self.var_role.set(profile.label)
        self._on_role()
        if entry.shot in self.shot_iid:
            self.tree.selection_set(self.shot_iid[entry.shot])
            self.tree.see(self.shot_iid[entry.shot])
            self._show_detail(entry)
        self.notebook.select(self.list_tab)

    def _mark_selected_passed(self) -> None:
        self._mark_selected(progress.PASSED)

    def _mark_selected_pending(self) -> None:
        self._mark_selected(progress.PENDING)

    def _mark_selected(self, status: str) -> None:
        """人工校正台账：人工镜/合成镜没有自动验收，录完后靠这一键落状态。"""
        entry = self._overview_selected()
        if entry is None:
            self.stage.config(text="请先在完成情况表里选中一个镜头")
            return
        if not messagebox.askyesno("确认标记", f"将 {entry.shot} 标记为“{status}”？"):
            return
        self.tracker.set_status(entry.role, entry.shot, status,
                                 source="manual", reason="人工标记")
        self._sync_entry_status(entry)
        self._refresh_overview()
        self._update_row(entry.shot, status)
        self._refresh_detail()

    def _sync_entry_status(self, entry: ShotEntry) -> None:
        """台账 → 内存镜像，让“跳过已通过”等依赖 ShotEntry.status 的流程跟着走。"""
        entry.status = progress.entry_status(self.tracker.status_of(entry.role, entry.shot))

    def _build_detail(self, parent) -> None:
        box = ttk.LabelFrame(parent, text="③ 镜头详情")
        box.pack(fill="both", expand=True, pady=(0, 6))
        self.detail_text = tk.Text(box, height=15, wrap="word", relief="flat")
        self.detail_text.pack(fill="both", expand=True, padx=8, pady=8)
        self.detail_text.configure(state="disabled")

    def _build_inject(self, parent) -> None:
        box = ttk.LabelFrame(parent, text="④ 测试数据注入")
        box.pack(fill="x", pady=(0, 6))
        head = ttk.Frame(box)
        head.pack(fill="x", padx=8, pady=6)
        ttk.Label(head, text="模板").pack(side="left")
        self.cb_tpl = ttk.Combobox(head, state="readonly", width=30)
        self.cb_tpl.pack(side="left", padx=6)
        self.cb_tpl.bind("<<ComboboxSelected>>", self._on_tpl)
        self.btn_inject = ttk.Button(head, text="注入", command=self._do_inject, state="disabled")
        self.btn_inject.pack(side="left", padx=6)
        ttk.Button(head, text="校验模板", command=self._check_templates).pack(side="left", padx=(0, 6))
        self.var_inject_before = tk.BooleanVar(value=False)
        ttk.Checkbutton(head, text="录制前先注入", variable=self.var_inject_before).pack(
            side="left", padx=4)

        self.param_box = ttk.Frame(box)
        self.param_box.pack(fill="x", padx=8)
        self.var_ignore_inject = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="忽略注入失败继续录制（默认关，开启后该镜可能缺数据）",
                        variable=self.var_ignore_inject).pack(anchor="w", padx=8, pady=(4, 0))
        self.inject_out = ttk.Label(box, text="（未注入）", foreground="#64748b",
                                    wraplength=560, justify="left")
        self.inject_out.pack(fill="x", padx=8, pady=(4, 8))

    def _build_results(self, parent) -> None:
        box = ttk.LabelFrame(parent, text="⑤ 结果区（倒序，最近 20 条）")
        box.pack(fill="both", expand=True)
        columns = ("t", "role", "shot", "res", "target", "actual", "delta", "art", "log", "why")
        self.res_tree = ttk.Treeview(box, columns=columns, show="headings", height=6)
        for name, width, title in (
            ("t", 64, "时间"), ("role", 74, "角色"), ("shot", 88, "镜号"),
            ("res", 112, "结果"), ("target", 56, "目标"), ("actual", 56, "实测"),
            ("delta", 58, "偏差"), ("art", 190, "产物或取证"), ("log", 180, "日志"),
            ("why", 210, "失败阶段与原因"),
        ):
            self.res_tree.heading(name, text=title)
            self.res_tree.column(name, width=width,
                                 anchor="w" if name in ("art", "log", "why") else "center")
        self.res_tree.pack(fill="both", expand=True, padx=8, pady=8)

    def _build_actions(self) -> None:
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=10, pady=(0, 8))
        self.btn_rec = ttk.Button(bar, text="录制", command=self._do_record)
        self.btn_rec.pack(side="left")
        self.btn_group = ttk.Button(bar, text="顺序录制本角色", command=self._do_group)
        self.btn_group.pack(side="left", padx=6)
        self.var_policy = tk.StringVar(value="失败继续")
        ttk.Combobox(bar, textvariable=self.var_policy, state="readonly", width=10,
                     values=["失败继续", "失败即停"]).pack(side="left", padx=6)
        self.var_skip = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="跳过已通过", variable=self.var_skip).pack(side="left", padx=6)
        # [方案A 常驻窗口] 默认开：一个 Edge 全程复用、登录只做一次。
        self.var_persistent = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="常驻窗口（不重复登录）", variable=self.var_persistent).pack(
            side="left", padx=6)
        self.btn_stop = ttk.Button(bar, text="停止后续", command=self._do_stop, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(bar, mode="determinate", length=240)
        self.progress.pack(side="left", padx=10)
        self.stage = ttk.Label(bar, text=TEXT["STAGE_IDLE"])
        self.stage.pack(side="left", fill="x", expand=True)

    # ---------------- 选择与详情 ----------------
    def _selected(self):
        selection = self.tree.selection()
        if not selection:
            return None
        iid = selection[0]
        return next((e for e in self.entries if e.uid == iid), None)

    def _selected_tpl(self):
        name = self.cb_tpl.get()
        return next((t for t in self.templates if t.name == name), None)

    @staticmethod
    def _fmt(value) -> str:
        if value is None:
            return ""
        if isinstance(value, (int, float)):
            return f"{float(value):.1f}s"
        return str(value)

    # ---------------- 凭证（就地校验，不弹窗） ----------------
    def _profile(self, key: str | None = None):
        """当前角色档案；公共镜是虚拟角色，没有登录档案。"""
        key = key or self.cred_key
        if key == SHARED_ROLE:
            return SimpleNamespace(key=SHARED_ROLE, label=SHARED_LABEL,
                                   entry="", tenant_code=None)
        return self.role_profiles[key]

    def _read_cred(self, manual: bool = False) -> CredentialState | None:
        url = self.var_url.get().strip()
        if not url.startswith(("http://", "https://")):
            self.tip.config(text=TEXT["ERR_URL"], foreground="#f87171")
            return None
        profile = self._profile()
        account = self.var_account.get().strip()
        password = self.var_password.get()
        tenant = self.var_tenant.get().strip()
        if profile.key not in ("guest", SHARED_ROLE) and not manual:
            if not account:
                self.tip.config(text=TEXT["ERR_ACCOUNT"], foreground="#f87171")
                return None
            if not password:
                self.tip.config(text=TEXT["ERR_PASSWORD"], foreground="#f87171")
                return None
        tenant_spec = profile.tenant_code or {}
        if not manual:
            if tenant_spec.get("mode") == "input":
                if not tenant:
                    self.tip.config(text=TEXT["ERR_TENANT_REQUIRED"], foreground="#f87171")
                    return None
                if not re.fullmatch(r"[a-z0-9_-]+", tenant):
                    self.tip.config(text=TEXT["ERR_TENANT_FORMAT"], foreground="#f87171")
                    return None
            elif tenant_spec.get("mode") == "readonly":
                tenant = str(tenant_spec.get("expect", ""))
        self.tip.config(text=TEXT["TIP_MANUAL_RECORD"] if manual else TEXT["TIP_NORMAL"],
                        foreground="#64748b")
        self.cred = CredentialState(role=profile.key, url=url, account=account,
                                    password=password, tenant_code=tenant)
        return self.cred

    # ---------------- 角色三态控件 ----------------
    def _apply_role_widgets(self) -> None:                        # [P2]
        profile = self._profile()
        tenant_spec = profile.tenant_code or {}
        if profile.key in ("guest", SHARED_ROLE):
            for widget in (self.lbl_account, self.ent_account,
                           self.lbl_password, self.ent_password,
                           self.lbl_tenant, self.ent_tenant):
                widget.grid_remove()
            return
        for widget in (self.lbl_account, self.ent_account,
                       self.lbl_password, self.ent_password):
            widget.grid()
        if not tenant_spec:
            self.lbl_tenant.grid_remove()
            self.ent_tenant.grid_remove()
            return
        self.lbl_tenant.grid()
        self.ent_tenant.grid()
        if tenant_spec.get("mode") == "readonly":
            self.var_tenant.set(str(tenant_spec.get("expect", "")))
            self.ent_tenant.configure(state="readonly")
        else:
            self.var_tenant.set("")
            self.ent_tenant.configure(state="normal")

    def _on_role(self, _event=None) -> None:                       # [FR-C02.5]
        label = self.var_role.get()
        key = next((k for k, p in self.role_profiles.items() if p.label == label), None)
        self.cred_key = key or SHARED_ROLE
        self.cred = CredentialState(role=self.cred_key, url=self.var_url.get())
        self.var_account.set("")
        self.var_password.set("")
        self.var_tenant.set("")
        self._apply_role_widgets()
        self.tip.config(
            text=TEXT["TIP_SHARED"] if self.cred_key == SHARED_ROLE else TEXT["TIP_NORMAL"],
            foreground="#64748b")
        # [手动登录] 切角色时登录灯按该角色是否登录过显示，确认按钮收起，
        # 避免上一个角色登录成功后换个角色还残留“已登录/可确认”的误导。
        if hasattr(self, "lbl_login"):
            done = self.cred_key in self.logged_roles
            self.lbl_login.config(
                text=f"{self.cred_key}：已登录" if done else f"{self.cred_key}：未登录",
                foreground="#22c55e" if done else "#64748b")
            self.btn_confirm_login.configure(state="disabled")
        self._reload_list()
        self._reload_templates()

    # ---------------- 清单与模板 ----------------
    def _kind_text(self, entry) -> str:
        if entry.is_login:
            return entry.kind.value
        return {"auto": entry.kind.value,
                "manual": TEXT["KIND_MANUAL"],
                "composite": TEXT["KIND_COMPOSITE"]}.get(entry.record_mode, entry.kind.value)

    def _role_label(self, key: str) -> str:
        if key == SHARED_ROLE:
            return SHARED_LABEL
        profile = self.role_profiles.get(key)
        return profile.label if profile else key

    def _reload_list(self) -> None:                               # [P3 / P3b]
        self.catalog = catalog.scan(self.role_profiles)
        self.all_entries = self.catalog.entries                    # [进度台账] 刷新清单不丢台账
        self.tracker.sync_entries(self.all_entries)
        for entry in self.all_entries:
            self._sync_entry_status(entry)
        self.entries = catalog.for_role(self.catalog, self.cred_key)
        self.shot_iid.clear()
        self.tree.delete(*self.tree.get_children())
        for entry in self.entries:
            episode = "登录片段" if entry.is_login else str(entry.episode or "—")
            target = f"{entry.target_seconds:.1f}s" if entry.target_seconds else "—"
            # [进度台账] 状态取台账而非新扫出来的 PENDING，否则切角色/刷新就把完成记录抹掉
            status = (f"配置错误：{entry.error}" if entry.error else
                      self.tracker.status_of(entry.role, entry.shot))
            self.tree.insert(
                "", "end", iid=entry.uid,
                values=(entry.order, self._kind_text(entry), episode, entry.shot,
                        entry.title, target, status),
                tags=("dup" if entry.error else self._status_tag(status)),
            )
            self.shot_iid.setdefault(entry.shot, entry.uid)
        self.cb_shot["values"] = [f"{e.shot}｜{e.title}" for e in self.entries]
        if self.entries:
            first = self.entries[0]
            self.cb_shot.current(0)
            self.tree.selection_set(first.uid)      # 未选中时“录制”会被误判为空目标
            self._show_detail(first)
        else:
            self.cb_shot.set("")
            self._set_detail_text("该角色当前没有可用镜头。")
        self._refresh_buttons()
        self._refresh_overview()

    def _reload_templates(self) -> None:                          # [FR-C09.4]
        self.templates, self.bad_templates = inject.load_templates(self.role_profiles)
        mine = [t.name for t in inject.templates_for(self.templates, self.cred_key)]
        self.cb_tpl["values"] = mine
        self.cb_tpl.set(mine[0] if mine else "")
        self._on_tpl()

    def _on_tpl(self, _event=None) -> None:                       # [FR-C09.3]
        for child in self.param_box.winfo_children():
            child.destroy()
        self.param_vars = {}
        template = self._selected_tpl()
        if template is None:
            self.btn_inject.configure(state="disabled")
            self.inject_out.config(text="（当前角色无可用模板）", foreground="#64748b")
            return
        for index, param in enumerate(template.params):
            row, col = index // 2, (index % 2) * 2
            ttk.Label(self.param_box, text=param.label).grid(
                row=row, column=col, sticky="w", padx=4, pady=3)
            var = tk.StringVar(value=str(param.default if param.default != "" else param.example))
            if param.type == "enum":
                widget = ttk.Combobox(self.param_box, textvariable=var, values=param.options,
                                      state="readonly", width=18)
            else:
                widget = ttk.Entry(self.param_box, textvariable=var, width=20)
            widget.grid(row=row, column=col + 1, padx=4, pady=3)
            self.param_vars[param.name] = var
        self.btn_inject.configure(state="normal")
        self.inject_out.config(
            text=f"说明：{template.notes or template.precondition or '—'}", foreground="#64748b")
        self._refresh_buttons()

    def _check_templates(self) -> None:                           # [P8] 只做静态校验
        valid, bad = inject.load_templates(self.role_profiles)
        self._reload_templates()      # [FR-C09.6] 增删改后无需重启即可刷新
        message = f"可用 {len(valid)} 份，非法 {len(bad)} 份"
        if bad:
            message += "\n" + "\n".join(f"{name}：{why}" for name, why in bad[:5])
        self.inject_out.config(text=message, foreground="#22c55e" if not bad else "#f87171")

    # ---------------- 详情 ----------------
    def _set_detail_text(self, text: str) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text)
        self.detail_text.configure(state="disabled")

    def _show_detail(self, entry) -> None:                        # [P4 / P11]
        detail = catalog.detail(entry, self.var_url.get(), self.role_profiles)
        lines = [
            f"镜号：{entry.shot}    类型：{self._kind_text(entry)}    角色：{self._role_label(entry.role)}"
            + (f"    集内镜号：{detail.shot_no}" if detail.shot_no else ""),
        ]
        if entry.is_manual:
            lines.append(f"录制方式：{entry.mode_text}（可点“录制”开窗播旁白并按节奏录屏/演练）")
            cues = self._manual_cues(entry, detail)
            if cues:
                lines.append(f"旁白提词（{len(cues)} 条，录制中按此逐句播报）：")
                for at, text in cues:
                    lines.append(f"    {at:4.1f}s  {text}")
            elif detail.narration:
                lines.append("旁白提词：无字幕入点，录制时只播整段旁白，请按详情里的旁白文字自行控节奏")
        if detail.scene:
            lines.append(f"画面要点：{detail.scene}")
        lines += [
            f"入口页：{detail.entry_name}  {detail.entry_path}",
            (f"目标时长 {self._fmt(detail.target_seconds)} ｜ 音频实际 {self._fmt(detail.audio_seconds)}"
             f" ｜ 建议朗读 {self._fmt(detail.read_seconds)}"
             f" ｜ 镜头秒 {self._fmt(detail.delay_seconds)}"
             f" ｜ 字数 {detail.char_count if detail.char_count is not None else '—'}"),
        ]
        if entry.is_login:
            lines.append("登录类型：不录制（登录片段不进成片；每组 S01 的登录界面镜头照常可录，如 E03_S01）")
        elif entry.role not in ("shared", "guest"):
            session_name = (entry.raw.get("session") or entry.role)
            note = ("已检测到 %s.json" % session_name) if session_file(session_name).exists() else "未检测到会话文件"
            lines.append(f"登录态：不判断（默认操作者已登录；{note}，页面若回登录页会静默续登一次）")
        if detail.srt_to is not None:
            lines.append(
                f"字幕区间（全集）：{catalog.range_text(detail.srt_from, detail.srt_to)}"
                f"    集内：{catalog.range_text(max(0.0, detail.srt_from - detail.srt_offset), detail.srt_to - detail.srt_offset)}"
            )
        else:
            lines.append("字幕区间：未知（配音分段清单缺该镜入点/出点）")
        for start, end, text in detail.srt_lines:
            lines.append(f"    {catalog.hms(start)} - {catalog.hms(end)}：{text}")
        if detail.narration:
            seconds = detail.narration_seconds if detail.narration_seconds else detail.read_seconds
            lines.append(f"配音旁白（{self._fmt(seconds)}）：{detail.narration}")
        for media in detail.media:
            lines.append(f"{media.kind.upper()}：{media.path}  "
                         f"[{'存在' if media.exists else '缺失'}] {media.detail}")
        for warning in detail.warnings:
            lines.append(f"⚠ {warning}")
        if entry.error:
            lines.append(f"✖ {entry.error}")

        last_inject = self.last_inject.get(entry.shot)
        last_result = self.last_result.get(entry.shot)
        lines.append(
            "最近注入：" + ("未注入" if not last_inject else
                            f"{last_inject.get('template')}｜"
                            f"{'成功' if last_inject.get('ok') else '失败'}｜"
                            f"影响 {last_inject.get('affected_rows')}")
        )
        # [进度台账] 详情里的“最近录制”取落盘台账而非只活在当前进程的结果缓存，
        # 重开控制台、从总览跳看别的角色镜头时也能看到真实完成状态。
        record = self.tracker.get(entry.role, entry.shot, entry)
        lines.append(
            "最近录制：" + ("未录制" if not last_result and not record.get("updatedAt") else
                            f"{record.get('status') or ('通过' if last_result.get('ok') else '失败')}"
                            f"｜{record.get('updatedAt') or '本次会话'}"
                            + (f"｜偏差 {self._fmt(last_result['delta'])}"
                               if last_result and last_result.get("delta") is not None else "")
                            + (f"｜{record.get('reason')}" if record.get("reason") else ""))
        )
        self._set_detail_text("\n".join(lines))

    def _manual_cues(self, entry, detail) -> list[tuple[float, str]]:
        try:
            return build_manual_cues(
                detail.narration, detail.srt_lines,
                (detail.srt_from or 0.0) - (detail.srt_offset or 0.0),
                float(detail.narration_seconds or detail.read_seconds or 0.0),
                float(entry.target_seconds or 0.0),
            )
        except Exception:
            return []

    def _on_tree_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        entry = next((e for e in self.entries if e.uid == selection[0]), None)
        if entry is None:
            return
        index = self.entries.index(entry)
        self.cb_shot.current(index)
        self._show_detail(entry)

    def _on_shot_combo(self, _event=None) -> None:
        index = self.cb_shot.current()
        if 0 <= index < len(self.entries):
            entry = self.entries[index]
            self.tree.selection_set(entry.uid)
            self.tree.see(entry.uid)
            self._show_detail(entry)

    # ---------------- 按钮与状态 ----------------
    def _status_tag(self, status: str) -> str:
        if status.startswith("失败"):
            return "fail"
        if status.startswith("配置错误"):
            return "dup"
        return {"通过": "ok", "录制中": "run", "已演练": "ok",
                "已取消": "cxl"}.get(status, "cxl" if status.startswith("跳过") else "")

    def _set_locked(self, locked: bool) -> None:                  # [FR-C05.4]
        self.cb_role.configure(state="disabled" if locked else "readonly")
        self.cb_shot.configure(state="disabled" if locked else "readonly")
        for widget in (self.btn_rec, self.btn_group, self.btn_inject):
            widget.configure(state="disabled" if locked else "normal")
        self.btn_stop.configure(
            state="normal" if (locked and self.group_mode) else "disabled")

    def _refresh_buttons(self) -> None:                           # [FR-C05.3]
        if self.recording:
            return
        # 有镜头（无论自动/人工）就放开“录制”；顺序录制只跑自动镜且跳过登录类型
        has_any = bool(self.entries)
        has_auto = any(not entry.is_manual and not entry.is_login for entry in self.entries)
        self.btn_rec.configure(state="normal" if has_any else "disabled")
        self.btn_group.configure(
            state="normal" if (has_auto and not catalog.has_config_error(self.entries)) else "disabled")
        self.btn_stop.configure(state="disabled")

    # ---------------- 手动登录（界面显式入口） ----------------
    def _do_open_login(self) -> None:
        """打开可见常驻窗口并停在登录页，账号口令由用户在浏览器里自己填。"""
        credentials = self._read_cred(manual=True)   # 人工登录不强制界面填口令
        if credentials is None:
            return
        self.btn_confirm_login.configure(state="disabled")
        self.lbl_login.config(text="浏览器打开中…", foreground="#38bdf8")
        self.stage.config(text=TEXT["LOGIN_OPENING"])
        self.worker.post({"kind": "open_login", "cred": credentials})

    def _do_confirm_login(self) -> None:
        """用户确认已在浏览器完成登录后，校验 token 并登记，供录制复用。"""
        credentials = self._read_cred(manual=True)
        if credentials is None:
            return
        self.lbl_login.config(text="校验中…", foreground="#38bdf8")
        self.stage.config(text=TEXT["LOGIN_CONFIRMING"])
        self.worker.post({"kind": "confirm_login", "cred": credentials})

    def _do_relogin(self) -> None:
        """一键刷新：关窗清登录态并重开登录页；之后仍需人工登录 + 点“我已完成登录”。

        录制中禁止：relogin 会 close() 常驻窗口，正在录制的那一镜会被直接毁掉。
        """
        if self.recording:
            self.stage.config(text=TEXT["STATUS_RUNNING_ACTIVE"])
            messagebox.showwarning("正在录制", TEXT["STATUS_RUNNING_ACTIVE"])
            return
        credentials = self._read_cred(manual=True)
        if credentials is None:
            return
        # UI 镜像与窗口真相源同步清空：一个 profile 只有一套会话，清了就全角色失效
        self.logged_roles.clear()
        self.btn_confirm_login.configure(state="disabled")
        self.lbl_login.config(text="正在刷新浏览器…", foreground="#38bdf8")
        self.stage.config(text=TEXT["LOGIN_REFRESHING"])
        self.worker.post({"kind": "relogin", "cred": credentials})

    # ---------------- 任务发起 ----------------
    def _overwrite_guard(self, entry) -> bool:
        if entry.is_login:                       # 登录镜产物是会话文件，重录即刷新，无害
            return False
        output = cfg.DIR_OUT / f"{entry.shot}.mp4"
        if not output.exists():
            return False
        return not messagebox.askyesno("确认重录", TEXT["CONFIRM_OVERWRITE"])

    def _current_inject_task(self, entry) -> dict | None:
        template = self._selected_tpl()
        if template is None:
            return None
        values = {name: var.get().strip() for name, var in self.param_vars.items()}
        if inject.missing_required(template, values):
            return None
        if template.role != entry.role:
            return None
        return {
            "template": template,
            "values": values,
            "ignore_failure": self.var_ignore_inject.get(),
            "confirmed": True,
        }

    def _do_record(self) -> None:
        if self.recording:                       # [FR-C05.3] 并发启动必须被忽略并有提示
            self.stage.config(text=TEXT["STATUS_RUNNING_ACTIVE"])
            return
        entry = self._selected()
        if entry is None:
            self.stage.config(text=TEXT["ERR_SHOT_EMPTY"])
            return
        if entry.is_login:                      # 登录类型不录制；每组 S01 的登录界面照常可录
            self.stage.config(text=TEXT["ERR_LOGIN_NOT_RECORDED"])
            messagebox.showinfo("登录类型不录制", TEXT["ERR_LOGIN_NOT_RECORDED"])
            return
        if entry.is_manual:                     # 人工/合成镜：开窗 + 播旁白 + 计时录屏，画面人工操作
            credentials = self._read_cred(manual=True)
            if credentials is None or self._overwrite_guard(entry):
                return
            self.recording, self.group_mode = True, False
            self._set_locked(True)
            self.stage.config(text=TEXT["STAGE_MANUAL_PREPARE"].format(
                sec=entry.target_seconds or 12))
            self.worker.post({"kind": "manual_run", "entry": entry, "cred": credentials,
                              "persistent": self.var_persistent.get()})
            return
        credentials = self._read_cred()
        if credentials is None or self._overwrite_guard(entry):
            return
        inject_task = None
        if self.var_inject_before.get() and self._selected_tpl() is not None:
            inject_task = self._current_inject_task(entry)
            if inject_task is None:
                self.inject_out.config(
                    text="注入参数不完整或模板角色不匹配：请补齐必填项，或取消勾选「录制前先注入」",
                    foreground="#f87171")
                return
            if inject_task["template"].consumable and not messagebox.askyesno(
                    "确认注入", TEXT["CONFIRM_CONSUMABLE"]):
                return
        self.recording, self.group_mode = True, False
        self._set_locked(True)
        self.stage.config(text=f"准备录制 {entry.shot}")
        self.worker.post({"kind": "record_one", "entry": entry,
                          "cred": credentials, "inject": inject_task,
                          "persistent": self.var_persistent.get()})

    def _do_group(self) -> None:
        credentials = self._read_cred()
        if credentials is None:
            return
        if not self.entries:
            self.stage.config(text=TEXT["ERR_SHOT_EMPTY"])
            return
        # 从“当前选中的镜头”开始向下排：选中之前的镜头不参与本轮顺序录制
        current = self._selected()
        start = self.entries.index(current) if current is not None else 0
        ordered = self.entries[start:]
        auto = [entry for entry in ordered
                if not entry.is_manual and not entry.is_login]
        if not auto:
            messagebox.showinfo("无可自动录制镜头", TEXT["GROUP_ONLY_MANUAL"])
            self.stage.config(text=TEXT["GROUP_ONLY_MANUAL"])
            return
        if catalog.has_config_error(auto):
            first = next(e for e in auto if e.error)
            messagebox.showerror("配置错误", f"存在配置错误，不能顺序录制：\n{first.error}")
            return
        if self.var_inject_before.get():
            messagebox.showinfo("顺序录制说明", TEXT["TIP_GROUP_NO_INJECT"])
        self.recording, self.group_mode = True, True
        self._set_locked(True)
        self.progress.configure(maximum=len(auto), value=0)
        persistent = self.var_persistent.get()
        tail = ("；常驻窗口：登录一次，全程不退出" if persistent else "；逐镜开窗录制")
        head = f"从 {auto[0].shot} 开始向下"
        skipped = len(ordered) - len(auto)
        self.stage.config(
            text=f"顺序录制{head}：{len(auto)} 镜自动镜（跳过人工/登录镜 {skipped} 个{tail}）")
        self.worker.post({"kind": "record_group", "entries": ordered,
                          "cred": credentials, "policy": self.var_policy.get(),
                          "skip_passed": self.var_skip.get(), "inject_map": {},
                          "persistent": persistent})

    def _do_stop(self) -> None:
        self.worker.stop_after_current()
        self.btn_stop.configure(state="disabled")
        self.stage.config(text="已请求停止后续：当前镜收尾后不再启动新镜")

    def _do_inject(self) -> None:                                 # [FR-C08.7]
        template, entry = self._selected_tpl(), self._selected()
        if template is None or entry is None:
            return
        values = {name: var.get().strip() for name, var in self.param_vars.items()}
        missing = inject.missing_required(template, values)
        if missing:
            self.inject_out.config(text="必填参数为空：" + "、".join(missing), foreground="#f87171")
            return
        if template.role != entry.role:
            self.inject_out.config(
                text=f"该模板适用角色为 {template.role}，与当前镜头角色 {entry.role} 不一致",
                foreground="#f87171")
            return
        credentials = self._read_cred()
        if credentials is None:
            return
        confirmed = True
        if template.consumable:
            if not messagebox.askyesno("确认注入", TEXT["CONFIRM_CONSUMABLE"]):
                return
        self.inject_out.config(text=f"注入中（{template.name}）…", foreground="#38bdf8")
        self.worker.post({"kind": "inject_only", "entry": entry, "cred": credentials,
                          "template": template, "values": values, "confirmed": confirmed})

    # ---------------- 事件泵 ----------------
    def _pump(self) -> None:
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        for _ in range(200):
            try:
                event = self.q.get_nowait()
            except queue.Empty:
                break
            self._handle(event)
        try:
            self.root.after(120, self._pump)
        except tk.TclError:
            pass

    def _handle(self, event: dict) -> None:                        # [FR-C07]
        kind = event.get("kind")
        if kind == "stage":
            text = event.get("text", "")
            elapsed = event.get("elapsed")
            if elapsed:
                text = f"{text}（已用 {elapsed}s）"
            self.stage.config(text=text)
            if event.get("total"):
                self.progress.configure(maximum=event["total"], value=event.get("index", 0))
        elif kind == "shot_status":
            self._record_status(event)
            self._update_row(event.get("shot"), event.get("status"), event.get("reason", ""))
            self._refresh_overview()
        elif kind == "result":
            self.last_result[event.get("shot", "")] = event
            self._record_result(event)
            self._append_result(event)
            self._update_row(event.get("shot"),
                             self.tracker.status_of(self._role_for_shot(event.get("shot", "")) or event.get("role", ""),
                                                     event.get("shot", "")))
            self._refresh_overview()
            if not self.group_mode:
                self.recording = False
                self._set_locked(False)
                self._refresh_buttons()
                self._refresh_detail()
        elif kind == "summary":
            self.last_result.setdefault("__summary__", event)
            self._record_summary(event)
            self._finish_group(event)
        elif kind == "inject_result":
            self.last_inject[event.get("shot", "")] = event
            self._show_inject_result(event)
            self._refresh_detail()
        elif kind == "login_state":
            self._handle_login_state(event)

    # ---------------- 手动登录事件 → 界面 ----------------
    def _handle_login_state(self, event: dict) -> None:
        """开登录页 / 确认登录的结果回传：更新状态灯，放开对应按钮。"""
        state, ok = event.get("state", ""), bool(event.get("ok"))
        role = event.get("role", self.cred_key)
        if state == "login_page":
            # 登录页已可见：放开“我已完成登录”，让用户人工操作完再确认
            self.btn_confirm_login.configure(state="normal")
            self.lbl_login.config(text=f"{role}：请在浏览器登录", foreground="#f59e0b")
            self.stage.config(text=TEXT["LOGIN_REFRESHED"] if event.get("refreshed")
                              else TEXT["LOGIN_PAGE_READY"])
        elif state == "already_logged":
            self.logged_roles.add(role)
            self.btn_confirm_login.configure(state="disabled")
            self.lbl_login.config(text=f"{role}：已登录（复用）", foreground="#22c55e")
            self.stage.config(text=TEXT["LOGIN_REUSED"])
        elif state == "confirmed" and ok:
            self.logged_roles.add(role)
            self.btn_confirm_login.configure(state="disabled")
            self.lbl_login.config(text=f"{role}：已登录", foreground="#22c55e")
        elif state in ("unknown_page",) and ok:
            self.btn_confirm_login.configure(state="normal")
            self.lbl_login.config(text=f"{role}：待确认", foreground="#f59e0b")
            if event.get("refreshed"):
                self.stage.config(text=TEXT["LOGIN_REFRESHED"])
        else:
            # 失败：清掉界面镜像（刷新失败时旧登录态可能已被清），错误原因透出到阶段栏
            self.logged_roles.discard(role)
            self.lbl_login.config(text=f"{role}：未登录", foreground="#f87171")
            reason = event.get("error") or TEXT["LOGIN_FAILED"]
            self.stage.config(text=reason)
            messagebox.showwarning("登录未完成", reason)

    # ---------------- 事件 → 进度台账 ----------------
    def _role_for_shot(self, shot: str) -> str:
        """shot_status 事件不带 role：先查当前角色，再查全角色清单。"""
        for entry in self.entries:
            if entry.shot == shot:
                return entry.role
        for entry in self.all_entries:
            if entry.shot == shot:
                return entry.role
        return ""

    def _record_status(self, event: dict) -> None:
        shot, status = event.get("shot", ""), event.get("status", "")
        role = self._role_for_shot(shot) or event.get("role", "")
        if not role or not shot:
            return
        if status == progress.RUNNING:
            self.tracker.mark_running(role, shot)
        elif status.startswith(("通过", "失败", "跳过", "已取消", "已演练")):
            # [进度台账] 跳过/取消也要落账：否则顺序录制后总览会永远停在“未录制”
            self.tracker.set_status(role, shot, status,
                                     reason=event.get("reason", ""), source="run")
            for entry in self.all_entries:
                if entry.role == role and entry.shot == shot:
                    self._sync_entry_status(entry)
        self._refresh_detail()

    def _record_result(self, event: dict) -> None:
        shot = event.get("shot", "")
        role = event.get("role") or self._role_for_shot(shot)
        if not role or not shot:
            return
        payload = dict(event)
        payload["role"] = role
        self.tracker.apply_result(payload)
        for entry in self.all_entries:
            if entry.role == role and entry.shot == shot:
                self._sync_entry_status(entry)

    def _record_summary(self, _event: dict) -> None:
        """一轮录制结束：清掉残留的“录制中”，避免异常收尾后状态卡死。"""
        changed = False
        for record in self.tracker.records.values():
            if record.get("status") == progress.RUNNING:
                record["status"] = progress.PENDING
                record["reason"] = "录制中断，已重置为未录制"
                record["updatedAt"] = time.strftime("%F %T")
                changed = True
        if changed:
            self.tracker.save()
            self._refresh_overview()

    def _update_row(self, shot: str, status: str, reason: str = "") -> None:
        iid = self.shot_iid.get(shot or "")
        if not iid or not self.tree.exists(iid):
            return
        values = list(self.tree.item(iid, "values"))
        if len(values) >= 7:
            values[6] = status if not reason else f"{status}｜{reason}"
            self.tree.item(iid, values=values, tags=(self._status_tag(status),))

    def _append_result(self, event: dict) -> None:
        fail_stage = event.get("failStage") or ""
        res = "通过" if event.get("ok") else (f"失败（{fail_stage}）" if fail_stage else "失败")
        if event.get("over"):
            res = "超差"
        row = (
            time.strftime("%H:%M:%S"),
            event.get("role", ""),
            event.get("shot", ""),
            res,
            self._fmt(event.get("target")),
            self._fmt(event.get("duration")),
            ("超差" if event.get("over") else self._fmt(event.get("delta"))),
            event.get("video") or event.get("evidence") or "",
            event.get("log") or "",
            (f"{fail_stage}｜{event.get('error')}" if event.get("error") else ""),
        )
        self.res_tree.insert("", 0, values=row)
        for extra in self.res_tree.get_children()[20:]:
            self.res_tree.delete(extra)

    def _show_inject_result(self, event: dict) -> None:
        ok = bool(event.get("ok"))
        text = (f"{'成功' if ok else '失败'}｜模板 {event.get('template')}｜"
                f"HTTP {event.get('http_status')}｜影响 {event.get('affected_rows')}｜"
                f"{event.get('duration_ms')}ms")
        if not ok:
            text += f"｜{event.get('error')}"
        if event.get("http_status_note"):
            text += f"｜{event['http_status_note']}"
        self.inject_out.config(text=text, foreground="#22c55e" if ok else "#f87171")

    def _finish_group(self, event: dict) -> None:
        self.recording, self.group_mode = False, False
        self._set_locked(False)
        self._refresh_buttons()
        head = (f"通过 {event.get('passed', 0)} ｜ 失败 {event.get('failed', 0)} ｜ "
                f"已取消 {event.get('cancelled', 0)} ｜ 未执行 {event.get('notrun', 0)} ｜ "
                f"人工镜跳过 {event.get('skipped', 0)} ｜ "
                f"耗时 {event.get('total_ms', 0) / 1000:.1f}s")
        detail = ""
        if event.get("note"):
            detail += "\n" + event["note"]
        if event.get("fail_list"):
            detail += "\n失败：" + "；".join(f"{s}（{r}）" for s, r in event["fail_list"])
        self.stage.config(text=head)
        messagebox.showinfo("顺序录制汇总", head + detail)

    def _refresh_detail(self) -> None:
        entry = self._selected()
        if entry is not None and self.recording is False:
            self._show_detail(entry)

    # ---------------- 生命周期 ----------------
    def _write_start_log(self) -> None:                            # [P13]
        try:
            cfg.DIR_LOG.mkdir(parents=True, exist_ok=True)
            with (cfg.DIR_LOG / "控制台启动.log").open("a", encoding="utf-8") as handle:
                handle.write(f"{time.strftime('%F %T')} pid={__import__('os').getpid()} "
                             f"hwnd={self.root.winfo_id()} argv={self.argv}\n")
        except Exception:
            pass

    def run(self) -> int:
        self.lock_path, error, cleaned = lock.acquire()
        if self.lock_path is None:
            messagebox.showwarning("已在运行", TEXT["SINGLE_INSTANCE"].format(msg=error))
            self.root.destroy()
            return 0                                               # [Q-C02] 不改退出码语义
        if cleaned:
            self.stage.config(text="检测到上次异常退出遗留的锁文件，已清理")
        orphans = lock.orphan_edge_count()                         # [P1b]
        if orphans:
            messagebox.showwarning(
                "残留浏览器",
                f"检测到 {orphans} 个 msedge.exe 进程，可能是上次异常退出遗留。\n"
                "建议先在任务管理器结束这些进程，再开始录制（否则可能出现双窗口抢焦点）。")
        self._write_start_log()
        try:
            self.root.mainloop()
        finally:
            self.worker.shutdown()
            lock.release(self.lock_path)
        return 0

    def _on_close(self) -> None:                                   # [P1] 先收尾再退出
        if self._closing:
            return
        if not self.recording:
            self._destroy()
            return
        if not messagebox.askyesno("确认退出", TEXT["CONFIRM_CLOSE_RECORDING"]):
            return
        self._closing = True
        self.worker.stop_after_current()
        self.stage.config(text="当前镜收尾中，完成后自动退出…")
        self.btn_stop.configure(state="disabled")
        self.root.after(400, self._close_when_idle)

    def _close_when_idle(self) -> None:
        if self.recording:
            self.root.after(400, self._close_when_idle)
            return
        self._destroy()

    def _destroy(self) -> None:
        self._closing = True
        self.root.destroy()
