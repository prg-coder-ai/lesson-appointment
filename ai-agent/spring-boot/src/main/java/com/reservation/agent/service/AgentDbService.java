package com.reservation.agent.service;

import com.reservation.agent.config.AgentProperties;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Agent 自有库 agent_center 读写；与业务库 lesson_appointment 物理隔离。 */
@Service
public class AgentDbService {
    private final AgentProperties props;
    private final JdbcTemplate jdbc;
    private final SecureRandom random = new SecureRandom();

    public AgentDbService(AgentProperties props) {
        this.props = props;
        if (props.agentDbEnabled) {
            // characterEncoding 需要 Java 字符集名（UTF-8），传 MySQL 名 utf8mb4 会被驱动拒绝
            String javaCharset = "utf8mb4".equalsIgnoreCase(props.agentDbCharset)
                    || "utf8".equalsIgnoreCase(props.agentDbCharset) ? "UTF-8" : props.agentDbCharset;
            String url = "jdbc:mysql://" + props.agentDbHost + ":" + props.agentDbPort + "/" + props.agentDbName
                    + "?useUnicode=true&characterEncoding=" + javaCharset
                    + "&useSSL=false&allowPublicKeyRetrieval=true";
            DriverManagerDataSource ds = new DriverManagerDataSource(url, props.agentDbUser, props.agentDbPassword);
            ds.setDriverClassName("com.mysql.cj.jdbc.Driver");
            this.jdbc = new JdbcTemplate(ds);
        } else {
            this.jdbc = null;
        }
    }

    public boolean isEnabled() { return jdbc != null; }

    private JdbcTemplate require() {
        if (jdbc == null) throw new IllegalStateException("Agent 自有库未启用（agent_db_enabled=false）");
        return jdbc;
    }

    /** 供管理端运营服务共用同一 agent_center 连接池，避免重复建池。 */
    public JdbcTemplate jdbc() {
        return require();
    }

    public String createTicket(long tenantId, String intent, String reason,
                               String contextJson, String externalUserid) {
        String ticketId = "T" + LocalDate.now().format(DateTimeFormatter.BASIC_ISO_DATE)
                + hex(randomBytes(4)).toUpperCase();
        require().update("INSERT INTO handoff_ticket "
                        + "(ticket_id, tenant_id, external_userid, intent, reason, context_json) "
                        + "VALUES (?, ?, ?, ?, ?, ?)",
                ticketId, tenantId, externalUserid, safe(intent), safe(reason).substring(0, Math.min(255, safe(reason).length())),
                contextJson);
        return ticketId;
    }

    public long logMessage(long tenantId, String msgId, String direction, String content,
                           String channel, String externalUserid, String replyStatus, Integer latencyMs) {
        if (msgId == null || msgId.isEmpty()) return 0;
        String hash = sha256(content == null ? "" : content);
        require().update("INSERT IGNORE INTO message_log "
                        + "(tenant_id, msg_id, channel, external_userid, direction, content_hash, "
                        + " reply_status, latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                tenantId, msgId.substring(0, Math.min(128, msgId.length())),
                channel == null ? "wecom_group" : channel, externalUserid, direction, hash,
                replyStatus == null ? "" : replyStatus, latencyMs);
        List<Long> ids = require().queryForList(
                "SELECT log_id FROM message_log WHERE tenant_id=? AND msg_id=? AND direction=? LIMIT 1",
                Long.class, tenantId, msgId.substring(0, Math.min(128, msgId.length())), direction);
        return ids.isEmpty() ? 0L : ids.get(0);
    }

    public int updateTicketNotifyStatus(long tenantId, String ticketId, String wecomStatus, String inboxStatus) {
        return require().update("UPDATE handoff_ticket SET notify_wecom_status=?, notify_inbox_status=? "
                        + "WHERE ticket_id=? AND tenant_id=?",
                clip(wecomStatus == null ? "failed" : wecomStatus, 16),
                clip(inboxStatus == null ? "failed" : inboxStatus, 16), ticketId, tenantId);
    }

    /** 兼容旧调用：仅按 external_userid 解析已核对生效的子女。 */
    public List<Map<String, String>> listActiveChildren(long tenantId, String externalUserid) {
        return listActiveChildren(tenantId, externalUserid, null, null);
    }

    /**
     * 2C 三字段身份匹配（与 Python binding.list_active_children 对齐）：
     * external_userid / wx_unionid / wx_openid 任一命中即可，严格限定租户 + verified=1 + active。
     */
    public List<Map<String, String>> listActiveChildren(long tenantId, String externalUserid,
                                                        String unionid, String openid) {
        if (!isEnabled()) return List.of();
        List<String> clauses = new ArrayList<>();
        List<Object> args = new ArrayList<>();
        args.add(tenantId);
        if (hasText(externalUserid)) {
            clauses.add("external_userid = ?");
            args.add(externalUserid.trim());
        }
        if (hasText(unionid)) {
            clauses.add("wx_unionid = ?");
            args.add(unionid.trim());
        }
        if (hasText(openid)) {
            clauses.add("wx_openid = ?");
            args.add(openid.trim());
        }
        if (clauses.isEmpty()) return List.of();
        String sql = "SELECT student_id, student_name FROM parent_binding "
                + "WHERE tenant_id=? AND verified=1 AND status='active' AND ("
                + String.join(" OR ", clauses) + ") ORDER BY created_at";
        try {
            return require().query(sql, (rs, rowNum) -> {
                Map<String, String> item = new LinkedHashMap<>();
                item.put("student_id", rs.getString("student_id"));
                item.put("name", rs.getString("student_name"));
                return item;
            }, args.toArray());
        } catch (Exception e) {
            return List.of();
        }
    }

    private static boolean hasText(String value) {
        return value != null && !value.isBlank();
    }

    public void insertMessageContent(long tenantId, long logId, String contentCipher) {
        require().update("INSERT INTO message_content (tenant_id, log_id, content_cipher) VALUES (?, ?, ?)",
                tenantId, logId, contentCipher);
    }

    public List<Long> distinctContentTenants() {
        return require().queryForList("SELECT DISTINCT tenant_id FROM message_content", Long.class);
    }

    public int deleteExpiredContent(long tenantId, String cutoff) {
        return require().update("DELETE FROM message_content WHERE tenant_id=? AND created_at<?", tenantId, cutoff);
    }

    private static String safe(String s) { return s == null ? "" : s; }
    private static String clip(String s, int max) { return s.substring(0, Math.min(max, s.length())); }
    private static String sha256(String s) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8));
            return hex(d);
        } catch (Exception e) { throw new IllegalStateException(e); }
    }
    private static String hex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) sb.append(String.format("%02x", b & 0xff));
        return sb.toString();
    }
    private byte[] randomBytes(int n) {
        byte[] out = new byte[n];
        random.nextBytes(out);
        return out;
    }
}
