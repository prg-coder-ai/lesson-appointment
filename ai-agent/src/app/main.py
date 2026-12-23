"""FastAPI 入口：企业微信回调验证 + 消息接收 + 幂等 + 调用 Agent。

WP4：移除所有公网可伪造身份的绑定写/查接口；绑定审核统一由管理端 Java JWT 端点处理。
回调验签/解密/MsgId 幂等为最小闭环，出站发送与异步 Worker 在 WP5 落地。
"""
import xml.etree.ElementTree as ET

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import PlainTextResponse

from .config import settings
from . import crypto, handler, redis_client

app = FastAPI(title="智能客服 Agent")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/callback")
async def verify(msg_signature: str, timestamp: str, nonce: str, echostr: str):
    """企业微信回调验证：校验签名并解密 echostr，原样返回。"""
    if not crypto.verify_signature(settings.token, timestamp, nonce, echostr, msg_signature):
        raise HTTPException(status_code=403, detail="signature invalid")
    msg, _ = crypto.decrypt(settings.encoding_aes_key, echostr)
    return PlainTextResponse(msg)


@app.post("/callback")
async def receive(request: Request):
    """接收家长消息：校验 → 解密 → MsgId 幂等 → 进入 Agent 处理。"""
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
    # MsgId 必须来自解密后的明文 XML（加密外层不含 MsgId）
    root = ET.fromstring(plain_text)
    msg_id = root.findtext("MsgId") or ""
    from_user = root.findtext("FromUserName") or ""

    # 幂等：Redis 不可用返回 503 让企微重试，不允许关闭幂等或回退内存
    client = redis_client.get_redis()
    if client is None:
        raise HTTPException(status_code=503, detail="Redis unavailable for idempotency")
    if msg_id:
        try:
            if client.set(f"msg:{msg_id}", "1", nx=True, ex=86400) is None:
                return PlainTextResponse("success")
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Redis unavailable for idempotency") from exc

    reply = handler.handle(from_user, plain_text, tenant_id=settings.default_tenant_id, msg_id=msg_id)

    # TODO(WP5): 调用企微「发送应用消息 / 发送消息（微信客服）」API 回复 reply.text；
    # 工单类回复同步经 1C 双通道通知教务坐席。
    _ = reply
    return PlainTextResponse("success")
