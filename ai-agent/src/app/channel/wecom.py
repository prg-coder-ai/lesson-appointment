"""企业微信入站解析、出站发送与 1C 双通道教务坐席提醒（WP5）。

设计口径（v1.1 第 5.2、6.2 节 + 1C 结论）：
- 家长答复走微信客服「发送消息」或企微「发送应用消息」，以配置项 WecomSendMode 选择；
- 转人工工单创建后双通道提醒：① 企微应用消息实时推送教务坐席；
  ② 经现网消息中心 8090 /api/v1/messages/system 写站内留痕（best-effort，失败只告警，不阻断企微）；
- 两路均以 ticket_id 关联；任何通道缺配置返回 skipped_config，绝不伪报送达。
"""
import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

import httpx

from .. import redis_client
from ..config import settings

log = logging.getLogger("agent.channel.wecom")


def parse_inbound_xml(plain_xml: str, tenant_id: int,
                      channel: str = "wecom_group") -> Dict[str, Any]:
    """从解密后的明文 XML 解析标准化入站消息（MsgId 只在此处取）。"""
    root = ET.fromstring(plain_xml)
    text = (root.findtext("Content") or "").strip()
    return {
        "tenant_id": tenant_id,
        "msg_id": root.findtext("MsgId") or "",
        "from_user": root.findtext("FromUserName") or "",
        "to_user": root.findtext("ToUserName") or "",
        "create_time": root.findtext("CreateTime") or "",
        "msg_type": root.findtext("MsgType") or "text",
        "agent_id": root.findtext("AgentID") or "",
        "text": text,
        "channel": channel or "wecom_group",
    }


def _token_cache_key(corp_id: str, agent_id: str) -> str:
    raw = f"{corp_id}:{agent_id}".encode("utf-8")
    return "agent:wecom:token:" + hashlib.sha256(raw).hexdigest()[:32]


def get_access_token(corp_id: str, secret: str,
                     agent_id: str = "", force_refresh: bool = False) -> Optional[str]:
    """获取企微 access_token；Redis 可用时缓存，否则每次实时拉取（不落内存假缓存）。"""
    if not corp_id or not secret:
        return None
    client = redis_client.get_redis()
    key = _token_cache_key(corp_id, agent_id)
    if client is not None and not force_refresh:
        try:
            cached = client.get(key)
            if cached:
                return cached
        except Exception as exc:
            log.warning("读取企微 token 缓存失败（继续实时拉取）: %s", exc)
    url = f"{settings.wecom_api_base_url.rstrip('/')}/cgi-bin/gettoken"
    try:
        with httpx.Client(timeout=settings.java_api_timeout) as http:
            resp = http.get(url, params={"corpid": corp_id, "corpsecret": secret})
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        log.warning("获取企微 access_token 失败: %s", exc)
        return None
    if data.get("errcode") not in (0, None) or not data.get("access_token"):
        log.warning("企微 access_token 返回错误: errcode=%s errmsg=%s",
                    data.get("errcode"), data.get("errmsg"))
        return None
    token = data["access_token"]
    if client is not None:
        try:
            client.set(key, token, ex=max(60, settings.wecom_token_cache_ttl))
        except Exception as exc:
            log.warning("写入企微 token 缓存失败: %s", exc)
    return token


def _post_wecom(path: str, token: str, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{settings.wecom_api_base_url.rstrip('/')}{path}"
    with httpx.Client(timeout=settings.java_api_timeout) as http:
        resp = http.post(url, params={"access_token": token}, json=body)
        resp.raise_for_status()
        return resp.json()


def _send_app_message(tenant_id: int, userids: str, text: str,
                      corp_id: str, agent_id: str, secret: str) -> str:
    """企微应用消息（企业成员，支持逗号分隔多接收人）；教务坐席提醒固定走此通道。"""
    if not agent_id or not str(agent_id).isdigit():
        log.warning("企微应用消息缺少合法 agent_id: tenant=%s agent_id=%s", tenant_id, agent_id)
        return "skipped_config"
    token = get_access_token(corp_id, secret, agent_id)
    if not token:
        log.warning("企微出站缺少凭据或取 token 失败: tenant=%s", tenant_id)
        return "skipped_config"
    body = {
        "touser": userids,
        "msgtype": "text",
        "agentid": int(agent_id),
        "text": {"content": text},
        "safe": 0,
    }
    try:
        data = _post_wecom("/cgi-bin/message/send", token, body)
    except Exception as exc:
        log.warning("企微应用消息发送失败: tenant=%s err=%s", tenant_id, exc)
        return "failed"
    if data.get("errcode") not in (0, None):
        log.warning("企微出站返回错误: tenant=%s errcode=%s errmsg=%s",
                    tenant_id, data.get("errcode"), data.get("errmsg"))
        return "failed"
    return "sent"


def send_to_user(tenant_id: int, external_userid: str, text: str,
                 channel: str = "wecom_group",
                 corp_id: str = "", agent_id: str = "",
                 secret: str = "") -> str:
    """发送答复给家长，返回 sent / skipped_config / failed。"""
    if not external_userid or not text:
        return "skipped_config"
    cid = corp_id or settings.corp_id
    aid = agent_id or settings.agent_id
    sec = secret or settings.secret
    mode = (settings.wecom_send_mode or "app").strip().lower()
    if mode == "kf":
        token = get_access_token(cid, sec, aid)
        if not token:
            log.warning("企微出站缺少凭据或取 token 失败: tenant=%s", tenant_id)
            return "skipped_config"
        body = {
            "msgid": uuid.uuid4().hex[:32],
            "touser": external_userid,
            "msgtype": "text",
            "text": {"content": text},
        }
        try:
            data = _post_wecom("/cgi-bin/kf/send_msg", token, body)
        except Exception as exc:
            log.warning("企微客服消息发送失败: tenant=%s err=%s", tenant_id, exc)
            return "failed"
        if data.get("errcode") not in (0, None):
            log.warning("企微客服消息返回错误: tenant=%s errcode=%s errmsg=%s",
                        tenant_id, data.get("errcode"), data.get("errmsg"))
            return "failed"
        return "sent"
    return _send_app_message(tenant_id, external_userid, text, cid, aid, sec)


def _split_userids(raw: str) -> List[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def wecom_agent_userids(tenant_id: int) -> List[str]:
    """教务坐席企微 userid：租户覆盖（JSON 配置）> 全局逗号列表。"""
    override: Dict[str, Any] = {}
    if settings.wecom_agent_userids_by_tenant:
        try:
            override = json.loads(settings.wecom_agent_userids_by_tenant) or {}
        except (ValueError, TypeError):
            log.warning("WECOM_AGENT_USERIDS_BY_TENANT 不是合法 JSON，忽略租户覆盖")
    key = str(tenant_id)
    if key in override:
        return _split_userids(override[key])
    return _split_userids(settings.wecom_agent_userids)


def _sign_system_jwt(tenant_id: int, secret: str, ttl: int) -> str:
    """自签 message-service 认可的 system 身份令牌（HS512，与 JwtUtil.generateToken 对齐）。"""
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    now = int(time.time())
    header = b64(json.dumps({"alg": "HS512", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = b64(json.dumps({
        "sub": "system",
        "role": "system",
        "tenantId": int(tenant_id),
        "type": "access",
        "iat": now,
        "exp": now + max(60, ttl),
    }, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha512).digest()
    return f"{header}.{payload}.{b64(sig)}"


def notify_inbox(tenant_id: int, ticket_id: str, reason: str,
                 recipient_userids: Optional[List[str]] = None) -> str:
    """1C 通道 B：经现网 message-service 8090 写站内留痕（best-effort）。"""
    users = recipient_userids if recipient_userids is not None else _split_userids(
        settings.message_center_inbox_userids)
    if not users:
        return "skipped_config"
    if not settings.message_center_jwt_secret:
        log.warning("站内留痕缺少 MESSAGE_CENTER_JWT_SECRET: tenant=%s ticket=%s", tenant_id, ticket_id)
        return "skipped_config"
    token = _sign_system_jwt(tenant_id, settings.message_center_jwt_secret,
                             settings.message_center_jwt_ttl)
    body = {
        "title": f"智能客服转人工工单 {ticket_id}",
        "content": f"工单 {ticket_id} 待教务处理（原因：{reason or '人工接入'}），请前往智能客服坐席台接管。",
        "priority": "MEDIUM",
        "recipientUserIds": users,
        "broadcast": False,
        "targetTenantId": int(tenant_id),
    }
    url = f"{settings.message_center_base_url.rstrip('/')}/api/v1/messages/system"
    try:
        with httpx.Client(timeout=settings.java_api_timeout) as http:
            resp = http.post(url, json=body, headers={"Authorization": f"Bearer {token}"})
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        log.warning("站内留痕投递失败（不阻断企微推送）: tenant=%s ticket=%s err=%s",
                    tenant_id, ticket_id, exc)
        return "failed"
    if str(data.get("code")) not in ("200", "None"):
        log.warning("站内留痕被拒: tenant=%s ticket=%s code=%s message=%s",
                    tenant_id, ticket_id, data.get("code"), data.get("message"))
        return "failed"
    return "sent"


def notify_handoff_ticket(tenant_id: int, ticket_id: str, reason: str,
                          external_userid: str = "") -> Dict[str, str]:
    """1C 双通道提醒教务坐席，返回两路送达状态（供 handoff_ticket 落库）。"""
    agents = wecom_agent_userids(tenant_id)
    if agents:
        content = (f"【智能客服转人工】工单号：{ticket_id}\n"
                   f"原因：{reason or '人工接入'}\n"
                   f"来源：{external_userid or '未知'}\n请登录管理端「智能客服」坐席台接管。")
        wecom_status = _send_app_message(
            tenant_id, ",".join(agents), content,
            settings.corp_id, settings.agent_id, settings.secret)
    else:
        log.warning("企微坐席提醒缺少 WECOM_AGENT_USERIDS 配置: tenant=%s ticket=%s",
                    tenant_id, ticket_id)
        wecom_status = "skipped_config"

    # 站内失败不阻断企微推送，只记日志告警
    try:
        inbox_status = notify_inbox(tenant_id, ticket_id, reason)
    except Exception as exc:
        log.warning("站内留痕异常（已忽略）: %s", exc)
        inbox_status = "failed"
    return {"wecom": wecom_status, "inbox": inbox_status}
