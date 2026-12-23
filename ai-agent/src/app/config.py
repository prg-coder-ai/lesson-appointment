"""配置读取：优先环境变量，其次本地 .env 文件。

v1.1 / WP4 口径：
- Agent 不再直连业务排期库，不持有 AES_KEY / HMAC_KEY；
- 所有业务事实经 Java 只读问答 API（HMAC 独立密钥 AGENT_API_HMAC_KEY）；
- 企微主体凭据、租户 ID、坐席名单等真实数据尚未到位时，统一由配置项提供，
  不在代码中硬编码演示数据；缺失关键配置时 fail-closed（降级/转人工）。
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

    # 大模型（OpenAI 兼容协议；留空则仅用规则引擎）
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout: float = 8.0
    llm_confidence_threshold: float = 0.6


settings = Settings()
