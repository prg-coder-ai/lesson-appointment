"""Java 只读问答 API 适配器（WP4，v1.1 唯一业务事实出口）。

契约来源：api/src/main/java/com/reservation/agent/
  - AgentQueryController（6 个 POST 端点）
  - AgentQueryDTO.QueryRequest / 出参白名单 record
  - AgentHmacVerifier（签名串 timestamp + "\\n" + nonce + "\\n" + rawBody）

关键点：
- 不直连 lesson_appointment，不持有 AES_KEY / HMAC_KEY；
- 请求体显式携带 tenant_id，且与 X-Agent-Tenant-Id 一致；
- 原始请求体先序列化再签名，httpx 以 content=bytes 发送，避免二次重排破坏签名；
- 超时/鉴权失败/非 200 统一抛 JavaQueryError，由 handler 降级转人工，绝不编造事实。
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Dict, List, Optional

from ..config import settings
from ..models import ScheduleRow


class JavaQueryError(RuntimeError):
    """Java 只读问答 API 不可用或拒绝（超时/鉴权失败/契约错误）。"""


def resolve_tenant_id(tenant_id: Optional[int | str] = None) -> int:
    """显式 tenant_id 优先；缺失时回退配置项 default_tenant_id。

    仍未配置（<=0）时拒绝查询，防止跨租户混查或空条件全表扫描。
    """
    value = tenant_id if tenant_id not in (None, "") else settings.default_tenant_id
    try:
        tid = int(value)
    except (TypeError, ValueError) as exc:
        raise JavaQueryError("无效的 tenant_id 配置") from exc
    if tid <= 0:
        raise JavaQueryError("未配置有效租户 ID（DEFAULT_TENANT_ID），已拒绝查询")
    return tid


def _compact_json(payload: Dict[str, Any]) -> str:
    """稳定序列化：只剔除 None，不重排键，保证签名串与发送体逐字节一致。"""
    cleaned = {k: v for k, v in payload.items() if v is not None}
    return json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))


def _sign_headers(raw_body: str, tenant_id: int) -> Dict[str, str]:
    key_text = (settings.agent_api_hmac_key or "").strip()
    if not key_text:
        raise JavaQueryError("AGENT_API_HMAC_KEY 未配置，拒绝调用只读问答 API")
    try:
        key = base64.b64decode(key_text, validate=True)
    except Exception as exc:
        raise JavaQueryError("AGENT_API_HMAC_KEY 不是合法 Base64") from exc
    if len(key) < 16:
        raise JavaQueryError("AGENT_API_HMAC_KEY 解码后长度不足 16 字节")

    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    signing_payload = f"{ts}\n{nonce}\n{raw_body}"
    signature = base64.b64encode(
        hmac.new(key, signing_payload.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")

    return {
        "Content-Type": "application/json; charset=utf-8",
        "X-Agent-Key": settings.java_api_key_id,
        "X-Agent-Timestamp": ts,
        "X-Agent-Nonce": nonce,
        "X-Agent-Signature": signature,
        "X-Agent-Tenant-Id": str(tenant_id),
    }


def _post(path: str, payload: Dict[str, Any], tenant_id: int) -> Any:
    raw_body = _compact_json(payload)
    headers = _sign_headers(raw_body, tenant_id)
    base = (settings.java_api_base_url or "").rstrip("/")
    if not base:
        raise JavaQueryError("JAVA_API_BASE_URL 未配置")
    url = base + path

    try:
        import httpx

        with httpx.Client(timeout=settings.java_api_timeout) as client:
            resp = client.post(url, content=raw_body.encode("utf-8"), headers=headers)
    except Exception as exc:
        raise JavaQueryError(f"只读问答 API 调用失败（{path}）: {exc}") from exc

    if resp.status_code != 200:
        raise JavaQueryError(f"只读问答 API HTTP {resp.status_code}（{path}）")
    try:
        body = resp.json()
    except Exception as exc:
        raise JavaQueryError(f"只读问答 API 响应非 JSON（{path}）") from exc
    if not isinstance(body, dict):
        raise JavaQueryError(f"只读问答 API 响应格式异常（{path}）")

    code = body.get("code")
    if code != 200:
        raise JavaQueryError(f"只读问答 API 返回 code={code}: {body.get('message') or ''}")
    return body.get("data")


def _row_to_schedule(row: Dict[str, Any]) -> ScheduleRow:
    """Java ScheduleRow 出参白名单 → 领域 ScheduleRow。"""
    return ScheduleRow(
        start_time=str(row.get("startLocal") or ""),
        end_time=str(row.get("endLocal") or row.get("startLocal") or ""),
        course_name=str(row.get("courseName") or ""),
        teacher_name=str(row.get("teacherName") or ""),
        room_name=str(row.get("scheduleName") or ""),
        status="active",
        note="",
    )


def query_teachers(tenant_id: int, name: str) -> List[Dict[str, Any]]:
    data = _post("/api/v1/agent/query/teachers",
                 {"tenantId": tenant_id, "name": name}, tenant_id)
    return data if isinstance(data, list) else []


def query_public_schedule(
    tenant_id: int,
    teacher_id: Optional[str] = None,
    course_name: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    time_zone: Optional[str] = None,
) -> List[ScheduleRow]:
    data = _post("/api/v1/agent/query/public-schedule", {
        "tenantId": tenant_id,
        "teacherId": teacher_id,
        "courseName": course_name,
        "start": start,
        "end": end,
        "timeZone": time_zone or settings.time_zone,
    }, tenant_id)
    return [_row_to_schedule(r) for r in data] if isinstance(data, list) else []


def query_student_schedule(
    tenant_id: int,
    student_ids: List[str],
    start: Optional[str] = None,
    end: Optional[str] = None,
    time_zone: Optional[str] = None,
) -> List[Dict[str, Any]]:
    valid_ids = [str(s) for s in (student_ids or []) if s]
    if not valid_ids:
        return []
    data = _post("/api/v1/agent/query/student-schedule", {
        "tenantId": tenant_id,
        "studentIds": valid_ids,
        "start": start,
        "end": end,
        "timeZone": time_zone or settings.time_zone,
    }, tenant_id)
    if not isinstance(data, list):
        return []
    return [
        {
            "child_name": g.get("studentName") or "",
            "rows": [_row_to_schedule(r) for r in (g.get("rows") or [])],
        }
        for g in data
    ]


def query_teacher_profile(tenant_id: int, teacher_id: str) -> Optional[Dict[str, Any]]:
    data = _post("/api/v1/agent/query/teacher-profile",
                 {"tenantId": tenant_id, "teacherId": teacher_id}, tenant_id)
    return data if isinstance(data, dict) else None


def verify_guardian(
    tenant_id: int,
    student_id: str,
    phone_hmac: Optional[str] = None,
    phone: Optional[str] = None,
) -> bool:
    """核对手机号归属；仅返回布尔，不回传业务库手机号明文或密文。"""
    data = _post("/api/v1/agent/verify/guardian", {
        "tenantId": tenant_id,
        "studentId": student_id,
        "phoneHmac": phone_hmac,
        "phone": phone,
    }, tenant_id)
    return bool(isinstance(data, dict) and data.get("matched") is True)


def fetch_dict(tenant_id: int) -> Dict[str, Any]:
    """拉取 NLU 动态词典（teachers / courses / intents）。"""
    data = _post("/api/v1/agent/dict", {"tenantId": tenant_id}, tenant_id)
    if not isinstance(data, dict):
        raise JavaQueryError("词典响应格式异常")
    return {
        "teachers": data.get("teachers") or [],
        "courses": data.get("courses") or [],
        "intents": data.get("intents") or [],
        "degraded": False,
    }


def query_retention_config() -> Dict[str, Any]:
    """4D 留存配置：平台默认 + 各租户覆盖值（只读元数据，不含业务明细）。"""
    tid = resolve_tenant_id()
    data = _post("/api/v1/agent/query/retention-config", {"tenantId": tid}, tid)
    if not isinstance(data, dict):
        raise JavaQueryError("留存配置响应格式异常")
    return {
        "platformDays": data.get("platformDays"),
        "tenants": data.get("tenants") or [],
    }
