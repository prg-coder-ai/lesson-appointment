package com.reservation.agent.queue;

import java.util.List;

/** 队列后端抽象：Stream（默认，与 Python 版对齐）与 List（Redis 3.0 兼容回退）共用同一语义。 */
public interface QueueBackend {

    /** 队列记录标识 + 原始 payload JSON 字符串。 */
    record Entry(String id, String payload) {}

    String mode();

    /** 启动时确保消费组存在（Stream: XGROUP CREATE ... MKSTREAM）。 */
    void ensureReady();

    /** 入队主队列（Stream: XADD agent:inbox {"payload":...}）。 */
    void enqueue(String payload);

    /** 阻塞取一条待处理消息；返回 null 表示超时无消息。 */
    Entry take(String consumerName);

    /** 确认消费完成（Stream: XACK agent:inbox agent-workers <id>）。 */
    void ack(String deliveryId, String rawPayload);

    /** 入队延迟重试（Stream: XADD agent:retry {"payload":...}）。 */
    void enqueueRetry(String payload);

    /** 扫描重试队列（Stream: XRANGE agent:retry - + COUNT limit）。 */
    List<Entry> peekRetries(int limit);

    /** 删除已重投的重试记录（Stream: XDEL agent:retry <id>）。 */
    void removeRetry(String retryId, String rawPayload);

    /** 把到期重试重新投递到主队列。 */
    void requeue(String rawPayload);

    /** 超过最大重试次数进死信（Stream: XADD agent:dead_letter {"payload","error"}）。 */
    void deadLetter(String payload, String error);
}
