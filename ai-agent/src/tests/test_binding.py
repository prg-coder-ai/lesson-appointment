"""T2 绑定服务离线测试：写入 / 幂等 / 冲突 / 解绑 / 改绑（桩掉 Agent 库）。"""
import pytest

from app import binding, db
from app.config import settings


def setup_function():
    settings.agent_db_enabled = True


def _row(**over):
    row = {
        "binding_id": 1, "tenant_id": 1, "external_userid": "ext-123",
        "wx_openid": "wx-open", "wx_unionid": "u-uni",
        "student_id": "s1", "student_name": "小明",
        "guardian_phone": None, "phone_search_idx": "idx-1",
        "verified": 1, "bind_source": "wecom_contact", "status": "active",
    }
    row.update(over)
    return row


IDENTITY = {"external_userid": "ext-123", "unionid": "u-uni", "openid": "wx-open"}


def test_bind_inserts_active_verified(monkeypatch):
    captured = {}

    def fake_query(sql, params=None):
        return []  # 无已有绑定、无冲突绑定

    def fake_execute(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return 10

    monkeypatch.setattr(db, "agent_query", fake_query)
    monkeypatch.setattr(db, "agent_execute", fake_execute)

    rec = binding.bind(IDENTITY, "s1", "小明", phone_search_idx="idx-1")
    assert rec.binding_id == 10
    assert rec.status == "active"
    assert rec.verified == 1
    assert captured["params"]["student_id"] == "s1"
    assert captured["params"]["source"] == "wecom_contact"


def test_bind_idempotent_returns_existing(monkeypatch):
    executed = {"n": 0}

    def fake_query(sql, params=None):
        return [_row()]

    def fake_execute(sql, params=None):
        executed["n"] += 1
        return 1

    monkeypatch.setattr(db, "agent_query", fake_query)
    monkeypatch.setattr(db, "agent_execute", fake_execute)

    rec = binding.bind(IDENTITY, "s1", "小明")
    assert rec.binding_id == 1
    assert executed["n"] == 0, "已有生效绑定不应重复写入"


def test_bind_conflict_with_other_identity(monkeypatch):
    def fake_query(sql, params=None):
        # 身份作用域查询（查重）：无命中；学生作用域查询：已有其他身份生效绑定
        if "external_userid = %(external_userid)s" in sql:
            return []
        return [_row(external_userid="other-ext", wx_unionid=None, wx_openid=None)]

    monkeypatch.setattr(db, "agent_query", fake_query)

    with pytest.raises(binding.BindingConflict):
        binding.bind(IDENTITY, "s1", "小明")


def test_unbind_own_binding(monkeypatch):
    captured = {}

    def fake_execute(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return 1

    monkeypatch.setattr(db, "agent_execute", fake_execute)
    affected = binding.unbind(IDENTITY, "s1")
    assert affected == 1
    # 非管理员解绑必须带身份匹配条件
    assert "external_userid" in captured["sql"]
    assert captured["params"]["unbound"] == "unbound"


def test_unbind_admin_skips_identity(monkeypatch):
    captured = {}

    def fake_execute(sql, params=None):
        captured["sql"] = sql
        return 1

    monkeypatch.setattr(db, "agent_execute", fake_execute)
    binding.unbind(IDENTITY, "s1", admin=True)
    assert "external_userid" not in captured["sql"]


def test_unbind_not_found_raises(monkeypatch):
    monkeypatch.setattr(db, "agent_execute", lambda sql, params=None: 0)
    with pytest.raises(binding.BindingError):
        binding.unbind(IDENTITY, "s1")


def test_disabled_agent_db_rejects_write(monkeypatch):
    settings.agent_db_enabled = False
    with pytest.raises(binding.BindingError):
        binding.bind(IDENTITY, "s1", "小明")


def test_list_children_empty_when_disabled(monkeypatch):
    settings.agent_db_enabled = False
    assert binding.list_active_children(IDENTITY) == []
