"""异步 Worker：Redis Stream 消费 → handler 编排 → 企微出站 → 1C 双通道 → 4D 清理（WP5）。

- 回调入口只做验签/解密/幂等/入队，业务处理全部在此异步完成（5s 契约）；
- 失败最多重试 3 次（指数退避），重试携带已生成的 reply 快照避免重复建单；
  超限进死信队列 agent:dead_letter 并告警；
- 转人工工单触发 1C 双通道提醒并回写 notify_wecom_status / notify_inbox_status；
- 定时按租户生效天数清理 message_content 加密原文，不动 message_log 摘要与审计。
"""
import json
import logging
import threading
import time
import uuid
from typing import Any, Dict, Optional

from . import handler, redis_client, tools
from .channel import wecom
from .config import settings
from .core import content_store

log = logging.getLogger("agent.worker")


class OutboundError(RuntimeError):
    """出站发送失败，需要重试（携带已生成的 reply 快照，避免重复建单）。"""

    def __init__(self, message: str, reply_snapshot: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.reply_snapshot = reply_snapshot


def _record_log_safe(tenant_id: int, msg_id: str, direction: str, content: str,
                     **kwargs) -> None:
    """留痕与加密原文失败不阻断主流程，只记录告警。"""
    try:
        log_id = tools.log_message(tenant_id, msg_id, direction, content, **kwargs)
        if log_id:
            content_store.save_encrypted_content(tenant_id, log_id, content)
    except Exception as exc:
        log.warning("消息留痕失败（不阻断）: tenant=%s msg=%s err=%s", tenant_id, msg_id, exc)


def process_message(payload: Dict[str, Any],
                    send_reply=None,
                    notify_handoff=None) -> Dict[str, Any]:
    """处理一条入站消息；所有外部出站依赖可注入，便于离线契约测试。

    返回 {"reply_status": auto|handoff|degraded, "outbound": sent|..., "notify": {...}|None}
    """
    send_reply = send_reply or wecom.send_to_user
    notify_handoff = notify_handoff or wecom.notify_handoff_ticket
    tid = int(payload["tenant_id"])
    msg_id = str(payload.get("msg_id") or "")
    from_user = str(payload.get("from_user") or "")
    text = str(payload.get("text") or "")
    channel = payload.get("channel") or "wecom_group"
    corp_id = payload.get("corp_id") or ""
    agent_id = payload.get("agent_id") or ""
    started = time.monotonic()

    _record_log_safe(tid, msg_id, "inbound", text, channel=channel,
                     external_userid=from_user)

    cached = payload.get("_cached_reply")
    reply = handler.Reply(**cached) if isinstance(cached, dict) else handler.handle(
        from_user, text, tenant_id=tid, channel=channel, msg_id=msg_id,
        unionid=payload.get("unionid"), openid=payload.get("openid"),
        student_id=payload.get("student_id"), guardian_phone=payload.get("guardian_phone"))
    reply_status = "handoff" if reply.handoff else "auto"

    outbound = send_reply(tid, from_user, reply.text, channel=channel,
                          corp_id=corp_id, agent_id=agent_id)
    if outbound == "failed":
        raise OutboundError(
            f"企微出站失败: tenant={tid} msg={msg_id}",
            reply_snapshot={
                "text": reply.text, "handoff": reply.handoff,
                "ticket_id": reply.ticket_id, "handoff_reason": reply.handoff_reason,
                "rows": [r.__dict__ for r in reply.rows],
            },
        )

    latency_ms = int((time.monotonic() - started) * 1000)
    out_msg_id = f"{msg_id}:out" if msg_id else uuid.uuid4().hex
    _record_log_safe(tid, out_msg_id, "outbound", reply.text, channel=channel,
                     external_userid=from_user, reply_status=reply_status,
                     latency_ms=latency_ms)

    notify = None
    if reply.handoff and reply.ticket_id:
        notify = notify_handoff(tid, reply.ticket_id, reply.handoff_reason or "人工接入",
                                external_userid=from_user)
        try:
            tools.update_ticket_notify_status(tid, reply.ticket_id,
                                              notify.get("wecom", "failed"),
                                              notify.get("inbox", "failed"))
        except Exception as exc:
            log.warning("工单通知状态回写失败: ticket=%s err=%s", reply.ticket_id, exc)
    return {"reply_status": reply_status, "outbound": outbound, "notify": notify}


def ensure_group(client) -> None:
    """确保消费组存在（MKSTREAM 兼容空队列）。"""
    try:
        client.xgroup_create(settings.stream_key, settings.stream_group, id="0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _retry_payload(payload: Dict[str, Any], attempt: int,
                   reply_snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    delayed = dict(payload)
    delayed["_attempt"] = attempt
    delayed["available_at"] = time.time() + max(1, settings.worker_retry_base_seconds) * (2 ** (attempt - 1))
    if reply_snapshot:
        delayed["_cached_reply"] = reply_snapshot
    return delayed


def _enqueue_dead_letter(client, payload: Dict[str, Any], error: str) -> None:
    try:
        client.xadd(settings.dead_letter_stream_key,
                    {"payload": json.dumps(payload, ensure_ascii=False), "error": error[:500]})
    except Exception as exc:
        log.error("死信写入失败: %s", exc)
    log.error("消息进入死信队列: msg=%s err=%s", payload.get("msg_id"), error)


def handle_stream_entry(client, entry_id: str, fields: Dict[str, Any],
                        stream_key: Optional[str] = None) -> bool:
    """消费一条 Stream 记录；成功返回 True，重试/死信后同样 ACK 原记录。"""
    key = stream_key or settings.stream_key
    raw = fields.get("payload") or "{}"
    try:
        payload = json.loads(raw)
        process_message(payload)
    except OutboundError as exc:
        attempt = int(payload.get("_attempt") or 0) + 1
        if attempt <= max(1, settings.worker_max_retries):
            delayed = _retry_payload(payload, attempt, exc.reply_snapshot)
            client.xadd(settings.retry_stream_key,
                        {"payload": json.dumps(delayed, ensure_ascii=False)})
            log.warning("出站失败进入重试队列: msg=%s attempt=%s/%s",
                        payload.get("msg_id"), attempt, settings.worker_max_retries)
        else:
            _enqueue_dead_letter(client, payload, str(exc))
    except Exception as exc:
        attempt = int(payload.get("_attempt") or 0) + 1
        if attempt <= max(1, settings.worker_max_retries):
            delayed = _retry_payload(payload, attempt)
            client.xadd(settings.retry_stream_key,
                        {"payload": json.dumps(delayed, ensure_ascii=False)})
            log.warning("处理失败进入重试队列: msg=%s attempt=%s/%s err=%s",
                        payload.get("msg_id"), attempt, settings.worker_max_retries, exc)
        else:
            _enqueue_dead_letter(client, payload, str(exc))
    finally:
        client.xack(key, settings.stream_group, entry_id)
    return True


def drain_retries(client, limit: int = 20) -> int:
    """把到期的重试消息重新投递到主 Stream（保留 attempt 与 reply 快照）。"""
    moved = 0
    try:
        entries = client.xrange(settings.retry_stream_key, count=limit) or []
    except Exception as exc:
        log.warning("读取重试队列失败: %s", exc)
        return 0
    now = time.time()
    for entry_id, fields in entries:
        raw = fields.get("payload") or "{}"
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            payload = {}
        if float(payload.get("available_at") or 0) > now:
            continue
        try:
            client.xadd(settings.stream_key, {"payload": raw})
            client.xdel(settings.retry_stream_key, entry_id)
            moved += 1
        except Exception as exc:
            log.warning("重试消息重投失败: %s", exc)
    return moved


def consume_loop(client, consumer_name: str, stop_event: threading.Event) -> None:
    """单消费者循环。"""
    while not stop_event.is_set():
        try:
            resp = client.xreadgroup(
                settings.stream_group, consumer_name,
                {settings.stream_key: ">"},
                count=1, block=settings.worker_block_ms,
            ) or []
        except Exception as exc:
            log.warning("Stream 读取失败: %s", exc)
            time.sleep(1)
            continue
        for _stream, entries in resp:
            for entry_id, fields in entries:
                handle_stream_entry(client, entry_id, fields)


def run_worker(stop_event: Optional[threading.Event] = None) -> None:
    """启动多消费者 + 重试扫描 + 4D 定时清理（CLI 入口）。"""
    stop_event = stop_event or threading.Event()
    client = redis_client.get_redis()
    if client is None:
        raise RuntimeError("Redis 不可用，Worker 无法启动（幂等与 Stream 强制依赖 Redis）")
    ensure_group(client)
    consumers = []
    for i in range(max(1, settings.worker_consumers)):
        t = threading.Thread(target=consume_loop,
                             args=(client, f"worker-{i}-{uuid.uuid4().hex[:6]}", stop_event),
                             daemon=True)
        t.start()
        consumers.append(t)

    last_cleanup = 0.0
    while not stop_event.is_set():
        drain_retries(client)
        now = time.time()
        if now - last_cleanup >= max(60, settings.worker_cleanup_interval_seconds):
            result = content_store.cleanup_expired_contents()
            log.info("4D 原文清理完成: %s", result)
            last_cleanup = now
        stop_event.wait(1)
    for t in consumers:
        t.join(timeout=3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker()
