# -*- coding: utf-8 -*-
"""静态校验与交叉引用校验（阶段 A，不启浏览器、不建目录、不写视频）。

规则编号对应技术设计 2.6.1：S01–S20。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

from . import settings
from .specs import (
    CANONICAL_ACTIONS,
    LEGACY_ONLY_ACTIONS,
    EnvironmentProfile,
    EpisodeSpec,
    Level,
    PageSelectors,
    RoleProfile,
    ShotSpec,
    StepSpec,
    selector_page_key,
)

_SHOT_RE = re.compile(r"^E(\d{2})_S(\d{2})$")
_FORBIDDEN_SELECTOR = re.compile(r"(nth-child|:nth|nth=|\btranslate\()", re.IGNORECASE)


@dataclass(frozen=True)
class ConfigIssue:
    code: str
    severity: str  # "error" | "warning"
    file: str
    field: str
    expected: str
    actual: str
    hint: str = ""

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "file": self.file,
            "field": self.field,
            "expected": self.expected,
            "actual": self.actual,
            "hint": self.hint,
        }

    def format(self) -> str:
        tag = "错误" if self.severity == "error" else "警告"
        return f"[{tag}] {self.code} {self.file}::{self.field} 期望={self.expected} 实测={self.actual} {self.hint}".rstrip()


def _err(code: str, file: str, field: str, expected: str, actual: str, hint: str = "") -> ConfigIssue:
    return ConfigIssue(code, "error", file, field, expected, actual, hint)


def _warn(code: str, file: str, field: str, expected: str, actual: str, hint: str = "") -> ConfigIssue:
    return ConfigIssue(code, "warning", file, field, expected, actual, hint)


def _is_inline_selector(target: str) -> bool:
    return target.startswith(("#", ".", "[", ">")) or ">" in target


def validate_environment(env: EnvironmentProfile, recording: Mapping | None = None) -> list[ConfigIssue]:
    """S17 环境档案视频参数与容差。"""
    issues: list[ConfigIssue] = []
    file = "config/environments.json"
    video = env.video or {}
    expect = {"width": 1920, "height": 1080, "fps": 25, "codec": "h264", "pixFmt": "yuv420p"}
    for key, value in expect.items():
        actual = video.get(key)
        if actual != value:
            issues.append(_err("ENV_VIDEO_PARAM_INVALID", file, f"{env.name}.video.{key}", str(value), str(actual)))
    tolerances = env.tolerances or {}
    for key in ("durationSeconds", "nodeLagSeconds", "dualDurationDeltaSeconds", "padLimitSeconds"):
        if key not in tolerances:
            issues.append(_warn("ENV_TOLERANCE_MISSING", file, f"{env.name}.tolerances.{key}", "已定义", "缺失"))
    return issues


def validate_shot(
    shot: ShotSpec,
    *,
    env: EnvironmentProfile | None = None,
    roles: Mapping[str, RoleProfile] | None = None,
    pages: Mapping[str, PageSelectors] | None = None,
    episode: EpisodeSpec | None = None,
    audio_target: float | None = None,
) -> list[ConfigIssue]:
    issues: list[ConfigIssue] = []
    file = f"actions/{shot.shot}.json"

    # S03 镜号一致
    match = _SHOT_RE.match(shot.shot)
    if not match:
        issues.append(_err("SHOT_ID_MISMATCH", file, "shot", "匹配 ^E\\d{2}_S\\d{2}$", shot.shot))
    elif int(match.group(1)) != shot.episode:
        issues.append(_err("SHOT_ID_MISMATCH", file, "episode", f"集号 {match.group(1)}", str(shot.episode)))

    # S04 标题
    if not (1 <= len(shot.title) <= 40) or "\n" in shot.title:
        issues.append(_err("TITLE_INVALID", file, "title", "1~40 字且无换行", f"{len(shot.title)} 字"))

    # S05 等级
    if episode is not None:
        entry = next((s for s in episode.shots if s.shot == shot.shot), None)
        if entry is not None and entry.level != shot.level:
            issues.append(_err("LEVEL_MISMATCH", file, "level", entry.level.value, shot.level.value))
    else:
        issues.append(_warn("LEVEL_UNVERIFIED", file, "level", "与集清单一致", "集清单缺失，降级告警"))

    # S06 时长
    if audio_target is None:
        issues.append(_warn("TARGET_SECONDS_UNVERIFIED", file, "targetSeconds", "与音频清单一致", "音频清单缺失，降级告警"))
    elif abs(audio_target - shot.target_seconds) > 0.1 + 1e-9:
        issues.append(_err("TARGET_SECONDS_MISMATCH", file, "targetSeconds", f"{audio_target}", f"{shot.target_seconds}"))

    # S07 入口引用
    if env is not None and shot.entry not in (env.entrypoints or {}):
        issues.append(_err("ENTRY_NOT_FOUND", file, "entry", f"环境 {env.name} 的 entrypoints 键", shot.entry))

    # S08 角色引用
    if roles is not None:
        if shot.roles.main not in roles:
            issues.append(_err("ROLE_NOT_FOUND", file, "roles.main", "存在的角色键", shot.roles.main))
        if shot.roles.sub is not None:
            if shot.roles.sub not in roles:
                issues.append(_err("ROLE_NOT_FOUND", file, "roles.sub", "存在的角色键", shot.roles.sub))
            elif shot.roles.sub == shot.roles.main:
                issues.append(_err("ROLE_NOT_FOUND", file, "roles.sub", "与主端不同的角色", shot.roles.sub))
        for key in filter(None, (shot.roles.main, shot.roles.sub)):
            role = roles.get(key)
            if role is None:
                continue
            for step in shot.timeline:
                if step.action in role.forbidden_actions:
                    issues.append(
                        _err("ROLE_FORBIDDEN_ACTION", file, f"timeline[{step.index}].action", f"{key} 禁止该动作", step.action,
                             hint="游客角色不得引用登录/输入/对话框等动作")
                    )

    # S09 时间轴
    if not shot.timeline:
        issues.append(_err("TIMELINE_NOT_MONOTONIC", file, "timeline", "非空", "空"))
    else:
        last_at = -1.0
        for step in shot.timeline:
            if step.at < last_at - 1e-9:
                issues.append(_err("TIMELINE_NOT_MONOTONIC", file, f"timeline[{step.index}].at", "单调不减", f"{step.at}"))
            last_at = step.at
            if step.until is not None:
                if step.until < step.at - 1e-9:
                    issues.append(_err("TIMELINE_NOT_MONOTONIC", file, f"timeline[{step.index}].until", ">= at", f"{step.until}"))
                if step.until > shot.target_seconds + 0.001:
                    issues.append(
                        _err("TIMELINE_OVERRUN", file, f"timeline[{step.index}].until", f"<= {shot.target_seconds}", f"{step.until}",
                             hint="最后一步超出目标时长；请压缩停顿或同步修改音频清单/集清单")
                    )

    # S10 动作登记
    allowed = CANONICAL_ACTIONS | LEGACY_ONLY_ACTIONS
    for step in shot.timeline:
        if step.action not in allowed:
            issues.append(_err("ACTION_NOT_REGISTERED", file, f"timeline[{step.index}].action", "注册表内动作", step.action))
        if step.action.startswith(("input.", "select.", "pointer.", "scroll.", "feedback.", "dialog.")) and not step.target and step.action not in ("scroll.by",):
            issues.append(_err("ACTION_PARAM_MISSING", file, f"timeline[{step.index}].target", "需要 target", "缺失"))

    # S11 选择器引用
    issues.extend(_validate_step_targets(shot, pages))

    # S12 断言声明
    if not shot.assertions and not shot.assertions_declared.declared:
        issues.append(_err("ASSERTION_REASON_MISSING", file, "assertionsDeclared", "无断言时必须 declared=true 且给 reason", "未声明"))
    elif not shot.assertions and not shot.assertions_declared.reason:
        issues.append(_err("ASSERTION_REASON_MISSING", file, "assertionsDeclared.reason", "非空理由", "空"))

    # S13 抽帧
    frames = shot.frames
    if not (1 <= frames.count <= 5):
        issues.append(_err("FRAME_PLAN_INVALID", file, "frames.count", "1~5", str(frames.count)))
    if frames.mode.value == "ratio" and frames.ratios:
        if any(not (0.0 < r < 1.0) for r in frames.ratios):
            issues.append(_err("FRAME_PLAN_INVALID", file, "frames.ratios", "∈(0,1)", str(frames.ratios)))
    if frames.points and any(p > shot.target_seconds + 0.001 for p in frames.points):
        issues.append(_err("FRAME_PLAN_INVALID", file, "frames.points", f"<= {shot.target_seconds}", str(frames.points)))

    # S14 双端
    if shot.dual is not None and shot.dual.enabled:
        if not shot.dual.left or not shot.dual.right:
            issues.append(_err("DUAL_SPEC_INVALID", file, "dual.left/right", "两端齐全", "缺失"))
        if shot.dual.max_duration_delta_seconds > 0.5 + 1e-9:
            issues.append(_err("DUAL_SPEC_INVALID", file, "dual.maxDurationDeltaSeconds", "<= 0.5", str(shot.dual.max_duration_delta_seconds)))

    return issues


def _validate_step_targets(shot: ShotSpec, pages: Mapping[str, PageSelectors] | None) -> list[ConfigIssue]:
    issues: list[ConfigIssue] = []
    file = f"actions/{shot.shot}.json"
    # legacy v1 动作表按设计把选择器直接写在 selector 字段，运行时也读原字段；
    # 对它们逐条发 LEGACY_INLINE 告警只会淹没真实错误，v2 手写语义名才要求入库。
    legacy_inline_ok = shot.normalized_from == "legacy"
    for step in shot.timeline:
        target = step.target
        if not target:
            continue
        if _is_inline_selector(target):
            if _FORBIDDEN_SELECTOR.search(target):
                issues.append(_err("SELECTOR_FORBIDDEN_FORM", file, f"timeline[{step.index}].target", "语义名或 id/css", target,
                                   hint="禁止 nth-child/坐标/索引链"))
            elif not legacy_inline_ok:
                issues.append(_warn("SELECTOR_LEGACY_INLINE", file, f"timeline[{step.index}].target", "语义名", target,
                                    hint="v2 动作表应迁入选择器库"))
            continue
        if pages is None:
            continue
        page = selector_page_key(target)
        page_selectors = pages.get(page)
        if page_selectors is None or target not in page_selectors.controls:
            issues.append(_err("SELECTOR_NOT_FOUND", file, f"timeline[{step.index}].target", "选择器库中存在该语义名", target))
    return issues


def validate_episode(episode: EpisodeSpec) -> list[ConfigIssue]:
    """S15 集清单：镜号不重复、依赖存在且无环。"""
    issues: list[ConfigIssue] = []
    file = f"episodes/第{episode.episode}集.json"
    seen: set[str] = set()
    for entry in episode.shots:
        if entry.shot in seen:
            issues.append(_err("EPISODE_SHOT_DUPLICATE", file, "shots", "镜号唯一", entry.shot))
        seen.add(entry.shot)
    for entry in episode.shots:
        for dep in entry.depends_on:
            if dep not in seen:
                issues.append(_err("EPISODE_SHOT_DUPLICATE", file, f"{entry.shot}.dependsOn", "依赖的镜头存在", dep))
    if _has_cycle({s.shot: s.depends_on for s in episode.shots}):
        issues.append(_err("EPISODE_DEPENDENCY_CYCLE", file, "shots[].dependsOn", "无环", "存在环"))
    return issues


def _has_cycle(graph: Mapping[str, tuple[str, ...]]) -> bool:
    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        if state.get(node) == 1:
            return True
        if state.get(node) == 2:
            return False
        state[node] = 1
        for nxt in graph.get(node, ()):
            if nxt in graph and visit(nxt):
                return True
        state[node] = 2
        return False

    return any(visit(node) for node in list(graph))


def validate_selectors(pages: Mapping[str, PageSelectors]) -> list[ConfigIssue]:
    """S16 选择器库：语义名唯一、策略非空、禁用写法。"""
    issues: list[ConfigIssue] = []
    seen: dict[str, str] = {}
    for page, selectors in pages.items():
        file = f"selectors/{page}.json"
        for name, control in selectors.controls.items():
            if name in seen:
                issues.append(_err("SELECTOR_DUPLICATE", file, name, "全局唯一", f"与 {seen[name]} 重复"))
            seen[name] = file
            if not control.strategies:
                issues.append(_err("SELECTOR_STRATEGY_EMPTY", file, name, "策略非空", "空"))
            for strategy in control.strategies:
                if strategy.kind == "css" and strategy.value and _FORBIDDEN_SELECTOR.search(strategy.value):
                    issues.append(_err("SELECTOR_FORBIDDEN_FORM", file, f"{name}.strategies", "单层 css", strategy.value))
    return issues


def has_error(issues: list[ConfigIssue]) -> bool:
    return any(i.severity == "error" for i in issues)


def format_issues(issues: list[ConfigIssue]) -> str:
    return "\n".join(i.format() for i in issues)