"""FastAPI 入口：企业微信回调验证 + 消息接收 + 幂等 + 调用 Agent。"""
import xml.etree.ElementTree as ET
from typing import Optional, Dict, Any

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .config import settings
from . import crypto, handler, binding

app = FastAPI(title="家长答疑 Agent 演示")


class BindingIn(BaseModel):
    external_userid: Optional[str] = None
    unionid: Optional[str] = None
    openid: Optional[str] = None
    student_id: str
    student_name: str = ""
    phone: Optional[str] = None
    phone_search_idx: Optional[str] = None
    source: str = binding.SRC_WECOM_CONTACT
    tenant_id: str = ""


class UnbindIn(BaseModel):
    external_userid: Optional[str] = None
    unionid: Optional[str] = None
    openid: Optional[str] = None
    student_id: str
    admin: bool = False


def _identity(body) -> Dict[str, Optional[str]]:
    return {
        "external_userid": body.external_userid,
        "unionid": body.unionid,
        "openid": body.openid,
    }

_redis = None


def _get_redis():
    """惰性创建 Redis 客户端；未启用或不可用时返回 None。"""
    global _redis
    if not settings.redis_enabled:
        return None
    if _redis is None:
        import redis

        _redis = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            db=settings.redis_db,
            password=settings.redis_password or None,
            decode_responses=True,
        )
    return _redis


@app.get("/health")
async def health():
    return {"status": "ok"}


# ---------- 绑定管理（Agent 自有库；身份通常来自已校验的企业微信回调） ----------

@app.get("/api/v1/binding")
def list_binding(external_userid: Optional[str] = None,
                 unionid: Optional[str] = None, openid: Optional[str] = None):
    """查询某微信身份当前生效的绑定子女。"""
    identity = {"external_userid": external_userid, "unionid": unionid, "openid": openid}
    records = binding.list_active_children(identity)
    return {"bindings": [
        {"student_id": r.student_id, "student_name": r.student_name,
         "bind_source": r.bind_source, "status": r.status}
        for r in records
    ]}


@app.post("/api/v1/binding")
def create_binding(body: BindingIn):
    """建立家长—学生绑定（幂等；学生已被其他身份绑定时返回 409 冲突）。"""
    try:
        rec = binding.bind(
            _identity(body), body.student_id, body.student_name,
            phone=body.phone, phone_search_idx=body.phone_search_idx,
            source=body.source, tenant_id=body.tenant_id,
        )
    except binding.BindingConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except binding.BindingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"binding_id": rec.binding_id, "student_id": rec.student_id, "status": rec.status}


@app.delete("/api/v1/binding")
def remove_binding(body: UnbindIn):
    """解绑；`admin=true` 为教务人工操作，跳过身份匹配。"""
    try:
        affected = binding.unbind(_identity(body), body.student_id, admin=body.admin)
    except binding.BindingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"unbound": affected}


@app.post("/api/v1/binding/transfer")
def transfer_binding(body: BindingIn):
    """冲突改绑：人工把学生从旧身份改绑到新身份（先解绑旧绑定再写新绑定）。"""
    try:
        rec = binding.admin_transfer_student(
            body.student_id, _identity(body), body.student_name,
            source=binding.SRC_ADMIN_MANUAL, tenant_id=body.tenant_id,
        )
    except binding.BindingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"binding_id": rec.binding_id, "student_id": rec.student_id, "status": rec.status}


@app.get("/callback")
async def verify(msg_signature: str, timestamp: str, nonce: str, echostr: str):
    """企业微信回调验证：校验签名并解密 echostr，原样返回。"""
    if not crypto.verify_signature(settings.token, timestamp, nonce, echostr, msg_signature):
        raise HTTPException(status_code=403, detail="signature invalid")
    msg, _ = crypto.decrypt(settings.encoding_aes_key, echostr)
    return PlainTextResponse(msg)


@app.post("/callback")
async def receive(request: Request):
    """接收家长消息：校验 → 解密 → 幂等 → 进入 Agent 处理。"""
    body = await request.body()
    if not body:
        return PlainTextResponse("success")

    xml = ET.fromstring(body)
    encrypt_msg = xml.findtext("Encrypt", default="")
    msg_signature = request.query_params.get("msg_signature", "")
    timestamp = request.query_params.get("timestamp", "")
    nonce = request.query_params.get("nonce", "")

    if not crypto.verify_signature(settings.token, timestamp, nonce, encrypt_msg, msg_signature):
        raise HTTPException(status_code=403, detail="signature invalid")

    plain_text, _ = crypto.decrypt(settings.encoding_aes_key, encrypt_msg)
    msg_id = xml.findtext("MsgId") or ""
    from_user = xml.findtext("FromUserName") or ""

    # 幂等：同一 MsgId 只处理一次（Redis 启用时）
    client = _get_redis()
    if client and msg_id:
        if client.set(f"msg:{msg_id}", "1", nx=True, ex=86400) is None:
            return PlainTextResponse("success")

    reply = handler.handle(from_user, plain_text)

    # TODO: 通过企业微信发送消息 API 回复 reply.text；
    # 工单类回复需同步通知人工台排队。
    _ = reply
    return PlainTextResponse("success")
