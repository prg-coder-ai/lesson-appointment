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
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * Redis 3.0 兼容异步 Worker：RPOPLPUSH 取任务 → 编排 → 出站 → ACK；
 * 失败按指数退避进重试队列，超限进死信；定时重投到期重试与执行 4D 清理。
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
            log.error("Redis 不可用，Agent Worker 无法启动（幂等与队列强制依赖 Redis）");
            return;
        }
        int consumers = Math.max(1, props.workerConsumers);
        for (int i = 0; i < consumers; i++) {
            pool.submit(() -> consumeLoop("worker-" + Thread.currentThread().getId()));
        }
        pool.submit(this::maintenanceLoop);
        log.info("Agent Worker 已启动：consumers={} inbox={} retry={} dead_letter={}",
                consumers, props.inboxListKey, props.retryListKey, props.deadLetterListKey);
    }

    private void consumeLoop(String name) {
        while (!Thread.currentThread().isInterrupted()) {
            try {
                String raw = queue.take();
                if (raw == null) {
                    sleep(300);
                    continue;
                }
                try {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> payload = mapper.readValue(raw, LinkedHashMap.class);
                    pipeline.process(payload);
                    queue.ack(raw);
                } catch (Exception e) {
                    handleFailure(raw, e);
                    queue.ack(raw);
                }
            } catch (Exception e) {
                log.warn("Agent Worker 读取队列失败: {}", e.getMessage());
                sleep(1000);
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
        List<String> entries = queue.peekRetries(limit);
        for (String raw : entries) {
            try {
                @SuppressWarnings("unchecked")
                Map<String, Object> payload = mapper.readValue(raw, LinkedHashMap.class);
                double availableAt = parseDouble(payload.get("available_at"));
                if (availableAt > now) continue;
                queue.requeue(raw);
                queue.removeRetry(raw);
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
