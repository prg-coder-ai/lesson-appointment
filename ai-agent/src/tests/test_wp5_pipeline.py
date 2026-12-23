"""WP5 离线契约测试：回调验签/解密/MsgId 幂等/入队、异步 Worker、1C 双通道、4D 清理。

全程离线：Redis / HTTP / MySQL 均以假实现注入，不依赖真实企微凭据与网络。
"""
import base64
import hashlib
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from app import config, crypto, db, handler, main, redis_client, tools, worker
from app.channel import wecom
from app.core import content_store
from app.models import Reply

AES_KEY = base64.b64encode(os.urandom(32)).decode("ascii").rstrip("=")
TOKEN = "wp5_test_token"
CORP_ID = "ww_wp5_probe"
AGENT_ID = "1000002"


class FakeRedis:
    def __init__(self):
        self.kv = {}
        self.streams = {}
        self.fail_xadd = False

    def get(self, key):
        return self.kv.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def delete(self, key):
        self.kv.pop(key, None)
        return 1

    def incr(self, key):
        self.kv[key] = int(self.kv.get(key) or 0) + 1
        return self.kv[key]

    def expire(self, key, seconds):
        return True

    def xadd(self, key, fields):
        if self.fail_xadd:
            raise RuntimeError("stream down")
        entry_id = f"{int(time.time() * 1000)}-0"
        self.streams.setdefault(key, []).append((entry_id, dict(fields)))
        return entry_id

    def xgroup_create(self, *args, **kwargs):
        return "OK"

    def xrange(self, key, count=10):
        return list(self.streams.get(key, []))[:count]

    def xack(self, *args):
        return 1

    def xdel(self, key, entry_id):
        self.streams[key] = [(eid, f) for eid, f in self.streams.get(key, []) if eid != entry_id]
        return 1

    def xreadgroup(self, group, consumer, streams, count=1, block=0):
        entries = self.streams.get(settings_stream_key(), [])[:count]
        return [(settings_stream_key(), entries)] if entries else []


def settings_stream_key():
    return config.settings.stream_key


@pytest.fixture
def channel_settings(monkeypatch):
    s = config.settings
    monkeypatch.setattr(s, "corp_id", CORP_ID)
    monkeypatch.setattr(s, "agent_id", AGENT_ID)
    monkeypatch.setattr(s, "token", TOKEN)
    monkeypatch.setattr(s, "encoding_aes_key", AES_KEY)
    monkeypatch.setattr(s, "secret", "wp5_secret")
    monkeypatch.setattr(s, "default_tenant_id", 7)
    monkeypatch.setattr(s, "callback_channels", "")
    monkeypatch.setattr(s, "callback_timestamp_ttl", 300)
    monkeypatch.setattr(s, "callback_idempotency_ttl", 86400)
    monkeypatch.setattr(s, "callback_rate_limit_per_minute", 60)
    monkeypatch.setattr(s, "callback_body_max_bytes", 1048576)
    monkeypatch.setattr(s, "stream_key", "agent:inbox")
    monkeypatch.setattr(s, "agent_db_enabled", True)
    fake = FakeRedis()
    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    return fake


def _plain_xml(msg_id="MSG_WP5_001", content="明天有什么课", from_user="wm_parent_1"):
    return (
        "<xml>"
        f"<ToUserName><![CDATA[{CORP_ID}]]></ToUserName>"
        "<FromUserName><![CDATA[wm_parent_1]]></FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        "<AgentID>1000002</AgentID>"
        "</xml>"
    )


def _signed_params(plain, token=TOKEN, ts=None, aes_key=AES_KEY, receive_id=CORP_ID):
    encrypt = crypto.encrypt(aes_key, plain, receive_id)
    timestamp = str(int(ts or time.time()))
    nonce = "n12345"
    sig = crypto.make_signature(token, timestamp, nonce, encrypt)
    return {
        "msg_signature": sig, "timestamp": timestamp, "nonce": nonce,
    }, encrypt


# ---------- 1. 验签与加解密加固 ----------

def test_verify_signature_constant_time_and_ttl():
    params, encrypt = _signed_params(_plain_xml())
    assert crypto.verify_signature(TOKEN, params["timestamp"], "n12345",
                                   encrypt, params["msg_signature"], 300)
    assert not crypto.verify_signature(TOKEN, params["timestamp"], "n12345",
                                       encrypt, "0" * 40, 300)
    assert not crypto.verify_signature(TOKEN, str(int(params["timestamp"]) - 600), "n12345",
                                       encrypt, params["msg_signature"], 300)


def test_decrypt_rejects_bad_receive_id_and_bad_padding():
    params, encrypt = _signed_params(_plain_xml())
    plain, rid = crypto.decrypt(AES_KEY, encrypt, expected_receive_id=CORP_ID)
    assert rid == CORP_ID and "MSG_WP5_001" in plain
    with pytest.raises(ValueError, match="receive_id"):
        crypto.decrypt(AES_KEY, encrypt, expected_receive_id="ww_other")
    with pytest.raises(ValueError):
        crypto.decrypt(AES_KEY, encrypt[:-12])


# ---------- 2. 回调闭环与幂等 ----------

def test_callback_verify_endpoint(channel_settings):
    echostr = crypto.encrypt(AES_KEY, "echostr_wp5", CORP_ID)
    timestamp, nonce = str(int(time.time())), "n12345"
    query = {"msg_signature": crypto.make_signature(TOKEN, timestamp, nonce, echostr),
             "timestamp": timestamp, "nonce": nonce, "echostr": echostr}
    resp = TestClient(main.app).get("/agent/wecom/callback", params=query)
    assert resp.status_code == 200 and resp.text == "echostr_wp5"


def test_callback_idempotent_enqueue_and_replay(channel_settings):
    params, encrypt = _signed_params(_plain_xml())
    body = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    client = TestClient(main.app)
    resp = client.post("/agent/wecom/callback", params=params, content=body)
    assert resp.status_code == 200 and resp.text == "success"
    entries = channel_settings.streams[config.settings.stream_key]
    assert len(entries) == 1
    payload = json.loads(entries[0][1]["payload"])
    assert payload["msg_id"] == "MSG_WP5_001" and payload["tenant_id"] == 7
    assert "secret" not in payload  # 渠道 secret 不落队列
    # 重复 MsgId：0 重复入队
    assert client.post("/agent/wecom/callback", params=params, content=body).text == "success"
    assert len(channel_settings.streams[config.settings.stream_key]) == 1


def test_callback_redis_unavailable_returns_503(channel_settings, monkeypatch):
    monkeypatch.setattr(redis_client, "get_redis", lambda: None)
    params, encrypt = _signed_params(_plain_xml("MSG_WP5_503"))
    body = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    resp = TestClient(main.app).post("/agent/wecom/callback", params=params, content=body)
    assert resp.status_code == 503


def test_callback_xadd_failure_releases_idempotency_key(channel_settings):
    channel_settings.fail_xadd = True
    params, encrypt = _signed_params(_plain_xml("MSG_WP5_FAIL"))
    body = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    client = TestClient(main.app)
    assert client.post("/agent/wecom/callback", params=params, content=body).status_code == 503
    assert not any("MSG_WP5_FAIL" in str(k) for k in channel_settings.kv)
    channel_settings.fail_xadd = False
    assert client.post("/agent/wecom/callback", params=params, content=body).status_code == 200
    assert len(channel_settings.streams[config.settings.stream_key]) == 1


def test_callback_body_too_large(channel_settings):
    params, _ = _signed_params(_plain_xml())
    resp = TestClient(main.app).post("/agent/wecom/callback", params=params,
                                     content=b"x" * (config.settings.callback_body_max_bytes + 1))
    assert resp.status_code == 413


# ---------- 3. Worker 出站与 1C 双通道 ----------

def _base_payload():
    return {"tenant_id": 7, "msg_id": "MSG_WP5_W", "from_user": "wm_parent_1",
            "text": "我要投诉", "channel": "wecom_group", "corp_id": CORP_ID,
            "agent_id": AGENT_ID}


def test_worker_handoff_triggers_1c_dual_channel(channel_settings, monkeypatch):
    calls = {"sent": [], "notify": [], "status": [], "logs": []}
    monkeypatch.setattr(tools, "log_message",
                        lambda *a, **kw: (calls["logs"].append((a, kw)) or 101))
    monkeypatch.setattr(content_store, "save_encrypted_content", lambda *a, **kw: True)
    monkeypatch.setattr(handler, "handle",
                        lambda *a, **kw: Reply(text="已登记工单 T_WP5_1", handoff=True,
                                               ticket_id="T_WP5_1", handoff_reason="投诉建议"))
    monkeypatch.setattr(wecom, "send_to_user",
                        lambda *a, **kw: (calls["sent"].append(kw) or "sent"))
    monkeypatch.setattr(wecom, "notify_handoff_ticket",
                        lambda *a, **kw: (calls["notify"].append(a) or
                                          {"wecom": "sent", "inbox": "sent"}))
    monkeypatch.setattr(tools, "update_ticket_notify_status",
                        lambda *a, **kw: calls["status"].append(a))

    result = worker.process_message(_base_payload())
    assert result == {"reply_status": "handoff", "outbound": "sent",
                      "notify": {"wecom": "sent", "inbox": "sent"}}
    assert len(calls["logs"]) == 2  # inbound + outbound
    assert calls["notify"][0][1] == "T_WP5_1"
    assert calls["status"][0][1] == "T_WP5_1"
    assert calls["status"][0][2] == "sent"
    assert calls["status"][0][3] == "sent"


def test_worker_outbound_failure_retry_preserves_reply_snapshot(channel_settings, monkeypatch):
    monkeypatch.setattr(tools, "log_message", lambda *a, **kw: 1)
    monkeypatch.setattr(content_store, "save_encrypted_content", lambda *a, **kw: True)
    handle_calls = {"n": 0}

    def fake_handle(*a, **kw):
        handle_calls["n"] += 1
        return Reply(text="自动答复", handoff=False)

    monkeypatch.setattr(handler, "handle", fake_handle)
    with pytest.raises(worker.OutboundError) as exc:
        worker.process_message(_base_payload(), send_reply=lambda *a, **kw: "failed")
    assert exc.value.reply_snapshot["text"] == "自动答复"
    # 重试携带快照时不得重复调用 handler（避免重复建单）
    payload = {**_base_payload(), "_attempt": 1,
               "_cached_reply": exc.value.reply_snapshot}
    result = worker.process_message(payload, send_reply=lambda *a, **kw: "sent")
    assert result["outbound"] == "sent" and handle_calls["n"] == 1


def test_worker_retry_then_dead_letter(channel_settings, monkeypatch):
    monkeypatch.setattr(config.settings, "worker_max_retries", 2)
    monkeypatch.setattr(worker, "process_message", lambda p: (_ for _ in ()).throw(
        worker.OutboundError("down", {"text": "cached"})))
    payload = json.dumps(_base_payload(), ensure_ascii=False)
    for attempt in range(1, 4):
        worker.handle_stream_entry(channel_settings, f"1-{attempt}",
                                   {"payload": payload}, "agent:inbox")
        # 模拟 drain_retries 把带 _attempt 的重试消息重新投递到主 Stream
        retries = channel_settings.streams.get("agent:retry", [])
        if retries:
            payload = retries[-1][1]["payload"]
            channel_settings.streams["agent:retry"] = []
    assert len(channel_settings.streams.get("agent:dead_letter", [])) == 1
    assert len(channel_settings.streams.get("agent:retry", [])) == 0


# ---------- 4. 1C 双通道与 4D 清理 ----------

def test_1c_inbox_failure_does_not_block_wecom(channel_settings, monkeypatch):
    monkeypatch.setattr(config.settings, "wecom_agent_userids", "teacher_wx_1")
    monkeypatch.setattr(config.settings, "message_center_inbox_userids", "admin_1")
    monkeypatch.setattr(config.settings, "message_center_jwt_secret", "s" * 64)
    monkeypatch.setattr(wecom, "_send_app_message", lambda *a, **kw: "sent")
    monkeypatch.setattr(wecom, "notify_inbox", lambda *a, **kw: "failed")
    assert wecom.notify_handoff_ticket(7, "T_WP5_2", "人工接入") == {
        "wecom": "sent", "inbox": "failed"}


def test_1c_skipped_config_when_no_recipients(channel_settings, monkeypatch):
    monkeypatch.setattr(config.settings, "wecom_agent_userids", "")
    monkeypatch.setattr(config.settings, "message_center_inbox_userids", "")
    assert wecom.notify_handoff_ticket(7, "T_WP5_3", "人工接入") == {
        "wecom": "skipped_config", "inbox": "skipped_config"}


def test_system_jwt_claims_match_message_service():
    token = wecom._sign_system_jwt(7, "s" * 64, 3600)
    payload = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    assert payload["sub"] == "system" and payload["role"] == "system"
    assert payload["tenantId"] == 7 and payload["type"] == "access"


def test_4d_retention_priority_and_cleanup(channel_settings, monkeypatch):
    cfg = {"platformDays": 90, "tenants": [{"tenantId": 7, "days": 30}]}
    assert content_store.resolve_retention_days(7, cfg) == 30
    assert content_store.resolve_retention_days(8, cfg) == 90
    monkeypatch.setattr(db, "agent_query",
                        lambda sql, params=None: [{"tenant_id": 7}, {"tenant_id": 8}])
    deleted = []
    monkeypatch.setattr(db, "agent_execute",
                        lambda sql, params=None: (deleted.append((sql, params)) or 3))
    result = content_store.cleanup_expired_contents(cfg)
    assert result == {"scanned": 2, "deleted": 6, "skipped": False}
    assert all("message_content" in sql and "message_log" not in sql for sql, _ in deleted)
    assert deleted[0][0].startswith("DELETE FROM message_content")


def test_4d_cleanup_fail_closed_when_config_unavailable(channel_settings, monkeypatch):
    monkeypatch.setattr(content_store.java_query, "query_retention_config",
                        lambda: (_ for _ in ()).throw(RuntimeError("java down")))
    assert content_store.cleanup_expired_contents()["skipped"] is True
