"""企业微信回调签名校验与 AES 报文加解密（按官方 Demo 口径）。"""
import base64
import hashlib
import struct

from Crypto.Cipher import AES


def make_signature(token: str, timestamp: str, nonce: str, encrypt_msg: str) -> str:
    """生成 msg_signature：token/timestamp/nonce/encrypt 字典序拼接后 SHA1。"""
    items = sorted([token, timestamp, nonce, encrypt_msg])
    return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()


def verify_signature(token: str, timestamp: str, nonce: str,
                     encrypt_msg: str, msg_signature: str) -> bool:
    return make_signature(token, timestamp, nonce, encrypt_msg) == msg_signature


def _aes_key(encoding_aes_key: str) -> bytes:
    return base64.b64decode(encoding_aes_key + "=")


def decrypt(encoding_aes_key: str, encrypt_msg: str):
    """解密回调报文，返回 (明文消息, 接收方 CorpID/AgentId)。"""
    key = _aes_key(encoding_aes_key)
    cipher = AES.new(key, AES.MODE_CBC, iv=key[:16])
    plain = cipher.decrypt(base64.b64decode(encrypt_msg))
    plain = plain[: -plain[-1]]  # 去除 PKCS7 填充

    content = plain[16:]  # 去掉 16 字节随机串
    msg_len = struct.unpack("!I", content[:4])[0]
    msg = content[4 : 4 + msg_len].decode("utf-8")
    receive_id = content[4 + msg_len :].decode("utf-8")
    return msg, receive_id


def encrypt(encoding_aes_key: str, plain_text: str, receive_id: str) -> str:
    """加密被动回复报文（本工程默认走 API 回复，保留备用）。"""
    import os

    key = _aes_key(encoding_aes_key)
    random_bytes = os.urandom(16)
    msg_bytes = plain_text.encode("utf-8")
    id_bytes = receive_id.encode("utf-8")
    body = random_bytes + struct.pack("!I", len(msg_bytes)) + msg_bytes + id_bytes

    pad_len = 32 - (len(body) % 32)
    body += bytes([pad_len] * pad_len)

    cipher = AES.new(key, AES.MODE_CBC, iv=key[:16])
    encrypted = cipher.encrypt(body)
    return base64.b64encode(encrypted).decode("utf-8")
