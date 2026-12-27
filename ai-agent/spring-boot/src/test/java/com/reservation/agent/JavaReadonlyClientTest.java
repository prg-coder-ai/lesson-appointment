package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class JavaReadonlyClientTest {
    private static final String KEY = Base64.getEncoder().encodeToString(
            "0123456789abcdef0123456789abcdef".getBytes(StandardCharsets.UTF_8));

    @Test
    void hmacHeadersAndTenantIsolation() throws Exception {
        AtomicReference<String> capturedSigning = new AtomicReference<>();
        AtomicReference<String> capturedTenant = new AtomicReference<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/v1/agent/query/teachers", exchange -> {
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            String ts = exchange.getRequestHeaders().getFirst("X-Agent-Timestamp");
            String nonce = exchange.getRequestHeaders().getFirst("X-Agent-Nonce");
            String sig = exchange.getRequestHeaders().getFirst("X-Agent-Signature");
            capturedTenant.set(exchange.getRequestHeaders().getFirst("X-Agent-Tenant-Id"));
            capturedSigning.set(ts + "\n" + nonce + "\n" + body + "|" + sig);
            byte[] resp = "{\"code\":200,\"data\":[{\"teacherId\":\"t1\"}]}".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, resp.length);
            exchange.getResponseBody().write(resp);
            exchange.close();
        });
        server.start();
        try {
            AgentProperties props = new AgentProperties();
            props.agentApiHmacKey = KEY;
            props.defaultTenantId = 7;
            props.javaApiBaseUrl = "http://127.0.0.1:" + server.getAddress().getPort();
            JavaReadonlyClient client = new JavaReadonlyClient(props, new ObjectMapper());
            assertEquals(7, client.resolveTenantId(null));
            assertEquals(8, client.resolveTenantId(8L));
            assertTrue(client.queryTeachers(8L, "张老师").isArray());
            assertEquals("8", capturedTenant.get());

            String[] parts = capturedSigning.get().split("\\|", 2);
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(Base64.getDecoder().decode(KEY), "HmacSHA256"));
            String expected = Base64.getEncoder().encodeToString(mac.doFinal(parts[0].getBytes(StandardCharsets.UTF_8)));
            assertEquals(expected, parts[1]);

            props.defaultTenantId = 0;
            assertThrows(JavaReadonlyClient.JavaQueryError.class, () -> client.resolveTenantId(null));
        } finally {
            server.stop(0);
        }
    }
}
