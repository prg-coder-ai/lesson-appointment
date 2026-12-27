package com.reservation.agent.util;

import com.reservation.agent.config.AgentProperties;
import org.springframework.stereotype.Service;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;

/**
 * 与现网 {@code api/utils/CryptoUtil.encrypt} 逐字节兼容的 AES-256-GCM 凭据加密。
 *
 * <p>格式：{@code Base64(12字节IV || 密文 || 16字节Tag)}，密钥为
 * {@code AGENT_CONTENT_ENCRYPT_KEY}（Base64 解码后 32 字节，部署时与现网 {@code AES_KEY} 同值），
 * 保证 Spring Boot 写入的 {@code sys_tenant_agent_config.token / encoding_aes_key}
 * 能被现网 8081 直接解密，反之亦然。密钥缺失时 fail-closed，绝不落明文。
 */
@Service
public class AgentCredentialCrypto {

    private final AgentProperties props;
    private final SecureRandom random = new SecureRandom();

    public AgentCredentialCrypto(AgentProperties props) {
        this.props = props;
    }

    public String encrypt(String plaintext) {
        byte[] key = keyBytes();
        try {
            byte[] iv = new byte[12];
            random.nextBytes(iv);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
            byte[] encrypted = cipher.doFinal((plaintext == null ? "" : plaintext)
                    .getBytes(StandardCharsets.UTF_8));
            byte[] combined = new byte[iv.length + encrypted.length];
            System.arraycopy(iv, 0, combined, 0, iv.length);
            System.arraycopy(encrypted, 0, combined, iv.length, encrypted.length);
            return Base64.getEncoder().encodeToString(combined);
        } catch (Exception e) {
            throw new IllegalStateException("AES-GCM 凭据加密失败", e);
        }
    }

    public String decrypt(String stored) {
        if (stored == null || stored.isEmpty()) return stored;
        byte[] key = keyBytes();
        try {
            byte[] combined = Base64.getDecoder().decode(stored);
            if (combined.length <= 12) return stored;
            byte[] iv = new byte[12];
            byte[] cipherText = new byte[combined.length - 12];
            System.arraycopy(combined, 0, iv, 0, 12);
            System.arraycopy(combined, 12, cipherText, 0, cipherText.length);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
            return new String(cipher.doFinal(cipherText), StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new IllegalStateException("AES-GCM 凭据解密失败", e);
        }
    }

    /** 提取 parent_binding.guardian_phone 中的 HMAC-SHA256 搜索索引（冒号前 64 位十六进制）。 */
    public static String extractIndex(String stored) {
        if (stored == null) return null;
        int idx = stored.indexOf(':');
        return idx > 0 ? stored.substring(0, idx) : null;
    }

    private byte[] keyBytes() {
        String raw = props.agentContentEncryptKey == null ? "" : props.agentContentEncryptKey.trim();
        byte[] key;
        try {
            key = Base64.getDecoder().decode(raw);
        } catch (Exception e) {
            throw new IllegalStateException("AGENT_CONTENT_ENCRYPT_KEY 不是合法 Base64", e);
        }
        if (key.length != 32) {
            throw new IllegalStateException("AGENT_CONTENT_ENCRYPT_KEY 解码后必须为 32 字节（AES-256）");
        }
        return key;
    }
}
