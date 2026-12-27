package com.reservation.agent;

import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.queue.QueueBackend;
import com.reservation.agent.queue.RedisQueueService;
import com.reservation.agent.queue.RedisStreamQueue;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.data.redis.RedisSystemException;
import org.springframework.data.redis.connection.stream.Consumer;
import org.springframework.data.redis.connection.stream.MapRecord;
import org.springframework.data.redis.connection.stream.ReadOffset;
import org.springframework.data.redis.connection.stream.RecordId;
import org.springframework.data.redis.connection.stream.StreamOffset;
import org.springframework.data.redis.connection.stream.StreamReadOptions;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.StreamOperations;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** 钉死 Java Stream 与 Python 版 worker.py 的键名、消费组、字段与命令契约。 */
class RedisStreamQueueTest {

    private StringRedisTemplate redis;
    private StreamOperations<String, String, String> stream;
    private AgentProperties props;
    private RedisStreamQueue queue;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() {
        redis = mock(StringRedisTemplate.class);
        stream = mock(StreamOperations.class);
        when(redis.<String, String>opsForStream()).thenReturn(stream);
        props = new AgentProperties();
        queue = new RedisStreamQueue(redis, props);
    }

    @Test
    void defaultKeysMatchPythonContract() {
        assertEquals("agent:inbox", props.streamKey);
        assertEquals("agent-workers", props.streamGroup);
        assertEquals("agent:retry", props.retryStreamKey);
        assertEquals("agent:dead_letter", props.deadLetterStreamKey);
        assertEquals("stream", queue.mode());
    }

    @Test
    void ensureReadyCreatesGroupAtZeroWithBusyGroupIgnored() {
        queue.ensureReady();
        verify(stream).createGroup("agent:inbox", ReadOffset.from("0-0"), "agent-workers");

        reset(stream);
        when(stream.createGroup(anyString(), any(ReadOffset.class), anyString()))
                .thenThrow(new RedisSystemException("BUSYGROUP Consumer Group name already exists",
                        new RuntimeException("BUSYGROUP")));
        assertDoesNotThrow(queue::ensureReady);
    }

    @Test
    void enqueueAddsPayloadFieldToInboxStream() {
        String payload = "{\"msg_id\":\"1001\",\"text\":\"你好\"}";
        queue.enqueue(payload);
        verify(stream).add("agent:inbox", Map.of("payload", payload));
    }

    @Test
    @SuppressWarnings("unchecked")
    void takeUsesXReadGroupWithCountOneAndBlockTwoSeconds() {
        String payload = "{\"msg_id\":\"1002\"}";
        MapRecord<String, String, String> record = MapRecord
                .<String, String, String>create("agent:inbox", Map.of("payload", payload))
                .withId(RecordId.of("1700000000000-0"));
        when(stream.read(any(Consumer.class), any(StreamReadOptions.class), any(StreamOffset.class)))
                .thenReturn(List.of(record));

        QueueBackend.Entry entry = queue.take("worker-0-abc123");
        assertNotNull(entry);
        assertEquals("1700000000000-0", entry.id());
        assertEquals(payload, entry.payload());

        ArgumentCaptor<Consumer> consumer = ArgumentCaptor.forClass(Consumer.class);
        ArgumentCaptor<StreamReadOptions> options = ArgumentCaptor.forClass(StreamReadOptions.class);
        ArgumentCaptor<StreamOffset<String>> offset = ArgumentCaptor.forClass(StreamOffset.class);
        verify(stream).read(consumer.capture(), options.capture(), offset.capture());
        assertEquals(Consumer.from("agent-workers", "worker-0-abc123"), consumer.getValue());
        assertEquals(1L, options.getValue().getCount());
        assertEquals(Duration.ofSeconds(2).toMillis(), options.getValue().getBlock());
        assertEquals(StreamOffset.create("agent:inbox", ReadOffset.lastConsumed()), offset.getValue());
    }

    @Test
    @SuppressWarnings("unchecked")
    void ackRetryDrainAndDeadLetterUsePythonFields() {
        String raw = "{\"msg_id\":\"1003\"}";
        String delayed = "{\"msg_id\":\"1003\",\"_attempt\":1,\"available_at\":1700000001.0}";

        queue.ack("1700000000000-0", raw);
        verify(stream).acknowledge("agent:inbox", "agent-workers", "1700000000000-0");

        queue.enqueueRetry(delayed);
        verify(stream).add("agent:retry", Map.of("payload", delayed));

        MapRecord<String, String, String> retryRecord = MapRecord
                .<String, String, String>create("agent:retry", Map.of("payload", delayed))
                .withId(RecordId.of("9-0"));
        when(stream.range(eq("agent:retry"), any(), any())).thenReturn(List.of(retryRecord));
        List<QueueBackend.Entry> retries = queue.peekRetries(20);
        assertEquals(1, retries.size());
        assertEquals("9-0", retries.get(0).id());
        assertEquals(delayed, retries.get(0).payload());

        queue.requeue(delayed);
        verify(stream).add("agent:inbox", Map.of("payload", delayed));
        queue.removeRetry("9-0", delayed);
        verify(stream).delete("agent:retry", "9-0");

        queue.deadLetter(raw, "x".repeat(700));
        ArgumentCaptor<Map<String, String>> fields = ArgumentCaptor.forClass(Map.class);
        verify(stream).add(eq("agent:dead_letter"), fields.capture());
        assertEquals(raw, fields.getValue().get("payload"));
        assertEquals(500, fields.getValue().get("error").length());
    }

    @Test
    void queueModeSwitchAndValidation() {
        assertEquals("stream", new RedisQueueService(redis, props).mode());
        AgentProperties listProps = new AgentProperties();
        listProps.queueMode = "list";
        assertEquals("list", new RedisQueueService(redis, listProps).mode());
        AgentProperties badProps = new AgentProperties();
        badProps.queueMode = "kafka";
        assertThrows(IllegalArgumentException.class, () -> new RedisQueueService(redis, badProps));
    }
}
