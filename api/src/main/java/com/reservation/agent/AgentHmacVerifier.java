package com.reservation.agent;

import jakarta.servlet.http.HttpServletRequest;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.Base64;

/**
 * Agent → Java 只读问答 API 的内部服务 HMAC-SHA256 鉴权（WP2，Redis 严格防重放）。
 *
 * <p>独立于 {@code com.reservation.utils.HmacVerifier}（后者与 classroom-service 共享
 * {@code crypto.hmac-key}），本类使用独立密钥 {@code agent.api.hmac-key} ← {@code AGENT_API_HMAC_KEY}，
 * 不复用现网字段加密/索引密钥，也不向 Python Agent 下发 AES_KEY / HMAC_KEY。
 *
 * <p>签名串：{@code timestamp + "\n" + nonce + "\n" + rawBody}，Base64(HMAC-SHA256)。
 * 请求头：X-Agent-Key / X-Agent-Timestamp / X-Agent-Nonce / X-Agent-Signature / X-Agent-Tenant-Id。
 *
 * <p>防重放：以 {@code SET agent:hmac:nonce:<sha256(nonce)> "1" NX EX 600} 原子消费 nonce，
 * 多实例共享同一 Redis 严格去重；TTL 600s 覆盖 ±300s 时间窗后自动过期。
 * Redis 不可用时 fail-closed（拒绝 Agent 请求，不降级到 JVM 内存，避免多实例绕过）。
 * 未注入密钥时同样 fail-closed，不影响既有服务启动。
 */
@Slf4j
@Component
public class AgentHmacVerifier {

    private static final String EXPECTED_KEY = "agent-core";
    private static final long MAX_CLOCK_SKEW_SECONDS = 300L;
    private static final String NONCE_KEY_PREFIX = "agent:hmac:nonce:";
    private static final long NONCE_TTL_SECONDS = 600L;

    private final StringRedisTemplate stringRedisTemplate;

    @Value("${agent.api.hmac-key:}")
    private String hmacKeyBase64;

    private volatile SecretKeySpec hmacKey;

    public AgentHmacVerifier(StringRedisTemplate stringRedisTemplate) {
        this.stringRedisTemplate = stringRedisTemplate;
    }

    @jakarta.annotation.PostConstruct
    public void init() {
        if (hmacKeyBase64 == null || hmacKeyBase64.isBlank()) {
            // fail-closed：不阻断既有服务启动，但所有 Agent 查询均被拒绝
            return;
        }
        byte[] raw = Base64.getDecoder().decode(hmacKeyBase64.trim());
        if (raw.length < 16) {
            throw new IllegalStateException("agent.api.hmac-key 解码后至少 16 字节，须通过 AGENT_API_HMAC_KEY 注入");
        }
        this.hmacKey = new SecretKeySpec(raw, "HmacSHA256");
    }

    /**
     * 校验请求并返回验签后的 tenantId；失败抛 {@link AgentAuthException}。
     *
     * @param rawBody 原始请求体字节对应的字符串（必须与签名时完全一致，不做任何重排）
     */
    public Long verify(HttpServletRequest request, String rawBody) {
        SecretKeySpec key = this.hmacKey;
        if (key == null) {
            throw new AgentAuthException("Agent 内部鉴权密钥未配置");
        }
        String keyId = request.getHeader("X-Agent-Key");
        String tsText = request.getHeader("X-Agent-Timestamp");
        String nonce = request.getHeader("X-Agent-Nonce");
        String signature = request.getHeader("X-Agent-Signature");
        String tenantText = request.getHeader("X-Agent-Tenant-Id");

        if (!EXPECTED_KEY.equals(keyId)) {
            throw new AgentAuthException("无效的 X-Agent-Key");
        }
        long ts;
        try {
            ts = Long.parseLong(tsText);
        } catch (Exception e) {
            throw new AgentAuthException("无效的 X-Agent-Timestamp");
        }
        long now = System.currentTimeMillis() / 1000L;
        if (Math.abs(now - ts) > MAX_CLOCK_SKEW_SECONDS) {
            throw new AgentAuthException("请求时间戳超出 ±300s 窗口");
        }
        if (nonce == null || nonce.length() < 8 || nonce.length() > 128) {
            throw new AgentAuthException("无效的 X-Agent-Nonce");
        }
        if (signature == null || signature.length() != 44) {
            throw new AgentAuthException("无效的 X-Agent-Signature");
        }
        long tenantId;
        try {
            tenantId = Long.parseLong(tenantText);
        } catch (Exception e) {
            throw new AgentAuthException("无效的 X-Agent-Tenant-Id");
        }
        if (tenantId <= 0) {
            throw new AgentAuthException("X-Agent-Tenant-Id 必须为正整数");
        }

        // 防重放：先消费 nonce，再验签；即便签名错也消耗该 nonce（不影响合法请求）
        String nonceKey = NONCE_KEY_PREFIX + sha256Hex(nonce);
        try {
            Boolean first = stringRedisTemplate.opsForValue()
                    .setIfAbsent(nonceKey, "1", Duration.ofSeconds(NONCE_TTL_SECONDS));
            if (!Boolean.TRUE.equals(first)) {
                throw new AgentAuthException("重复的 X-Agent-Nonce");
            }
        } catch (AgentAuthException e) {
            throw e;
        } catch (Exception e) {
            log.warn("Agent HMAC nonce 去重依赖 Redis 不可用，已拒绝请求: {}", e.getMessage());
            throw new AgentAuthException("Redis 防重放校验不可用");
        }

        String payload = ts + "\n" + nonce + "\n" + (rawBody == null ? "" : rawBody);
        String expected = sign(key, payload);
        if (!constantTimeEquals(expected, signature)) {
            throw new AgentAuthException("HMAC 签名不匹配");
        }
        return tenantId;
    }

    private static String sha256Hex(String text) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (byte b : digest) {
                sb.append(Character.forDigit((b >> 4) & 0xF, 16));
                sb.append(Character.forDigit(b & 0xF, 16));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("nonce 摘要计算失败", e);
        }
    }

    private static String sign(SecretKeySpec key, String payload) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(key);
            return Base64.getEncoder().encodeToString(mac.doFinal(payload.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("Agent HMAC 签名计算失败", e);
        }
    }

    private static boolean constantTimeEquals(String a, String b) {
        if (a.length() != b.length()) return false;
        int diff = 0;
        for (int i = 0; i < a.length(); i++) {
            diff |= a.charAt(i) ^ b.charAt(i);
        }
        return diff == 0;
    }

    public static class AgentAuthException extends RuntimeException {
        public AgentAuthException(String message) {
            super(message);
        }
    }
}
