package com.reservation.agent.security;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.config.AgentProperties;
import org.springframework.stereotype.Service;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;

/**
 * 管理端运营 API 的 JWT 鉴权（与现网 api/utils/JwtUtil.java 的 access token 契约一致）。
 *
 * <p>零第三方依赖实现 HS512 验签：
 * <ul>
 *   <li>算法白名单仅 {@code HS512}，显式拒绝 {@code none} 及算法混淆；</li>
 *   <li>{@code MessageDigest.isEqual} 恒定时间比较签名；</li>
 *   <li>{@code exp} 必须存在且未过期；{@code type} 必须为 {@code access}（或老 token 缺失）；</li>
 *   <li>密钥从 {@code ADMIN_JWT_SECRET} 注入，至少 64 字节，未配置时 fail-closed；</li>
 *   <li>角色常量与现网 {@code RoleConst} 一致：{@code admin}（租户管理员）、
 *       {@code platform_admin}（平台管理员）、{@code student} / {@code teacher}（普通角色）。</li>
 * </ul>
 */
@Service
public class AdminJwtService {

    public static final String ROLE_ADMIN = "admin";
    public static final String ROLE_PLATFORM_ADMIN = "platform_admin";
    private static final String ALG = "HS512";

    /** 鉴权失败（401 未登录 / 403 无权限），由 Controller 映射为 Result.fail。 */
    public static class AdminAuthException extends RuntimeException {
        private final int code;

        public AdminAuthException(int code, String message) {
            super(message);
            this.code = code;
        }

        public int getCode() {
            return code;
        }
    }

    public record AdminPrincipal(String userId, String role, Long tenantId) {
        public boolean isPlatformAdmin() {
            return ROLE_PLATFORM_ADMIN.equals(role);
        }

        public boolean isAdmin() {
            return ROLE_ADMIN.equals(role) || isPlatformAdmin();
        }
    }

    private final AgentProperties props;
    private final ObjectMapper mapper;

    public AdminJwtService(AgentProperties props, ObjectMapper mapper) {
        this.props = props;
        this.mapper = mapper;
    }

    public AdminPrincipal parse(String token) {
        String secret = props.adminJwtSecret == null ? "" : props.adminJwtSecret.trim();
        if (secret.getBytes(StandardCharsets.UTF_8).length < 64) {
            throw new AdminAuthException(401, "管理端 JWT 密钥未配置或长度不足（ADMIN_JWT_SECRET 至少 64 字节）");
        }
        if (token == null || token.isBlank()) {
            throw new AdminAuthException(401, "缺少 Authorization 请求头");
        }
        String raw = token.startsWith("Bearer ") ? token.substring(7).trim() : token.trim();
        String[] parts = raw.split("\\.", -1);
        if (parts.length != 3) {
            throw new AdminAuthException(401, "Token 格式非法");
        }
        try {
            JsonNode header = mapper.readTree(Base64.getUrlDecoder().decode(parts[0]));
            if (header == null || !ALG.equals(header.path("alg").asText(""))) {
                throw new AdminAuthException(401, "Token 签名算法不允许");
            }
            byte[] key = secret.getBytes(StandardCharsets.UTF_8);
            Mac mac = Mac.getInstance("HmacSHA512");
            mac.init(new SecretKeySpec(key, "HmacSHA512"));
            byte[] expected = mac.doFinal((parts[0] + "." + parts[1]).getBytes(StandardCharsets.UTF_8));
            byte[] actual = Base64.getUrlDecoder().decode(parts[2]);
            if (!MessageDigest.isEqual(expected, actual)) {
                throw new AdminAuthException(401, "Token 签名校验失败");
            }
            JsonNode claims = mapper.readTree(Base64.getUrlDecoder().decode(parts[1]));
            if (claims == null || !claims.hasNonNull("exp")) {
                throw new AdminAuthException(401, "Token 缺少过期时间");
            }
            long exp = claims.path("exp").asLong(0L);
            if (exp <= System.currentTimeMillis() / 1000L) {
                throw new AdminAuthException(401, "Token 已过期");
            }
            String type = claims.path("type").asText("");
            if (!type.isEmpty() && !"access".equals(type)) {
                throw new AdminAuthException(401, "仅允许 access token 访问管理端");
            }
            String userId = claims.path("sub").asText("");
            String role = claims.path("role").asText("");
            Long tenantId = claims.hasNonNull("tenantId") ? claims.path("tenantId").asLong() : null;
            if (userId.isEmpty() || role.isEmpty()) {
                throw new AdminAuthException(401, "Token 缺少身份声明");
            }
            return new AdminPrincipal(userId, role, tenantId);
        } catch (AdminAuthException e) {
            throw e;
        } catch (Exception e) {
            throw new AdminAuthException(401, "Token 解析失败，请重新登录");
        }
    }

    public AdminPrincipal requireAdmin(String token) {
        AdminPrincipal principal = parse(token);
        if (!principal.isAdmin()) {
            throw new AdminAuthException(403, "您无权限执行该操作");
        }
        return principal;
    }
}
