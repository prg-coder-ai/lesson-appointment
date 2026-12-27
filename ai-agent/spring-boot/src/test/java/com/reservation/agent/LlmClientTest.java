package com.reservation.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.adapter.LlmClient;
import com.reservation.agent.config.AgentProperties;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

/** 离线验证 OpenAI 兼容客户端的脱敏、报文契约、重试与 fail-closed。 */
class LlmClientTest {
    private final ObjectMapper mapper = new ObjectMapper();

    private AgentProperties enabledProps() {
        AgentProperties props = new AgentProperties();
        props.llmBaseUrl = "https://api.example.com/v1/";
        props.llmApiKey = "sk-test";
        props.llmModel = "demo-model";
        return props;
    }

    private static String openAiResponse(String content) throws java.io.IOException {
        ObjectMapper m = new ObjectMapper();
        var root = m.createObjectNode();
        var choices = root.putArray("choices");
        var choice = choices.addObject();
        choice.putObject("message").put("content", content);
        return m.writeValueAsString(root);
    }

    @Test
    void enableRequiresBaseUrlApiKeyAndModel() {
        AgentProperties props = new AgentProperties();
        assertFalse(new LlmClient(props, mapper).isEnabled());
        props.llmBaseUrl = "https://api.example.com/v1";
        assertFalse(new LlmClient(props, mapper).isEnabled());
        props.llmApiKey = "sk-test";
        assertFalse(new LlmClient(props, mapper).isEnabled());
        props.llmModel = "demo-model";
        assertTrue(new LlmClient(props, mapper).isEnabled());
    }

    @Test
    void maskSensitiveReplacesMainlandPhoneNumbers() {
        assertEquals("请联系[手机号]处理", LlmClient.maskSensitive("请联系13812345678处理"));
        assertEquals("订单 12345678901234 不脱敏", LlmClient.maskSensitive("订单 12345678901234 不脱敏"));
    }

    @Test
    void extractRawBuildsContractRequestAndMasksUserText() throws Exception {
        AgentProperties props = enabledProps();
        AtomicReference<String> urlRef = new AtomicReference<>();
        AtomicReference<String> bodyRef = new AtomicReference<>();
        LlmClient client = new LlmClient(props, mapper, (url, body) -> {
            urlRef.set(url);
            bodyRef.set(body);
            return openAiResponse("{\"intent\":\"chitchat\",\"confidence\":0.9,\"slots\":{}}");
        });

        JsonNode raw = client.extractRaw("你好，我的手机号是 13900001111");
        assertNotNull(raw);
        assertEquals("chitchat", raw.path("intent").asText());
        assertEquals("https://api.example.com/v1/chat/completions", urlRef.get());

        JsonNode req = mapper.readTree(bodyRef.get());
        assertEquals("demo-model", req.path("model").asText());
        assertEquals(0.0, req.path("temperature").asDouble());
        assertEquals("json_object", req.path("response_format").path("type").asText());
        assertEquals("system", req.path("messages").get(0).path("role").asText());
        assertEquals(LlmClient.SYSTEM_PROMPT, req.path("messages").get(0).path("content").asText());
        assertTrue(req.path("messages").get(1).path("content").asText().contains("[手机号]"));
        assertFalse(req.path("messages").get(1).path("content").asText().contains("13900001111"));
    }

    @Test
    void nonJsonDoesNotRetryAndTransportErrorsRetryTwiceThenReturnNull() {
        List<String> calls = new ArrayList<>();
        LlmClient badJson = new LlmClient(enabledProps(), mapper, (url, body) -> {
            calls.add("call");
            return "not-json";
        });
        assertNull(badJson.extractRaw("你好"));
        assertEquals(1, calls.size());

        calls.clear();
        LlmClient flaky = new LlmClient(enabledProps(), mapper, (url, body) -> {
            calls.add("call");
            throw new java.io.IOException("timeout");
        });
        assertNull(flaky.extractRaw("你好"));
        assertEquals(2, calls.size());
    }

    @Test
    void transportFailureOnceThenSuccessReturnsParsedObject() {
        int[] count = {0};
        LlmClient client = new LlmClient(enabledProps(), mapper, (url, body) -> {
            if (++count[0] == 1) throw new java.io.IOException("transient");
            return openAiResponse("{\"intent\":\"complaint\",\"confidence\":0.95}");
        });
        JsonNode raw = client.extractRaw("我要投诉");
        assertNotNull(raw);
        assertEquals("complaint", raw.path("intent").asText());
        assertEquals(2, count[0]);
    }

    @Test
    void jdkTransportSendsBearerHeaderToOpenAiCompatibleEndpoint() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        AtomicReference<String> auth = new AtomicReference<>();
        AtomicReference<String> path = new AtomicReference<>();
        server.createContext("/v1/chat/completions", exchange -> {
            auth.set(exchange.getRequestHeaders().getFirst("Authorization"));
            path.set(exchange.getRequestURI().getPath());
            byte[] resp = openAiResponse("{\"intent\":\"chitchat\",\"confidence\":0.8}").getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, resp.length);
            try (var os = exchange.getResponseBody()) { os.write(resp); }
        });
        server.start();
        try {
            AgentProperties props = enabledProps();
            props.llmBaseUrl = "http://127.0.0.1:" + server.getAddress().getPort() + "/v1";
            JsonNode raw = new LlmClient(props, mapper).extractRaw("你好");
            assertNotNull(raw);
            assertEquals("chitchat", raw.path("intent").asText());
            assertEquals("Bearer sk-test", auth.get());
            assertEquals("/v1/chat/completions", path.get());
        } finally {
            server.stop(0);
        }
    }
}
