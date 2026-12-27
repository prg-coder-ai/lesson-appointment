package com.reservation.agent.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import org.springframework.stereotype.Service;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.security.SecureRandom;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;

/** 4D：独立 AES-256-GCM 密钥加密原文入 message_content，按租户生效天数只删原文不动摘要与审计。 */
@Service
public class ContentStoreService {
    private static final DateTimeFormatter SQL_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private final AgentProperties props;
    private final AgentDbService db;
    private final JavaReadonlyClient client;
    private final SecureRandom random = new SecureRandom();

    public ContentStoreService(AgentProperties props, AgentDbService db, JavaReadonlyClient client) {
        this.props = props;
        this.db = db;
        this.client = client;
    }

    public String encryptContent(String plainText) {
        String raw = props.agentContentEncryptKey == null ? "" : props.agentContentEncryptKey.trim();
        if (raw.isEmpty()) return null;
        byte[] key;
        try {
            key = Base64.getDecoder().decode(raw);
        } catch (Exception e) {
            return null;
        }
        if (key.length != 32) return null;
        try {
            byte[] nonce = new byte[12];
            random.nextBytes(nonce);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
            byte[] encrypted = cipher.doFinal((plainText == null ? "" : plainText).getBytes(java.nio.charset.StandardCharsets.UTF_8));
            byte[] out = new byte[nonce.length + encrypted.length];
            System.arraycopy(nonce, 0, out, 0, nonce.length);
            System.arraycopy(encrypted, 0, out, nonce.length, encrypted.length);
            return Base64.getEncoder().encodeToString(out);
        } catch (Exception e) {
            return null;
        }
    }

    public boolean saveEncryptedContent(long tenantId, long logId, String content) {
        if (!db.isEnabled() || logId <= 0) return false;
        String cipher = encryptContent(content);
        if (cipher == null) return false;
        try {
            // 使用 JdbcTemplate 直写，避免暴露 db 内部对象
            db.insertMessageContent(tenantId, logId, cipher);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    public int resolveRetentionDays(long tenantId, JsonNode config) {
        if (config != null && config.path("tenants").isArray()) {
            for (JsonNode t : config.path("tenants")) {
                if (t.path("tenantId").asLong(-1) == tenantId && t.path("days").asInt(0) > 0) {
                    return t.path("days").asInt();
                }
            }
        }
        if (config != null && config.path("platformDays").asInt(0) > 0) {
            return config.path("platformDays").asInt();
        }
        return Math.max(1, props.retentionFallbackDays);
    }

    public Map<String, Object> cleanupExpiredContents() {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("scanned", 0);
        result.put("deleted", 0);
        if (!db.isEnabled()) {
            result.put("skipped", true);
            result.put("reason", "agent_db_disabled");
            return result;
        }
        JsonNode config;
        try {
            config = client.queryRetentionConfig(client.resolveTenantId(null));
        } catch (Exception e) {
            result.put("skipped", true);
            result.put("reason", "config_unavailable");
            return result;
        }
        try {
            java.util.List<Long> tenants = db.distinctContentTenants();
            int deleted = 0;
            for (Long tid : tenants) {
                int days = resolveRetentionDays(tid, config);
                String cutoff = LocalDateTime.now().minusDays(days).format(SQL_FMT);
                try {
                    deleted += db.deleteExpiredContent(tid, cutoff);
                } catch (Exception ignored) { }
            }
            result.put("scanned", tenants.size());
            result.put("deleted", deleted);
            result.put("skipped", false);
            return result;
        } catch (Exception e) {
            result.put("skipped", true);
            result.put("reason", "db_unavailable");
            return result;
        }
    }
}
