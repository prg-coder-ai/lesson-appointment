"""WP4 编排离线契约测试：健康检查、租户隔离、身份拦截、降级转人工、两轮澄清。"""
from fastapi.testclient import TestClient

from app.main import app
from app import handler, db
from app.adapter import dict_cache, java_query
from app.core import session
from app.config import settings

SID = "123e4567-e89b-12d3-a456-426614174000"
DICT = {
    "teachers": [
        {"id": "uuid-t1", "name": "张桂兰", "aliases": ["张桂兰", "张老师"]},
        {"id": "uuid-t2", "name": "张伟", "aliases": ["张伟", "张老师"]},
    ],
    "courses": [{"id": "c-1", "name": "少儿围棋提高班"}],
    "intents": [],
    "degraded": False,
}


def setup_function():
    settings.default_tenant_id = 7
    settings.agent_db_enabled = False
    settings.llm_model = ""
    settings.clarify_limit = 2
    settings.agent_api_hmac_key = "dGVzdC1hZ2VudC1obWFjLWtleS0zMi1ieXRlcy1sb25nIQ=="
    dict_cache._local_cache.clear()
    session.clear(7, "ext-123")


def test_health():
    resp = TestClient(app).get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_unconfigured_tenant_never_queries(monkeypatch):
    settings.default_tenant_id = 0
    monkeypatch.setattr(java_query, "_post", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("不应发起查询")))
    reply = handler.handle("ext-123", "张老师这周有课吗？")
    assert reply.handoff is True
    assert "租户配置" in reply.text


def test_unbound_my_schedule_blocks(monkeypatch):
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: DICT)
    reply = handler.handle("ext-123", "我家孩子最近什么课")
    assert "绑定" in reply.text
    assert not reply.rows


def test_public_schedule_returns_rows(monkeypatch):
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: DICT)
    monkeypatch.setattr(java_query, "query_public_schedule", lambda tid, **kwargs: [
        handler.ScheduleRow("2026-12-26 10:00", "2026-12-26 11:30",
                            "少儿围棋提高班", "张桂兰", "周六班", "active")
    ])
    reply = handler.handle("ext-123", "张桂兰这周有课吗？")
    assert "少儿围棋提高班" in reply.text
    assert not reply.handoff
    assert len(reply.rows) == 1


def test_java_query_failure_handoff(monkeypatch):
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: DICT)

    def fail(*args, **kwargs):
        raise java_query.JavaQueryError("timeout")

    monkeypatch.setattr(java_query, "query_public_schedule", fail)
    reply = handler.handle("ext-123", "张桂兰这周有课吗？")
    assert reply.handoff is True
    assert "转人工" in reply.text or "登记" in reply.text


def test_two_round_clarification_handoff(monkeypatch):
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: DICT)
    monkeypatch.setattr(session, "get_redis", lambda: None)
    first = handler.handle("ext-123", "张老师这周有课吗？")
    assert "多位同名老师" in first.text
    second = handler.handle("ext-123", "张老师这周有课吗？")
    assert second.handoff is True
    assert "澄清" in second.text


def test_bound_my_schedule_returns_student_rows(monkeypatch):
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: DICT)
    monkeypatch.setattr(handler.identity, "resolve_children",
                        lambda uid, tenant_id=None, unionid=None, openid=None: [
                            {"student_id": SID, "name": "小明"}
                        ])
    monkeypatch.setattr(java_query, "query_student_schedule", lambda tid, ids, **kwargs: [{
        "child_name": "小明",
        "rows": [handler.ScheduleRow("2026-12-26 10:00", "2026-12-26 11:30",
                                     "少儿围棋提高班", "张桂兰", "", "active")],
    }])
    reply = handler.handle("ext-123", "我家孩子这周上什么课？")
    assert "小明" in reply.text
    assert reply.rows


def test_change_request_handoff_records_ticket(monkeypatch):
    settings.agent_db_enabled = True
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: DICT)
    captured = {}
    monkeypatch.setattr(db, "agent_execute", lambda sql, params=None: captured.update(params) or 1)
    reply = handler.handle("ext-123", "下周想请一次假。")
    assert reply.handoff is True
    assert reply.ticket_id
    assert captured.get("tenant_id") == 7
