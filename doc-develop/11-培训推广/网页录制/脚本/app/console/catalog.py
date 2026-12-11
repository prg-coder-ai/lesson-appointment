# -*- coding: utf-8 -*-
"""角色镜头组扫描、清单、镜头详情、字幕区间与素材定位。

与方案 §7.2 的差异（实测修正，详见交付说明）：
1. 配音分段清单与音频清单的“镜号”列是集内镜号（4-1），不是 E04_S01；
   本模块改从“文件/文件名”列反推 shot 作为键，否则详情永远查不到数据。
2. 两个清单的时间格式并不统一（`00:0:00.000` / `00:2:30.000`），
   SRT 时间正则放宽到 1~2 位。
3. 第 2~5 集的入点/出点是全集绝对时间（02:30 起），而各集 SRT 从 0 起，
   匹配前必须减去该集首镜入点偏移，否则一律提示“未匹配到字幕段落”。
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .. import config_loader, settings
from .models import (RECORD_MODES, SHARED_ROLE, MediaRef, ShotDetail, ShotEntry,
                     ShotKind)

_SRT_TIME = re.compile(r"(\d{1,3}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")
_SHOT_NUM = re.compile(r"E(\d{2})_S(\d{2})")
_SHOT_IN_FILENAME = re.compile(r"(E\d{2}_S\d{2})")
_MEDIA_ROOT = settings.SHOT_ROOT.parent      # doc-develop/11-培训推广

_MANIFEST_CACHE: dict[str, tuple[float, dict]] = {}


@dataclass
class CatalogResult:
    entries: list[ShotEntry]
    errors: list[tuple[str, str]]      # (路径或镜号, 原因)


def _read_csv_rows(path: Path, key_col: str) -> dict[str, dict]:
    """按文件名反推 shot 建索引；文件 mtime 变化才重读。"""
    if not path.exists():
        return {}
    mtime = path.stat().st_mtime
    cached = _MANIFEST_CACHE.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    rows: dict[str, dict] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            shot = _shot_from_media((row.get(key_col) or "").strip())
            if shot:
                rows[shot] = row
    _MANIFEST_CACHE[str(path)] = (mtime, rows)
    return rows


def _shot_from_media(name: str) -> str:
    match = _SHOT_IN_FILENAME.search(name or "")
    return match.group(1) if match else ""


def audio_rows() -> dict[str, dict]:
    return _read_csv_rows(_MEDIA_ROOT / "音频" / "音频清单.csv", "文件")


def segment_rows() -> dict[str, dict]:
    return _read_csv_rows(_MEDIA_ROOT / "配音分段清单.csv", "文件名")


def episode_offset(episode: int | None) -> float:
    """该集首镜入点 = SRT 的 0 起点。第 1 集为 0。"""
    if not episode:
        return 0.0
    values = [
        t for row in segment_rows().values()
        if str(row.get("集", "")).strip() == str(episode)
        for t in [_parse_srt_seconds(row.get("入点", ""))]
        if t is not None
    ]
    return min(values) if values else 0.0


# [FR-C03] 扫描并按动作表自身声明的角色归组
def scan(roles: dict) -> CatalogResult:
    entries: list[ShotEntry] = []
    errors: list[tuple[str, str]] = []
    seg = segment_rows()

    for path in sorted(settings.DIR_ACTION.rglob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            errors.append((str(path), f"JSON 解析失败：{exc}"))
            continue
        shot = (raw.get("shot") or "").strip()
        if not shot:
            errors.append((str(path), "缺少 shot 字段"))
            continue
        match = _SHOT_NUM.fullmatch(shot)
        episode = int(match.group(1)) if match else None
        record_mode = str(raw.get("recordMode") or ("manual" if raw.get("manual") else "auto")).strip()
        if record_mode not in RECORD_MODES:
            errors.append((shot, f"recordMode 非法：{record_mode}（只允许 auto/manual/composite）"))
            continue
        if raw.get("session"):
            role, kind = raw["session"], ShotKind.BUSINESS
        elif record_mode != "auto":
            # 人工/合成镜用 role 声明业务归属，不参与“有 role 即登录镜”的判定
            role, kind = (raw.get("role") or SHARED_ROLE), ShotKind.BUSINESS
        elif raw.get("role"):
            role, kind = raw["role"], ShotKind.LOGIN
        elif raw.get("guest"):
            # 未登录浏览镜（如 E05_S03“先浏览师资”）声明 guest:true，必须归游客组，
            # 否则会被兜底成平台管理员，凭证校验与界面都会走错分支
            role, kind = "guest", ShotKind.BUSINESS
        else:
            role, kind = "platform_admin", ShotKind.BUSINESS      # E02_S01（登录联动演示）兜底
        if role not in roles and role != SHARED_ROLE:
            errors.append((shot, f"角色未在 roles.json 登记：{role}"))
            continue

        row = seg.get(shot, {})
        entries.append(
            ShotEntry(
                shot=shot,
                title=raw.get("title", ""),
                role=role,
                kind=kind,
                episode=None if kind is ShotKind.LOGIN else episode,
                target_seconds=float(raw.get("targetSeconds", 0.0) or 0.0),
                order=0,
                action_path=path,
                raw=raw,
                inject_shot_no=(row.get("镜号") or "").strip(),
                record_mode=record_mode,
                scene=(raw.get("scene") or "").strip(),
                narration_seconds=_f(raw.get("narrationSeconds")),
            )
        )

    # [FR-C03.3 / P3b] 同角色镜号重复：两处都标错、都不丢弃，等 UI 标红并禁用顺序
    grouped: dict[tuple[str, str], list[ShotEntry]] = {}
    for entry in entries:
        grouped.setdefault((entry.role, entry.shot), []).append(entry)
    for key, group in grouped.items():
        if len(group) > 1:
            paths = " 与 ".join(str(x.action_path) for x in group)
            for item in group:
                item.error = f"镜号重复：{paths}"
            errors.append((key[1], f"镜号重复：{paths}"))

    # [FR-C06.1] 排序：登录优先，再集号、镜号
    entries.sort(key=lambda x: (
        0 if x.is_login else 1,
        x.episode or 0,
        int(_SHOT_NUM.fullmatch(x.shot).group(2)) if _SHOT_NUM.fullmatch(x.shot) else 0,
        str(x.action_path),
    ))
    for index, item in enumerate(entries, 1):
        item.order = index
    return CatalogResult(entries, errors)


def for_role(catalog: CatalogResult, role: str) -> list[ShotEntry]:
    return [e for e in catalog.entries if e.role == role]


def login_entry(entries: list[ShotEntry], role: str) -> ShotEntry | None:
    return next((e for e in entries if e.role == role and e.is_login), None)


def has_config_error(entries: list[ShotEntry]) -> bool:
    return any(e.error for e in entries)


# [FR-C04] 镜头详情：入口页、时长三列一致性、字数、字幕段落、素材存在性
def detail(entry: ShotEntry, base_url: str, roles: dict | None = None) -> ShotDetail:
    env = config_loader.load_environment()
    audio = audio_rows().get(entry.shot, {})
    seg = segment_rows().get(entry.shot, {})

    entry_name = (entry.raw.get("entry") or "").strip()
    if not entry_name and not entry.is_manual:
        # 登录镜的动作表通常不写 entry，按角色档案里的默认登录入口补齐
        profile = (roles or {}).get(entry.role)
        entry_name = (getattr(profile, "entry", "") or "").strip()
    entry_rel = (env.entrypoints or {}).get(entry_name, "")
    origin = ""
    if base_url:
        parts = base_url.strip().split("/")
        if len(parts) >= 3 and parts[0].startswith("http"):
            origin = "/".join(parts[:3])

    d = ShotDetail(
        entry_name=entry_name or "（未声明）",
        entry_path=(origin + entry_rel) if (origin and entry_rel) else (entry_rel or "（环境档案缺该入口）"),
        target_seconds=entry.target_seconds or None,
        audio_seconds=_f(audio.get("实际时长秒")),
        read_seconds=_f(audio.get("建议朗读秒")),
        delay_seconds=_f(audio.get("镜头秒")),
        srt_from=_parse_srt_seconds(seg.get("入点", "")),
        srt_to=_parse_srt_seconds(seg.get("出点", "")),
        srt_offset=episode_offset(entry.episode),
        char_count=_i(seg.get("字数")),
        shot_no=(seg.get("镜号") or "").strip(),
        scene=entry.scene,
        record_mode=entry.record_mode,
        narration_seconds=entry.narration_seconds,
    )
    if entry.is_manual and not entry_name:
        # 人工/合成镜没有可导航入口，详情只给画面要点与素材，避免显示“环境档案缺该入口”
        d.entry_name = "（人工镜无固定入口）"
        d.entry_path = "按画面要点人工操作或后期合成"

    wav = _MEDIA_ROOT / "音频" / f"{entry.shot}.wav"
    if not entry.is_login:
        # 登录镜只用会话文件，按设计不配旁白；列成“缺失”会误导，也会让前置检查误挡
        d.media.append(MediaRef("wav", wav, wav.exists(), _size(wav) or "缺失"))

    fname = (seg.get("文件名") or "").strip()
    if fname:
        txt = _MEDIA_ROOT / "配音分段" / fname
        d.narration = _full(txt)
        d.media.append(MediaRef("txt", txt, txt.exists(), _head(txt, 60) or "缺失"))
    elif entry.is_login:
        d.warnings.append("登录镜无配音分段文本（属正常，以集级字幕为准）")
    else:
        d.warnings.append("配音分段清单未收录该镜，无法定位配音文本")

    # [P4 / 附录 C.1.6] 三列时长一致性（0.1s 容差）
    if None not in (d.target_seconds, d.delay_seconds) and abs(d.target_seconds - d.delay_seconds) > 0.1:
        d.warnings.append(
            f"动作表目标 {d.target_seconds}s 与音频清单镜头秒 {d.delay_seconds}s "
            f"相差 {abs(d.target_seconds - d.delay_seconds):.1f}s"
        )
    # 配音短于镜头秒是分镜设计（留白给演示操作），不再按异常告警，由界面直接展示留白
    if None not in (d.read_seconds, d.delay_seconds) and d.read_seconds > d.delay_seconds + 0.1:
        d.warnings.append(
            f"建议朗读 {d.read_seconds}s 已超过镜头秒 {d.delay_seconds}s，配音会被画面切走，请拆句或提速"
        )

    if d.srt_from is None or d.srt_to is None:
        d.warnings.append("配音分段清单缺该镜入点/出点，字幕段落无法定位")
    elif entry.episode:
        srt = _MEDIA_ROOT / "字幕" / f"第{entry.episode}集.srt"
        d.media.append(MediaRef("srt", srt, srt.exists(), range_text(d.srt_from, d.srt_to) if srt.exists() else "缺失"))
        if not srt.exists():
            d.warnings.append(f"字幕文件缺失：{srt}")
        else:
            rel_in, rel_to = d.srt_from - d.srt_offset, d.srt_to - d.srt_offset
            if rel_in < -0.3:
                d.warnings.append(
                    f"入点早于该集首镜（偏移 {d.srt_offset:.1f}s），字幕区间可能错位，请人工核对"
                )
            d.srt_lines = srt_lines_in(srt, rel_in, rel_to)
            if not d.srt_lines:
                d.warnings.append(
                    f"未匹配到字幕段落（集内区间 {_hms(max(0.0, rel_in))} - {_hms(rel_to)}）"
                )
    elif not entry.is_login:
        d.warnings.append("业务镜缺少集号，无法定位字幕文件")

    for ref in d.media:
        if not ref.exists:
            d.warnings.append(f"素材缺失：{ref.path.name}")
    return d


def parse_srt(path: Path) -> list[tuple[float, float, str]]:
    text = path.read_text(encoding="utf-8-sig", errors="ignore")
    out: list[tuple[float, float, str]] = []
    for block in re.split(r"\r?\n\r?\n", text.strip()):
        lines = [x for x in block.splitlines() if x.strip()]
        idx = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if idx is None:
            continue
        left, right = lines[idx].split("-->")[:2]
        start, end = _parse_srt_seconds(left), _parse_srt_seconds(right)
        body = " ".join(lines[idx + 1:]).strip()
        if start is not None and end is not None:
            out.append((start, end, body))
    return out


# [FR-C04.3] 按区间截取，容差 0.2s（Q-C06）
def srt_lines_in(path: Path, t_in: float, t_out: float, tol: float = 0.2) -> list[tuple[float, float, str]]:
    return [(a, b, text) for a, b, text in parse_srt(path) if b >= t_in - tol and a <= t_out + tol]


def _parse_srt_seconds(value: str) -> float | None:
    match = _SRT_TIME.search(value or "")
    if not match:
        return None
    h, mi, s, ms = match.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def _f(value) -> float | None:
    try:
        return float(str(value).strip())
    except Exception:
        return None


def _i(value) -> int | None:
    try:
        return int(float(str(value).strip()))
    except Exception:
        return None


def range_text(t_from: float, t_to: float) -> str:
    return f"{_hms(t_from)} - {_hms(t_to)}"


def hms(seconds: float) -> str:
    """公开的时间格式化（界面与详情共用，避免外部直接摸私有名）。"""
    return _hms(seconds)


def _hms(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _size(path: Path) -> str:
    return f"{path.stat().st_size / 1024:.0f}KB" if path.exists() else ""


def _head(path: Path, length: int) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8-sig", errors="ignore").strip().replace("\n", " ")
    return text[:length]


def _full(path: Path) -> str:
    """配音稿全文（切镜时直接显示，便于对照录音语速）。"""
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8-sig", errors="ignore").strip().replace("\n", " ")
