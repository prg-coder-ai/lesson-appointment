"""数据库连接与查询辅助（业务库只读 / Agent 自有库读写分离）。

两类库物理隔离：
- 业务排期库（`db_*` 配置）：仅暴露 SELECT，使用只读账号，条件全部占位符传参；
- Agent 自有库（`agent_db_*` 配置）：绑定表等 Agent 侧数据，提供查询与写操作。

现网业务库为 MySQL `lesson_appointment`（PostgreSQL 分支仅作预留）；
未启用对应库时，上层回退到演示数据或拒绝写操作。
"""
from contextlib import contextmanager
from typing import List, Dict, Any, Optional

from .config import settings


def _connect(
    db_type: str,
    host: str,
    port: int,
    name: str,
    user: str,
    password: str,
    charset: str,
):
    if db_type == "mysql":
        import pymysql
        from pymysql.cursors import DictCursor

        return pymysql.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            database=name,
            charset=charset,
            cursorclass=DictCursor,
            autocommit=True,
        )
    if db_type == "postgres":
        import psycopg2
        from psycopg2.extras import RealDictCursor

        return psycopg2.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            dbname=name,
            cursor_factory=RealDictCursor,
        )
    raise ValueError(f"不支持的数据库类型: {db_type}")


@contextmanager
def _business_connection():
    conn = _connect(
        settings.db_type, settings.db_host, settings.db_port,
        settings.db_name, settings.db_user, settings.db_password, settings.db_charset,
    )
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _agent_connection():
    conn = _connect(
        settings.agent_db_type, settings.agent_db_host, settings.agent_db_port,
        settings.agent_db_name, settings.agent_db_user, settings.agent_db_password,
        settings.agent_db_charset,
    )
    try:
        yield conn
    finally:
        conn.close()


def query(sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """业务库只读 SELECT，返回字典列表。"""
    params = params or {}
    with _business_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())


def agent_query(sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Agent 自有库 SELECT，返回字典列表。"""
    params = params or {}
    with _agent_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())


def agent_execute(sql: str, params: Optional[Dict[str, Any]] = None) -> int:
    """Agent 自有库写操作（INSERT/UPDATE/DELETE），返回最后插入 ID 或影响行数。"""
    params = params or {}
    with _agent_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.lastrowid or cur.rowcount
