"""Agent 工具层：只读问答 API 调用 + 转人工工单落库 + 消息留痕。

所有工具不回写业务库；调课/请假/报名仅生成 handoff_ticket 转人工。
message_log 只存原文 SHA-256 哈希（不存原文），原文加密分离由 WP5 落地。
"""
import datetime
import hashlib
import json
import re
import uuid
from typing import List, Dict, Any, Optional

from . import db
from .adapter import java_query
from .config import settings
from .models import IntentResult, ScheduleRow


_PHONE_RE = re.compile(r"1[3-9]\d{9}")
_SENSITIVE_KEYS = {"phone", "guardian_phone", "phone_hmac", "guardian_phone_hmac",
                   "student_name", "child_name", "raw", "text", "content"}


def _time_window(result: IntentResult) -> tuple:
    tr = result.slots.time_range if result else None
    return (tr.start, tr.end) if tr else (None, None)


def query_schedule(result: IntentResult, tenant_id: int) -> List[Dict[str, Any]]:
    """按意图查询公共排期，返回单组课表结构（与 handler 兼容）。"""
    tid = java_query.resolve_tenant_id(tenant_id)
    start, end = _time_window(result)
    slots = result.slots

    if result.intent == "teacher_schedule":
        teacher_id = slots.teacher_id
        if not teacher_id and slots.teacher_name:
            matches = java_query.query_teachers(tid, slots.teacher_name)
            if len(matches) == 1:
                teacher_id = matches[0].get("teacherId")
        if not teacher_id:
            return []
        rows = java_query.query_public_schedule(tid, teacher_id=teacher_id, start=start, end=end)
        return [{"child_name": slots.teacher_name or "教师", "rows": rows}]

    if result.intent == "course_schedule" and slots.course_name:
        rows = java_query.query_public_schedule(tid, course_name=slots.course_name, start=start, end=end)
        return [{"child_name": slots.course_name, "rows": rows}]

    return []


def query_my(children: List[Dict[str, str]], result: IntentResult,
             tenant_id: int) -> List[Dict[str, Any]]:
    """查询已绑定子女的个人课次；children 来自已核对的绑定层。"""
    tid = java_query.resolve_tenant_id(tenant_id)
    ids = [c["student_id"] for c in (children or []) if c.get("student_id")]
    if not ids:
        return []
    start, end = _time_window(result)
    return java_query.query_student_schedule(tid, ids, start=start, end=end)


def sanitize_context(context: Dict[str, Any]) -> str:
    """工单上下文脱敏：剔除密钥/手机号/姓名与原文，仅保留结构化意图、槽位标记。"""
    safe: Dict[str, Any] = {}
    for key, value in (context or {}).items():
        if key in _SENSITIVE_KEYS:
            continue
        text = str(value)
        if _PHONE_RE.search(text):
            text = _PHONE_RE.sub("[手机号]", text)
        safe[key] = text[:200]
    return json.dumps(safe, ensure_ascii=False)


def create_ticket(
    tenant_id: int,
    intent: str,
    reason: str,
    context: Dict[str, Any],
    external_userid: Optional[str] = None,
    student_id: Optional[str] = None,
) -> str:
    """生成转人工工单并落 agent_center.handoff_ticket；返回工单号。"""
    _require_agent_db()
    tid = java_query.resolve_tenant_id(tenant_id)
    ticket_id = "T" + datetime.datetime.now().strftime("%Y%m%d") + uuid.uuid4().hex[:8].upper()
    db.agent_execute(
        """
        INSERT INTO handoff_ticket
            (ticket_id, tenant_id, external_userid, student_id, intent, reason, context_json)
        VALUES
            (%(ticket_id)s, %(tenant_id)s, %(external_userid)s, %(student_id)s,
             %(intent)s, %(reason)s, %(context_json)s)
        """,
        {
            "ticket_id": ticket_id,
            "tenant_id": tid,
            "external_userid": external_userid,
            "student_id": student_id,
            "intent": intent or "",
            "reason": (reason or "")[:255],
            "context_json": sanitize_context(context),
        },
    )
    return ticket_id


def log_message(
    tenant_id: int,
    msg_id: str,
    direction: str,
    content: str,
    channel: str = "wecom_group",
    external_userid: Optional[str] = None,
    intent: Optional[str] = None,
    tool_called: Optional[str] = None,
    reply_status: str = "",
    latency_ms: Optional[int] = None,
) -> Optional[int]:
    """写 message_log：只存原文 SHA-256 哈希，不存原文（4D 摘要与原文分离）。"""
    _require_agent_db()
    tid = java_query.resolve_tenant_id(tenant_id)
    if not msg_id or direction not in ("inbound", "outbound"):
        return None
    content_hash = hashlib.sha256((content or "").encode("utf-8")).hexdigest()
    return db.agent_execute(
        """
        INSERT IGNORE INTO message_log
            (tenant_id, msg_id, channel, external_userid, direction, content_hash,
             intent, tool_called, reply_status, latency_ms)
        VALUES
            (%(tenant_id)s, %(msg_id)s, %(channel)s, %(external_userid)s, %(direction)s,
             %(content_hash)s, %(intent)s, %(tool_called)s, %(reply_status)s, %(latency_ms)s)
        """,
        {
            "tenant_id": tid,
            "msg_id": msg_id[:128],
            "channel": channel,
            "external_userid": external_userid,
            "direction": direction,
            "content_hash": content_hash,
            "intent": intent,
            "tool_called": tool_called,
            "reply_status": reply_status,
            "latency_ms": latency_ms,
        },
    )


def update_ticket_notify_status(
    tenant_id: int,
    ticket_id: str,
    wecom_status: str,
    inbox_status: str,
) -> int:
    """1C：把企微推送与站内留痕两路送达状态写回 handoff_ticket。"""
    _require_agent_db()
    tid = java_query.resolve_tenant_id(tenant_id)
    return db.agent_execute(
        """
        UPDATE handoff_ticket
           SET notify_wecom_status = %(wecom_status)s,
               notify_inbox_status = %(inbox_status)s
         WHERE ticket_id = %(ticket_id)s AND tenant_id = %(tenant_id)s
        """,
        {
            "ticket_id": ticket_id,
            "tenant_id": tid,
            "wecom_status": (wecom_status or "failed")[:16],
            "inbox_status": (inbox_status or "failed")[:16],
        },
    )


def _require_agent_db() -> None:
    if not settings.agent_db_enabled:
        raise RuntimeError("Agent 自有库未启用（agent_db_enabled=false），无法写工单或留痕")
