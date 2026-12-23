"""WP4 只读问答 API 适配器离线契约测试（桩掉 HTTP，不连任何业务库）。"""
import base64
import hashlib
import hmac
import json

import pytest

from app.adapter import java_query
from app.config import settings

KEY = base64.b64encode(b"test-agent-hmac-key-32-bytes-long!").decode("ascii")


def setup_function():
    settings.agent_api_hmac_key = KEY
    settings.java_api_base_url = "http://127.0.0.1:8081"
    settings.java_api_key_id = "agent-core"
    settings.java_api_timeout = 5.0
    settings.default_tenant_id = 0
    settings.time_zone = "Asia/Shanghai"


def test_sign_headers_match_java_contract():
    raw = '{"tenantId":7,"name":"张老师"}'
    headers = java_query._sign_headers(raw, 7)
    assert headers["X-Agent-Key"] == "agent-core"
    assert headers["X-Agent-Tenant-Id"] == "7"
    payload = f"{headers['X-Agent-Timestamp']}\n{headers['X-Agent-Nonce']}\n{raw}"
    expected = base64.b64encode(
        hmac.new(base64.b64decode(KEY), payload.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")
    assert headers["X-Agent-Signature"] == expected
    assert len(headers["X-Agent-Nonce"]) >= 8


def test_resolve_tenant_id_uses_config_and_rejects_zero():
    settings.default_tenant_id = 9
    assert java_query.resolve_tenant_id(None) == 9
    assert java_query.resolve_tenant_id("12") == 12
    settings.default_tenant_id = 0
    with pytest.raises(java_query.JavaQueryError):
        java_query.resolve_tenant_id(None)


def test_post_sends_exact_signed_body_and_unwraps_result(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"code": 200, "message": "ok", "data": [{"teacherId": "u-1", "name": "张桂兰"}]}

    class FakeClient:
        def __init__(self, timeout):
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, content, headers):
            captured["url"] = url
            captured["content"] = content
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr("httpx.Client", FakeClient)
    result = java_query.query_teachers(7, "张老师")
    assert result[0]["teacherId"] == "u-1"
    raw = captured["content"].decode("utf-8")
    assert json.loads(raw) == {"tenantId": 7, "name": "张老师"}
    payload = f"{captured['headers']['X-Agent-Timestamp']}\n{captured['headers']['X-Agent-Nonce']}\n{raw}"
    expected = base64.b64encode(
        hmac.new(base64.b64decode(KEY), payload.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")
    assert captured["headers"]["X-Agent-Signature"] == expected
    assert captured["headers"]["X-Agent-Tenant-Id"] == "7"


def test_post_error_code_raises(monkeypatch):
    class FakeResponse:
        status_code = 200

        def json(self):
            return {"code": 403, "message": "HMAC 签名不匹配"}

    class FakeClient:
        def __init__(self, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def post(self, url, content, headers): return FakeResponse()

    monkeypatch.setattr("httpx.Client", FakeClient)
    with pytest.raises(java_query.JavaQueryError, match="403"):
        java_query.query_teachers(7, "张老师")


def test_schedule_row_mapping(monkeypatch):
    captured = {}

    def fake_post(path, payload, tid):
        captured["path"] = path
        captured["payload"] = payload
        return [{
            "startLocal": "2026-12-26 10:00", "endLocal": "2026-12-26 11:30",
            "courseName": "少儿围棋提高班", "teacherName": "张桂兰",
            "classDuration": 90, "scheduleName": "周六上午班", "timeZone": "Asia/Shanghai",
        }]

    monkeypatch.setattr(java_query, "_post", fake_post)
    rows = java_query.query_public_schedule(7, teacher_id="u-1", start="2026-12-21", end="2026-12-27")
    assert captured["path"] == "/api/v1/agent/query/public-schedule"
    assert captured["payload"]["tenantId"] == 7
    assert captured["payload"]["timeZone"] == "Asia/Shanghai"
    assert rows[0].start_time == "2026-12-26 10:00"
    assert rows[0].course_name == "少儿围棋提高班"
    assert rows[0].room_name == "周六上午班"


def test_verify_guardian_boolean_only(monkeypatch):
    monkeypatch.setattr(java_query, "_post", lambda path, payload, tid: {"matched": True})
    assert java_query.verify_guardian(7, "123e4567-e89b-12d3-a456-426614174000", phone_hmac="a1b2") is True
