# -*- coding: utf-8 -*-
"""控制台领域模型与界面文案常量。

文案集中在此，UI 层不得散写中文提示（NFR-C05.3）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class ShotKind(str, Enum):
    LOGIN = "登录"
    BUSINESS = "业务"


# 片头/架构动画/分屏合成类镜头不归属单一角色，集中放在虚拟角色“公共镜”下
SHARED_ROLE = "shared"
SHARED_LABEL = "公共镜（片头/合成）"

# 录制方式：auto=有可执行动作表；manual=需人工录屏；composite=需后期合成
RECORD_MODES = ("auto", "manual", "composite")


class ShotStatus(str, Enum):
    PENDING = "未录制"
    RUNNING = "录制中"
    PASSED = "通过"
    FAILED = "失败"
    SKIPPED = "跳过"
    CANCELLED = "已取消"
    PRACTICED = "已演练"


class FailStage(str, Enum):
    PRECHECK = "前置"
    INJECT = "注入"
    RECORD = "录制"
    POST = "后处理"


# 状态 → 界面文本；失败必须带阶段（FR-C07.1 封闭集合）
def fail_text(stage: FailStage | None) -> str:
    return f"失败（{(stage or FailStage.RECORD).value}不通过）" if stage is FailStage.PRECHECK else f"失败（{(stage or FailStage.RECORD).value}失败）"


TEXT: dict[str, str] = {
    "ERR_NO_SESSION": "未检测到 {role} 登录态（已按“操作者已登录”策略不再阻断）",
    "ERR_NO_MEDIA": "该镜素材缺失：{files}，补齐后再录",
    "ERR_TENANT_REQUIRED": "该角色需要租户编码，请填写",
    "ERR_TENANT_FORMAT": "租户编码只能含小写字母、数字、下划线、连字符",
    "ERR_URL": "请填写完整网址（以 http:// 或 https:// 开头）",
    "ERR_ACCOUNT": "账号不能为空",
    "ERR_PASSWORD": "口令不能为空",
    "ERR_SHOT_EMPTY": "请先在镜头清单里选择一个镜头",
    "ERR_TIMELINE": "动作表时间轴为空，无法录制",
    "ERR_MANUAL": "该镜属于“{kind}镜”，没有自动动作表：请按详情里的“画面要点”人工录屏或后期合成",
    "ERR_LOGIN_NOT_RECORDED": "登录类型不录制（登录片段不进成片）：请录每组 S01 的登录界面镜头，如 E03_S01",
    "ERR_DIR": "输出目录不可写：{path}",
    "STATUS_RUNNING": "录制中",
    "STATUS_RUNNING_ACTIVE": "正在录制中：请等当前镜收尾（可点“停止后续”）",
    "STATUS_PASS": "通过",
    "STATUS_CANCEL": "已取消",
    "STATUS_SKIP": "跳过",
    "ARIA_OVER": "超差（偏差 {delta}s，容差 {tol}s）",
    "CONFIRM_CONSUMABLE": "该注入会改变演示数据，且不可自动恢复。确认执行？",
    "CONFIRM_CLOSE_RECORDING": "正在录制，关闭将停止后续镜头。确认退出？",
    "CONFIRM_OVERWRITE": "将覆盖同名成品与日志，确认重录？",
    "SINGLE_INSTANCE": "{msg}；本次未启动。",
    "NO_BUSINESS_SHOT": "该角色暂无业务镜头（登录类型不录制）",
    "TIP_NORMAL": "凭证只存在于本次进程内存，不写入 config.local.json；内核日志按既有规则记录网址与账号，口令不落盘。",
    "TIP_DEFAULT_ENTRY": "无参数启动已进入交互式控制台；批处理请用 --roles / --shot（行为与原来一致）。",
    "TIP_GROUP_NO_INJECT": "顺序录制不执行注入（避免同一模板重复写数据）；需要注入请逐镜录制。",
    "STAGE_IDLE": "就绪",
    "STAGE_AFTER_INJECT_FAIL": "注入失败，按忽略设置继续录制",
    "KIND_MANUAL": "人工",
    "KIND_COMPOSITE": "合成",
    "STATUS_SKIP_MANUAL": "跳过（人工镜）",
    "STATUS_SKIP_LOGIN": "跳过（登录类型）",
    "TIP_SHARED": "公共镜是片头、架构动画、分屏合成类镜头，只提供清单、字幕与配音，不参与自动录制。",
    "GROUP_ONLY_MANUAL": "当前角色只剩人工/合成镜，无自动镜头可顺序录制",
    "STATUS_MANUAL_PRACTICED": "已演练（仅旁白）",
    "STAGE_MANUAL_PREPARE": "人工镜：即将播放旁白并录屏（{sec}s），请在 Edge 窗口按节奏操作",
    "STAGE_MANUAL_PLAY": "▶ 旁白已开始：{sec}s 后自动收尾，请在 Edge 窗口按节奏操作",
    "STAGE_MANUAL_PRACTICE": "▶ 旁白已开始：{sec}s 后结束（合成镜只演练、不录屏）",
    "STAGE_MANUAL_CUES": "旁白提词 {n} 条：录制中按时间点逐句提示",
    "STAGE_MANUAL_CUE": "⏱ {sec:.1f}s「{text}」",
    "TIP_MANUAL_RECORD": "人工镜录制：控制台只负责开窗、播旁白、计时与录屏，画面由你手动操作；到点自动收尾。",
    # [方案A 常驻窗口] 文案讲清“登录只做一次”：用户最关心的是别再每镜登录/退出
    "TIP_PERSISTENT": "常驻窗口（默认开）：全程一个 Edge，登录只做一次，镜头间不登录不退出；关闭后回到逐镜开窗模式。",
    # [手动登录] 显式两步：开浏览器人工登录 → 确认；之后逐镜录制不再登录
    "TIP_LOGIN_FLOW": "手动登录：点“打开浏览器并登录”→在 Edge 里自己登录（可过验证码）→点“我已完成登录”；之后逐镜录制只在该窗口操作，不再登录退出。换账号或登录态失效时点“刷新浏览器重新登录”。",
    "LOGIN_OPENING": "正在打开可见浏览器并进入登录页…",
    "LOGIN_PAGE_READY": "登录页已打开：请在浏览器窗口完成登录，再点“我已完成登录”",
    "LOGIN_CONFIRMING": "正在校验浏览器登录态…",
    "LOGIN_REUSED": "窗口已有登录态，无需重复登录，可直接录制",
    "LOGIN_FAILED": "登录态校验未通过，请确认已在浏览器完成登录后重试",
    # [一键重登] 关窗清态再开干净登录页，区别于首次 open_login 的复用语义
    "LOGIN_REFRESHING": "正在关闭并重新打开浏览器、清除旧登录态…",
    "LOGIN_REFRESHED": "浏览器已刷新、旧登录态已清除：请在浏览器重新登录，再点“我已完成登录”",
}


@dataclass
class ShotEntry:
    shot: str
    title: str
    role: str
    kind: ShotKind
    episode: int | None
    target_seconds: float
    order: int
    action_path: Path
    status: ShotStatus = ShotStatus.PENDING
    raw: dict = field(default_factory=dict)
    error: str = ""
    inject_shot_no: str = ""       # 集内镜号，如 4-1（来自配音分段清单）
    record_mode: str = "auto"      # auto | manual | composite
    scene: str = ""                # 分镜版“画面与操作位置”
    narration_seconds: float | None = None

    @property
    def is_login(self) -> bool:
        return self.kind is ShotKind.LOGIN

    @property
    def is_manual(self) -> bool:
        """无自动动作表：人工录屏或后期合成，控制台只提供清单与素材。"""
        return self.record_mode != "auto"

    @property
    def mode_text(self) -> str:
        return {"auto": "自动", "manual": TEXT["KIND_MANUAL"],
                "composite": TEXT["KIND_COMPOSITE"]}.get(self.record_mode, self.record_mode)

    @property
    def uid(self) -> str:
        """Treeview iid。重复镜号时仍唯一，避免 iid 冲突。"""
        return f"{self.shot}#{self.order}"


@dataclass
class MediaRef:
    kind: str            # "wav" | "srt" | "txt"
    path: Path
    exists: bool
    detail: str = ""


@dataclass
class ShotDetail:
    entry_name: str
    entry_path: str
    target_seconds: float | None
    audio_seconds: float | None
    read_seconds: float | None
    delay_seconds: float | None
    srt_from: float | None
    srt_to: float | None
    srt_offset: float = 0.0
    srt_lines: list[tuple[float, float, str]] = field(default_factory=list)
    media: list[MediaRef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    char_count: int | None = None
    shot_no: str = ""
    scene: str = ""
    narration: str = ""
    record_mode: str = "auto"
    narration_seconds: float | None = None


@dataclass
class CredentialState:
    role: str
    url: str = ""
    account: str = ""
    password: str = ""
    tenant_code: str = ""

    def masked(self) -> dict:
        return {
            "role": self.role,
            "url": self.url,
            "account": mask_account(self.account),
            "tenantCode": self.tenant_code,
        }


def mask_account(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 2:
        return "**"
    return value[0] + "***" + value[-1]


@dataclass
class ShotRuntime:
    entry: ShotEntry
    status: ShotStatus = ShotStatus.PENDING
    attempts: int = 0
    fail_stage: FailStage | None = None
    reason: str = ""
    video: str = ""
    log: str = ""
    frames: list[str] = field(default_factory=list)
    inject_ref: str | None = None
    duration: float | None = None
    target: float | None = None
    delta: float | None = None


@dataclass
class InjectParam:
    name: str
    label: str
    type: str = "text"
    required: bool = True
    default: Any = ""
    example: Any = ""
    options: list[str] = field(default_factory=list)


@dataclass
class InjectTemplate:
    name: str
    role: str
    method: str
    path: str
    body: dict
    params: list[InjectParam]
    consumable: bool
    success: dict | None = None
    count_path: str | None = None
    precondition: str = ""
    notes: str = ""
    headers: dict = field(default_factory=dict)
    token_from: str = "auto"
    source: Path | None = None


@dataclass
class InjectResult:
    ok: bool
    template: str
    http_status: int | None
    code: str | None
    affected_rows: int | str
    duration_ms: int
    error: str = ""
    log_path: str = ""
    masked_params: dict = field(default_factory=dict)
    http_status_note: str = ""


@dataclass
class RunSummary:
    passed: int
    failed: int
    cancelled: int
    notrun: int
    total_ms: int
    fail_list: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""
    skipped: int = 0               # 顺序录制里被跳过的人工/合成镜
