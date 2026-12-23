"""离线契约测试全局夹具：禁用 Redis 外部依赖，确保 pytest 完全离线可重复。"""
from app.config import settings
from app import redis_client

settings.redis_enabled = False
redis_client.reset()
