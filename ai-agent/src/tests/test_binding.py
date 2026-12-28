"""WP4 绑定服务离线契约测试：2C 人工审核 / UUID / 复合手机号 / 核对留痕。"""
from pathlib import Path

import pytest

from app import binding, db
from app.adapter import java_query
from app.config import settings

SID = "123e4567-e89b-12d3-a456-426614174000"
PHONE = "a1b2c3:ENC_BLOB"
IDENTITY = {"external_userid": "ext-123", "unionid": "u-uni", "openid": "wx-open"}


def setup_function():
    settings.agent_db_enabled = True
    settings.default_tenant_id = 7


def _row(**over):
    row = {
        "binding_id": 1, "tenant_id": 7, "external_userid": "ext-123",
        "wx_openid": "wx-open", "wx_unionid": "u-uni",
        "student_id": SID, "student_name": "小明",
        "guardian_phone": PHONE, "verified": 0,
        "bind_source": "pending_audit", "status": "active",
    }
    row.update(over)
    return row


def test_submit_binding_starts_pending_audit(monkeypatch):
    executed = []

    def fake_query(sql, params=None):
        return []

    def fake_execute(sql, params=None):
        executed.append((sql, params))
        return 10 if len(executed) == 1 else 11

    monkeypatch.setattr(db, "agent_query", fake_query)
    monkeypatch.setattr(db, "agent_execute", fake_execute)

    rec = binding.submit_binding(7, IDENTITY, SID, PHONE, "小明")
    assert rec.binding_id == 10
    assert rec.verified == 0
    assert rec.bind_source == "pending_audit"
    assert executed[0][1]["verified"] == 0
    assert executed[0][1]["source"] == "pending_audit"
    assert "binding_audit" in executed[1][0]


def test_submit_rejects_non_uuid_and_plain_phone(monkeypatch):
    monkeypatch.setattr(db, "agent_query", lambda sql, params=None: [])
    with pytest.raises(binding.BindingError, match="UUID"):
        binding.submit_binding(7, IDENTITY, "s001", PHONE)
    with pytest.raises(binding.BindingError, match="密文"):
        binding.submit_binding(7, IDENTITY, SID, "13812345678")


def test_submit_conflict_with_other_identity(monkeypatch):
    def fake_query(sql, params=None):
        if "external_userid = %(external_userid)s" in sql:
            return []
        return [_row(external_userid="other-ext", wx_unionid=None, wx_openid=None)]

    monkeypatch.setattr(db, "agent_query", fake_query)
    with pytest.raises(binding.BindingConflict):
        binding.submit_binding(7, IDENTITY, SID, PHONE)


def test_audit_approve_requires_guardian_match(monkeypatch):
    executed = []
    monkeypatch.setattr(db, "agent_query", lambda sql, params=None: [_row()])
    monkeypatch.setattr(db, "agent_execute", lambda sql, params=None: executed.append((sql, params)) or 1)
    monkeypatch.setattr(java_query, "verify_guardian", lambda tid, sid, phone_hmac=None: False)

    rec = binding.audit_binding(7, 1, "approve", "admin_1", "人工核对")
    assert rec.status == "unbound"  # 不匹配自动驳回
    audit_params = [p for sql, p in executed if "binding_audit" in sql][0]
    assert audit_params["action"] == "reject"
    assert audit_params["phone_match"] == 0


def test_audit_approve_success_sets_verified(monkeypatch):
    executed = []
    monkeypatch.setattr(db, "agent_query", lambda sql, params=None: [_row()])
    monkeypatch.setattr(db, "agent_execute", lambda sql, params=None: executed.append((sql, params)) or 1)
    monkeypatch.setattr(java_query, "verify_guardian", lambda tid, sid, phone_hmac=None: True)

    rec = binding.audit_binding(7, 1, "approve", "admin_1")
    assert rec.verified == 1
    assert rec.bind_source == "admin_audit"
    assert executed[-1][1]["action"] == "approve"
    assert executed[-1][1]["phone_match"] == 1


def test_active_children_require_tenant_and_verified(monkeypatch):
    captured = {}

    def fake_query(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return [_row(verified=1, bind_source="admin_audit")]

    monkeypatch.setattr(db, "agent_query", fake_query)
    children = binding.list_active_children(7, IDENTITY)
    assert len(children) == 1
    assert captured["params"]["tenant_id"] == 7
    assert captured["params"]["verified"] == 1
    assert "b.tenant_id = %(tenant_id)s" in captured["sql"]


def test_public_main_has_no_binding_write_endpoints():
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text(encoding="utf-8")
    assert '@app.post("/api/v1/binding")' not in src
    assert '@app.delete("/api/v1/binding")' not in src
    assert "admin: bool" not in src


def test_audit_rebind_exclusively_unbinds_other_active_students(monkeypatch):
    executed = []
    monkeypatch.setattr(db, "agent_query", lambda sql, params=None: [_row()])
    monkeypatch.setattr(db, "agent_execute", lambda sql, params=None: executed.append((sql, params)) or 1)
    monkeypatch.setattr(java_query, "verify_guardian", lambda tid, sid, phone_hmac=None: True)

    new_sid = "99999999-8888-7777-6666-555555555555"
    rec = binding.audit_binding(7, 1, "rebind", "admin_1", "", student_id=new_sid)
    assert rec.student_id == new_sid
    exclusives = [p for sql, p in executed if "binding_id <> %(binding_id)s" in sql]
    assert len(exclusives) == 2
    assert {p["student_id"] for p in exclusives} == {new_sid, SID}
    assert all(p["verified"] == 0 and p["unbound"] == "unbound" for p in exclusives)


def test_audit_fails_closed_when_guardian_service_unavailable(monkeypatch):
    executed = []
    monkeypatch.setattr(db, "agent_query", lambda sql, params=None: [_row()])
    monkeypatch.setattr(db, "agent_execute", lambda sql, params=None: executed.append((sql, params)) or 1)
    monkeypatch.setattr(java_query, "verify_guardian",
                        lambda tid, sid, phone_hmac=None: (_ for _ in ()).throw(
                            java_query.JavaQueryError("API down")))
    with pytest.raises(binding.BindingError, match="核对服务不可用"):
        binding.audit_binding(7, 1, "approve", "admin_1")
    assert not any("verified" in p and p["verified"] == 1 for _, p in executed)


def test_bind_guardian_intent_and_handler_guard(monkeypatch):
    from app import handler, nlu, tools
    from app.adapter import dict_cache

    assert nlu.classify_by_rules("我要绑定我家孩子", {}).intent == nlu.BIND_GUARDIAN
    monkeypatch.setattr(java_query, "resolve_tenant_id", lambda tid: 7)
    monkeypatch.setattr(dict_cache, "get_dict", lambda tid: {"teachers": [], "courses": [], "intents": []})
    monkeypatch.setattr(tools, "create_ticket",
                        lambda tid, intent, reason, ctx, external_userid=None: "T-1")

    reply = handler.handle("ext-123", "我要绑定孩子", tenant_id=7)
    assert reply.handoff is True
    assert "教务" in reply.text

    submitted = []
    monkeypatch.setattr(binding, "submit_binding",
                        lambda tid, identity, sid, phone, name="": submitted.append((tid, sid, phone)) or _row())
    ok = handler.handle("ext-123", "我要绑定孩子", tenant_id=7,
                        student_id=SID, guardian_phone=PHONE)
    assert ok.handoff is False
    assert "等待教务老师核对" in ok.text
    assert submitted == [(7, SID, PHONE)]
