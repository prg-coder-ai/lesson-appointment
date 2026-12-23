"""FastAPI 入口：企业微信回调验签 + 解密 + MsgId 幂等 + 入队（WP5）。

WP4 起移除所有公网可伪造身份的绑定写/查接口；绑定审核统一由管理端 Java JWT 端点处理。
WP5 回调只做验签、解密、限频、幂等、入队，立即返回 "success"（<5s）；
业务编排、出站回复、1C 双通道提醒与 4D 清理由 worker.py 异步完成。

回调走独立 /agent/ 前缀（不污染 /api/v1 四处免登录白名单），保留 /callback 兼容别名。
"""
import hashlib
import json
import logging
import xml.etree.ElementTree as ET
from typing import Dict, Optional

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import PlainTextResponse

from . import crypto, redis_client
from .channel import wecom
from .config import settings

log = logging.getLogger("agent.main")
app = FastAPI(title="智能客服 Agent")


class ChannelConfig:
    """单个企微应用/客服账号的回调凭据与租户映射（3B 多应用，全部来自配置项）。"""

    def __init__(self, tenant_id: int, corp_id: str, agent_id: str,
                 token: str, encoding_aes_key: str,
                 secret: str = "", channel_type: str = "wecom_group"):
        self.tenant_id = tenant_id
        self.corp_id = corp_id
        self.agent_id = agent_id
        self.token = token
        self.encoding_aes_key = encoding_aes_key
        self.secret = secret
        self.channel_type = channel_type


def resolve_channel(corp_id: str = "", agent_id: str = "") -> Optional[ChannelConfig]:
    """按 (corp_id, agent_id) 解析渠道配置；缺配置 fail-closed。

    生产可由 sys_tenant_agent_config 下发并写 Redis 缓存；真实凭据尚未到位时
    全部由配置项 CALLBACK_CHANNELS / 全局企微配置项提供。
    """
    cid = (corp_id or "").strip()
    aid = (agent_id or "").strip()
    if settings.callback_channels:
        try:
            mapping = json.loads(settings.callback_channels) or {}
        except (ValueError, TypeError):
            log.warning("CALLBACK_CHANNELS 不是合法 JSON，忽略多应用映射")
            mapping = {}
        for key, cfg in mapping.items():
            parts = str(key).split(":")
            key_corp, key_agent = parts[0], (parts[1] if len(parts) > 1 else "")
            if key_corp == cid and (not key_agent or key_agent == aid):
                return ChannelConfig(
                    tenant_id=int(cfg["tenant_id"]),
                    corp_id=key_corp,
                    agent_id=key_agent,
                    token=cfg.get("token", ""),
                    encoding_aes_key=cfg.get("encoding_aes_key", ""),
                    secret=cfg.get("secret", ""),
                    channel_type=cfg.get("channel_type", "wecom_group"),
                )
    # 全局单应用兜底（仅当回调 corp_id 与配置一致或回调未携带 corp_id）
    if settings.corp_id and settings.token and settings.encoding_aes_key:
        if not cid or cid == settings.corp_id:
            if not aid or aid == settings.agent_id:
                return ChannelConfig(
                    tenant_id=settings.default_tenant_id,
                    corp_id=settings.corp_id,
                    agent_id=settings.agent_id,
                    token=settings.token,
                    encoding_aes_key=settings.encoding_aes_key,
                    secret=settings.secret,
                )
    return None


def _require_redis():
    client = redis_client.get_redis()
    if client is None:
        raise HTTPException(status_code=503, detail="Redis unavailable for idempotency")
    return client


def _msg_key(msg: Dict[str, str]) -> str:
    """MsgId 幂等键；事件回调无 MsgId 时用确定性摘要兜底。"""
    mid = msg.get("msg_id") or ""
    if mid:
        return "agent:msg:" + hashlib.sha256(mid.encode("utf-8")).hexdigest()
    seed = "|".join([str(msg.get("tenant_id")), msg.get("from_user", ""),
                     msg.get("msg_type", ""), msg.get("create_time", ""),
                     msg.get("text", "")])
    return "agent:msg:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _check_rate_limit(client, tenant_id: int, external_userid: str) -> bool:
    """按 tenant_id + external_userid 限频；Redis 失败不阻断，仅告警。"""
    limit = max(1, settings.callback_rate_limit_per_minute)
    key = f"agent:rate:{tenant_id}:{external_userid or 'unknown'}"
    try:
        count = client.incr(key)
        if count == 1:
            client.expire(key, 60)
        return count <= limit
    except Exception as exc:
        log.warning("限频检查失败（放行）: %s", exc)
        return True


def _verify_request(request: Request, channel: ChannelConfig) -> str:
    """校验签名与 timestamp，返回加密报文中的 Encrypt 字段。"""
    body_size = len(request.state.raw_body)
    if body_size > settings.callback_body_max_bytes:
        raise HTTPException(status_code=413, detail="callback body too large")
    try:
        root = ET.fromstring(request.state.raw_body)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="invalid xml") from exc
    encrypt_msg = root.findtext("Encrypt", default="")
    if not crypto.verify_signature(
        channel.token,
        request.query_params.get("timestamp", ""),
        request.query_params.get("nonce", ""),
        encrypt_msg,
        request.query_params.get("msg_signature", ""),
        settings.callback_timestamp_ttl,
    ):
        raise HTTPException(status_code=403, detail="signature invalid")
    return encrypt_msg


async def _verify_endpoint(request: Request):
    body = await request.body()
    request.state.raw_body = body
    channel = resolve_channel(request.query_params.get("corp_id", ""),
                              request.query_params.get("agent_id", ""))
    if channel is None:
        raise HTTPException(status_code=403, detail="channel config missing")
    if len(body) > settings.callback_body_max_bytes:
        raise HTTPException(status_code=413, detail="callback body too large")
    if not crypto.verify_signature(
        channel.token,
        request.query_params.get("timestamp", ""),
        request.query_params.get("nonce", ""),
        request.query_params.get("echostr", ""),
        request.query_params.get("msg_signature", ""),
        settings.callback_timestamp_ttl,
    ):
        raise HTTPException(status_code=403, detail="signature invalid")
    try:
        msg, _ = crypto.decrypt(channel.encoding_aes_key,
                                request.query_params.get("echostr", ""),
                                expected_receive_id=channel.corp_id)
    except Exception as exc:
        raise HTTPException(status_code=403, detail="echostr decrypt failed") from exc
    return PlainTextResponse(msg)


async def _receive_endpoint(request: Request):
    body = await request.body()
    request.state.raw_body = body
    if not body:
        return PlainTextResponse("success")
    channel = resolve_channel(request.query_params.get("corp_id", ""),
                              request.query_params.get("agent_id", ""))
    if channel is None:
        raise HTTPException(status_code=403, detail="channel config missing")
    encrypt_msg = _verify_request(request, channel)
    try:
        plain_text, _ = crypto.decrypt(channel.encoding_aes_key, encrypt_msg,
                                       expected_receive_id=channel.corp_id)
    except Exception as exc:
        raise HTTPException(status_code=403, detail="decrypt failed") from exc

    msg = wecom.parse_inbound_xml(plain_text, channel.tenant_id, channel.channel_type)
    client = _require_redis()
    if not _check_rate_limit(client, channel.tenant_id, msg["from_user"]):
        log.warning("回调限频丢弃: tenant=%s from=%s", channel.tenant_id, msg["from_user"])
        return PlainTextResponse("success")

    # 幂等：Redis 不可用返回 503 让企微重试，不允许关闭幂等或回退内存
    key = _msg_key(msg)
    try:
        acquired = client.set(key, "1", nx=True, ex=settings.callback_idempotency_ttl)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Redis unavailable for idempotency") from exc
    if acquired is None:
        return PlainTextResponse("success")

    # Stream 只传 corp_id/agent_id 定位渠道，不落渠道 secret 到队列
    payload = json.dumps({**msg, "corp_id": channel.corp_id,
                          "agent_id": channel.agent_id}, ensure_ascii=False)
    try:
        client.xadd(settings.stream_key, {"payload": payload})
    except Exception as exc:
        # 入队失败必须释放幂等键，否则企微重试会被误判为重复消息
        try:
            client.delete(key)
        except Exception:
            pass
        raise HTTPException(status_code=503, detail="Redis stream unavailable") from exc
    return PlainTextResponse("success")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/agent/wecom/callback")
@app.get("/callback")
async def verify(request: Request):
    """企业微信回调验证：校验签名并解密 echostr，原样返回。"""
    return await _verify_endpoint(request)


@app.post("/agent/wecom/callback")
@app.post("/callback")
async def receive(request: Request):
    """接收家长消息：校验 → 解密 → 限频 → MsgId 幂等 → 入队，立即返回 success。"""
    return await _receive_endpoint(request)
