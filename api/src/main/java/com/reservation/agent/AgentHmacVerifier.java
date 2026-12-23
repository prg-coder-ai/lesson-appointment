package com.reservation.agent;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Agent → Java 只读问答 API 的内部服务 HMAC-SHA256 鉴权（WP2）。
 *
 * <p>独立于 {@code com.reservation.utils.HmacVerifier}（后者与 classroom-service 共享
 * {@code crypto.hmac-key}），本类使用独立密钥 {@code agent.api.hmac-key} ← {@code AGENT_API_HMAC_KEY}，
 * 不复用现网字段加密/索引密钥，也不向 Python Agent 下发 AES_KEY / HMAC_KEY。
 *
 * <p>签名串：{@code timestamp + "\n" + nonce + "\n" + rawBody}，Base64(HMAC-SHA256)。
 * 请求头：X-Agent-Key / X-Agent-Timestamp / X-Agent-Nonce / X-Agent-Signature / X-Agent-Tenant-Id。
 *
 * <p>⚠️ 现网 api 服务未引入 Redis 客户端依赖，nonce 去重当前走 JVM 内存缓存
 * （单实例有效、300s 窗口、上限 10000 条）。多实例部署需切换为 Redis SETNX，
 * 否则同一 nonce 可能在不同实例各通过一次；timestamp ±300s 与签名校验仍保证无法伪造请求。
 * 未注入密钥时 fail-closed（所有 Agent 查询返回 403），不影响既有服务启动。
 */
@Component
public class AgentHmacVerifier {

    private static final String EXPECTED_KEY = "agent-core";
    private static final long MAX_CLOCK_SKEW_SECONDS = 300L;
    private static final int MAX_NONCES = 10_000;

    private final ConcurrentHashMap<String, Long> seenNonces = new ConcurrentHashMap<>();

    @Value("${agent.api.hmac-key:}")
    private String hmacKeyBase64;

    private volatile SecretKeySpec hmacKey;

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
        evictExpired(now);
        if (seenNonces.putIfAbsent(nonce, now) != null) {
            throw new AgentAuthException("重复的 X-Agent-Nonce");
        }

        String payload = ts + "\n" + nonce + "\n" + (rawBody == null ? "" : rawBody);
        String expected = sign(key, payload);
        if (!constantTimeEquals(expected, signature)) {
            throw new AgentAuthException("HMAC 签名不匹配");
        }
        return tenantId;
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

    private void evictExpired(long now) {
        if (seenNonces.size() < MAX_NONCES) return;
        for (Map.Entry<String, Long> e : seenNonces.entrySet()) {
            if (now - e.getValue() > MAX_CLOCK_SKEW_SECONDS) {
                seenNonces.remove(e.getKey(), e.getValue());
            }
        }
        if (seenNonces.size() >= MAX_NONCES) {
            seenNonces.clear();
        }
    }

    public static class AgentAuthException extends RuntimeException {
        public AgentAuthException(String message) {
            super(message);
        }
    }
}
