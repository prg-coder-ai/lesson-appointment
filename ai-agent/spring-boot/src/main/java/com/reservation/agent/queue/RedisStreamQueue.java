package com.reservation.agent.queue;

import com.reservation.agent.config.AgentProperties;
import org.springframework.data.domain.Range;
import org.springframework.data.redis.connection.Limit;
import org.springframework.data.redis.connection.stream.Consumer;
import org.springframework.data.redis.connection.stream.MapRecord;
import org.springframework.data.redis.connection.stream.ReadOffset;
import org.springframework.data.redis.connection.stream.StreamOffset;
import org.springframework.data.redis.connection.stream.StreamReadOptions;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.StreamOperations;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Redis 7 Stream 队列：与 Python 版 ai-agent/src/app/worker.py 完全同构。
 *
 * <ul>
 *   <li>入队：XADD agent:inbox {"payload": json}</li>
 *   <li>消费组：XGROUP CREATE agent:inbox agent-workers 0-0 MKSTREAM（BUSYGROUP 忽略）</li>
 *   <li>消费：XREADGROUP GROUP agent-workers &lt;consumer&gt; COUNT 1 BLOCK 2000 STREAMS agent:inbox &gt;</li>
 *   <li>确认：XACK agent:inbox agent-workers &lt;entryId&gt;（无论成功/重试/死信都 ACK 原记录）</li>
 *   <li>重试：XADD agent:retry {"payload": delayedJson}，其中含 _attempt / available_at / _cached_reply</li>
 *   <li>重投：XRANGE agent:retry - + COUNT 20 → XADD agent:inbox → XDEL agent:retry &lt;id&gt;</li>
 *   <li>死信：XADD agent:dead_letter {"payload": json, "error": msg[:500]}</li>
 * </ul>
 */
public final class RedisStreamQueue implements QueueBackend {
    private static final String FIELD_PAYLOAD = "payload";
    private static final String FIELD_ERROR = "error";

    private final StringRedisTemplate redis;
    private final AgentProperties props;
    private final StreamOperations<String, String, String> stream;

    public RedisStreamQueue(StringRedisTemplate redis, AgentProperties props) {
        this.redis = redis;
        this.props = props;
        this.stream = redis.opsForStream();
    }

    @Override
    public String mode() {
        return "stream";
    }

    @Override
    public void ensureReady() {
        try {
            stream.createGroup(props.streamKey, ReadOffset.from("0-0"), props.streamGroup);
        } catch (Exception e) {
            if (!hasBusyGroup(e)) throw e;
        }
    }

    @Override
    public void enqueue(String payload) {
        stream.add(props.streamKey, Collections.singletonMap(FIELD_PAYLOAD, payload));
    }

    @Override
    public Entry take(String consumerName) {
        long blockMs = Math.max(1L, props.workerBlockSeconds) * 1000L;
        List<MapRecord<String, String, String>> records = stream.read(
                Consumer.from(props.streamGroup, consumerName),
                StreamReadOptions.empty().count(1).block(Duration.ofMillis(blockMs)),
                StreamOffset.create(props.streamKey, ReadOffset.lastConsumed()));
        if (records == null || records.isEmpty()) return null;
        MapRecord<String, String, String> record = records.get(0);
        return new Entry(record.getId().getValue(), payloadOf(record.getValue()));
    }

    @Override
    public void ack(String deliveryId, String rawPayload) {
        stream.acknowledge(props.streamKey, props.streamGroup, deliveryId);
    }

    @Override
    public void enqueueRetry(String payload) {
        stream.add(props.retryStreamKey, Collections.singletonMap(FIELD_PAYLOAD, payload));
    }

    @Override
    public List<Entry> peekRetries(int limit) {
        List<MapRecord<String, String, String>> records = stream.range(
                props.retryStreamKey,
                Range.closed("-", "+"),
                Limit.limit().count(Math.max(1, limit)));
        if (records == null || records.isEmpty()) return Collections.emptyList();
        List<Entry> entries = new ArrayList<>(records.size());
        for (MapRecord<String, String, String> record : records) {
            entries.add(new Entry(record.getId().getValue(), payloadOf(record.getValue())));
        }
        return entries;
    }

    @Override
    public void removeRetry(String retryId, String rawPayload) {
        stream.delete(props.retryStreamKey, retryId);
    }

    @Override
    public void requeue(String rawPayload) {
        stream.add(props.streamKey, Collections.singletonMap(FIELD_PAYLOAD, rawPayload));
    }

    @Override
    public void deadLetter(String payload, String error) {
        String safeErr = error == null ? "" : error.substring(0, Math.min(500, error.length()));
        Map<String, String> fields = new LinkedHashMap<>();
        fields.put(FIELD_PAYLOAD, payload);
        fields.put(FIELD_ERROR, safeErr);
        stream.add(props.deadLetterStreamKey, fields);
    }

    private static String payloadOf(Map<String, String> fields) {
        if (fields == null) return "{}";
        String payload = fields.get(FIELD_PAYLOAD);
        return payload == null ? "{}" : payload;
    }

    private static boolean hasBusyGroup(Throwable t) {
        for (Throwable cur = t; cur != null; cur = cur.getCause()) {
            String msg = cur.getMessage();
            if (msg != null && msg.contains("BUSYGROUP")) return true;
        }
        return false;
    }
}
