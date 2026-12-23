"""配置读取：优先环境变量，其次本地 .env 文件。

v1.1 / WP4~WP5 口径：
- Agent 不直连业务排期库，不持有 AES_KEY / HMAC_KEY；
- 所有业务事实经 Java 只读问答 API（HMAC 独立密钥 AGENT_API_HMAC_KEY）；
- 企微主体凭据、租户 ID、坐席名单、出站密钥等真实数据尚未到位时统一由配置项提供，
  不在代码中硬编码演示数据；缺失关键配置时 fail-closed（降级/转人工/不伪报送达）。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 企业微信（本地离线联调按 (corp_id, agent_id) 配置；生产由 sys_tenant_agent_config 下发）
    corp_id: str = ""
    agent_id: str = ""
    secret: str = ""
    token: str = ""
    encoding_aes_key: str = ""

    # 内部服务鉴权：Agent → Java /api/v1/agent/query/*，独立于 crypto.hmac-key
    agent_api_hmac_key: str = ""

    # Java 只读问答 API 地址与默认租户（真实数据缺失时由配置项指定）
    java_api_base_url: str = "http://127.0.0.1:8081"
    java_api_key_id: str = "agent-core"
    java_api_timeout: float = 5.0
    default_tenant_id: int = 0
    time_zone: str = "Asia/Shanghai"
    dict_cache_ttl: int = 300
    clarify_limit: int = 2

    # 服务
    app_host: str = "0.0.0.0"
    app_port: int = 8093

    # Redis（v1.1 强制幂等：MsgId / 会话 / Stream / 字典缓存 / HMAC nonce）
    redis_enabled: bool = True
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""

    # Agent 自有库（agent_center：绑定/工单/日志，读写；与业务库物理隔离）
    agent_db_enabled: bool = False
    agent_db_type: str = "mysql"
    agent_db_host: str = "127.0.0.1"
    agent_db_port: int = 3306
    agent_db_name: str = "agent_center"
    agent_db_user: str = ""
    agent_db_password: str = ""
    agent_db_charset: str = "utf8mb4"

    # WP5 回调安全（企微官方要求）
    callback_channels: str = ""  # JSON: {"<corp_id>:<agent_id>": {"tenant_id":1,"token":"...","encoding_aes_key":"...","secret":"...","channel_type":"wecom_group"}}
    callback_body_max_bytes: int = 1048576
    callback_timestamp_ttl: int = 300
    callback_idempotency_ttl: int = 86400
    callback_rate_limit_per_minute: int = 60

    # WP5 Redis Stream / 异步 Worker
    stream_key: str = "agent:inbox"
    stream_group: str = "agent-workers"
    worker_consumers: int = 2
    worker_block_ms: int = 2000
    worker_max_retries: int = 3
    worker_retry_base_seconds: float = 5.0
    worker_cleanup_interval_seconds: int = 3600
    retry_stream_key: str = "agent:retry"
    dead_letter_stream_key: str = "agent:dead_letter"

    # WP5 企微出站发送（应用消息 / 微信客服消息；真实凭据由配置项注入）
    wecom_api_base_url: str = "https://qyapi.weixin.qq.com"
    wecom_send_mode: str = "app"  # app / kf
    wecom_token_cache_ttl: int = 7000
    wecom_agent_userids: str = ""  # 逗号分隔教务坐席企微 userid（缺省值）
    wecom_agent_userids_by_tenant: str = ""  # JSON: {"<tenant_id>": "u1,u2"}（租户覆盖）

    # WP5 1C 站内留痕（message-service 8090 /api/v1/messages/system）
    message_center_base_url: str = "http://127.0.0.1:8090"
    message_center_jwt_secret: str = ""  # 独立注入的 system 令牌签名密钥；缺失则跳过站内留痕
    message_center_jwt_ttl: int = 3600
    message_center_inbox_userids: str = ""  # 逗号分隔管理端坐席 user_id

    # WP5 4D 加密原文（独立 AES-GCM 密钥，绝不复用 AES_KEY/HMAC_KEY）与清理兜底
    agent_content_encrypt_key: str = ""  # base64 编码的 32 字节密钥
    retention_fallback_days: int = 90

    # 大模型（OpenAI 兼容协议；留空则仅用规则引擎）
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout: float = 8.0
    llm_confidence_threshold: float = 0.6


settings = Settings()
