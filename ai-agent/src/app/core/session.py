"""多轮澄清会话状态（Redis 为主，进程内短 TTL 兜底；DB agent_session 作审计备份）。

规则：同一 (tenant_id, external_userid) 澄清轮次达到 settings.clarify_limit（默认 2）
仍未收敛，直接转人工，避免反复追问家长。
"""
import json
import time
from typing import Any, Dict, List, Optional

from ..config import settings
from ..redis_client import get_redis

TTL_SECONDS = 1800
_local_sessions: Dict[str, Dict[str, Any]] = {}


def session_key(tenant_id: int, external_userid: str) -> str:
    return f"agent:session:{int(tenant_id)}:{external_userid}"


def get_state(tenant_id: int, external_userid: str) -> Dict[str, Any]:
    key = session_key(tenant_id, external_userid)
    client = get_redis()
    if client is not None:
        try:
            raw = client.get(key)
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass

    local = _local_sessions.get(key)
    if local and local["expires_at"] > time.monotonic():
        return {"clarify_count": local["clarify_count"],
                "pending_candidates": local["pending_candidates"]}
    return {"clarify_count": 0, "pending_candidates": []}


def bump_clarify(
    tenant_id: int,
    external_userid: str,
    candidates: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """澄清轮次 +1 并返回最新状态。"""
    key = session_key(tenant_id, external_userid)
    state = get_state(tenant_id, external_userid)
    state["clarify_count"] = int(state.get("clarify_count", 0)) + 1
    if candidates is not None:
        state["pending_candidates"] = candidates
    payload = json.dumps(state, ensure_ascii=False)

    client = get_redis()
    if client is not None:
        try:
            client.setex(key, TTL_SECONDS, payload)
            return state
        except Exception:
            pass
    _local_sessions[key] = {
        "clarify_count": state["clarify_count"],
        "pending_candidates": state.get("pending_candidates") or [],
        "expires_at": time.monotonic() + TTL_SECONDS,
    }
    return state


def clear(tenant_id: int, external_userid: str) -> None:
    key = session_key(tenant_id, external_userid)
    _local_sessions.pop(key, None)
    client = get_redis()
    if client is not None:
        try:
            client.delete(key)
        except Exception:
            pass


def should_handoff(state: Dict[str, Any]) -> bool:
    return int(state.get("clarify_count", 0)) >= max(1, int(settings.clarify_limit))
