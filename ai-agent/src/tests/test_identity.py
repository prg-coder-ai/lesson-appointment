"""WP4 身份解析与多轮澄清会话离线契约测试。"""
import json

from app import identity, db
from app.adapter import dict_cache
from app.core import session
from app.config import settings

SID = "123e4567-e89b-12d3-a456-426614174000"


def setup_function():
    settings.agent_db_enabled = True
    settings.default_tenant_id = 7
    settings.clarify_limit = 2
    settings.agent_api_hmac_key = "dGVzdC1hZ2VudC1obWFjLWtleS0zMi1ieXRlcy1sb25nIQ=="
    session.clear(7, "ext-123")
    dict_cache._local_cache.clear()


def test_unverified_binding_not_resolved(monkeypatch):
    captured = {}

    def fake_query(sql, params=None):
        # 模拟真实库：待审核记录（verified=0）被 WHERE verified=1 过滤掉
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(db, "agent_query", fake_query)
    assert identity.resolve_children("ext-123", tenant_id=7) == []
    assert captured["params"]["verified"] == 1
    assert "verified = %(verified)s" in captured["sql"]


def test_verified_binding_resolved_with_tenant(monkeypatch):
    captured = {}

    def fake_query(sql, params=None):
        captured["params"] = params
        return [{
            "binding_id": 1, "tenant_id": 7, "external_userid": "ext-123",
            "student_id": SID, "student_name": "小明",
            "guardian_phone": "a1b2:ENC", "verified": 1,
            "bind_source": "admin_audit", "status": "active",
        }]

    monkeypatch.setattr(db, "agent_query", fake_query)
    children = identity.resolve_children("ext-123", tenant_id=7)
    assert children == [{"student_id": SID, "name": "小明"}]
    assert captured["params"]["tenant_id"] == 7


def test_agent_db_disabled_returns_no_children():
    settings.agent_db_enabled = False
    assert identity.resolve_children("ext-123", tenant_id=7) == []


def test_clarify_limit_handoff():
    state = session.bump_clarify(7, "ext-123", [{"teacher_id": "t1"}])
    assert not session.should_handoff(state)
    state = session.bump_clarify(7, "ext-123", [{"teacher_id": "t1"}])
    assert session.should_handoff(state)
    session.clear(7, "ext-123")
    assert session.get_state(7, "ext-123")["clarify_count"] == 0
