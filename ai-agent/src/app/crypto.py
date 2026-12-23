"""企业微信回调签名校验与 AES 报文加解密（按官方 Demo 口径 + WP5 安全加固）。

加固点：
- 签名用 hmac.compare_digest 恒定时间比较，timestamp ±ttl 防重放；
- decrypt 校验 PKCS7 填充合法性与长度、可选 receive_id == corp_id；
- 密钥长度与报文字节数校验，不规范报文直接拒绝，不抛未处理异常。
"""
import base64
import hashlib
import hmac
import os
import struct
import time

from Crypto.Cipher import AES


def make_signature(token: str, timestamp: str, nonce: str, encrypt_msg: str) -> str:
    """生成 msg_signature：token/timestamp/nonce/encrypt 字典序拼接后 SHA1。"""
    items = sorted([token, timestamp, nonce, encrypt_msg])
    return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()


def verify_signature(token: str, timestamp: str, nonce: str,
                     encrypt_msg: str, msg_signature: str,
                     ttl_seconds: int | None = None) -> bool:
    """恒定时间比较签名，并校验 timestamp 在允许窗口内（默认 ±300s）。"""
    if not token or not msg_signature or not timestamp:
        return False
    if ttl_seconds is None:
        from .config import settings
        ttl_seconds = settings.callback_timestamp_ttl
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(time.time() - ts) > max(0, ttl_seconds):
        return False
    expected = make_signature(token, str(timestamp), nonce or "", encrypt_msg or "")
    return hmac.compare_digest(expected, msg_signature)


def _aes_key(encoding_aes_key: str) -> bytes:
    key = base64.b64decode((encoding_aes_key or "") + "=")
    if len(key) != 32:
        raise ValueError("EncodingAESKey 非法：AES-256 密钥必须为 32 字节")
    return key


def decrypt(encoding_aes_key: str, encrypt_msg: str,
            expected_receive_id: str | None = None):
    """解密回调报文，返回 (明文消息, 接收方 CorpID/AgentId)。

    校验 PKCS7 填充（1..32 且填充字节一致）、4 字节长度前缀与可选 receive_id。
    """
    key = _aes_key(encoding_aes_key)
    raw = base64.b64decode(encrypt_msg or "", validate=True)
    if len(raw) < AES.block_size or len(raw) % AES.block_size != 0:
        raise ValueError("加密报文长度非法")
    cipher = AES.new(key, AES.MODE_CBC, iv=key[:16])
    plain = cipher.decrypt(raw)

    # 企微回调 PKCS7 按 32 字节分组（非 AES 的 16 字节块）
    pad = plain[-1]
    if not (1 <= pad <= 32) or plain[-pad:] != bytes([pad]) * pad:
        raise ValueError("PKCS7 填充非法")
    plain = plain[:-pad]

    if len(plain) < 20:  # 16 字节随机串 + 4 字节长度前缀
        raise ValueError("解密后报文长度非法")
    content = plain[16:]
    msg_len = struct.unpack("!I", content[:4])[0]
    if msg_len < 0 or 4 + msg_len > len(content):
        raise ValueError("明文长度字段越界")
    msg = content[4: 4 + msg_len].decode("utf-8")
    receive_id = content[4 + msg_len:].decode("utf-8")
    if expected_receive_id and receive_id != expected_receive_id:
        raise ValueError("receive_id 与 corp_id 不一致")
    return msg, receive_id


def encrypt(encoding_aes_key: str, plain_text: str, receive_id: str) -> str:
    """加密被动回复报文（本工程默认走 API 回复，保留备用）。"""
    key = _aes_key(encoding_aes_key)
    random_bytes = os.urandom(16)
    msg_bytes = plain_text.encode("utf-8")
    id_bytes = receive_id.encode("utf-8")
    body = random_bytes + struct.pack("!I", len(msg_bytes)) + msg_bytes + id_bytes

    pad_len = 32 - (len(body) % 32)
    body += bytes([pad_len] * pad_len)

    cipher = AES.new(key, AES.MODE_CBC, iv=key[:16])
    return base64.b64encode(cipher.encrypt(body)).decode("utf-8")
