package com.reservation.agent.queue;

import com.reservation.agent.config.AgentProperties;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.util.Collections;
import java.util.List;

/**
 * Redis &lt;5.0 兼容回退队列（LPUSH + RPOPLPUSH + LREM），仅在 AGENT_QUEUE_MODE=list 时启用。
 * 与 Stream 模式共用 MsgId 幂等键和限频键，但队列键不同，不可与 Python 版 Stream 互通。
 */
public final class RedisListQueue implements QueueBackend {
    private final StringRedisTemplate redis;
    private final AgentProperties props;

    public RedisListQueue(StringRedisTemplate redis, AgentProperties props) {
        this.redis = redis;
        this.props = props;
    }

    @Override
    public String mode() {
        return "list";
    }

    @Override
    public void ensureReady() {
        // List 无需预建消费组
    }

    @Override
    public void enqueue(String payload) {
        redis.opsForList().leftPush(props.inboxListKey, payload);
    }

    @Override
    public Entry take(String consumerName) {
        String payload = redis.opsForList().rightPopAndLeftPush(
                props.inboxListKey, props.processingListKey);
        return payload == null ? null : new Entry(payload, payload);
    }

    @Override
    public void ack(String deliveryId, String rawPayload) {
        redis.opsForList().remove(props.processingListKey, 1, rawPayload);
    }

    @Override
    public void enqueueRetry(String payload) {
        redis.opsForList().leftPush(props.retryListKey, payload);
    }

    @Override
    public List<Entry> peekRetries(int limit) {
        List<String> items = redis.opsForList().range(
                props.retryListKey, 0, Math.max(0, limit - 1));
        if (items == null || items.isEmpty()) return Collections.emptyList();
        List<Entry> entries = new java.util.ArrayList<>(items.size());
        for (String item : items) entries.add(new Entry(item, item));
        return entries;
    }

    @Override
    public void removeRetry(String retryId, String rawPayload) {
        redis.opsForList().remove(props.retryListKey, 1, rawPayload);
    }

    @Override
    public void requeue(String rawPayload) {
        redis.opsForList().leftPush(props.inboxListKey, rawPayload);
    }

    @Override
    public void deadLetter(String payload, String error) {
        String safeErr = error == null ? "" : error.substring(0, Math.min(500, error.length()));
        String entry = "{\"payload\":" + quote(payload) + ",\"error\":" + quote(safeErr) + "}";
        redis.opsForList().leftPush(props.deadLetterListKey, entry);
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
