package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.service.CallbackService.ChannelConfig;
import com.reservation.agent.service.ChannelRegistryService;
import com.reservation.agent.util.AgentCredentialCrypto;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** 3B 渠道热生效：主库（/channels/save 写入）→ Redis 密文缓存 → CALLBACK_CHANNELS → 全局单应用。 */
class ChannelRegistryServiceTest {

    private static final String KEY_B64 = Base64.getEncoder().encodeToString(
            "0123456789abcdef0123456789abcdef".getBytes(StandardCharsets.UTF_8));
    private static final String CACHE_KEY = "agent:channel:wwA:1001";

    private AgentProperties props;
    private JdbcTemplate mainJdbc;
    private StringRedisTemplate redis;
    private ValueOperations<String, String> ops;
    private AgentCredentialCrypto crypto;
    private ObjectMapper mapper;
    private ChannelRegistryService registry;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() {
        props = new AgentProperties();
        props.mainDbEnabled = true;
        props.redisEnabled = true;
        props.agentContentEncryptKey = KEY_B64;
        props.defaultTenantId = 1;
        props.channelCacheTtl = 300;
        mainJdbc = mock(JdbcTemplate.class);
        redis = mock(StringRedisTemplate.class);
        ops = mock(ValueOperations.class);
        when(redis.opsForValue()).thenReturn(ops);
        crypto = new AgentCredentialCrypto(props);
        mapper = new ObjectMapper();
        registry = new ChannelRegistryService(props, mainJdbc, crypto, redis, mapper);
    }

    private Map<String, Object> dbRow(String corpId, String agentId, long tenantId,
                                      String plainToken, String plainAes) {
        return dbRow(corpId, agentId, tenantId, plainToken, plainAes, null);
    }

    private Map<String, Object> dbRow(String corpId, String agentId, long tenantId,
                                      String plainToken, String plainAes, String plainSecret) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("tenant_id", tenantId);
        row.put("channel_type", "wecom_group");
        row.put("corp_id", corpId);
        row.put("agent_id", agentId);
        row.put("token", crypto.encrypt(plainToken));
        row.put("encoding_aes_key", crypto.encrypt(plainAes));
        row.put("secret", plainSecret == null ? null : crypto.encrypt(plainSecret));
        return row;
    }

    @SuppressWarnings("unchecked")
    private void stubDbQuery(String corpId, String agentId, List<Map<String, Object>> rows) {
        if (agentId == null || agentId.isEmpty()) {
            doReturn(rows).when(mainJdbc).query(contains("FROM sys_tenant_agent_config"),
                    any(RowMapper.class), eq(corpId));
        } else {
            doReturn(rows).when(mainJdbc).query(contains("FROM sys_tenant_agent_config"),
                    any(RowMapper.class), eq(corpId), eq(agentId));
        }
    }

    @Test
    void dbHitDecryptsCredentialsAndCachesCiphertextOnly() {
        stubDbQuery("wwA", "1001", List.of(dbRow("wwA", "1001", 5L, "plain-token", "plain-aes")));
        when(ops.get(CACHE_KEY)).thenReturn(null);

        ChannelConfig ch = registry.resolve("wwA", "1001");
        assertNotNull(ch);
        assertEquals(5L, ch.tenantId);
        assertEquals("wwA", ch.corpId);
        assertEquals("1001", ch.agentId);
        assertEquals("wecom_group", ch.channelType);
        assertEquals("plain-token", ch.token);
        assertEquals("plain-aes", ch.encodingAesKey);

        // Redis 只缓存密文与元数据，不落明文凭据
        verify(ops).set(eq(CACHE_KEY), anyString(), any(Duration.class));
        verify(ops, never()).set(eq(CACHE_KEY), contains("plain-token"), any(Duration.class));
        verify(ops, never()).set(eq(CACHE_KEY), contains("plain-aes"), any(Duration.class));
    }

    @Test
    void redisHitSkipsDatabaseAndDecrypts() {
        when(ops.get(CACHE_KEY)).thenReturn(mapper.valueToTree(
                dbRow("wwA", "1001", 5L, "cached-token", "cached-aes")).toString());

        ChannelConfig ch = registry.resolve("wwA", "1001");
        assertNotNull(ch);
        assertEquals(5L, ch.tenantId);
        assertEquals("cached-token", ch.token);
        assertEquals("cached-aes", ch.encodingAesKey);
        verifyNoInteractions(mainJdbc);
    }

    @Test
    void decryptFailureIsFailClosedAndDoesNotFallBackToEnv() {
        // 同一 corp 也在环境变量里有配置，但主库命中却解密失败必须阻断，防止串租户
        props.callbackChannels = "{\"wwA:1001\":{\"tenant_id\":9,\"token\":\"env-token\",\"encoding_aes_key\":\"env-aes\"}}";
        Map<String, Object> broken = new LinkedHashMap<>();
        broken.put("tenant_id", 5L);
        broken.put("channel_type", "wecom_group");
        broken.put("corp_id", "wwA");
        broken.put("agent_id", "1001");
        broken.put("token", Base64.getEncoder().encodeToString(new byte[40]));
        broken.put("encoding_aes_key", crypto.encrypt("plain-aes"));
        stubDbQuery("wwA", "1001", List.of(broken));
        when(ops.get(CACHE_KEY)).thenReturn(null);

        assertNull(registry.resolve("wwA", "1001"));
    }

    @Test
    void dbErrorFallsBackToCallbackChannels() {
        props.callbackChannels = "{\"wwA:1001\":{\"tenant_id\":9,\"token\":\"env-token\","
                + "\"encoding_aes_key\":\"env-aes\",\"secret\":\"env-secret\",\"channel_type\":\"wecom_kf\"}}";
        doThrow(new org.springframework.dao.DataAccessResourceFailureException("db down"))
                .when(mainJdbc).query(contains("FROM sys_tenant_agent_config"),
                        any(RowMapper.class), eq("wwA"), eq("1001"));

        ChannelConfig ch = registry.resolve("wwA", "1001");
        assertNotNull(ch);
        assertEquals(9L, ch.tenantId);
        assertEquals("env-token", ch.token);
        assertEquals("env-secret", ch.secret);
        assertEquals("wecom_kf", ch.channelType);
    }

    @Test
    void dbSecretDecryptsAndTakesPriorityOverEnvAndGlobal() {
        props.secret = "global-secret";
        props.callbackChannels = "{\"wwA:1001\":{\"secret\":\"env-secret\"}}";
        stubDbQuery("wwA", "1001", List.of(dbRow("wwA", "1001", 5L, "db-token", "db-aes", "db-secret")));
        when(ops.get(CACHE_KEY)).thenReturn(null);

        ChannelConfig ch = registry.resolve("wwA", "1001");
        assertNotNull(ch);
        assertEquals("db-secret", ch.secret);
        // 缓存仍是密文：不落明文 secret
        verify(ops).set(eq(CACHE_KEY), anyString(), any(Duration.class));
        verify(ops, never()).set(eq(CACHE_KEY), contains("db-secret"), any(Duration.class));
    }

    @Test
    void dbSecretDecryptFailureIsFailClosed() {
        Map<String, Object> broken = dbRow("wwA", "1001", 5L, "db-token", "db-aes", null);
        broken.put("secret", Base64.getEncoder().encodeToString(new byte[40]));
        stubDbQuery("wwA", "1001", List.of(broken));
        when(ops.get(CACHE_KEY)).thenReturn(null);

        assertNull(registry.resolve("wwA", "1001"));
    }

    @Test
    void dbHitMergesSecretFromEnvEntryThenGlobalFallback() {
        props.secret = "global-secret";
        stubDbQuery("wwA", "1001", List.of(dbRow("wwA", "1001", 5L, "db-token", "db-aes")));
        when(ops.get(CACHE_KEY)).thenReturn(null);

        // 无 CALLBACK_CHANNELS 同名项 → 回退全局 SECRET
        assertEquals("global-secret", registry.resolve("wwA", "1001").secret);

        props.callbackChannels = "{\"wwA:1001\":{\"secret\":\"channel-secret\"}}";
        ChannelConfig ch = registry.resolve("wwA", "1001");
        assertEquals("db-token", ch.token);
        assertEquals("channel-secret", ch.secret);
    }

    @Test
    void globalSingleAppFallbackWhenMainDbDisabled() {
        props.mainDbEnabled = false;
        props.corpId = "wwGlobal";
        props.agentId = "1000002";
        props.token = "global-token";
        props.encodingAesKey = "global-aes";
        props.secret = "global-secret";

        ChannelConfig ch = registry.resolve("wwGlobal", "1000002");
        assertNotNull(ch);
        assertEquals(1L, ch.tenantId);
        assertEquals("global-token", ch.token);
        assertEquals("global-secret", ch.secret);
        assertNull(registry.resolve("wwOther", "1000002"));
        verifyNoInteractions(mainJdbc);
    }

    @Test
    void disabledOrMissingChannelReturnsNull() {
        stubDbQuery("wwA", "1001", List.of());
        when(ops.get(CACHE_KEY)).thenReturn(null);
        assertNull(registry.resolve("wwA", "1001"));
        // 未命中不写缓存（避免缓存穿透占位）；主库查询按 status='active' 过滤
        verify(ops, never()).set(anyString(), anyString(), any(Duration.class));
    }

    @Test
    void evictDeletesRedisKeyForImmediateEffect() {
        registry.evict("wwA", "1001");
        verify(redis).delete(CACHE_KEY);
    }
}
