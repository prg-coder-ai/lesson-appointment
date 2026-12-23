"""4D 消息原文加密存储与按租户到期清理（WP5）。

- 原文用独立 AES-GCM 密钥（AGENT_CONTENT_ENCRYPT_KEY）加密后存 message_content，
  绝不复用现网 AES_KEY/HMAC_KEY；message_log 只存 SHA-256 摘要，不随原文删除。
- 生效留存天数优先级：租户 sys_tenant_agent_config.message_retention_days >
  平台 sys_system_config.agent.message.retention.days > 代码兜底（默认 90 天）。
- 取不到留存配置时 fail-closed 跳过清理，避免误删配置了更长留存期的租户原文。
"""
import base64
import datetime
import logging
import os
from typing import Any, Dict, List, Optional

from .. import db
from ..adapter import java_query
from ..config import settings

log = logging.getLogger("agent.core.content_store")


def _gcm_key() -> Optional[bytes]:
    raw = (settings.agent_content_encrypt_key or "").strip()
    if not raw:
        return None
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception:
        log.warning("AGENT_CONTENT_ENCRYPT_KEY 不是合法 Base64")
        return None
    if len(key) != 32:
        log.warning("AGENT_CONTENT_ENCRYPT_KEY 解码后必须为 32 字节")
        return None
    return key


def encrypt_content(plain_text: str) -> Optional[str]:
    """AES-256-GCM 加密原文，返回 base64(nonce + ciphertext + tag)；密钥缺失返回 None。"""
    key = _gcm_key()
    if key is None:
        return None
    from Crypto.Cipher import AES

    nonce = os.urandom(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest((plain_text or "").encode("utf-8"))
    return base64.b64encode(nonce + ciphertext + tag).decode("ascii")


def save_encrypted_content(tenant_id: int, log_id: int, content: str) -> bool:
    """原文加密落 message_content；密钥或 Agent 库不可用时返回 False（不伪报已存）。"""
    if not settings.agent_db_enabled or not log_id:
        return False
    cipher = encrypt_content(content)
    if cipher is None:
        log.warning("原文加密密钥未配置，跳过加密原文存储: tenant=%s log=%s", tenant_id, log_id)
        return False
    try:
        db.agent_execute(
            "INSERT INTO message_content (tenant_id, log_id, content_cipher) "
            "VALUES (%(tenant_id)s, %(log_id)s, %(content_cipher)s)",
            {"tenant_id": tenant_id, "log_id": log_id, "content_cipher": cipher},
        )
        return True
    except Exception as exc:
        log.warning("加密原文落库失败: tenant=%s log=%s err=%s", tenant_id, log_id, exc)
        return False


def resolve_retention_days(tenant_id: int, config: Dict[str, Any]) -> int:
    """按 4D 优先级计算某租户生效留存天数。"""
    overrides = {int(c["tenantId"]): int(c["days"])
                 for c in (config.get("tenants") or [])
                 if c.get("tenantId") is not None and c.get("days") is not None}
    if tenant_id in overrides and overrides[tenant_id] > 0:
        return overrides[tenant_id]
    platform = config.get("platformDays")
    if platform is not None and int(platform) > 0:
        return int(platform)
    return max(1, settings.retention_fallback_days)


def cleanup_expired_contents(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """逐租户只清理到期 message_content；不动 message_log 摘要与工单/绑定审计。"""
    if not settings.agent_db_enabled:
        return {"scanned": 0, "deleted": 0, "skipped": True, "reason": "agent_db_disabled"}
    if config is None:
        try:
            config = java_query.query_retention_config()
        except Exception as exc:
            log.warning("留存配置拉取失败，跳过本次清理（fail-closed，避免误删）: %s", exc)
            return {"scanned": 0, "deleted": 0, "skipped": True, "reason": "config_unavailable"}
    try:
        rows = db.agent_query("SELECT DISTINCT tenant_id FROM message_content")
    except Exception as exc:
        log.warning("扫描 message_content 租户失败: %s", exc)
        return {"scanned": 0, "deleted": 0, "skipped": True, "reason": "db_unavailable"}

    deleted = 0
    tenants: List[int] = [int(r["tenant_id"]) for r in rows if r.get("tenant_id") is not None]
    for tid in tenants:
        days = resolve_retention_days(tid, config)
        cutoff = datetime.datetime.now() - datetime.timedelta(days=days)
        try:
            affected = db.agent_execute(
                "DELETE FROM message_content WHERE tenant_id = %(tenant_id)s AND created_at < %(cutoff)s",
                {"tenant_id": tid, "cutoff": cutoff.strftime("%Y-%m-%d %H:%M:%S")},
            )
            deleted += int(affected or 0)
        except Exception as exc:
            log.warning("清理到期原文失败: tenant=%s days=%s err=%s", tid, days, exc)
    return {"scanned": len(tenants), "deleted": deleted, "skipped": False}
