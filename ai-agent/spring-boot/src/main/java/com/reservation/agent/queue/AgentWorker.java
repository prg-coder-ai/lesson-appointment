package com.reservation.agent.queue;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.service.AgentPipelineService;
import com.reservation.agent.service.ContentStoreService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 异步 Worker：与 Python 版 worker.py 对齐。
 *
 * <p>Stream 模式启动时 XGROUP CREATE agent:inbox agent-workers 0-0 MKSTREAM；
 * 每个消费者用 XREADGROUP COUNT 1 BLOCK 2000 读取，成功/重试/死信后一律 XACK 原记录；
 * 失败按指数退避写入 agent:retry，超限写 agent:dead_letter；维护循环重投到期重试与执行 4D 清理。
 */
@Component
public class AgentWorker implements ApplicationRunner {
    private static final Logger log = LoggerFactory.getLogger(AgentWorker.class);
    private final AgentProperties props;
    private final RedisQueueService queue;
    private final AgentPipelineService pipeline;
    private final ContentStoreService contentStore;
    private final ObjectMapper mapper;
    private final ExecutorService pool = Executors.newCachedThreadPool();

    public AgentWorker(AgentProperties props, RedisQueueService queue,
                       AgentPipelineService pipeline, ContentStoreService contentStore,
                       ObjectMapper mapper) {
        this.props = props;
        this.queue = queue;
        this.pipeline = pipeline;
        this.contentStore = contentStore;
        this.mapper = mapper;
    }

    @Override
    public void run(ApplicationArguments args) {
        if (!props.redisEnabled) {
            throw new IllegalStateException("Redis 不可用，Agent Worker 无法启动（幂等与队列强制依赖 Redis）");
        }
        // fail-closed：Stream 消费组创建失败（例如 Redis <5.0 未切 list 模式）直接拒绝启动
        queue.ensureReady();
        int consumers = Math.max(1, props.workerConsumers);
        for (int i = 0; i < consumers; i++) {
            final int index = i;
            pool.submit(() -> consumeLoop(index));
        }
        pool.submit(this::maintenanceLoop);
        log.info("Agent Worker 已启动：mode={} consumers={} {}",
                queue.mode(), consumers, queueDescription());
    }

    private String queueDescription() {
        if ("stream".equals(queue.mode())) {
            return "stream=" + props.streamKey + " group=" + props.streamGroup
                    + " retry=" + props.retryStreamKey + " dead_letter=" + props.deadLetterStreamKey;
        }
        return "inbox=" + props.inboxListKey + " processing=" + props.processingListKey
                + " retry=" + props.retryListKey + " dead_letter=" + props.deadLetterListKey;
    }

    private void consumeLoop(int index) {
        String consumer = "worker-" + index + "-"
                + UUID.randomUUID().toString().replace("-", "").substring(0, 6);
        while (!Thread.currentThread().isInterrupted()) {
            try {
                QueueBackend.Entry entry = queue.take(consumer);
                if (entry == null) {
                    sleep(300);
                    continue;
                }
                handleEntry(entry);
            } catch (Exception e) {
                log.warn("Agent Worker 读取/确认队列失败: {}", e.getMessage());
                sleep(1000);
            }
        }
    }

    /** 处理单条队列记录；无论成功、重试还是死信，最后都 ACK 原记录。 */
    public void handleEntry(QueueBackend.Entry entry) {
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> payload = mapper.readValue(entry.payload(), LinkedHashMap.class);
            pipeline.process(payload);
        } catch (Exception e) {
            handleFailure(entry.payload(), e);
        } finally {
            try {
                queue.ack(entry.id(), entry.payload());
            } catch (Exception e) {
                log.warn("ACK 失败: id={} err={}", entry.id(), e.getMessage());
            }
        }
    }

    public void handleFailure(String raw, Exception error) {
        int attempt = 1;
        Map<String, Object> delayed = null;
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> payload = mapper.readValue(raw, LinkedHashMap.class);
            attempt = parseInt(payload.get("_attempt")) + 1;
            delayed = new LinkedHashMap<>(payload);
            delayed.put("_attempt", attempt);
            delayed.put("available_at", System.currentTimeMillis() / 1000.0
                    + Math.max(1, props.workerRetryBaseSeconds) * Math.pow(2, attempt - 1));
            if (error instanceof AgentPipelineService.OutboundError oe && oe.replySnapshot != null) {
                delayed.put("_cached_reply", oe.replySnapshot);
            }
        } catch (Exception ignored) { }
        if (attempt <= Math.max(1, props.workerMaxRetries) && delayed != null) {
            try {
                queue.enqueueRetry(mapper.writeValueAsString(delayed));
                log.warn("处理失败进入重试队列: attempt={}/{} err={}",
                        attempt, props.workerMaxRetries, error.getMessage());
                return;
            } catch (Exception e) {
                log.error("写入重试队列失败: {}", e.getMessage());
            }
        }
        queue.deadLetter(raw, error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage());
        log.error("消息进入死信队列: err={}", error.getMessage());
    }

    private void maintenanceLoop() {
        long lastCleanup = 0L;
        while (!Thread.currentThread().isInterrupted()) {
            try {
                drainRetries(20);
                long interval = Math.max(60, props.workerCleanupIntervalSeconds);
                long now = System.currentTimeMillis();
                if (now - lastCleanup >= interval * 1000L) {
                    log.info("4D 原文清理完成: {}", contentStore.cleanupExpiredContents());
                    lastCleanup = now;
                }
                sleep(1000);
            } catch (Exception e) {
                log.warn("Worker 维护任务异常: {}", e.getMessage());
                sleep(1000);
            }
        }
    }

    public int drainRetries(int limit) {
        int moved = 0;
        double now = System.currentTimeMillis() / 1000.0;
        List<QueueBackend.Entry> entries = queue.peekRetries(limit);
        for (QueueBackend.Entry entry : entries) {
            try {
                @SuppressWarnings("unchecked")
                Map<String, Object> payload = mapper.readValue(entry.payload(), LinkedHashMap.class);
                double availableAt = parseDouble(payload.get("available_at"));
                if (availableAt > now) continue;
                queue.requeue(entry.payload());
                queue.removeRetry(entry.id(), entry.payload());
                moved++;
            } catch (Exception e) {
                log.warn("重试消息重投失败: {}", e.getMessage());
            }
        }
        return moved;
    }

    private static int parseInt(Object v) {
        try { return v == null ? 0 : Integer.parseInt(String.valueOf(v)); } catch (Exception e) { return 0; }
    }
    private static double parseDouble(Object v) {
        try { return v == null ? 0.0 : Double.parseDouble(String.valueOf(v)); } catch (Exception e) { return 0.0; }
    }
    private static void sleep(long ms) {
        try { Thread.sleep(ms); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
    }
}
