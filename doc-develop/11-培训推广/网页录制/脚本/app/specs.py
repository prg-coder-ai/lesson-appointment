# -*- coding: utf-8 -*-
"""配置与运行态强类型模型。

配置对象加载后冻结（frozen=True），运行期不得回写；运行态对象仅由运行产生。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Mapping


class Level(str, Enum):
    A = "A"
    B = "B"
    C = "C"


class Side(str, Enum):
    LEFT = "left"
    RIGHT = "right"


class FrameMode(str, Enum):
    RATIO = "ratio"
    EXPLICIT = "explicit"


class AssertionType(str, Enum):
    URL = "url"
    ATTRIBUTE = "attribute"
    TEXT_VISIBLE = "textVisible"
    LIST_RESULT = "listResult"
    CROSS_END = "crossEnd"
    FLOW_RESULT = "flowResult"


# 十类动作的 26 个规范名（封闭集合，注册表以此为准）
CANONICAL_ACTIONS: frozenset[str] = frozenset(
    {
        "navigate.goto",
        "navigate.back",
        "wait.visible",
        "wait.idle",
        "wait.duration",
        "wait.url",
        "input.typeText",
        "input.clear",
        "input.press",
        "select.option",
        "select.checkbox",
        "select.switch",
        "select.tab",
        "pointer.move",
        "pointer.hover",
        "pointer.click",
        "scroll.by",
        "scroll.intoView",
        "scroll.toBottom",
        "feedback.toastStay",
        "feedback.validationStay",
        "feedback.loadingWait",
        "file.upload",
        "dialog.confirm",
        "dialog.alert",
        "composite.login",
    }
)

# 仅用于归一 legacy，不属于 26 个规范名，但静态校验允许出现在 legacy 表中。
# 2026-12-15 补入实际 57 张 legacy 动作表已在用的归一名：这些名字由真实录制脚本
# 与 legacy_runner 共同约定，若不放行，--check-config 会把已可录制的步骤误判为未登记动作。
# 保持 CANONICAL_ACTIONS 仍是封闭 26 项，避免把 legacy 专有动作写成 v2 规范。
LEGACY_ONLY_ACTIONS: frozenset[str] = frozenset(
    {"assert.attribute", "dialog.click", "assert.text", "wait.hidden", "data.fetch"}
)


def selector_page_key(target: str) -> str:
    """从选择器文本取页面档案名（div.menu-item[...] → div，button[title=...] → button）。

    不能按第一个 '.' 单独切：legacy 表里还有 button[title=...] / a:has-text(...) 这类
    无点选择器，按 '.' 切会把整段 CSS 当页面名，而 Windows 文件名又禁止引号，
    最终既加载不到选择器库，也无法落盘对应的页面档案。
    """
    end = min((target.find(ch) for ch in ".[" if ch in target), default=-1)
    colon = target.find(":")
    cuts = [i for i in (end, colon) if i > 0]
    return target[: min(cuts)] if cuts else target

# legacy 动作名 -> 规范名（None 表示忽略）
LEGACY_ACTION_ALIASES: Mapping[str, str | None] = {
    "type": "input.typeText",
    "selectOverlay": "select.option",
    "assertReadonly": "assert.attribute",
    "hover": "pointer.hover",
    "click": "pointer.click",
    "waitUrl": "wait.url",
    "hold": "wait.duration",
    "end": None,
}


@dataclass(frozen=True)
class SelectorStrategy:
    kind: Literal["id", "role", "dataNode", "text", "css"]
    value: str | None = None
    role: str | None = None
    name: str | None = None
    exact: bool = False


@dataclass(frozen=True)
class ControlSpec:
    name: str
    desc: str
    strategies: tuple[SelectorStrategy, ...]
    scope: Literal["page", "row"] = "page"
    expect: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PageSelectors:
    schema_version: int
    page: str
    entry: str | None
    controls: Mapping[str, ControlSpec] = field(default_factory=dict)


@dataclass(frozen=True)
class StepSpec:
    index: int
    at: float
    until: float | None
    action: str
    target: str | None
    params: Mapping[str, Any] = field(default_factory=dict)
    label: str = ""
    optional: bool = False
    sync: bool = False

    @property
    def budget(self) -> float:
        if self.until is None:
            return 0.0
        return max(0.0, float(self.until) - float(self.at))


@dataclass(frozen=True)
class AssertionSpec:
    type: AssertionType
    target: str | None
    expect: Any
    name: str
    at: float | None = None


@dataclass(frozen=True)
class AssertionsDeclared:
    declared: bool
    reason: str = ""


@dataclass(frozen=True)
class FramePlan:
    mode: FrameMode = FrameMode.RATIO
    count: int = 3
    ratios: tuple[float, ...] = (0.07, 0.55, 0.93)
    points: tuple[float, ...] = ()

    def resolve(self, target_seconds: float) -> tuple[float, ...]:
        """解析出相对于 T0 的抽帧时刻（秒），两位小数。"""
        from decimal import ROUND_HALF_UP, Decimal

        if self.mode is FrameMode.EXPLICIT or self.points:
            return tuple(float(p) for p in self.points[: self.count])
        target = Decimal(str(target_seconds))
        resolved: list[float] = []
        for ratio in self.ratios[: self.count]:
            value = (target * Decimal(str(ratio))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            resolved.append(float(value))
        return tuple(resolved)


@dataclass(frozen=True)
class RoleBinding:
    main: str
    sub: str | None = None


@dataclass(frozen=True)
class DataRequirement:
    semantic: str
    expected_state: str = ""
    count: int = 1
    hint: str = ""
    probe: str | None = None
    manual_confirm: bool = False


@dataclass(frozen=True)
class ConsumableSpec:
    enabled: bool = False
    required_count: int = 0
    reset_hint: str = ""


@dataclass(frozen=True)
class PreconditionSpec:
    data: tuple[DataRequirement, ...] = ()
    consumable: ConsumableSpec = field(default_factory=ConsumableSpec)


@dataclass(frozen=True)
class BadgeSpec:
    enabled: bool = False
    text: str = ""
    corner: Literal["bottom-right", "bottom-left", "top-right", "top-left"] = "bottom-right"


@dataclass(frozen=True)
class AnnotateSpec:
    target: str
    style: Literal["ring", "box"] = "ring"
    at: float = 0.0
    until: float = 0.0


@dataclass(frozen=True)
class CalloutSpec:
    target: str
    text: str
    at: float = 0.0
    until: float = 0.0


@dataclass(frozen=True)
class WatermarkSpec:
    enabled: bool = True
    text: str = ""
    opacity: float = 0.18


@dataclass(frozen=True)
class EnhanceSpec:
    cursor: bool = True
    ripple: bool = True
    badge: BadgeSpec | None = None
    readonly_mask: bool = True
    select_overlay: bool = True
    annotate: tuple[AnnotateSpec, ...] = ()
    callout: tuple[CalloutSpec, ...] = ()
    watermark: WatermarkSpec | None = None
    focus_ring: bool = False


@dataclass(frozen=True)
class SidePlan:
    role: str
    entry: str
    timeline: tuple[StepSpec, ...] = ()


@dataclass(frozen=True)
class DualSpec:
    enabled: bool
    layout: Literal["side_by_side"] = "side_by_side"
    primary_side: Side = Side.LEFT
    left: SidePlan | None = None
    right: SidePlan | None = None
    cross_assertions: tuple[AssertionSpec, ...] = ()
    max_duration_delta_seconds: float = 0.5


@dataclass(frozen=True)
class ShotSpec:
    schema_version: int
    shot: str
    episode: int
    title: str
    level: Level
    target_seconds: float
    entry: str
    roles: RoleBinding
    preconditions: PreconditionSpec | None
    timeline: tuple[StepSpec, ...]
    assertions: tuple[AssertionSpec, ...]
    assertions_declared: AssertionsDeclared
    frames: FramePlan
    enhance: EnhanceSpec
    dual: DualSpec | None
    notes: str
    fingerprint: str
    normalized_from: str | None = None


@dataclass(frozen=True)
class EpisodeShotEntry:
    shot: str
    level: Level
    skip: bool = False
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class EpisodeSpec:
    schema_version: int
    episode: int
    title: str
    total_seconds: float
    order_rule: str = "shot_asc"
    data_package: tuple[str, ...] = ()
    shots: tuple[EpisodeShotEntry, ...] = ()


@dataclass(frozen=True)
class RoleProfile:
    key: str
    label: str
    entry: str = "login"
    identity: Mapping[str, str] | None = None
    tenant_code: Mapping[str, Any] | None = None
    landing: Mapping[str, str] = field(default_factory=dict)
    credential_keys: tuple[str, ...] = ()
    forbidden_actions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class EnvironmentProfile:
    name: str
    label: str
    base_url: str
    entrypoints: Mapping[str, str] = field(default_factory=dict)
    readiness: tuple[Mapping[str, Any], ...] = ()
    video: Mapping[str, Any] = field(default_factory=dict)
    tolerances: Mapping[str, float] = field(default_factory=dict)
    launch: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DurationReport:
    target: float
    raw: float | None = None
    before_calibration: float | None = None
    final: float | None = None
    delta: float | None = None
    padded_seconds: float = 0.0


@dataclass(frozen=True)
class ArtifactSet:
    raw: str | None = None
    output: str | None = None
    frames: tuple[str, ...] = ()
    log: str | None = None


@dataclass(frozen=True)
class QcReport:
    passed: bool = False
    rules: tuple[Mapping[str, Any], ...] = ()
    frame_stats: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ShotResult:
    shot: str
    status: Literal["passed", "failed", "skipped", "blocked"] = "failed"
    fingerprint: str = ""
    started_at: str = ""
    finished_at: str = ""
    duration: DurationReport | None = None
    artifacts: ArtifactSet | None = None
    qc: QcReport | None = None
    error: str | None = None


@dataclass(frozen=True)
class ShotState:
    status: Literal["passed", "failed", "skipped", "blocked", "pending"] = "pending"
    attempts: int = 0
    fingerprint: str = ""
    qc_passed: bool = False


@dataclass(frozen=True)
class EpisodeState:
    episode: int
    run_id: str = ""
    updated_at: str = ""
    shots: Mapping[str, ShotState] = field(default_factory=dict)