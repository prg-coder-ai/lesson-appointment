package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.security.AdminJwtService;
import com.reservation.agent.security.AdminJwtService.AdminAuthException;
import com.reservation.agent.security.AdminJwtService.AdminPrincipal;
import org.junit.jupiter.api.Test;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/** 管理端 HS512 JWT 鉴权：与现网 JwtUtil access token 契约兼容，拒绝算法混淆/过期/refresh。 */
class AdminJwtServiceTest {

    private static final String SECRET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-0123456789abcdefghijklmnopqrstuvwxyz";

    private AdminJwtService service(String secret) {
        AgentProperties props = new AgentProperties();
        props.adminJwtSecret = secret;
        return new AdminJwtService(props, new ObjectMapper());
    }

    private String sign(Map<String, Object> header, Map<String, Object> claims, String key) throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        String h = Base64.getUrlEncoder().withoutPadding().encodeToString(mapper.writeValueAsBytes(header));
        String p = Base64.getUrlEncoder().withoutPadding().encodeToString(mapper.writeValueAsBytes(claims));
        Mac mac = Mac.getInstance("HmacSHA512");
        mac.init(new SecretKeySpec(key.getBytes(StandardCharsets.UTF_8), "HmacSHA512"));
        String s = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(mac.doFinal((h + "." + p).getBytes(StandardCharsets.UTF_8)));
        return h + "." + p + "." + s;
    }

    private Map<String, Object> claims(String role, Long tenantId, long exp, String type) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("sub", "u-100");
        m.put("role", role);
        m.put("tenantId", tenantId);
        m.put("type", type);
        m.put("exp", exp);
        return m;
    }

    private Map<String, Object> hs512() {
        return Map.of("alg", "HS512", "typ", "JWT");
    }

    @Test
    void parsesPlatformAndTenantAdminAndRejectsStudent() throws Exception {
        long exp = System.currentTimeMillis() / 1000L + 600;
        AdminJwtService svc = service(SECRET);
        String token = sign(hs512(), claims("platform_admin", 7L, exp, "access"), SECRET);

        AdminPrincipal platform = svc.requireAdmin("Bearer " + token);
        assertEquals("u-100", platform.userId());
        assertEquals(7L, platform.tenantId());
        assertTrue(platform.isPlatformAdmin());
        assertTrue(platform.isAdmin());

        String tenantAdmin = sign(hs512(), claims("admin", 3L, exp, "access"), SECRET);
        AdminPrincipal p2 = svc.requireAdmin(tenantAdmin);
        assertFalse(p2.isPlatformAdmin());
        assertTrue(p2.isAdmin());

        String student = sign(hs512(), claims("student", 3L, exp, "access"), SECRET);
        assertEquals(403, assertThrows(AdminAuthException.class, () -> svc.requireAdmin(student)).getCode());
        assertNotNull(svc.parse(student)); // /config 对 ALL_ROLES 开放
    }

    @Test
    void rejectsExpiredRefreshWrongAlgAndTamperedSignature() throws Exception {
        long future = System.currentTimeMillis() / 1000L + 600;
        AdminJwtService svc = service(SECRET);
        String expired = sign(hs512(), claims("admin", 1L, 1L, "access"), SECRET);
        String refresh = sign(hs512(), claims("admin", 1L, future, "refresh"), SECRET);
        String none = sign(Map.of("alg", "none", "typ", "JWT"), claims("admin", 1L, future, "access"), SECRET);
        String hs256 = sign(Map.of("alg", "HS256", "typ", "JWT"), claims("admin", 1L, future, "access"), SECRET);
        String valid = sign(hs512(), claims("admin", 1L, future, "access"), SECRET);
        String tampered = valid.substring(0, valid.length() - 2) + (valid.endsWith("AA") ? "BB" : "AA");

        assertEquals(401, assertThrows(AdminAuthException.class, () -> svc.parse(expired)).getCode());
        assertEquals(401, assertThrows(AdminAuthException.class, () -> svc.parse(refresh)).getCode());
        assertEquals(401, assertThrows(AdminAuthException.class, () -> svc.parse(none)).getCode());
        assertEquals(401, assertThrows(AdminAuthException.class, () -> svc.parse(hs256)).getCode());
        assertEquals(401, assertThrows(AdminAuthException.class, () -> svc.parse(tampered)).getCode());
        assertEquals(401, assertThrows(AdminAuthException.class, () -> svc.parse(null)).getCode());
    }

    @Test
    void failsClosedWhenSecretMissingOrTooShort() throws Exception {
        String token = sign(hs512(), claims("admin", 1L, System.currentTimeMillis() / 1000L + 600, "access"), SECRET);
        assertEquals(401, assertThrows(AdminAuthException.class, () -> service("").parse(token)).getCode());
        assertEquals(401, assertThrows(AdminAuthException.class, () -> service("short-secret").parse(token)).getCode());
    }
}
