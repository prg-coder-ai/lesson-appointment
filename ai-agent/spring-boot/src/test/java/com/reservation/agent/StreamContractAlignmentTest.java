package com.reservation.agent;

import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

import static org.junit.jupiter.api.Assertions.*;

/** 跨语言钉死 Java Stream 配置与 Python 版（WP5）的键名/消费组/环境变量契约。 */
class StreamContractAlignmentTest {

    private static Path repoRoot() {
        Path p = Paths.get("").toAbsolutePath();
        for (int i = 0; i < 8 && p != null; i++) {
            if (Files.exists(p.resolve("ai-agent/src/app/config.py"))) return p;
            p = p.getParent();
        }
        throw new IllegalStateException("cannot locate ai-agent/src/app/config.py");
    }

    private static String read(String relative) throws IOException {
        return Files.readString(repoRoot().resolve(relative), StandardCharsets.UTF_8);
    }

    @Test
    void pythonAndJavaStreamKeysAndEnvVarsAreIdentical() throws IOException {
        String pyConfig = read("ai-agent/src/app/config.py");
        String pyWorker = read("ai-agent/src/app/worker.py");
        String pyMain = read("ai-agent/src/app/main.py");
        String yml = read("ai-agent/spring-boot/src/main/resources/application.yml");

        // Python 默认值
        assertTrue(pyConfig.contains("stream_key: str = \"agent:inbox\""));
        assertTrue(pyConfig.contains("stream_group: str = \"agent-workers\""));
        assertTrue(pyConfig.contains("retry_stream_key: str = \"agent:retry\""));
        assertTrue(pyConfig.contains("dead_letter_stream_key: str = \"agent:dead_letter\""));

        // Java 默认值与环境变量同名
        assertTrue(yml.contains("queue-mode: ${AGENT_QUEUE_MODE:stream}"));
        assertTrue(yml.contains("stream-key: ${STREAM_KEY:agent:inbox}"));
        assertTrue(yml.contains("stream-group: ${STREAM_GROUP:agent-workers}"));
        assertTrue(yml.contains("retry-stream-key: ${RETRY_STREAM_KEY:agent:retry}"));
        assertTrue(yml.contains("dead-letter-stream-key: ${DEAD_LETTER_STREAM_KEY:agent:dead_letter}"));

        // Stream 字段与命令语义
        assertTrue(pyMain.contains("client.xadd(settings.stream_key, {\"payload\": payload})"));
        assertTrue(pyWorker.contains("client.xgroup_create(settings.stream_key, settings.stream_group, id=\"0\", mkstream=True)"));
        assertTrue(pyWorker.contains("client.xreadgroup("));
        assertTrue(pyWorker.contains("client.xack(key, settings.stream_group, entry_id)"));
        assertTrue(pyWorker.contains("client.xrange(settings.retry_stream_key, count=limit)"));
        assertTrue(pyWorker.contains("client.xdel(settings.retry_stream_key, entry_id)"));
        assertTrue(pyWorker.contains("\"_attempt\""));
        assertTrue(pyWorker.contains("\"available_at\""));
        assertTrue(pyWorker.contains("\"_cached_reply\""));
        assertTrue(pyWorker.contains("\"error\": error[:500]"));
    }
}
