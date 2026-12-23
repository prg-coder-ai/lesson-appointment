"""T2 身份绑定离线测试：Agent 自有库查询（桩掉 DB）+ 演示兜底 + 未绑定拦截。"""
from app import identity, handler, db
from app.config import settings


def setup_function():
    settings.db_enabled = False
    settings.agent_db_enabled = False


def test_demo_children_resolved():
    children = identity.resolve_children("wu_001")
    assert children == [{"student_id": "s001", "name": "小明"}]


def test_demo_unbound_returns_empty():
    assert identity.resolve_children("nobody_999") == []


def test_agent_db_binding_query_maps_children(monkeypatch):
    captured = {}

    def fake_agent_query(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return [{
            "binding_id": 1, "tenant_id": 1, "external_userid": "ext-123",
            "wx_openid": "wx-open", "wx_unionid": "u-uni",
            "student_id": "u-s1", "student_name": "小明",
            "guardian_phone": None, "phone_search_idx": None,
            "verified": 1, "bind_source": "wecom_contact", "status": "active",
        }]

    monkeypatch.setattr(db, "agent_query", fake_agent_query)
    settings.agent_db_enabled = True

    children = identity.resolve_children("ext-123", unionid="u-uni", openid="wx-open")
    assert children == [{"student_id": "u-s1", "name": "小明"}]
    # 仅取生效且已验证的绑定；身份字段进参数化占位符
    assert "parent_binding" in captured["sql"]
    assert "status = %(status)s" in captured["sql"]
    assert "verified = %(verified)s" in captured["sql"]
    assert captured["params"]["external_userid"] == "ext-123"
    assert captured["params"]["unionid"] == "u-uni"
    assert captured["params"]["openid"] == "wx-open"


def test_handler_unbound_my_schedule_blocks():
    reply = handler.handle("nobody_999", "我家孩子最近什么课")
    assert "绑定" in reply.text
    assert not reply.rows


def test_handler_bound_my_schedule_returns_demo():
    reply = handler.handle("wu_001", "我家小明什么时候上课")
    assert reply.rows, "已绑定子女应返回课次"
