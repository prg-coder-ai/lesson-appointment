"""Redis 客户端单例（惰性创建；不可用时返回 None，由调用方按降级策略处理）。"""
from typing import Any, Optional

from .config import settings

_client: Optional[Any] = None


def get_redis():
    global _client
    if not settings.redis_enabled:
        return None
    if _client is None:
        try:
            import redis
        except ImportError:
            return None
        _client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            db=settings.redis_db,
            password=settings.redis_password or None,
            decode_responses=True,
            socket_connect_timeout=2,
        )
    return _client


def reset() -> None:
    """仅供测试或配置热更新使用。"""
    global _client
    _client = None
