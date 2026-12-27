package com.reservation.agent.queue;

import com.reservation.agent.config.AgentProperties;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.Collections;
import java.util.List;

/**
 * Redis 3.0 兼容队列：LPUSH + RPOPLPUSH + LREM 实现 FIFO 与至少一次投递。
 * 对应 Python 版 Redis Stream（agent:inbox / agent:retry / agent:dead_letter），
 * 因本机 Redis 3.0.504 不支持 XGROUP/XADD，第一阶段用 List 契约替代；
 * 幂等键 agent:msg:<sha256(MsgId)> 与限频键 agent:rate:* 保持完全一致。
 */
@Service
public class RedisQueueService {
    private final StringRedisTemplate redis;
    private final AgentProperties props;

    public RedisQueueService(StringRedisTemplate redis, AgentProperties props) {
        this.redis = redis;
        this.props = props;
    }

    public String msgKey(String msgId, String seed) {
        String source = (msgId != null && !msgId.isEmpty()) ? msgId : seed;
        return "agent:msg:" + sha256(source);
    }

    public boolean acquireIdempotency(String key) {
        Boolean ok = redis.opsForValue().setIfAbsent(key, "1",
                Duration.ofSeconds(Math.max(1, props.callbackIdempotencyTtl)));
        return Boolean.TRUE.equals(ok);
    }

    public void releaseIdempotency(String key) {
        redis.delete(key);
    }

    public boolean checkRateLimit(long tenantId, String externalUserid) {
        try {
            String key = "agent:rate:" + tenantId + ":" + (externalUserid == null || externalUserid.isEmpty()
                    ? "unknown" : externalUserid);
            Long count = redis.opsForValue().increment(key);
            if (count != null && count == 1L) {
                redis.expire(key, Duration.ofSeconds(60));
            }
            return count == null || count <= Math.max(1, props.callbackRateLimitPerMinute);
        } catch (Exception e) {
            return true; // 限频失败放行，不阻断主流程
        }
    }

    public void enqueue(String payload) {
        redis.opsForList().leftPush(props.inboxListKey, payload);
    }

    /** 原子移入处理中列表；返回 null 表示队列为空。 */
    public String take() {
        return redis.opsForList().rightPopAndLeftPush(props.inboxListKey, props.processingListKey);
    }

    public void ack(String payload) {
        redis.opsForList().remove(props.processingListKey, 1, payload);
    }

    public void enqueueRetry(String payload) {
        redis.opsForList().leftPush(props.retryListKey, payload);
    }

    public List<String> peekRetries(int limit) {
        List<String> items = redis.opsForList().range(props.retryListKey, 0, Math.max(0, limit - 1));
        return items == null ? Collections.emptyList() : items;
    }

    public void removeRetry(String payload) {
        redis.opsForList().remove(props.retryListKey, 1, payload);
    }

    public void requeue(String rawPayload) {
        redis.opsForList().leftPush(props.inboxListKey, rawPayload);
    }

    public void deadLetter(String payload, String error) {
        String safeErr = error == null ? "" : error.substring(0, Math.min(500, error.length()));
        String entry = "{\"payload\":" + quote(payload) + ",\"error\":" + quote(safeErr) + "}";
        redis.opsForList().leftPush(props.deadLetterListKey, entry);
    }

    private static String sha256(String text) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (byte b : digest) sb.append(String.format("%02x", b & 0xff));
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    private static String quote(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' || c == '"') sb.append('\\').append(c);
            else if (c == '\n') sb.append("\\n");
            else if (c == '\r') sb.append("\\r");
            else if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
            else sb.append(c);
        }
        return sb.append('"').toString();
    }
}
