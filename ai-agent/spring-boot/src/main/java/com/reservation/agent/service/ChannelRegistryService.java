package com.reservation.agent.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.util.AgentCredentialCrypto;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 3B 多应用渠道解析（回调验签凭据 + 出站 secret），管理端保存后即时生效。
 *
 * <p>解析顺序（fail-closed）：
 * <ol>
 *   <li>主库 {@code sys_tenant_agent_config}（{@code status='active'}）：{@code /channels/save}
 *       落库后无需重启即生效；Redis 缓存 {@code agent:channel:<corp_id>:<agent_id>}
 *       （TTL 见 {@code CHANNEL_CACHE_TTL}，默认 300s），缓存只存密文，不落明文凭据；</li>
 *   <li>环境变量 {@code CALLBACK_CHANNELS}（离线联调；或主库未维护 secret 时的兜底来源）；</li>
 *   <li>全局单应用 {@code CORP_ID / AGENT_ID / TOKEN / ENCODING_AES_KEY / SECRET}。</li>
 * </ol>
 *
 * <p>降级与阻断边界：
 * <ul>
 *   <li>主库未启用（{@code AGENT_MAIN_DB_ENABLED=false}）或查询异常：记录告警并降级到环境变量，不阻断回调；</li>
 *   <li>主库命中但凭据 AES-GCM 解密失败（密钥不一致 / 非 {@code /channels/save} 写入）：
 *       返回 {@code null} 让回调 403，绝不回退到其它租户配置（防串租户）。</li>
 * </ul>
 */
@Service
public class ChannelRegistryService {
    private static final Logger log = LoggerFactory.getLogger(ChannelRegistryService.class);
    static final String CACHE_PREFIX = "agent:channel:";

    private final AgentProperties props;
    private final JdbcTemplate mainJdbc;
    private final AgentCredentialCrypto crypto;
    private final StringRedisTemplate redis;
    private final ObjectMapper mapper;

    public ChannelRegistryService(AgentProperties props,
                                  @Qualifier("agentMainJdbcTemplate") JdbcTemplate mainJdbc,
                                  AgentCredentialCrypto crypto,
                                  StringRedisTemplate redis,
                                  ObjectMapper mapper) {
        this.props = props;
        this.mainJdbc = mainJdbc;
        this.crypto = crypto;
        this.redis = redis;
        this.mapper = mapper;
    }

    /** 解析渠道配置；返回 {@code null} 表示该 (corp_id, agent_id) 无可用配置（回调 403）。 */
    public CallbackService.ChannelConfig resolve(String corpId, String agentId) {
        String cid = safe(corpId);
        String aid = safe(agentId);
        CallbackService.ChannelConfig env = resolveFromEnv(cid, aid);
        DbLookup lookup = lookupDb(cid, aid);
        if (lookup.blocked) return null;
        if (lookup.config != null) {
            CallbackService.ChannelConfig ch = lookup.config;
            // 主库已存加密 secret 时以表内为准；为空才回退 CALLBACK_CHANNELS 同名项 → 全局 SECRET
            if (safe(ch.secret).isEmpty()) {
                ch.secret = env != null && !safe(env.secret).isEmpty() ? env.secret : safe(props.secret);
            }
            return ch;
        }
        if (env != null) return env;
        return resolveGlobalSingle(cid, aid);
    }

    /** 管理端保存/切换渠道后失效缓存；旧 (corp_id, agent_id) 也需由调用方一并失效。 */
    public void evict(String corpId, String agentId) {
        String key = CACHE_PREFIX + safe(corpId) + ":" + safe(agentId);
        if (props.redisEnabled) {
            try {
                redis.delete(key);
            } catch (Exception e) {
                log.debug("渠道缓存失效失败（TTL 兜底）: {}", e.getMessage());
            }
        }
    }

    // ================================================================== 主库 + 缓存

    private DbLookup lookupDb(String cid, String aid) {
        if (!props.mainDbEnabled || cid.isEmpty()) return DbLookup.miss();
        String cacheKey = CACHE_PREFIX + cid + ":" + aid;
        if (props.redisEnabled) {
            try {
                String cached = redis.opsForValue().get(cacheKey);
                if (cached != null && !cached.isEmpty()) {
                    return decodeDbRow(mapper.readTree(cached));
                }
            } catch (Exception ignored) {
                // Redis 波动时回源主库
            }
        }
        List<Map<String, Object>> rows;
        try {
            if (aid.isEmpty()) {
                rows = mainJdbc.query(
                        "SELECT tenant_id, channel_type, corp_id, agent_id, token, encoding_aes_key, secret " +
                                "FROM sys_tenant_agent_config WHERE status = 'active' AND corp_id = ? " +
                                "ORDER BY config_id ASC LIMIT 1",
                        (rs, i) -> {
                            Map<String, Object> row = new LinkedHashMap<>();
                            row.put("tenant_id", rs.getLong("tenant_id"));
                            row.put("channel_type", rs.getString("channel_type"));
                            row.put("corp_id", rs.getString("corp_id"));
                            row.put("agent_id", rs.getString("agent_id"));
                            row.put("token", rs.getString("token"));
                            row.put("encoding_aes_key", rs.getString("encoding_aes_key"));
                            row.put("secret", rs.getString("secret"));
                            return row;
                        }, cid);
            } else {
                rows = mainJdbc.query(
                        "SELECT tenant_id, channel_type, corp_id, agent_id, token, encoding_aes_key, secret " +
                                "FROM sys_tenant_agent_config WHERE status = 'active' AND corp_id = ? AND agent_id = ? LIMIT 1",
                        (rs, i) -> {
                            Map<String, Object> row = new LinkedHashMap<>();
                            row.put("tenant_id", rs.getLong("tenant_id"));
                            row.put("channel_type", rs.getString("channel_type"));
                            row.put("corp_id", rs.getString("corp_id"));
                            row.put("agent_id", rs.getString("agent_id"));
                            row.put("token", rs.getString("token"));
                            row.put("encoding_aes_key", rs.getString("encoding_aes_key"));
                            row.put("secret", rs.getString("secret"));
                            return row;
                        }, cid, aid);
            }
        } catch (Exception e) {
            log.warn("主库渠道配置查询失败，降级环境变量 CALLBACK_CHANNELS: {}", e.getMessage());
            return DbLookup.miss();
        }
        if (rows == null || rows.isEmpty()) return DbLookup.miss();
        Map<String, Object> row = rows.get(0);
        JsonNode node = mapper.valueToTree(row);
        DbLookup lookup = decodeDbRow(node);
        if (!lookup.blocked && lookup.config != null && props.redisEnabled) {
            try {
                // 只缓存密文与元数据，明文凭据不出库
                redis.opsForValue().set(cacheKey, node.toString(),
                        Duration.ofSeconds(Math.max(30, props.channelCacheTtl)));
            } catch (Exception ignored) { }
        }
        return lookup;
    }

    private DbLookup decodeDbRow(JsonNode row) {
        if (row == null || row.isNull() || !row.isObject()) return DbLookup.miss();
        String encToken = row.path("token").asText("");
        String encAes = row.path("encoding_aes_key").asText("");
        String encSecret = row.path("secret").asText("");
        CallbackService.ChannelConfig ch = new CallbackService.ChannelConfig();
        ch.tenantId = row.path("tenant_id").asLong(props.defaultTenantId);
        ch.corpId = row.path("corp_id").asText("");
        ch.agentId = row.path("agent_id").asText("");
        ch.channelType = row.path("channel_type").asText("wecom_group");
        try {
            ch.token = crypto.decrypt(encToken);
            ch.encodingAesKey = crypto.decrypt(encAes);
            // secret 可选（历史行 / 未配置为 NULL）；有值则同样 fail-closed 解密，失败不接受该渠道
            ch.secret = encSecret == null || encSecret.isEmpty() ? "" : crypto.decrypt(encSecret);
        } catch (IllegalStateException e) {
            log.error("渠道凭据解密失败（AGENT_CONTENT_ENCRYPT_KEY 与写入端不一致？）corp={} agent={}: {}",
                    ch.corpId, ch.agentId, e.getMessage());
            return DbLookup.blockedLookup();
        }
        if (ch.token == null || ch.token.isEmpty() || ch.encodingAesKey == null || ch.encodingAesKey.isEmpty()) {
            return DbLookup.blockedLookup();
        }
        return new DbLookup(false, ch);
    }

    // ================================================================== 环境变量回退

    private CallbackService.ChannelConfig resolveFromEnv(String cid, String aid) {
        if (props.callbackChannels == null || props.callbackChannels.trim().isEmpty()) return null;
        try {
            JsonNode root = mapper.readTree(props.callbackChannels);
            if (root == null || !root.isObject()) return null;
            for (Map.Entry<String, JsonNode> entry : root.properties()) {
                String[] parts = entry.getKey().split(":", 2);
                String keyCorp = parts[0];
                String keyAgent = parts.length > 1 ? parts[1] : "";
                if (keyCorp.equals(cid) && (keyAgent.isEmpty() || keyAgent.equals(aid))) {
                    JsonNode cfg = entry.getValue();
                    CallbackService.ChannelConfig ch = new CallbackService.ChannelConfig();
                    ch.corpId = keyCorp;
                    ch.agentId = keyAgent;
                    ch.tenantId = cfg.path("tenant_id").asLong(props.defaultTenantId);
                    ch.token = cfg.path("token").asText("");
                    ch.encodingAesKey = cfg.path("encoding_aes_key").asText("");
                    ch.secret = cfg.path("secret").asText("");
                    ch.channelType = cfg.path("channel_type").asText("wecom_group");
                    return ch;
                }
            }
        } catch (Exception e) {
            log.warn("CALLBACK_CHANNELS 不是合法 JSON，已忽略多应用映射: {}", e.getMessage());
        }
        return null;
    }

    private CallbackService.ChannelConfig resolveGlobalSingle(String cid, String aid) {
        if (safe(props.corpId).isEmpty() || safe(props.token).isEmpty() || safe(props.encodingAesKey).isEmpty()) {
            return null;
        }
        if (!cid.isEmpty() && !cid.equals(props.corpId)) return null;
        if (!aid.isEmpty() && !aid.equals(props.agentId)) return null;
        CallbackService.ChannelConfig ch = new CallbackService.ChannelConfig();
        ch.corpId = props.corpId;
        ch.agentId = safe(props.agentId);
        ch.tenantId = props.defaultTenantId;
        ch.token = props.token;
        ch.encodingAesKey = props.encodingAesKey;
        ch.secret = safe(props.secret);
        ch.channelType = "wecom_group";
        return ch;
    }

    private static String safe(String s) {
        return s == null ? "" : s;
    }

    private record DbLookup(boolean blocked, CallbackService.ChannelConfig config) {
        static DbLookup miss() { return new DbLookup(false, null); }
        static DbLookup blockedLookup() { return new DbLookup(true, null); }
    }
}
