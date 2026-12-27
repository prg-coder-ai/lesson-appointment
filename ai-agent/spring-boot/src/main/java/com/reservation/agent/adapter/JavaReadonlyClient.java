package com.reservation.agent.adapter;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import org.springframework.stereotype.Service;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 现网 Java 只读问答 API 客户端（7 个 HMAC 端点，业务事实唯一出口）。
 * 契约对齐 api/src/main/java/com/reservation/agent/AgentQueryController.java：
 * 签名串 timestamp + "\n" + nonce + "\n" + rawBody，Base64(HMAC-SHA256)。
 */
@Service
public class JavaReadonlyClient {
    public static class JavaQueryError extends RuntimeException {
        public JavaQueryError(String message) { super(message); }
        public JavaQueryError(String message, Throwable cause) { super(message, cause); }
    }

    private final AgentProperties props;
    private final ObjectMapper mapper;
    private final HttpClient http;
    private final SecureRandom random = new SecureRandom();

    public JavaReadonlyClient(AgentProperties props, ObjectMapper mapper) {
        this.props = props;
        this.mapper = mapper;
        this.http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
    }

    public JsonNode parse(String json) {
        try {
            return mapper.readTree(json);
        } catch (Exception e) {
            return null;
        }
    }

    public long resolveTenantId(Long tenantId) {
        long tid = tenantId == null ? props.defaultTenantId : tenantId;
        if (tid <= 0) throw new JavaQueryError("未配置有效租户 ID（DEFAULT_TENANT_ID），已拒绝查询");
        return tid;
    }

    public JsonNode post(String path, LinkedHashMap<String, Object> body, long tenantId) {
        String keyText = props.agentApiHmacKey == null ? "" : props.agentApiHmacKey.trim();
        if (keyText.isEmpty()) throw new JavaQueryError("AGENT_API_HMAC_KEY 未配置，拒绝调用只读问答 API");
        byte[] key;
        try {
            key = Base64.getDecoder().decode(keyText);
        } catch (Exception e) {
            throw new JavaQueryError("AGENT_API_HMAC_KEY 不是合法 Base64", e);
        }
        if (key.length < 16) throw new JavaQueryError("AGENT_API_HMAC_KEY 解码后长度不足 16 字节");

        String compact = compactJson(body);
        String ts = String.valueOf(System.currentTimeMillis() / 1000L);
        byte[] nonceBytes = new byte[16];
        random.nextBytes(nonceBytes);
        String nonce = hex(nonceBytes);
        String signing = ts + "\n" + nonce + "\n" + compact;
        String signature;
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            signature = Base64.getEncoder().encodeToString(mac.doFinal(signing.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new JavaQueryError("HMAC 签名失败", e);
        }

        String base = props.javaApiBaseUrl == null ? "" : props.javaApiBaseUrl.replaceAll("/+$", "");
        if (base.isEmpty()) throw new JavaQueryError("JAVA_API_BASE_URL 未配置");
        HttpRequest request = HttpRequest.newBuilder(URI.create(base + path))
                .timeout(Duration.ofMillis((long) Math.max(1, props.javaApiTimeout) * 1000))
                .header("Content-Type", "application/json; charset=utf-8")
                .header("X-Agent-Key", props.javaApiKeyId)
                .header("X-Agent-Timestamp", ts)
                .header("X-Agent-Nonce", nonce)
                .header("X-Agent-Signature", signature)
                .header("X-Agent-Tenant-Id", String.valueOf(tenantId))
                .POST(HttpRequest.BodyPublishers.ofString(compact, StandardCharsets.UTF_8))
                .build();
        HttpResponse<String> resp;
        try {
            resp = http.send(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        } catch (Exception e) {
            throw new JavaQueryError("只读问答 API 调用失败（" + path + "）", e);
        }
        if (resp.statusCode() != 200) {
            throw new JavaQueryError("只读问答 API HTTP " + resp.statusCode() + "（" + path + "）");
        }
        JsonNode root;
        try {
            root = mapper.readTree(resp.body());
        } catch (Exception e) {
            throw new JavaQueryError("只读问答 API 响应非 JSON（" + path + "）", e);
        }
        if (root == null || !root.isObject() || root.path("code").asInt(-1) != 200) {
            String msg = root == null ? "" : root.path("message").asText("");
            throw new JavaQueryError("只读问答 API 返回 code=" + (root == null ? "null" : root.path("code").asText()) + ": " + msg);
        }
        return root.path("data");
    }

    public JsonNode queryTeachers(long tenantId, String name) {
        return post("/api/v1/agent/query/teachers", body(tenantId, "name", name), tenantId);
    }

    public JsonNode queryPublicSchedule(long tenantId, String teacherId, String courseName,
                                        String start, String end) {
        LinkedHashMap<String, Object> body = body(tenantId, "teacherId", teacherId);
        body.put("courseName", courseName);
        body.put("start", start);
        body.put("end", end);
        body.put("timeZone", props.timeZone);
        return post("/api/v1/agent/query/public-schedule", body, tenantId);
    }

    public JsonNode queryStudentSchedule(long tenantId, java.util.List<String> studentIds,
                                         String start, String end) {
        LinkedHashMap<String, Object> body = new LinkedHashMap<>();
        body.put("tenantId", tenantId);
        body.put("studentIds", studentIds);
        body.put("start", start);
        body.put("end", end);
        body.put("timeZone", props.timeZone);
        return post("/api/v1/agent/query/student-schedule", body, tenantId);
    }

    public JsonNode queryTeacherProfile(long tenantId, String teacherId) {
        return post("/api/v1/agent/query/teacher-profile", body(tenantId, "teacherId", teacherId), tenantId);
    }

    public boolean verifyGuardian(long tenantId, String studentId, String phoneHmac) {
        LinkedHashMap<String, Object> body = body(tenantId, "studentId", studentId);
        body.put("phoneHmac", phoneHmac);
        JsonNode data = post("/api/v1/agent/verify/guardian", body, tenantId);
        return data != null && data.path("matched").asBoolean(false);
    }

    public JsonNode fetchDict(long tenantId) {
        return post("/api/v1/agent/dict", body(tenantId, null, null), tenantId);
    }

    public JsonNode queryRetentionConfig(long tenantId) {
        return post("/api/v1/agent/query/retention-config", body(tenantId, null, null), tenantId);
    }

    private LinkedHashMap<String, Object> body(long tenantId, String key, Object value) {
        LinkedHashMap<String, Object> body = new LinkedHashMap<>();
        body.put("tenantId", tenantId);
        if (key != null && value != null) body.put(key, value);
        return body;
    }

    private String compactJson(LinkedHashMap<String, Object> payload) {
        LinkedHashMap<String, Object> cleaned = new LinkedHashMap<>();
        payload.forEach((k, v) -> { if (v != null) cleaned.put(k, v); });
        try {
            return mapper.writeValueAsString(cleaned);
        } catch (Exception e) {
            throw new JavaQueryError("请求体序列化失败", e);
        }
    }

    private static String hex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) sb.append(String.format("%02x", b & 0xff));
        return sb.toString();
    }
}
