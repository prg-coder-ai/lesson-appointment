package com.reservation.agent.adapter;

import com.fasterxml.jackson.databind.JsonNode;
import com.reservation.agent.config.AgentProperties;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.concurrent.ConcurrentHashMap;

/** NLU 动态词典缓存：Redis TTL（默认 300s）+ 本地 60s 兜底；词典降级时事实意图转人工。 */
@Service
public class DictCacheService {
    private static final long LOCAL_TTL_SECONDS = 60;
    private final JavaReadonlyClient client;
    private final StringRedisTemplate redis;
    private final AgentProperties props;
    private final ConcurrentHashMap<String, LocalEntry> local = new ConcurrentHashMap<>();

    public DictCacheService(JavaReadonlyClient client, StringRedisTemplate redis, AgentProperties props) {
        this.client = client;
        this.redis = redis;
        this.props = props;
    }

    public JsonNode getDict(long tenantId) {
        String key = "agent:dict:" + tenantId;
        if (props.redisEnabled) {
            try {
                String cached = redis.opsForValue().get(key);
                if (cached != null && !cached.isEmpty()) {
                    JsonNode parsed = client.parse(cached);
                    if (parsed != null && parsed.isObject()) return parsed;
                }
            } catch (Exception ignored) {
                // Redis 波动降级本地缓存
            }
        }
        LocalEntry entry = local.get(key);
        long now = System.nanoTime();
        if (entry != null && now < entry.expiresAt) return entry.data;
        JsonNode data = client.fetchDict(tenantId);
        JsonNode result = data == null || !data.isObject() ? client.parse("{}") : data;
        local.put(key, new LocalEntry(result, now + Duration.ofSeconds(
                Math.min(LOCAL_TTL_SECONDS, Math.max(1, props.dictCacheTtl))).toNanos()));
        if (props.redisEnabled) {
            try {
                redis.opsForValue().set(key, result.toString(), Duration.ofSeconds(Math.max(1, props.dictCacheTtl)));
            } catch (Exception ignored) { }
        }
        return result;
    }

    public void invalidate(long tenantId) {
        String key = "agent:dict:" + tenantId;
        local.remove(key);
        if (props.redisEnabled) {
            try { redis.delete(key); } catch (Exception ignored) { }
        }
    }

    private static class LocalEntry {
        final JsonNode data;
        final long expiresAt;
        LocalEntry(JsonNode data, long expiresAt) { this.data = data; this.expiresAt = expiresAt; }
    }
}
