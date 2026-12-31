package com.reservation.agent.queue;

import com.reservation.agent.config.AgentProperties;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.List;

/**
 * 回调幂等、限频与队列门面。
 *
 * <p>幂等键 agent:msg:&lt;sha256(MsgId)&gt; 与限频键 agent:rate:* 与 Python 版完全一致；
 * 队列默认使用 {@link RedisStreamQueue}（agent:inbox / agent:retry / agent:dead_letter，
 * 消费组 agent-workers），仅当 AGENT_QUEUE_MODE=list 时回退 {@link RedisListQueue}。
 */
@Service
public class RedisQueueService {
    private final QueueBackend backend;
    private final StringRedisTemplate redis;
    private final AgentProperties props;

    public RedisQueueService(StringRedisTemplate redis, AgentProperties props) {
        this.redis = redis;
        this.props = props;
        String mode = props.queueMode == null || props.queueMode.isBlank()
                ? "stream" : props.queueMode.trim().toLowerCase();
        switch (mode) {
            case "stream" -> this.backend = new RedisStreamQueue(redis, props);
            case "list" -> this.backend = new RedisListQueue(redis, props);
            default -> throw new IllegalArgumentException(
                    "Unsupported AGENT_QUEUE_MODE: " + mode + " (expected stream|list)");
        }
    }

    public String mode() {
        return backend.mode();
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

    public void ensureReady() {
        backend.ensureReady();
    }

    public void enqueue(String payload) {
        backend.enqueue(payload);
    }

    public QueueBackend.Entry take(String consumerName) {
        return backend.take(consumerName);
    }

    public void ack(String deliveryId, String rawPayload) {
        backend.ack(deliveryId, rawPayload);
    }

    public void enqueueRetry(String payload) {
        backend.enqueueRetry(payload);
    }

    public List<QueueBackend.Entry> peekRetries(int limit) {
        return backend.peekRetries(limit);
    }

    public void removeRetry(String retryId, String rawPayload) {
        backend.removeRetry(retryId, rawPayload);
    }

    public void requeue(String rawPayload) {
        backend.requeue(rawPayload);
    }

    public void deadLetter(String payload, String error) {
        backend.deadLetter(payload, error);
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
}
