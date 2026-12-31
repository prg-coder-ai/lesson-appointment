"""NLU 动态词典缓存：Java /api/v1/agent/dict → Redis TTL 5 min（配置项）。

- 配置变更主动失效：invalidate(tenant_id)；
- Redis 不可用时降级为进程内短 TTL 缓存（60s），避免打爆 Java；
- Java 也不可用时返回 degraded=True 空词典，NLU 对事实类意图转人工，绝不回退演示数据。
"""
import json
import time
from typing import Any, Dict, Optional, Tuple

from ..config import settings
from ..redis_client import get_redis
from . import java_query

LOCAL_TTL_SECONDS = 60
_local_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _key(tenant_id: int) -> str:
    return f"agent:dict:{tenant_id}"


def get_dict(tenant_id: int) -> Dict[str, Any]:
    """返回 {'teachers': [...], 'courses': [...], 'intents': [...], 'degraded': bool}。"""
    tid = java_query.resolve_tenant_id(tenant_id)
    key = _key(tid)
    client = get_redis()
    if client is not None:
        try:
            cached = client.get(key)
            if cached:
                parsed = json.loads(cached)
                if isinstance(parsed, dict):
                    return {**parsed, "degraded": bool(parsed.get("degraded"))}
        except Exception:
            client = None  # Redis 波动，本轮降级本地缓存

    now = time.monotonic()
    local = _local_cache.get(key)
    if local and local[0] > now:
        return {**local[1], "degraded": bool(local[1].get("degraded"))}

    try:
        data = java_query.fetch_dict(tid)
    except java_query.JavaQueryError:
        # 最后一次已知词典可用则短暂沿用，但标记 degraded 让事实意图转人工
        data = {
            "teachers": [], "courses": [], "intents": [], "degraded": True,
        }
        if local:
            data = {**local[1], "degraded": True}

    ttl = max(1, int(settings.dict_cache_ttl))
    _local_cache[key] = (now + min(LOCAL_TTL_SECONDS, ttl), data)
    if client is not None:
        try:
            client.setex(key, ttl, json.dumps(data, ensure_ascii=False))
        except Exception:
            pass
    return data


def invalidate(tenant_id: Optional[int] = None) -> None:
    """渠道/词典配置变更后主动失效（管理端配置保存可调用）。"""
    if tenant_id is not None:
        key = _key(java_query.resolve_tenant_id(tenant_id))
        _local_cache.pop(key, None)
        client = get_redis()
        if client is not None:
            try:
                client.delete(key)
            except Exception:
                pass
        return
    _local_cache.clear()
    client = get_redis()
    if client is not None:
        try:
            keys = client.keys("agent:dict:*")
            if keys:
                client.delete(*keys)
        except Exception:
            pass
