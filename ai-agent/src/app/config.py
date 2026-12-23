"""配置读取：优先环境变量，其次本地 .env 文件。"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 企业微信
    corp_id: str = ""
    agent_id: str = ""
    secret: str = ""
    token: str = ""
    encoding_aes_key: str = ""

    # 内部服务鉴权：Agent → Java /api/v1/agent/query/*，独立于 crypto.hmac-key
    agent_api_hmac_key: str = ""

    # 服务
    app_host: str = "0.0.0.0"
    app_port: int = 8093

    # Redis（v1.1 强制幂等：MsgId / 会话 / Stream / 字典缓存 / HMAC nonce）
    redis_enabled: bool = True
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""

    # 业务排期库（v1.1 起 Agent 不再直连，WP4 移除以下 db_* 字段）
    # 现网为 MySQL，库名 lesson_appointment（见 api/src/main/resources/application.properties）
    db_enabled: bool = False
    db_type: str = "mysql"  # mysql | postgres
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_name: str = "lesson_appointment"
    db_user: str = ""
    db_password: str = ""
    db_charset: str = "utf8mb4"

    # Agent 自有库（绑定/工单/日志等 Agent 侧数据，读写；与业务排期库物理隔离）
    # 绑定表 parent_binding 落此库；业务库仅保持只读。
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
