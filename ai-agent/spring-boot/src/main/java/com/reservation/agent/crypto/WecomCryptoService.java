package com.reservation.agent.crypto;

import org.springframework.stereotype.Service;

import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;

/**
 * 企业微信回调签名校验与 AES-256-CBC 加解密（PKCS7 按 32 字节分组）。
 * 口径与 ai-agent/src/app/crypto.py 完全一致，不复用现网 AES_KEY / HMAC_KEY。
 */
@Service
public class WecomCryptoService {

    public String makeSignature(String token, String timestamp, String nonce, String encryptMsg) {
        String[] items = {token, timestamp, nonce, encryptMsg};
        Arrays.sort(items);
        String joined = String.join("", items);
        try {
            byte[] digest = MessageDigest.getInstance("SHA-1").digest(joined.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (byte b : digest) sb.append(String.format("%02x", b & 0xff));
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("SHA-1 unavailable", e);
        }
    }

    public boolean verifySignature(String token, String timestamp, String nonce,
                                   String encryptMsg, String msgSignature, int ttlSeconds) {
        if (isBlank(token) || isBlank(msgSignature) || isBlank(timestamp)) return false;
        try {
            long ts = Long.parseLong(timestamp.trim());
            if (Math.abs(System.currentTimeMillis() / 1000L - ts) > Math.max(0, ttlSeconds)) return false;
        } catch (NumberFormatException e) {
            return false;
        }
        String expected = makeSignature(token, timestamp, nonce == null ? "" : nonce,
                encryptMsg == null ? "" : encryptMsg);
        return MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8),
                msgSignature.getBytes(StandardCharsets.UTF_8));
    }

    public String decrypt(String encodingAesKey, String encryptMsg, String expectedReceiveId) {
        byte[] key = aesKey(encodingAesKey);
        byte[] raw = Base64.getDecoder().decode(encryptMsg == null ? "" : encryptMsg);
        if (raw.length < 32 || raw.length % 32 != 0) {
            throw new IllegalArgumentException("加密报文长度非法");
        }
        try {
            Cipher cipher = Cipher.getInstance("AES/CBC/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new IvParameterSpec(Arrays.copyOf(key, 16)));
            byte[] plain = cipher.doFinal(raw);
            int pad = plain[plain.length - 1] & 0xff;
            if (pad < 1 || pad > 32) throw new IllegalArgumentException("PKCS7 填充非法");
            for (int i = plain.length - pad; i < plain.length; i++) {
                if ((plain[i] & 0xff) != pad) throw new IllegalArgumentException("PKCS7 填充非法");
            }
            plain = Arrays.copyOf(plain, plain.length - pad);
            if (plain.length < 20) throw new IllegalArgumentException("解密后报文长度非法");
            ByteBuffer buf = ByteBuffer.wrap(plain);
            buf.position(16); // 16 字节随机串
            int msgLen = buf.getInt();
            if (msgLen < 0 || msgLen > buf.remaining()) throw new IllegalArgumentException("明文长度字段越界");
            byte[] msgBytes = new byte[msgLen];
            buf.get(msgBytes);
            byte[] idBytes = new byte[buf.remaining()];
            buf.get(idBytes);
            String receiveId = new String(idBytes, StandardCharsets.UTF_8);
            if (expectedReceiveId != null && !expectedReceiveId.isEmpty()
                    && !expectedReceiveId.equals(receiveId)) {
                throw new IllegalArgumentException("receive_id 与 corp_id 不一致");
            }
            return new String(msgBytes, StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            throw e;
        } catch (Exception e) {
            throw new IllegalArgumentException("解密失败", e);
        }
    }

    public String encrypt(String encodingAesKey, String plainText, String receiveId) {
        byte[] key = aesKey(encodingAesKey);
        byte[] msgBytes = (plainText == null ? "" : plainText).getBytes(StandardCharsets.UTF_8);
        byte[] idBytes = (receiveId == null ? "" : receiveId).getBytes(StandardCharsets.UTF_8);
        byte[] body = new byte[16 + 4 + msgBytes.length + idBytes.length];
        byte[] random = new byte[16];
        new java.security.SecureRandom().nextBytes(random);
        System.arraycopy(random, 0, body, 0, 16);
        ByteBuffer.wrap(body).putInt(16, msgBytes.length);
        System.arraycopy(msgBytes, 0, body, 20, msgBytes.length);
        System.arraycopy(idBytes, 0, body, 20 + msgBytes.length, idBytes.length);
        int padLen = 32 - (body.length % 32);
        byte[] padded = Arrays.copyOf(body, body.length + padLen);
        Arrays.fill(padded, body.length, padded.length, (byte) padLen);
        try {
            Cipher cipher = Cipher.getInstance("AES/CBC/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"), new IvParameterSpec(Arrays.copyOf(key, 16)));
            return Base64.getEncoder().encodeToString(cipher.doFinal(padded));
        } catch (Exception e) {
            throw new IllegalStateException("加密失败", e);
        }
    }

    private byte[] aesKey(String encodingAesKey) {
        String raw = encodingAesKey == null ? "" : encodingAesKey.trim();
        byte[] key = Base64.getDecoder().decode(raw + "=");
        if (key.length != 32) throw new IllegalArgumentException("EncodingAESKey 非法：AES-256 密钥必须为 32 字节");
        return key;
    }

    private boolean isBlank(String s) {
        return s == null || s.trim().isEmpty();
    }
}
