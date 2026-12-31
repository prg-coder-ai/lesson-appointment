package com.reservation.agent.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** 企微家长答复出站 + 1C 双通道教务提醒（企微应用消息 + 8090 站内留痕）。 */
@Service
public class WecomOutboundService {
    private static final Logger log = LoggerFactory.getLogger(WecomOutboundService.class);

    private final AgentProperties props;
    private final StringRedisTemplate redis;
    private final JavaReadonlyClient client;
    private final SeatDirectoryService seats;
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

    public WecomOutboundService(AgentProperties props, StringRedisTemplate redis, JavaReadonlyClient client,
                                SeatDirectoryService seats) {
        this.props = props;
        this.redis = redis;
        this.client = client;
        this.seats = seats;
    }

    public String getAccessToken(String corpId, String secret, String agentId) {
        if (corpId == null || corpId.isEmpty() || secret == null || secret.isEmpty()) return null;
        String key = "agent:wecom:token:" + sha256(corpId + ":" + (agentId == null ? "" : agentId)).substring(0, 32);
        if (props.redisEnabled) {
            try {
                String cached = redis.opsForValue().get(key);
                if (cached != null && !cached.isEmpty()) return cached;
            } catch (Exception ignored) { }
        }
        String url = props.wecomApiBaseUrl.replaceAll("/+$", "") + "/cgi-bin/gettoken?corpid="
                + urlEncode(corpId) + "&corpsecret=" + urlEncode(secret);
        try {
            HttpResponse<String> resp = http.send(HttpRequest.newBuilder(URI.create(url))
                    .timeout(Duration.ofSeconds((long) Math.max(1, props.javaApiTimeout) * 1000)).GET().build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            JsonNode data = client.parse(resp.body());
            if (data == null || data.path("errcode").asInt(-1) != 0 || data.path("access_token").asText("").isEmpty()) {
                return null;
            }
            String token = data.path("access_token").asText();
            if (props.redisEnabled) {
                try {
                    redis.opsForValue().set(key, token, Duration.ofSeconds(Math.max(60, props.wecomTokenCacheTtl)));
                } catch (Exception ignored) { }
            }
            return token;
        } catch (Exception e) {
            return null;
        }
    }

    public String sendToUser(long tenantId, String externalUserid, String text,
                             String corpId, String agentId, String secret) {
        if (externalUserid == null || externalUserid.isEmpty() || text == null || text.isEmpty()) {
            return "skipped_config";
        }
        String cid = nonEmpty(corpId, props.corpId);
        String aid = nonEmpty(agentId, props.agentId);
        String sec = nonEmpty(secret, props.secret);
        String mode = props.wecomSendMode == null ? "app" : props.wecomSendMode.trim().toLowerCase();
        String token = getAccessToken(cid, sec, aid);
        if (token == null) return "skipped_config";
        String path;
        String body;
        if ("kf".equals(mode)) {
            path = "/cgi-bin/kf/send_msg";
            body = "{\"msgid\":\"" + UUID.randomUUID().toString().replace("-", "") + "\",\"touser\":"
                    + quote(externalUserid) + ",\"msgtype\":\"text\",\"text\":{\"content\":" + quote(text) + "}}";
        } else {
            if (!aid.matches("\\d+")) return "skipped_config";
            path = "/cgi-bin/message/send";
            body = "{\"touser\":" + quote(externalUserid) + ",\"msgtype\":\"text\",\"agentid\":"
                    + aid + ",\"text\":{\"content\":" + quote(text) + "},\"safe\":0}";
        }
        return postWecom(path, token, body);
    }

    public String sendAppMessage(String userids, String text, String corpId, String agentId, String secret) {
        if (agentId == null || !agentId.matches("\\d+")) return "skipped_config";
        String token = getAccessToken(corpId, secret, agentId);
        if (token == null) return "skipped_config";
        String body = "{\"touser\":" + quote(userids) + ",\"msgtype\":\"text\",\"agentid\":"
                + agentId + ",\"text\":{\"content\":" + quote(text) + "},\"safe\":0}";
        return postWecom("/cgi-bin/message/send", token, body);
    }

    public Map<String, String> notifyHandoffTicket(long tenantId, String ticketId, String reason,
                                                   String externalUserid) {
        return notifyHandoffTicket(tenantId, ticketId, reason, externalUserid, null, null, null);
    }

    /** 3B 多应用：通知优先用回调所属渠道的 (corp_id, agent_id, secret)，缺省回退全局配置。 */
    public Map<String, String> notifyHandoffTicket(long tenantId, String ticketId, String reason,
                                                   String externalUserid, String corpId,
                                                   String agentId, String secret) {
        Map<String, String> result = new LinkedHashMap<>();
        List<String> agents = resolveWecomSeatUserids(tenantId);
        String wecomStatus;
        if (!agents.isEmpty()) {
            String content = "【智能客服转人工】工单号：" + ticketId + "\n原因：" + safe(reason)
                    + "\n来源：" + safe(externalUserid) + "\n请登录管理端「智能客服」坐席台接管。";
            wecomStatus = sendAppMessage(String.join(",", agents), content,
                    nonEmpty(corpId, props.corpId), nonEmpty(agentId, props.agentId),
                    nonEmpty(secret, props.secret));
        } else {
            wecomStatus = "skipped_config";
        }
        String inboxStatus;
        try {
            inboxStatus = notifyInbox(tenantId, ticketId, reason);
        } catch (Exception e) {
            inboxStatus = "failed";
        }
        result.put("wecom", wecomStatus);
        result.put("inbox", inboxStatus);
        return result;
    }

    public String notifyInbox(long tenantId, String ticketId, String reason) {
        List<String> users = resolveInboxSeatUserids(tenantId);
        if (users.isEmpty() || props.messageCenterJwtSecret == null || props.messageCenterJwtSecret.isEmpty()) {
            return "skipped_config";
        }
        String token = signSystemJwt(tenantId, props.messageCenterJwtSecret, props.messageCenterJwtTtl);
        String title = "智能客服转人工工单 " + ticketId;
        String content = "工单 " + ticketId + " 待教务处理（原因：" + safe(reason) + "），请前往智能客服坐席台接管。";
        StringBuilder body = new StringBuilder("{\"title\":").append(quote(title))
                .append(",\"content\":").append(quote(content))
                .append(",\"priority\":\"MEDIUM\",\"recipientUserIds\":[");
        for (int i = 0; i < users.size(); i++) {
            if (i > 0) body.append(',');
            body.append(quote(users.get(i)));
        }
        body.append("],\"broadcast\":false,\"targetTenantId\":").append(tenantId).append('}');
        String url = props.messageCenterBaseUrl.replaceAll("/+$", "") + "/api/v1/messages/system";
        try {
            HttpResponse<String> resp = http.send(HttpRequest.newBuilder(URI.create(url))
                    .timeout(Duration.ofSeconds((long) Math.max(1, props.javaApiTimeout) * 1000))
                    .header("Authorization", "Bearer " + token)
                    .header("Content-Type", "application/json; charset=utf-8")
                    .POST(HttpRequest.BodyPublishers.ofString(body.toString(), StandardCharsets.UTF_8)).build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            JsonNode data = client.parse(resp.body());
            int code = data == null ? -1 : data.path("code").asInt(-1);
            return (resp.statusCode() == 200 && code == 200) ? "sent" : "failed";
        } catch (Exception e) {
            return "failed";
        }
    }

    private String postWecom(String path, String token, String body) {
        String url = props.wecomApiBaseUrl.replaceAll("/+$", "") + path + "?access_token=" + urlEncode(token);
        try {
            HttpResponse<String> resp = http.send(HttpRequest.newBuilder(URI.create(url))
                    .timeout(Duration.ofSeconds((long) Math.max(1, props.javaApiTimeout) * 1000))
                    .header("Content-Type", "application/json; charset=utf-8")
                    .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8)).build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            JsonNode data = client.parse(resp.body());
            return (resp.statusCode() == 200 && (data == null || data.path("errcode").asInt(-1) == 0))
                    ? "sent" : "failed";
        } catch (Exception e) {
            return "failed";
        }
    }

    /**
     * 企微应用消息坐席名单（1C 通道 A）：
     * 租户级显式配置 {@code WECOM_AGENT_USERIDS_BY_TENANT[tenantId]}（空值视为显式停用）
     * &gt; 全局显式配置 {@code WECOM_AGENT_USERIDS} &gt; **缺省：本租户全部管理员**（{@code account} 约定为企微 userid）。
     */
    public List<String> resolveWecomSeatUserids(long tenantId) {
        if (props.wecomAgentUseridsByTenant != null && !props.wecomAgentUseridsByTenant.trim().isEmpty()) {
            try {
                JsonNode map = client.parse(props.wecomAgentUseridsByTenant);
                if (map != null && map.has(String.valueOf(tenantId))) {
                    return split(map.path(String.valueOf(tenantId)).asText(""));
                }
            } catch (Exception ignored) { }
        }
        List<String> explicit = split(props.wecomAgentUserids);
        if (!explicit.isEmpty()) return explicit;
        List<String> admins = seats == null ? List.of() : seats.tenantAdminAccounts(tenantId);
        if (admins.isEmpty()) {
            log.warn("企微坐席提醒无接收人：未配置 WECOM_AGENT_USERIDS(_BY_TENANT) 且本租户无可用管理员 tenant={}", tenantId);
        }
        return admins;
    }

    /**
     * 站内留痕收件人（1C 通道 B）：显式配置 {@code MESSAGE_CENTER_INBOX_USERIDS} 优先；
     * 缺省为本租户全部管理员的 {@code user_id}。
     */
    public List<String> resolveInboxSeatUserids(long tenantId) {
        List<String> explicit = split(props.messageCenterInboxUserids);
        if (!explicit.isEmpty()) return explicit;
        return seats == null ? List.of() : seats.tenantAdminUserIds(tenantId);
    }

    public String signSystemJwt(long tenantId, String secret, int ttl) {
        try {
            String header = b64("{\"alg\":\"HS512\",\"typ\":\"JWT\"}".getBytes(StandardCharsets.UTF_8));
            long now = System.currentTimeMillis() / 1000L;
            String payload = b64(("{\"sub\":\"system\",\"role\":\"system\",\"tenantId\":" + tenantId
                    + ",\"type\":\"access\",\"iat\":" + now + ",\"exp\":" + (now + Math.max(60, ttl)) + "}")
                    .getBytes(StandardCharsets.UTF_8));
            String signingInput = header + "." + payload;
            Mac mac = Mac.getInstance("HmacSHA512");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA512"));
            return signingInput + "." + b64(mac.doFinal(signingInput.getBytes(StandardCharsets.US_ASCII)));
        } catch (Exception e) {
            throw new IllegalStateException("system JWT 签名失败", e);
        }
    }

    private static String b64(byte[] data) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(data);
    }
    private static String urlEncode(String s) {
        return URLEncoder.encode(s, StandardCharsets.UTF_8);
    }
    private static String quote(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < safe(s).length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' || c == '"') sb.append('\\').append(c);
            else if (c == '\n') sb.append("\\n");
            else if (c == '\r') sb.append("\\r");
            else if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
            else sb.append(c);
        }
        return sb.append('"').toString();
    }
    private static String safe(String s) { return s == null ? "" : s; }
    private static String nonEmpty(String a, String b) { return (a != null && !a.isEmpty()) ? a : safe(b); }
    private static List<String> split(String raw) {
        List<String> out = new ArrayList<>();
        if (raw == null) return out;
        for (String s : raw.split(",")) if (!s.trim().isEmpty()) out.add(s.trim());
        return out;
    }
    private static String sha256(String s) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            for (byte b : d) sb.append(String.format("%02x", b & 0xff));
            return sb.toString();
        } catch (Exception e) { throw new IllegalStateException(e); }
    }
}
