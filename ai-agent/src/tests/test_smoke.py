"""冒烟测试：服务健康检查 + 规则分类 + 编排回复。"""
from fastapi.testclient import TestClient

from app.main import app
from app import nlu, handler


def test_health():
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_classify_teacher_schedule():
    result = nlu.classify("张老师这周有课吗？")
    assert result.intent == nlu.TEACHER_SCHEDULE
    assert result.slots.teacher_id == 101


def test_classify_my_schedule():
    result = nlu.classify("我家孩子这周末上什么课？")
    assert result.intent == nlu.MY_SCHEDULE


def test_handle_my_schedule_bound():
    reply = handler.handle("wu_001", "我家孩子这周末上什么课？")
    assert "小明" in reply.text
    assert not reply.handoff


def test_handle_handoff():
    reply = handler.handle("wu_002", "下周想请一次假。")
    assert reply.handoff is True
    assert reply.ticket_id
