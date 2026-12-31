package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.queue.AgentWorker;
import com.reservation.agent.queue.QueueBackend;
import com.reservation.agent.queue.RedisQueueService;
import com.reservation.agent.service.AgentPipelineService;
import com.reservation.agent.service.ContentStoreService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

/** 离线验证 Worker 的重试/死信/ACK 与到期重投语义（对齐 Python worker.py）。 */
class AgentWorkerStreamContractTest {

    private AgentProperties props;
    private RedisQueueService queue;
    private AgentPipelineService pipeline;
    private AgentWorker worker;
    private List<QueueBackend.Entry> retries;
    private List<String> deadLetters;
    private List<String> acked;
    private List<String> requeued;

    @BeforeEach
    void setUp() {
        props = new AgentProperties();
        queue = mock(RedisQueueService.class);
        pipeline = mock(AgentPipelineService.class);
        retries = new ArrayList<>();
        deadLetters = new ArrayList<>();
        acked = new ArrayList<>();
        requeued = new ArrayList<>();

        doAnswer(inv -> {
            retries.add(new QueueBackend.Entry("r-" + retries.size(), inv.getArgument(0)));
            return null;
        }).when(queue).enqueueRetry(anyString());
        when(queue.peekRetries(anyInt())).thenAnswer(inv -> List.copyOf(retries));
        doAnswer(inv -> {
            requeued.add(inv.getArgument(0));
            return null;
        }).when(queue).requeue(anyString());
        doAnswer(inv -> {
            retries.removeIf(e -> e.id().equals(inv.getArgument(0)));
            return null;
        }).when(queue).removeRetry(anyString(), anyString());
        doAnswer(inv -> {
            deadLetters.add(inv.getArgument(0));
            return null;
        }).when(queue).deadLetter(anyString(), anyString());
        doAnswer(inv -> {
            acked.add(inv.getArgument(0));
            return null;
        }).when(queue).ack(anyString(), anyString());

        worker = new AgentWorker(props, queue, pipeline,
                mock(ContentStoreService.class), new ObjectMapper());
    }

    @Test
    void successAcknowledgesOriginalEntryId() throws Exception {
        String raw = "{\"msg_id\":\"2001\",\"tenant_id\":7}";
        QueueBackend.Entry entry = new QueueBackend.Entry("1700000000001-0", raw);
        worker.handleEntry(entry);
        verify(pipeline).process(anyMap());
        assertEquals(List.of("1700000000001-0"), acked);
        assertTrue(retries.isEmpty());
    }

    @Test
    void outboundErrorRetriesThreeTimesThenDeadLetterAndAlwaysAcks() throws Exception {
        String raw = "{\"msg_id\":\"2002\",\"tenant_id\":7}";
        ObjectMapper mapper = new ObjectMapper();
        doThrow(new AgentPipelineService.OutboundError("send failed",
                Map.of("text", "快照", "handoff", false)))
                .when(pipeline).process(anyMap());

        String current = raw;
        for (int i = 1; i <= props.workerMaxRetries; i++) {
            retries.clear();
            worker.handleEntry(new QueueBackend.Entry("id-" + i, current));
            assertEquals(1, retries.size(), "第 " + i + " 次失败应写入重试队列");
            @SuppressWarnings("unchecked")
            Map<String, Object> delayed = mapper.readValue(retries.get(0).payload(), LinkedHashMap.class);
            assertEquals(i, ((Number) delayed.get("_attempt")).intValue());
            assertTrue(((Number) delayed.get("available_at")).doubleValue() > System.currentTimeMillis() / 1000.0);
            assertEquals(Map.of("text", "快照", "handoff", false), delayed.get("_cached_reply"));
            assertEquals("id-" + i, acked.get(acked.size() - 1));
            current = retries.get(0).payload();
        }

        retries.clear();
        worker.handleEntry(new QueueBackend.Entry("id-final", current));
        assertTrue(retries.isEmpty(), "超过最大重试次数不应再入重试队列");
        assertEquals(1, deadLetters.size());
        assertTrue(deadLetters.get(0).contains("2002"));
        assertEquals("id-final", acked.get(acked.size() - 1));
        assertEquals(4, acked.size());
    }

    @Test
    void drainRetriesOnlyMovesDueEntriesAndRemovesThem() throws Exception {
        double past = System.currentTimeMillis() / 1000.0 - 10;
        double future = System.currentTimeMillis() / 1000.0 + 3600;
        retries.add(new QueueBackend.Entry("r-1", "{\"msg_id\":\"3001\",\"available_at\":" + past + "}"));
        retries.add(new QueueBackend.Entry("r-2", "{\"msg_id\":\"3002\",\"available_at\":" + future + "}"));

        assertEquals(1, worker.drainRetries(20));
        assertEquals(1, requeued.size());
        assertTrue(requeued.get(0).contains("3001"));
        assertEquals(List.of("r-2"), retries.stream().map(QueueBackend.Entry::id).toList());
    }
}
