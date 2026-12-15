# -*- coding: utf-8 -*-
"""录制完成情况台账：按「角色 + 镜号」持久化每个镜头的录制状态。

为什么要有这一层：控制台原先把状态只放在 ShotEntry.status（每次切角色都会
catalog.scan 重新生成）和 self.last_result（只在进程内存）里，切角色/重开程序
就全部归零，无法回答“每个角色的每个镜头到底录完没有”。本模块把完成情况落盘，
并作为界面状态的唯一真相源。

设计约束：
1. 键必须是 (role, shot) 复合键，不能只用 shot：同一镜号在不同角色下语义不同，
   且 catalog.scan 对同角色重复镜号会标配置错误，复合键才能让总览逐行唯一。
2. 既有 37 份录制日志是历史事实，首次运行要回填；但用户人工标记的状态优先——
   回填只填「台账里还不存在」的键，否则重开程序会把人工修正冲掉。
3. 写入用临时文件 + os.replace 原子替换：控制台可能被强制关闭，台账不能写一半。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

from .. import settings as cfg
from .models import FailStage, ShotStatus, ShotEntry, fail_text

KEY_SEP = "|"
PROGRESS_FILE = cfg.DIR_STATE / "recording_progress.json"
PENDING = ShotStatus.PENDING.value
RUNNING = ShotStatus.RUNNING.value
PASSED = ShotStatus.PASSED.value
PRACTICED = ShotStatus.PRACTICED.value
FAILED = ShotStatus.FAILED.value

# 台账里出现“录制中”说明进程曾中途退出，重开时必须降级为未录制，
# 否则界面会永远卡在“录制中”，且“跳过已通过”以外没有任何补救入口。
_STALE_RUNNING_REASON = "上次录制未完成，已重置为未录制"


def key_of(role: str, shot: str) -> str:
    return f"{role}{KEY_SEP}{shot}"


def status_from_event(event: dict) -> str:
    """把 worker 的 result 事件归一为台账状态文本。

    失败文本必须与 worker._apply_outcome 展示给用户的口径一致（含失败阶段），
    不能在台账里只写“失败”，否则总览和结果区会对不上。
    """
    if event.get("practice"):
        return PRACTICED
    if event.get("ok"):
        return PASSED
    stage = event.get("failStage") or ""
    try:
        return fail_text(FailStage(stage))
    except ValueError:
        return FAILED


def entry_status(status: str) -> ShotStatus:
    """台账文本 → ShotEntry 枚举，供“跳过已通过”等流程复用。"""
    if status == PASSED or status == PRACTICED:
        return ShotStatus.PASSED
    if status.startswith("失败"):
        return ShotStatus.FAILED
    if status.startswith("跳过"):
        return ShotStatus.SKIPPED
    if status == "已取消":
        return ShotStatus.CANCELLED
    return ShotStatus.PENDING


class ProgressStore:
    """线程不安全是有意的：所有读写都在 UI 线程的事件泵里完成。"""

    def __init__(self, path: Path | None = None):
        self.path = path or PROGRESS_FILE
        self.records: dict[str, dict] = {}
        self.load()

    # ---------------- 读写 ----------------
    def load(self) -> None:
        self.records = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8-sig"))
                raw = data.get("records", {})
                if isinstance(raw, dict):
                    self.records = {k: v for k, v in raw.items() if isinstance(v, dict)}
            except Exception:
                # 台账损坏不能拖垮控制台启动：退回空台账，日志回填会补齐历史
                self.records = {}
        for record in self.records.values():
            if record.get("status") == RUNNING:
                record["status"] = PENDING
                record["reason"] = _STALE_RUNNING_REASON
            record.setdefault("source", "unknown")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schemaVersion": 1,
            "updatedAt": time.strftime("%F %T"),
            "records": self.records,
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def sync_entries(self, entries: Iterable[ShotEntry], save: bool = True) -> None:
        """把当前镜头清单里的角色×镜头补进台账（默认未录制），不改已有状态。"""
        added = False
        for entry in entries:
            key = key_of(entry.role, entry.shot)
            if key in self.records:
                continue
            record = self._blank(entry)
            # 登录片段多数不进成片，默认标“跳过”免得虚增待办；
            # 但确实录过（日志回填/新录制）的登录镜以真实结果为准，不会被这里覆盖。
            if entry.is_login:
                record["status"] = "跳过（登录类型）"
                record["reason"] = "登录片段不录制，按设计只产出会话文件"
            self.records[key] = record
            added = True
        if added and save:
            self.save()

    @staticmethod
    def _blank(entry: ShotEntry) -> dict:
        return {
            "role": entry.role,
            "shot": entry.shot,
            "status": PENDING,
            "reason": "",
            "updatedAt": "",
            "target": entry.target_seconds,
            "duration": None,
            "delta": None,
            "video": "",
            "log": "",
            "source": "pending",
        }

    def get(self, role: str, shot: str, entry: ShotEntry | None = None) -> dict:
        key = key_of(role, shot)
        record = self.records.get(key)
        if record is None:
            record = self._blank(entry) if entry is not None else {
                "role": role, "shot": shot, "status": PENDING, "reason": "",
                "updatedAt": "", "target": None, "duration": None, "delta": None,
                "video": "", "log": "", "source": "pending",
            }
            self.records[key] = record
        return record

    def status_of(self, role: str, shot: str) -> str:
        return self.records.get(key_of(role, shot), {}).get("status", PENDING)

    def set_status(self, role: str, shot: str, status: str, *, reason: str = "",
                   source: str = "run", **fields: Any) -> dict:
        record = self.get(role, shot)
        record.update({
            "status": status,
            "reason": str(reason or "")[:300],   # 失败原因可能很长，界面与台账都只留摘要
            "updatedAt": time.strftime("%F %T"),
            "source": source,
        })
        record.update({k: v for k, v in fields.items() if v is not None})
        self.save()
        return record

    def mark_running(self, role: str, shot: str) -> dict:
        return self.set_status(role, shot, RUNNING, source="run")

    def apply_result(self, event: dict) -> dict:
        """result 事件落账；role 缺失时由调用方用镜头清单补齐后再传入。"""
        status = status_from_event(event)
        return self.set_status(
            event.get("role", ""), event.get("shot", ""), status,
            reason=event.get("error", "") or ("" if status in (PASSED, PRACTICED) else "录制未通过"),
            target=event.get("target"), duration=event.get("duration"),
            delta=event.get("delta"), video=event.get("video") or event.get("evidence") or "",
            log=event.get("log") or "", source="result",
        )

    def reset(self, role: str, shot: str) -> dict:
        return self.set_status(role, shot, PENDING, source="manual")

    # ---------------- 历史日志回填 ----------------
    def seed_from_logs(self, entries: Iterable[ShotEntry], save: bool = True) -> int:
        """从既有录制日志补齐历史完成情况；只填台账中不存在的键。

        日志里早期记录没有 role 字段，用镜头清单反查；查不到角色的日志不入库，
        避免出现总览里点不到、也无从修正的幽灵行。
        """
        role_by_shot: dict[str, str] = {}
        entry_by_key: dict[str, ShotEntry] = {}
        for entry in entries:
            role_by_shot.setdefault(entry.shot, entry.role)
            entry_by_key[key_of(entry.role, entry.shot)] = entry
        added = 0
        for path in sorted(cfg.DIR_LOG.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception:
                continue
            shot = str(data.get("shot") or path.stem).strip()
            role = str(data.get("role") or "").strip() or role_by_shot.get(shot, "")
            if not role or not shot:
                continue
            # [进度台账] data: URL 的 manual smoke 只是 3 秒白页 rehearsal，
            # 不是镜头成品。回填时跳过，否则会虚报一镜“通过”。
            if str(data.get("url") or "").startswith("data:"):
                continue
            key = key_of(role, shot)
            if key in self.records:
                continue
            entry = entry_by_key.get(key)
            if entry is None:
                continue
            record = self._blank(entry)
            if data.get("ok"):
                record["status"] = PASSED
            else:
                stage = data.get("failStage") or FailStage.RECORD.value
                try:
                    record["status"] = fail_text(FailStage(stage))
                except ValueError:
                    record["status"] = FAILED
                record["reason"] = str(data.get("failReason") or data.get("error") or "")[:300]
            record["updatedAt"] = str(data.get("startedAt") or time.strftime("%F %T"))[:19].replace("T", " ")
            record["target"] = data.get("targetSeconds")
            record["duration"] = data.get("durationSeconds")
            record["log"] = str(path)
            record["video"] = str(data.get("videoOut") or "")
            record["source"] = "log"
            self.records[key] = record
            added += 1
        if added and save:
            self.save()
        return added

    # ---------------- 汇总 ----------------
    def summary(self, entries: Iterable[ShotEntry]) -> dict:
        counts = {PENDING: 0, RUNNING: 0, PASSED: 0, FAILED: 0, PRACTICED: 0,
                  "跳过": 0, "已取消": 0}
        total = 0
        for entry in entries:
            total += 1
            status = self.status_of(entry.role, entry.shot)
            if status.startswith("失败"):
                counts[FAILED] += 1
            elif status.startswith("跳过"):
                counts["跳过"] += 1
            elif status in counts:
                counts[status] += 1
            else:
                counts[PENDING] += 1
        counts["total"] = total
        counts["done"] = counts[PASSED] + counts[PRACTICED]
        return counts
