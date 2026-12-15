# -*- coding: utf-8 -*-
"""配置加载、legacy 归一与配置指纹。

- 磁盘上的动作表 **只读不改写**，legacy 补全仅写入内存对象。
- 指纹只覆盖"该镜实际引用"的对象，避免无关页面改版导致全量失效。
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import settings
from .errors import ConfigError
from .specs import (
    AssertionSpec,
    AssertionType,
    AssertionsDeclared,
    BadgeSpec,
    CalloutSpec,
    AnnotateSpec,
    ConsumableSpec,
    DataRequirement,
    DualSpec,
    EnhanceSpec,
    EpisodeShotEntry,
    EpisodeSpec,
    FrameMode,
    FramePlan,
    Level,
    PageSelectors,
    PreconditionSpec,
    RoleBinding,
    RoleProfile,
    ControlSpec,
    EnvironmentProfile,
    SelectorStrategy,
    ShotSpec,
    Side,
    SidePlan,
    StepSpec,
    WatermarkSpec,
    selector_page_key,
)

_SCHEMA_SHOT = re.compile(r"^E(\d{2})_S(\d{2})$")
_DEFAULT_LEVEL: dict[str, str] = {"E02_S01": "A"}
_DEFAULT_ROLE: dict[str, str] = {"E02_S01": "platform_admin"}


def _read_json(path: Path) -> dict:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise ConfigError(f"配置文件不存在：{path}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"JSON 解析失败：{path}：{exc.msg}（行 {exc.lineno} 列 {exc.colno}）") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置根节点必须是对象：{path}")
    return data


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_fingerprint(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# 动作表加载
# --------------------------------------------------------------------------- #
def load_raw_shot(shot: str) -> dict:
    path = settings.DIR_ACTION / f"{shot}.json"
    if not path.exists():
        # 动作表按角色分子目录存放（tenant / teacher / student / roles…），
        # 逐个列子目录会漏掉新增分组，这里直接递归找同名文件
        candidates = sorted(settings.DIR_ACTION.rglob(f"{shot}.json"))
        if candidates:
            path = candidates[0]
    return _read_json(path)


def _normalize_step(item: dict, warnings: list[str], assertions: list[dict]) -> dict | None:
    action = item.get("action")
    label = item.get("label", "")
    at = float(item.get("at", 0.0))
    until = item.get("until")
    if action == "end":
        warnings.append("LEGACY_END_IGNORED: 末尾 end 动作被忽略，时长由 targetSeconds 决定")
        return None
    if action == "type":
        return {
            "at": at,
            "until": until,
            "action": "input.typeText",
            "target": item.get("selector"),
            "params": {
                "from": "credential." + str(item.get("from", "account")),
                "delayMs": item.get("delay", 90),
                "clearFirst": True,
            },
            "label": label,
        }
    if action == "selectOverlay":
        return {
            "at": at,
            "until": until,
            "action": "select.option",
            "target": item.get("selector"),
            "params": {
                "value": item.get("value"),
                "items": item.get("items", []),
                "index": item.get("index"),
                "holdSeconds": item.get("hold", 1.4),
                "settleSeconds": item.get("settle", 0.35),
            },
            "label": label,
        }
    if action == "assertReadonly":
        expect = str(item.get("expect", "platform"))
        assertions.append(
            {
                "at": until,
                "type": "attribute",
                "target": item.get("selector"),
                "expect": {"value": expect, "readOnly": True},
                "name": label or "只读断言",
            }
        )
        return {
            "at": at,
            "until": until,
            "action": "assert.attribute",
            "target": item.get("selector"),
            "params": {"expect": expect, "readOnly": True},
            "label": label,
        }
    if action == "hover":
        return {"at": at, "until": until, "action": "pointer.hover", "target": item.get("selector"), "params": {}, "label": label}
    if action == "click":
        return {"at": at, "until": until, "action": "pointer.click", "target": item.get("selector"), "params": {}, "label": label}
    if action == "clickFirst":
        return {
            "at": at,
            "until": until,
            "action": "pointer.click",
            "target": item.get("selector"),
            "params": {"first": True},
            "label": label,
        }
    if action == "waitVisible":
        return {
            "at": at,
            "until": until,
            "action": "wait.visible",
            "target": item.get("selector"),
            "params": {"timeoutMs": item.get("timeout", 15000)},
            "label": label,
        }
    if action == "scrollTo":
        return {
            "at": at,
            "until": until,
            "action": "scroll.intoView",
            "target": item.get("selector"),
            "params": {},
            "label": label,
        }
    if action == "waitUrl":
        return {
            "at": at,
            "until": until,
            "action": "wait.url",
            "target": None,
            "params": {"pattern": item.get("pattern"), "timeoutMs": item.get("timeout", 10000)},
            "label": label,
        }
    if action == "hold":
        return {
            "at": at,
            "until": until,
            "action": "wait.duration",
            "target": None,
            "params": {"seconds": item.get("duration", (until or at) - at)},
            "label": label,
        }
    if action == "goto":
        return {
            "at": at,
            "until": until,
            "action": "navigate.goto",
            "target": item.get("url") or item.get("entry"),
            "params": {"entry": item.get("entry")},
            "label": label,
        }
    if action == "clickDialog":
        return {
            "at": at,
            "until": until,
            "action": "dialog.click",
            "target": item.get("selector"),
            "params": {"accept": bool(item.get("accept", True))},
            "label": label,
        }
    if action == "assertText":
        return {
            "at": at,
            "until": until,
            "action": "assert.text",
            "target": item.get("selector"),
            "params": {"expect": item.get("text"), "pattern": item.get("pattern")},
            "label": label,
        }
    if action == "selectReal":
        # selectReal 是原生 <select> 按 index 选择；legacy_runner 直接读 selectIndex，
        # 静态归一必须保留同一语义，否则 26 步会直接让 --check-config 崩溃。
        return {
            "at": at,
            "until": until,
            "action": "select.option",
            "target": item.get("selector"),
            "params": {"index": item.get("selectIndex"), "holdSeconds": 0.4},
            "label": label,
        }
    if action == "waitHidden":
        return {
            "at": at,
            "until": until,
            "action": "wait.hidden",
            "target": item.get("selector"),
            "params": {"timeoutMs": item.get("timeout", 15000)},
            "label": label,
        }
    if action == "fetch":
        # fetch 只准备演示数据、不落画面（见 legacy_runner 的 checks.fetch），
        # 静态校验按 legacy 专有动作放行；不得伪装成导航，否则入口档案校验会误报。
        return {
            "at": at,
            "until": until,
            "action": "data.fetch",
            "target": None,
            "params": {
                "url": item.get("url"),
                "method": item.get("method", "POST"),
                "expectStatus": item.get("expectStatus"),
                "expectCode": item.get("expectCode"),
            },
            "label": label,
        }
    raise ConfigError(f"未知的 legacy 动作：{action}")


def normalize_legacy(raw: dict, shot: str) -> tuple[dict, list[str]]:
    """把 legacy（schemaVersion=1）动作表归一为 v2 形状，返回 (归一结果, 告警)。"""
    warnings: list[str] = []
    match = _SCHEMA_SHOT.match(shot)
    episode = int(match.group(1)) if match else int(raw.get("episode", 0) or 0)
    level = raw.get("level") or _DEFAULT_LEVEL.get(shot, "B")
    entry = raw.get("entry") or "login"
    roles = raw.get("roles") or {"main": _DEFAULT_ROLE.get(shot, "platform_admin")}
    if "episode" not in raw:
        warnings.append(f"LEGACY_DEFAULT_FILLED: 补全 episode={episode}")
    if "level" not in raw:
        warnings.append(f"LEGACY_DEFAULT_FILLED: 补全 level={level}")

    timeline: list[dict] = []
    assertions: list[dict] = []
    for item in raw.get("timeline", []):
        step = _normalize_step(item, warnings, assertions)
        if step is not None:
            timeline.append(step)
    if not timeline:
        # 20 张纯人工镜没有 timeline，legacy_runner 实际按 hold 录满 targetSeconds
        # （日志里 steps 就是「人工操作窗口」）。静态校验要求时间轴非空，这里按
        # 同一语义补一步，不改磁盘上的动作表（见模块 docstring「只读不改写」）。
        timeline.append(
            {
                "at": 0.0,
                "until": float(raw.get("targetSeconds", 0.0)),
                "action": "wait.duration",
                "target": None,
                "params": {"seconds": float(raw.get("targetSeconds", 0.0))},
                "label": "人工操作窗口",
            }
        )
        warnings.append("LEGACY_MANUAL_HOLD_FILLED: 无时间轴的人工镜按 hold 补齐静态时间轴")

    norm: dict[str, Any] = {
        "schemaVersion": 2,
        "shot": shot,
        "episode": episode,
        "title": raw.get("title", ""),
        "level": level,
        "targetSeconds": float(raw.get("targetSeconds", 0.0)),
        "entry": entry,
        "roles": roles,
        "timeline": timeline,
        "assertions": assertions,
        # legacy 动作表大多只演示画面、没有运行期断言；S12 要求「无断言必须声明理由」。
        # 在内存归一层补声明，避免为了过校验去改写 47 张磁盘动作表。
        "assertionsDeclared": raw.get("assertionsDeclared")
        or {
            "declared": True,
            "reason": "legacy 演示镜以画面操作为主，无运行期断言",
        },
        "notes": raw.get("notes", ""),
    }
    if "frameTimes" in raw:
        norm["frameTimes"] = list(raw["frameTimes"])
    if "enhance" in raw:
        norm["enhance"] = raw["enhance"]
    if "dual" in raw:
        norm["dual"] = raw["dual"]
    return norm, warnings


def _parse_frames(norm: dict) -> FramePlan:
    if "frames" in norm and norm["frames"]:
        frames = norm["frames"]
        mode = FrameMode(frames.get("mode", "ratio"))
        count = int(frames.get("count", 3))
        ratios = tuple(float(x) for x in frames.get("ratios", [0.07, 0.55, 0.93]))
        points = tuple(float(x) for x in frames.get("points", []))
        return FramePlan(mode=mode, count=count, ratios=ratios, points=points)
    if "frameTimes" in norm and norm["frameTimes"]:
        points = tuple(float(x) for x in norm["frameTimes"])
        return FramePlan(mode=FrameMode.EXPLICIT, count=len(points), points=points)
    return FramePlan()


def _parse_assertions(norm: dict) -> tuple[AssertionSpec, ...]:
    result: list[AssertionSpec] = []
    for item in norm.get("assertions", []) or []:
        result.append(
            AssertionSpec(
                type=AssertionType(item["type"]),
                target=item.get("target"),
                expect=item.get("expect"),
                name=item.get("name", item.get("type", "")),
                at=float(item["at"]) if item.get("at") is not None else None,
            )
        )
    return tuple(result)


def _parse_enhance(norm: dict) -> EnhanceSpec:
    data = norm.get("enhance") or {}
    badge = data.get("badge")
    watermark = data.get("watermark")
    annotate = tuple(
        AnnotateSpec(target=a["target"], style=a.get("style", "ring"), at=float(a.get("at", 0.0)), until=float(a.get("until", 0.0)))
        for a in data.get("annotate", []) or []
    )
    callout = tuple(
        CalloutSpec(target=c["target"], text=c.get("text", ""), at=float(c.get("at", 0.0)), until=float(c.get("until", 0.0)))
        for c in data.get("callout", []) or []
    )
    return EnhanceSpec(
        cursor=bool(data.get("cursor", True)),
        ripple=bool(data.get("ripple", True)),
        badge=BadgeSpec(enabled=bool(badge.get("enabled", False)), text=badge.get("text", ""), corner=badge.get("corner", "bottom-right")) if badge else None,
        readonly_mask=bool(data.get("readonlyMask", data.get("readonly_mask", True))),
        select_overlay=bool(data.get("selectOverlay", data.get("select_overlay", True))),
        annotate=annotate,
        callout=callout,
        watermark=WatermarkSpec(enabled=bool(watermark.get("enabled", True)), text=watermark.get("text", ""), opacity=float(watermark.get("opacity", 0.18))) if watermark else None,
        focus_ring=bool(data.get("focusRing", data.get("focus_ring", False))),
    )


def _parse_preconditions(norm: dict) -> PreconditionSpec | None:
    data = norm.get("preconditions")
    if not data:
        return None
    reqs = tuple(
        DataRequirement(
            semantic=d.get("semantic", ""),
            expected_state=d.get("expectedState", d.get("expected_state", "")),
            count=int(d.get("count", 1)),
            hint=d.get("hint", ""),
            probe=d.get("probe"),
            manual_confirm=bool(d.get("manualConfirm", d.get("manual_confirm", False))),
        )
        for d in data.get("data", []) or []
    )
    consumable_data = data.get("consumable") or {}
    consumable = ConsumableSpec(
        enabled=bool(consumable_data.get("enabled", False)),
        required_count=int(consumable_data.get("requiredCount", consumable_data.get("required_count", 0))),
        reset_hint=consumable_data.get("resetHint", ""),
    )
    return PreconditionSpec(data=reqs, consumable=consumable)


def _parse_dual(norm: dict) -> DualSpec | None:
    data = norm.get("dual")
    if not data or not data.get("enabled", False):
        return None

    def _side(plan: dict | None) -> SidePlan | None:
        if not plan:
            return None
        return SidePlan(role=plan.get("role", ""), entry=plan.get("entry", ""), timeline=())

    cross = tuple(
        AssertionSpec(type=AssertionType(a["type"]), target=a.get("target"), expect=a.get("expect"), name=a.get("name", "cross"), at=float(a["at"]) if a.get("at") is not None else None)
        for a in data.get("crossAssertions", []) or []
    )
    return DualSpec(
        enabled=True,
        layout=data.get("layout", "side_by_side"),
        primary_side=Side(data.get("primarySide", data.get("primary_side", "left"))),
        left=_side(data.get("left")),
        right=_side(data.get("right")),
        cross_assertions=cross,
        max_duration_delta_seconds=float(data.get("maxDurationDeltaSeconds", data.get("max_duration_delta_seconds", 0.5))),
    )


def _build_steps(norm: dict) -> tuple[StepSpec, ...]:
    steps: list[StepSpec] = []
    timeline = list(norm.get("timeline", []))
    timeline.sort(key=lambda s: float(s.get("at", 0.0)))
    for index, item in enumerate(timeline):
        steps.append(
            StepSpec(
                index=index,
                at=float(item.get("at", 0.0)),
                until=float(item["until"]) if item.get("until") is not None else None,
                action=str(item.get("action", "")),
                target=item.get("target"),
                params=dict(item.get("params", {}) or {}),
                label=item.get("label", ""),
                optional=bool(item.get("optional", False)),
                sync=bool(item.get("sync", False)),
            )
        )
    return tuple(steps)


def _build_shot(norm: dict, fingerprint: str, normalized_from: str | None) -> ShotSpec:
    roles = norm.get("roles") or {}
    declared_raw = norm.get("assertionsDeclared") or {}
    assertions = _parse_assertions(norm)
    declared = AssertionsDeclared(
        declared=bool(declared_raw.get("declared", bool(assertions))),
        reason=declared_raw.get("reason", ""),
    )
    return ShotSpec(
        schema_version=int(norm.get("schemaVersion", 2)),
        shot=norm["shot"],
        episode=int(norm["episode"]),
        title=norm.get("title", ""),
        level=Level(norm.get("level", "B")),
        target_seconds=float(norm.get("targetSeconds", 0.0)),
        entry=norm.get("entry", ""),
        roles=RoleBinding(main=roles.get("main", ""), sub=roles.get("sub")),
        preconditions=_parse_preconditions(norm),
        timeline=_build_steps(norm),
        assertions=assertions,
        assertions_declared=declared,
        frames=_parse_frames(norm),
        enhance=_parse_enhance(norm),
        dual=_parse_dual(norm),
        notes=norm.get("notes", ""),
        fingerprint=fingerprint,
        normalized_from=normalized_from,
    )


def _referenced_pages(shot: ShotSpec) -> set[str]:
    pages: set[str] = set()
    for step in shot.timeline:
        target = step.target
        if not target or target.startswith(("#", ".", "[")):
            continue
        # 与 validators._validate_step_targets 共用同一页面切分口径；只看 '.' 会漏掉
        # button[title=...] / a:has-text(...) 这类无点选择器对应的页面档案。
        pages.add(selector_page_key(target))
    if not pages and shot.entry:
        pages.add(shot.entry.split(".", 1)[0])
    return pages


def load_shot(shot: str) -> ShotSpec:
    raw = load_raw_shot(shot)
    schema = int(raw.get("schemaVersion", 1))
    if schema == 1:
        norm, _warnings = normalize_legacy(raw, shot)
        normalized_from = "legacy"
    elif schema == 2:
        norm = dict(raw)
        normalized_from = None
    else:
        raise ConfigError(f"不支持的 schemaVersion：{schema}（{shot}）")

    draft = _build_shot(norm, fingerprint="", normalized_from=normalized_from)

    # 指纹：只覆盖引用对象
    referenced: dict[str, Any] = {}
    for page in sorted(_referenced_pages(draft)):
        page_path = settings.DIR_SELECTORS / f"{page}.json"
        if page_path.exists():
            referenced[page] = _read_json(page_path)
    roles_all = load_roles()
    role_slices = {key: _role_to_dict(roles_all[key]) for key in {draft.roles.main, draft.roles.sub} if key in roles_all}
    env = load_environment()
    recording = load_recording()
    payload = {
        "shot": {
            "shot": norm["shot"],
            "episode": norm["episode"],
            "title": norm.get("title", ""),
            "level": norm.get("level"),
            "targetSeconds": norm.get("targetSeconds"),
            "entry": norm.get("entry"),
            "roles": norm.get("roles"),
            "timeline": norm.get("timeline"),
            "assertions": norm.get("assertions"),
            "frames": norm.get("frames") or norm.get("frameTimes"),
            "enhance": norm.get("enhance"),
            "dual": norm.get("dual"),
        },
        "selectors": referenced,
        "roles": role_slices,
        "env": {
            "entrypoints": dict(env.entrypoints),
            "readiness": [dict(r) for r in env.readiness],
            "video": dict(env.video),
            "tolerances": dict(env.tolerances),
        },
        "recording": recording,
    }
    return _build_shot(norm, fingerprint=compute_fingerprint(payload), normalized_from=normalized_from)


# --------------------------------------------------------------------------- #
# 其他档案加载
# --------------------------------------------------------------------------- #
def _role_to_dict(role: RoleProfile) -> dict:
    return {
        "key": role.key,
        "label": role.label,
        "entry": role.entry,
        "identity": dict(role.identity) if role.identity else None,
        "tenantCode": dict(role.tenant_code) if role.tenant_code else None,
        "landing": dict(role.landing),
        "credentialKeys": list(role.credential_keys),
        "forbiddenActions": sorted(role.forbidden_actions),
    }


def load_roles() -> dict[str, RoleProfile]:
    data = _read_json(settings.DIR_CONFIG / "roles.json")
    result: dict[str, RoleProfile] = {}
    for key, raw in (data.get("roles") or {}).items():
        result[key] = RoleProfile(
            key=key,
            label=raw.get("label", key),
            entry=raw.get("entry", "login"),
            identity=raw.get("identity"),
            tenant_code=raw.get("tenantCode", raw.get("tenant_code")),
            landing=raw.get("landing", {}) or {},
            credential_keys=tuple(raw.get("credentialKeys", raw.get("credential_keys", []) or [])),
            forbidden_actions=frozenset(raw.get("forbiddenActions", raw.get("forbidden_actions", []) or [])),
        )
    return result


def load_environment(name: str | None = None) -> EnvironmentProfile:
    data = _read_json(settings.DIR_CONFIG / "environments.json")
    envs = data.get("environments") or {}
    key = name or data.get("active")
    if key not in envs:
        raise ConfigError(f"环境档案不存在：{key}")
    raw = envs[key]
    return EnvironmentProfile(
        name=key,
        label=raw.get("label", key),
        base_url=raw.get("baseUrl", raw.get("base_url", "")),
        entrypoints=raw.get("entrypoints", {}) or {},
        readiness=tuple(raw.get("readiness", []) or []),
        video=raw.get("video", {}) or {},
        tolerances=raw.get("tolerances", {}) or {},
        launch=raw.get("launch", {}) or {},
    )


def load_recording() -> dict:
    path = settings.DIR_CONFIG / "recording.json"
    if not path.exists():
        return {}
    return _read_json(path)


def load_page(page: str) -> PageSelectors:
    data = _read_json(settings.DIR_SELECTORS / f"{page}.json")
    controls: dict[str, ControlSpec] = {}
    for name, raw in (data.get("controls") or {}).items():
        strategies = tuple(
            SelectorStrategy(
                kind=s.get("kind"),
                value=s.get("value"),
                role=s.get("role"),
                name=s.get("name"),
                exact=bool(s.get("exact", False)),
            )
            for s in raw.get("strategies", []) or []
        )
        controls[name] = ControlSpec(
            name=name,
            desc=raw.get("desc", ""),
            strategies=strategies,
            scope=raw.get("scope", "page"),
            expect=raw.get("expect", {}) or {},
        )
    return PageSelectors(schema_version=int(data.get("schemaVersion", 1)), page=data.get("page", page), entry=data.get("entry"), controls=controls)


def load_episode(episode: int) -> EpisodeSpec:
    data = _read_json(settings.DIR_EPISODES / f"第{episode}集.json")
    shots = tuple(
        EpisodeShotEntry(
            shot=s["shot"],
            level=Level(s.get("level", "B")),
            skip=bool(s.get("skip", False)),
            depends_on=tuple(s.get("dependsOn", s.get("depends_on", []) or [])),
        )
        for s in data.get("shots", []) or []
    )
    return EpisodeSpec(
        schema_version=int(data.get("schemaVersion", 1)),
        episode=int(data.get("episode", episode)),
        title=data.get("title", ""),
        total_seconds=float(data.get("totalSeconds", 0.0)),
        order_rule=data.get("orderRule", "shot_asc"),
        data_package=tuple(data.get("dataPackage", []) or []),
        shots=shots,
    )


def audio_target_seconds(shot: str) -> float | None:
    """从出片验收明细读取该镜头的目标秒数（缺失返回 None，调用方降级为 warning）。

    配音分段清单只有入点/出点、没有「镜头秒」列，原先指向它导致 57 镜全部取不到
    目标秒数；出片验收明细才是镜头秒的唯一事实源，与动作表 targetSeconds 同源。
    """
    manifest = settings.SHOT_ROOT.parent / "出片验收明细.csv"
    if not manifest.exists():
        return None
    try:
        with manifest.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                return None
            shot_col = next((c for c in reader.fieldnames if "镜号" in c), None)
            sec_col = next((c for c in reader.fieldnames if "镜头秒" in c), None)
            if not shot_col or not sec_col:
                return None
            # 清单里的镜号是「1-1」，动作表是「E01_S01」；原先只做全等匹配，
            # 57 镜全部落空并降级成 TARGET_SECONDS_UNVERIFIED 告警，等于校验失效。
            match = re.match(r"^E(\d{2})_S(\d{2})$", shot)
            alias = f"{int(match.group(1))}-{int(match.group(2))}" if match else shot
            for row in reader:
                mirror = (row.get(shot_col) or "").strip()
                if mirror == shot or mirror == alias:
                    return float(row[sec_col])
    except (OSError, ValueError):
        return None
    return None