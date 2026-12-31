"""Agent 自有库（agent_center）连接与查询辅助。

WP4 起 Python 侧**仅**连接 agent_center（绑定/工单/留痕），
业务排期库 lesson_appointment 不再由 Python 直连，全部事实经 Java 只读问答 API。
"""
from contextlib import contextmanager
from typing import List, Dict, Any, Optional

from .config import settings


def _connect():
    if settings.agent_db_type != "mysql":
        raise ValueError(f"不支持的 Agent 库类型: {settings.agent_db_type}")
    import pymysql
    from pymysql.cursors import DictCursor

    return pymysql.connect(
        host=settings.agent_db_host,
        port=settings.agent_db_port,
        user=settings.agent_db_user,
        password=settings.agent_db_password,
        database=settings.agent_db_name,
        charset=settings.agent_db_charset,
        cursorclass=DictCursor,
        autocommit=True,
    )


@contextmanager
def _agent_connection():
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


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
