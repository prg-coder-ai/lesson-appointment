"""WP4 工单落库与消息留痕离线契约测试（桩掉 Agent 库）。"""
import hashlib
import json

from app import tools, db
from app.config import settings


def setup_function():
    settings.agent_db_enabled = True
    settings.default_tenant_id = 7
    settings.agent_api_hmac_key = "dGVzdC1hZ2VudC1obWFjLWtleS0zMi1ieXRlcy1sb25nIQ=="


def test_create_ticket_persists_handoff_ticket(monkeypatch):
    captured = {}

    def fake_execute(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return 1

    monkeypatch.setattr(db, "agent_execute", fake_execute)
    tid = tools.create_ticket(7, "complaint", "投诉建议", {"intent": "complaint"},
                              external_userid="ext-123")
    assert tid.startswith("T") and len(tid) > 8
    assert "INSERT INTO handoff_ticket" in captured["sql"]
    assert captured["params"]["tenant_id"] == 7
    assert captured["params"]["external_userid"] == "ext-123"
    assert captured["params"]["intent"] == "complaint"


def test_context_sanitized():
    safe = json.loads(tools.sanitize_context({"intent": "complaint", "phone": "13812345678",
                                              "raw": "老师拖堂"}))
    assert safe == {"intent": "complaint"}


def test_log_message_stores_hash_only(monkeypatch):
    captured = {}

    def fake_execute(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return 1

    monkeypatch.setattr(db, "agent_execute", fake_execute)
    content = "家长原始提问：我家孩子电话 13812345678"
    tools.log_message(7, "MSG_1", "inbound", content, intent="my_schedule")
    assert "INSERT IGNORE INTO message_log" in captured["sql"]
    assert captured["params"]["content_hash"] == hashlib.sha256(content.encode("utf-8")).hexdigest()
    assert "13812345678" not in captured["sql"]
    assert "家长原始提问" not in json.dumps(captured["params"], ensure_ascii=False)


def test_no_in_memory_tickets():
    assert not hasattr(tools, "TICKETS")
