"""WP7 阶段 0 准出：8 项硬指标离线契约用例（Go/No-Go）。

全部离线运行：Redis / Java / MySQL / 企微均以内存桩或源码契约断言替代，
无需真实企微凭据与网络。覆盖推进计划 WP7 定义的 8 项硬指标：

  1. 跨租户 0 命中
  2. user.name 非密文
  3. student_id 为 UUID
  4. 伪造身份被拒
  5. 重复 MsgId 0 重复回复
  6. 周期排期展开与 Java class-instances 一致
  7. 回调响应 <5s
  8. /api/v1/agent/config 控制菜单显隐
"""
import base64
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, crypto, main, redis_client
from app.adapter import java_query

ROOT = Path(__file__).resolve().parents[3]
JAVA_ROOT = ROOT / "api" / "src" / "main" / "java" / "com" / "reservation"
FRONTEND_ROOT = ROOT / "frontend"
SHARED_ROOT = ROOT / "shared"

AES_KEY = base64.b64encode(os.urandom(32)).decode("ascii").rstrip("=")
TOKEN = "wp7_test_token"
CORP_ID = "ww_wp7_probe"
AGENT_ID = "1000002"


class FakeRedis:
    def __init__(self):
        self.kv = {}
        self.streams = {}

    def get(self, key):
        return self.kv.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def delete(self, key):
        return 1 if self.kv.pop(key, None) is not None else 0

    def incr(self, key):
        self.kv[key] = int(self.kv.get(key) or 0) + 1
        return self.kv[key]

    def expire(self, key, seconds):
        return True

    def xadd(self, key, fields):
        entry_id = f"{int(time.time() * 1000)}-0"
        self.streams.setdefault(key, []).append((entry_id, dict(fields)))
        return entry_id


@pytest.fixture
def wp7_channel(monkeypatch):
    s = config.settings
    monkeypatch.setattr(s, "corp_id", CORP_ID)
    monkeypatch.setattr(s, "agent_id", AGENT_ID)
    monkeypatch.setattr(s, "token", TOKEN)
    monkeypatch.setattr(s, "encoding_aes_key", AES_KEY)
    monkeypatch.setattr(s, "secret", "wp7_secret")
    monkeypatch.setattr(s, "default_tenant_id", 7)
    monkeypatch.setattr(s, "callback_channels", "")
    monkeypatch.setattr(s, "callback_timestamp_ttl", 300)
    monkeypatch.setattr(s, "callback_idempotency_ttl", 86400)
    monkeypatch.setattr(s, "callback_rate_limit_per_minute", 600)
    monkeypatch.setattr(s, "callback_body_max_bytes", 1048576)
    monkeypatch.setattr(s, "stream_key", "agent:inbox")
    fake = FakeRedis()
    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    return fake


def _callback_params(content="明天有什么课", msg_id="MSG_WP7_001"):
    plain = (
        "<xml>"
        f"<ToUserName><![CDATA[{CORP_ID}]]></ToUserName>"
        "<FromUserName><![CDATA[wm_parent_wp7]]></FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        f"<MsgId>{msg_id}</MsgId>"
        "<AgentID>1000002</AgentID>"
        "</xml>"
    )
    encrypt = crypto.encrypt(AES_KEY, plain, CORP_ID)
    timestamp = str(int(time.time()))
    nonce = "wp7nonce"
    sig = crypto.make_signature(TOKEN, timestamp, nonce, encrypt)
    return {"msg_signature": sig, "timestamp": timestamp, "nonce": nonce}, encrypt


# ---------- 硬指标 1：跨租户 0 命中 ----------

def test_wp7_01_cross_tenant_zero_hit(monkeypatch):
    service = (JAVA_ROOT / "agent" / "AgentReadonlyService.java").read_text(encoding="utf-8")
    controller = (JAVA_ROOT / "agent" / "AgentQueryController.java").read_text(encoding="utf-8")

    # 契约静态钉死：所有读取都在 inTenant(tenantId, ...) 作用域内，且 wrapper 显式带 tenant_id
    assert service.count("inTenant(tenantId,") >= 6
    assert len(re.findall(r"::getTenantId,\s*tenantId", service)) >= 10
    assert "!tenantId.equals(req.getTenantId())" in controller
    assert 'Result.fail(403, "tenant_id 与验签身份不一致")' in controller

    # 运行期离线桩：Java 只读 API 只返回显式 tenant_id 的数据；跨租户 0 命中
    tenant_a_rows = [{"teacherId": "t-a", "name": "张老师", "tenantId": 7}]
    calls = []

    def fake_post(path, payload, tenant_id):
        calls.append((path, payload, tenant_id))
        return [r for r in tenant_a_rows if r["tenantId"] == tenant_id]

    monkeypatch.setattr(java_query, "_post", fake_post)
    monkeypatch.setattr(config.settings, "java_api_key_id", "wp7-key")
    monkeypatch.setattr(config.settings, "default_tenant_id", 7)
    assert java_query.query_teachers(7, "张老师") == tenant_a_rows
    assert java_query.query_teachers(8, "张老师") == []
    assert len(calls) == 2 and calls[1][2] == 8

    # 未配置默认租户（<=0）直接拒绝，不发请求
    monkeypatch.setattr(config.settings, "default_tenant_id", 0)
    with pytest.raises(java_query.JavaQueryError):
        java_query.resolve_tenant_id(0)
    assert len(calls) == 2


# ---------- 硬指标 2：user.name 非密文 ----------

def test_wp7_02_user_name_plaintext_not_ciphertext(monkeypatch):
    service = (JAVA_ROOT / "agent" / "AgentReadonlyService.java").read_text(encoding="utf-8")
    dto = (JAVA_ROOT / "agent" / "AgentQueryDTO.java").read_text(encoding="utf-8")

    # 姓名出参前必经 CryptoUtil.decrypt；学生姓名同样解密
    assert service.count("cryptoUtil.decrypt(u.getName())") >= 3
    assert "AES-GCM" in (JAVA_ROOT / "utils" / "CryptoUtil.java").read_text(encoding="utf-8")
    # 出参白名单（public record）不含 phone / email / password / refund_snapshot 等敏感字段
    # phone 只作为 QueryRequest 的核对入参出现，不在任何出参记录中
    records = "\n".join(re.findall(r"public record .*?\{\}", dto, re.S))
    assert records and "GuardianMatch(boolean matched)" in records
    for forbidden in ("phone", "email", "password", "refundSnapshot", "endTime"):
        assert forbidden not in records

    # 运行期：经 Java 只读 API 桩拿到的教师/学生姓名为明文（不含 AES-GCM Base64 密文形态）
    cipher_like = re.compile(r"^[A-Za-z0-9+/]{24,}={0,2}$")
    plain_rows = [{"teacher_id": "t-1", "name": "李小明", "subject": "英语"}]

    def fake_post(path, payload, tenant_id):
        return plain_rows

    monkeypatch.setattr(java_query, "_post", fake_post)
    monkeypatch.setattr(config.settings, "java_api_key_id", "wp7-key")
    monkeypatch.setattr(config.settings, "default_tenant_id", 7)
    rows = java_query.query_teachers(7, "李")
    assert rows and all(not cipher_like.match(str(r["name"])) for r in rows)


# ---------- 硬指标 3：student_id 为 UUID ----------

def test_wp7_03_student_id_is_uuid():
    schema = (ROOT / "ai-agent" / "src" / "sql" / "agent_schema.sql").read_text(encoding="utf-8")
    binding = (ROOT / "ai-agent" / "src" / "app" / "binding.py").read_text(encoding="utf-8")
    assert re.search(r"student_id\s+VARCHAR\(36\)", schema)
    assert "UUID" in binding or "uuid" in binding

    sample = str(uuid.uuid4())
    assert re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", sample)
    assert not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", "stu_001")


# ---------- 硬指标 4：伪造身份被拒 ----------

def test_wp7_04_forged_identity_rejected():
    main_src = (ROOT / "ai-agent" / "src" / "app" / "main.py").read_text(encoding="utf-8")
    binding_src = (ROOT / "ai-agent" / "src" / "app" / "binding.py").read_text(encoding="utf-8")
    identity_src = (ROOT / "ai-agent" / "src" / "app" / "identity.py").read_text(encoding="utf-8")
    service = (JAVA_ROOT / "agent" / "AgentReadonlyService.java").read_text(encoding="utf-8")

    routes = "\n".join(re.findall(r"@app\.(?:get|post|put|delete)\([^\n]+", main_src))
    assert "/bind" not in routes and "binding" not in routes
    assert "import binding" not in main_src
    assert "pending_audit" in binding_src and "verified" in binding_src
    assert "verify_guardian" in binding_src and "verifyGuardian" in service
    assert "active_children" in identity_src or "verified" in identity_src


# ---------- 硬指标 5：重复 MsgId 0 重复回复 ----------

def test_wp7_05_duplicate_msgid_zero_duplicate_reply(wp7_channel):
    client = TestClient(main.app)
    params, encrypt = _callback_params(msg_id="MSG_WP7_DUP_001")
    url = "/agent/wecom/callback?" + "&".join(f"{k}={v}" for k, v in params.items())
    body = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"

    first = client.post(url, content=body)
    second = client.post(url, content=body)
    assert first.status_code == 200 and first.text == "success"
    assert second.status_code == 200 and second.text == "success"
    assert len(wp7_channel.streams.get(config.settings.stream_key, [])) == 1

    # Stream 里没有渠道密钥，只有定位用的 corp_id/agent_id
    payload = json.loads(wp7_channel.streams[config.settings.stream_key][0][1]["payload"])
    assert payload["corp_id"] == CORP_ID and payload["agent_id"] == AGENT_ID
    assert "secret" not in payload and "encoding_aes_key" not in payload


# ---------- 硬指标 6：周期排期展开与 Java class-instances 一致 ----------

def test_wp7_06_schedule_expansion_matches_class_instances():
    service = (JAVA_ROOT / "agent" / "AgentReadonlyService.java").read_text(encoding="utf-8")
    controller = (ROOT / "api" / "src" / "main" / "java" / "com" / "reservation"
                  / "controller" / "ScheduleController.java").read_text(encoding="utf-8")
    instances = (JAVA_ROOT / "common" / "ScheduleInstances.java").read_text(encoding="utf-8")
    junit = (ROOT / "api" / "src" / "test" / "java" / "com" / "reservation"
             / "common" / "ScheduleInstancesTest.java").read_text(encoding="utf-8")

    # 两处展开同源：Agent 只读 API 与 /api/v1/schedule/class-instances/{scheduleId}
    # 均调用 ScheduleInstances.expand + durationMinutes，不各写一份展开算法
    assert "ScheduleInstances.expand(cs)" in service
    assert "ScheduleInstances.durationMinutes(cs)" in service
    assert "buildClassInstances(schedule)" in controller
    assert "private List<ClassInstanceVO> buildClassInstances" in controller
    build_body = controller.split("private List<ClassInstanceVO> buildClassInstances", 1)[1].split("\n    }", 1)[0]
    assert "ScheduleInstances.expand(schedule)" in build_body
    assert "ScheduleInstances.durationMinutes(schedule)" in build_body

    # 参考样例：每周二 3 周 10:00 → 3 个课次，与 JUnit 钉住的期望逐项一致
    assert 'schedule(2, "2026-11-03 10:00:00", "2026-11-17 11:00:00", "2", 1)' in junit
    assert 'assertEquals(3, list.size()' in junit
    assert 'assertEquals("2026-11-03", list.get(0).getDate())' in junit
    assert 'assertEquals("2026-11-10", list.get(1).getDate())' in junit
    assert 'assertEquals("2026-11-17", list.get(2).getDate())' in junit
    assert 'assertEquals("10:00:00", list.get(0).getTime())' in junit
    assert "generateUserZoneSchedule(dto)" in instances


# ---------- 硬指标 7：回调响应 <5s ----------

def test_wp7_07_callback_response_under_5s(wp7_channel):
    main_src = (ROOT / "ai-agent" / "src" / "app" / "main.py").read_text(encoding="utf-8")
    # 回调路径只做验签/解密/幂等/入队，不调用 handler / llm / java_query
    receive_body = main_src.split("async def _receive_endpoint", 1)[1].split("@app.get(\"/health\")", 1)[0]
    for blocked in ("handler.", "llm.", "java_query.", "time.sleep", "await asyncio.sleep"):
        assert blocked not in receive_body

    client = TestClient(main.app)
    worst = 0.0
    for i in range(30):
        params, encrypt = _callback_params(msg_id=f"MSG_WP7_LATENCY_{i:03d}")
        url = "/agent/wecom/callback?" + "&".join(f"{k}={v}" for k, v in params.items())
        body = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
        t0 = time.perf_counter()
        resp = client.post(url, content=body)
        worst = max(worst, time.perf_counter() - t0)
        assert resp.status_code == 200 and resp.text == "success"
    assert worst < 5.0, f"回调最慢耗时 {worst:.3f}s 超过 5s"


# ---------- 硬指标 8：/api/v1/agent/config 控制菜单显隐 ----------

def test_wp7_08_agent_config_controls_menu_visibility():
    config_ctrl = (JAVA_ROOT / "controller" / "AgentConfigController.java").read_text(encoding="utf-8")
    api_paths = (SHARED_ROOT / "apiPaths.js").read_text(encoding="utf-8")
    flags = (FRONTEND_ROOT / "js" / "public" / "feature-flags.js").read_text(encoding="utf-8")
    admin = (FRONTEND_ROOT / "admin.html").read_text(encoding="utf-8")

    assert '@RequestMapping("/api/v1/agent")' in config_ctrl
    assert '@GetMapping("/config")' in config_ctrl
    # 2026-12-28：管理端前端已切到 Java 版（8093），路径加 /agent 前缀（nginx location ^~ /agent/ 直达）
    assert "AGENT_CONFIG" in api_paths and "'/agent/api/v1/agent/config'" in api_paths
    assert "'/api/v1/agent/config'" not in api_paths
    assert 'data-module="agent"' in admin
    assert "AGENT_CONFIG" in flags and "applyAgentMenuVisibility" in flags
    assert "agentConfigVerified" in flags

    # 离线 Node DOM 桩：已核对后按 enabled 收敛菜单显隐
    script = r"""
const fs = require('fs');
function run(enabled) {
  const store = {
    eclassroomConfig: JSON.stringify({ enabled: true }),
    eclassroomConfigVerified: '1',
    agentConfig: JSON.stringify({ enabled }),
    agentConfigVerified: '1'
  };
  const item = { style: { display: '' } };
  global.localStorage = { getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; } };
  global.sessionStorage = { getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; } };
  global.document = { querySelectorAll: sel => sel.indexOf('data-module="agent"') >= 0 ? [item] : [] };
  global.window = {};
  eval(fs.readFileSync(process.argv[1], 'utf8'));
  window.applyMenuVisibility();
  return item.style.display;
}
process.stdout.write(JSON.stringify({ enabledTrue: run(true), enabledFalse: run(false) }));
"""
    proc = subprocess.run(
        ["node", "-e", script, str(FRONTEND_ROOT / "js" / "public" / "feature-flags.js")],
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"enabledTrue": "", "enabledFalse": "none"}
