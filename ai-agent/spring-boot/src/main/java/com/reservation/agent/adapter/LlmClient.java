package com.reservation.agent.adapter;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.reservation.agent.config.AgentProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.regex.Pattern;

/**
 * 大模型适配层（OpenAI 兼容协议），对齐 Python 版 ai-agent/src/app/llm.py。
 *
 * <p>职责：固定系统提示词与 JSON 输出契约、送模型前脱敏、网络/协议异常有限次重试（2 次）；
 * 任何失败一律返回 {@code null} 由 NluService 回退规则引擎，绝不中断会话。
 * 模型只做「听懂问题、抽槽位」，事实校验在 NluService 完成。
 */
@Component
public class LlmClient {
    private static final Logger log = LoggerFactory.getLogger(LlmClient.class);
    // 不用 \b：中文汉字在 Unicode 正则中属于单词字符，紧贴中文的手机号不会被 \b 命中
    private static final Pattern PHONE_RE = Pattern.compile("(?<!\\d)1[3-9]\\d{9}(?!\\d)");

    public static final String SYSTEM_PROMPT = """
            你是教培机构答疑助手的意图识别模块。从家长消息中提取意图和槽位，只输出 JSON，不要解释。

            可选意图：teacher_schedule / course_schedule / my_schedule / change_request / enroll_request / complaint / bind_guardian / chitchat / unknown。
            槽位字段：teacher_name, course_name, campus, child_name, time_range{start, end}。

            规则：
            - 时间统一解析为 YYYY-MM-DD 日期范围；缺省本周。
            - 教师/课程只能引用消息中出现的名称，不要编造库中不存在的教师、课程或时间。
            - 不确定时 confidence 给低值（0~1）。

            输出格式：
            {"intent": "...", "confidence": 0.0,
             "slots": {"teacher_name": null, "course_name": null, "campus": null,
                       "child_name": null, "time_range": {"start": null, "end": null}}}""";

    /** HTTP 传输抽象，便于离线测试注入内存桩。 */
    public interface Transport {
        String post(String url, String jsonBody) throws Exception;
    }

    private final AgentProperties props;
    private final ObjectMapper mapper;
    private final Transport transport;

    @org.springframework.beans.factory.annotation.Autowired
    public LlmClient(AgentProperties props, ObjectMapper mapper) {
        this(props, mapper, new JdkTransport(props));
    }

    public LlmClient(AgentProperties props, ObjectMapper mapper, Transport transport) {
        this.props = props;
        this.mapper = mapper;
        this.transport = transport;
    }

    public boolean isEnabled() {
        return notBlank(props.llmBaseUrl) && notBlank(props.llmApiKey) && notBlank(props.llmModel);
    }

    public static String maskSensitive(String text) {
        if (text == null || text.isEmpty()) return "";
        return PHONE_RE.matcher(text).replaceAll("[手机号]");
    }

    /** 调用模型并返回 JSON 对象；未启用、非 JSON 或重试后仍失败均返回 null。 */
    public JsonNode extractRaw(String text) {
        if (!isEnabled()) return null;
        String body = buildRequestBody(maskSensitive(text));
        String url = endpoint();
        for (int attempt = 1; attempt <= 2; attempt++) {
            try {
                String response = transport.post(url, body);
                JsonNode root = mapper.readTree(response);
                JsonNode content = root == null ? null : root.path("choices").path(0).path("message").path("content");
                if (content == null || !content.isTextual()) return null;
                JsonNode parsed = mapper.readTree(content.asText());
                return parsed != null && parsed.isObject() ? parsed : null;
            } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
                // 报文非 JSON，重试无意义，直接交规则兜底
                return null;
            } catch (Exception e) {
                log.warn("LLM extract attempt {} failed: {}", attempt, e.getMessage());
            }
        }
        return null;
    }

    public String buildRequestBody(String maskedText) {
        ObjectNode root = mapper.createObjectNode();
        root.put("model", props.llmModel.trim());
        ArrayNode messages = root.putArray("messages");
        ObjectNode system = messages.addObject();
        system.put("role", "system");
        system.put("content", SYSTEM_PROMPT);
        ObjectNode user = messages.addObject();
        user.put("role", "user");
        user.put("content", maskedText);
        root.put("temperature", 0.0);
        ObjectNode format = root.putObject("response_format");
        format.put("type", "json_object");
        try {
            return mapper.writeValueAsString(root);
        } catch (Exception e) {
            throw new IllegalStateException("serialize LLM request failed", e);
        }
    }

    public String endpoint() {
        String base = props.llmBaseUrl.trim();
        while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
        return base.endsWith("/chat/completions") ? base : base + "/chat/completions";
    }

    private static boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }

    /** 基于 JDK 17 HttpClient 的默认传输实现，无额外第三方依赖。 */
    private static final class JdkTransport implements Transport {
        private final HttpClient client;
        private final long timeoutMs;
        private final String apiKey;

        JdkTransport(AgentProperties props) {
            long ms = (long) (Math.max(0.1, props.llmTimeout) * 1000);
            this.timeoutMs = ms;
            this.apiKey = props.llmApiKey == null ? "" : props.llmApiKey.trim();
            this.client = HttpClient.newBuilder()
                    .connectTimeout(Duration.ofMillis(ms))
                    .build();
        }

        @Override
        public String post(String url, String jsonBody) throws Exception {
            HttpRequest request = HttpRequest.newBuilder(URI.create(url))
                    .timeout(Duration.ofMillis(timeoutMs))
                    .header("Authorization", "Bearer " + apiKey)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(jsonBody, StandardCharsets.UTF_8))
                    .build();
            HttpResponse<String> response = client.send(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            if (response.statusCode() >= 400) {
                throw new IOException("LLM HTTP " + response.statusCode());
            }
            return response.body();
        }
    }
}
