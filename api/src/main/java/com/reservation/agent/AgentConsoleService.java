package com.reservation.agent;

import com.reservation.agent.AgentAdminDTO.*;
import com.reservation.utils.CryptoUtil;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Service;

import javax.sql.DataSource;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;

/**
 * 智能客服 Agent 管理端服务（WP3）。
 *
 * <p>两张库显式分工：
 * <ul>
 *   <li>{@code lesson_appointment}（主库）：仅读写平台级 {@code sys_tenant_agent_config}
 *       与读取 {@code sys_system_config}，不经过租户插件拼条件；</li>
 *   <li>{@code agent_center}（独立 JdbcTemplate）：读写 {@code parent_binding} /
 *       {@code binding_audit} / {@code handoff_ticket} / {@code message_log}。</li>
 * </ul>
 *
 * <p>租户边界：租户管理员强制锁定当前登录租户（传其它 tenant_id 即 403）；
 * 平台管理员可跨租户查看/维护，须显式传目标 tenant_id 或查看全部。
 * 所有 SQL 参数化绑定，出参经 {@link AgentAdminDTO} 白名单，绝不外泄凭据与原文。
 */
@Service
public class AgentConsoleService {

    private final JdbcTemplate mainJdbc;
    private final JdbcTemplate agentJdbc;
    private final CryptoUtil cryptoUtil;
    private final AgentReadonlyService readonlyService;
    private final StringRedisTemplate redisTemplate;

    public AgentConsoleService(DataSource dataSource,
                               @Qualifier("agentJdbcTemplate") JdbcTemplate agentJdbc,
                               CryptoUtil cryptoUtil,
                               AgentReadonlyService readonlyService,
                               StringRedisTemplate redisTemplate) {
        this.mainJdbc = new JdbcTemplate(dataSource);
        this.agentJdbc = agentJdbc;
        this.cryptoUtil = cryptoUtil;
        this.readonlyService = readonlyService;
        this.redisTemplate = redisTemplate;
    }

    // ================================================================== 显隐配置

    /** 菜单显隐唯一判据：enabled 与 sys_tenant_agent_config.enabled 同源。 */
    public AgentConfigView getConfig(Long tenantId) {
        if (tenantId == null || tenantId <= 0) {
            return new AgentConfigView(false, "Asia/Shanghai", null, 0);
        }
        Boolean enabled = mainJdbc.queryForObject(
                "SELECT MAX(enabled) FROM sys_tenant_agent_config WHERE tenant_id = ? AND status = 'active'",
                Boolean.class, tenantId);
        Integer channelCount = mainJdbc.queryForObject(
                "SELECT COUNT(*) FROM sys_tenant_agent_config WHERE tenant_id = ? AND status = 'active'",
                Integer.class, tenantId);
        List<String[]> meta = mainJdbc.query(
                "SELECT time_zone, message_retention_days FROM sys_tenant_agent_config " +
                        "WHERE tenant_id = ? AND status = 'active' " +
                        "ORDER BY enabled DESC, config_id ASC LIMIT 1",
                (rs, i) -> new String[]{rs.getString(1), rs.getString(2)}, tenantId);
        String zone = meta.isEmpty() || meta.get(0)[0] == null ? "Asia/Shanghai" : meta.get(0)[0];
        Integer retention = meta.isEmpty() || meta.get(0)[1] == null ? null : Integer.valueOf(meta.get(0)[1]);
        return new AgentConfigView(Boolean.TRUE.equals(enabled), zone, retention,
                channelCount == null ? 0 : channelCount);
    }

    // ================================================================== 渠道配置（3B）

    public List<ChannelView> listChannels(Long tokenTenantId, boolean platformAdmin, Long filterTenantId) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        String sql = "SELECT config_id, tenant_id, channel_type, corp_id, agent_id, time_zone, " +
                "status, enabled, message_retention_days, token, encoding_aes_key, created_at " +
                "FROM sys_tenant_agent_config WHERE " + scopeWhere(scope, "tenant_id") +
                " ORDER BY tenant_id, config_id LIMIT 200";
        java.util.List<Object> args = scopeArgs(scope);
        return mainJdbc.query(sql, (rs, i) -> new ChannelView(
                rs.getLong("config_id"), rs.getLong("tenant_id"), rs.getString("channel_type"),
                rs.getString("corp_id"), rs.getString("agent_id"), rs.getString("time_zone"),
                rs.getString("status"), rs.getInt("enabled") == 1,
                nullableInt(rs, "message_retention_days"),
                notBlank(rs.getString("token")) && notBlank(rs.getString("encoding_aes_key")),
                toLocalDateTime(rs.getTimestamp("created_at"))), args.toArray());
    }

    public boolean saveChannel(ChannelSaveRequest req, Long tokenTenantId, boolean platformAdmin) {
        if (req == null || !notBlank(req.corpId()) || !notBlank(req.agentId())
                || !notBlank(req.channelType()) || !notBlank(req.token()) || !notBlank(req.encodingAesKey())) {
            throw new AgentAdminException(400, "corp_id / agent_id / channel_type / token / encoding_aes_key 必填");
        }
        if (!"wecom_group".equals(req.channelType()) && !"wecom_kf".equals(req.channelType())) {
            throw new AgentAdminException(400, "channel_type 仅支持 wecom_group / wecom_kf");
        }
        Long tenantId = resolveWriteTenant(req.tenantId(), tokenTenantId, platformAdmin);
        String status = notBlank(req.status()) ? req.status() : "active";
        if (!"active".equals(status) && !"disabled".equals(status)) {
            throw new AgentAdminException(400, "status 仅支持 active / disabled");
        }
        int enabled = Boolean.TRUE.equals(req.enabled()) ? 1 : 0;
        String zone = notBlank(req.timeZone()) ? req.timeZone().trim() : "Asia/Shanghai";
        String encToken = cryptoUtil.encrypt(req.token().trim());
        String encAesKey = cryptoUtil.encrypt(req.encodingAesKey().trim());
        try {
            if (req.configId() != null && req.configId() > 0) {
                int rows = mainJdbc.update(
                        "UPDATE sys_tenant_agent_config SET channel_type = ?, corp_id = ?, agent_id = ?, " +
                                "token = ?, encoding_aes_key = ?, time_zone = ?, status = ?, enabled = ?, " +
                                "message_retention_days = ? WHERE config_id = ? AND tenant_id = ?",
                        req.channelType().trim(), req.corpId().trim(), req.agentId().trim(),
                        encToken, encAesKey, zone, status, enabled, req.messageRetentionDays(),
                        req.configId(), tenantId);
                if (rows == 0) throw new AgentAdminException(404, "渠道配置不存在或不属于当前租户");
            } else {
                mainJdbc.update(
                        "INSERT INTO sys_tenant_agent_config " +
                                "(tenant_id, channel_type, corp_id, agent_id, token, encoding_aes_key, " +
                                "time_zone, status, enabled, message_retention_days) " +
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        tenantId, req.channelType().trim(), req.corpId().trim(), req.agentId().trim(),
                        encToken, encAesKey, zone, status, enabled, req.messageRetentionDays());
            }
        } catch (DataIntegrityViolationException e) {
            throw new AgentAdminException(409, "同一 (corp_id, agent_id) 已存在渠道配置");
        }
        evictDictCache(tenantId);
        return true;
    }

    public boolean updateConfig(ConfigUpdateRequest req, Long tokenTenantId, boolean platformAdmin) {
        if (req == null) throw new AgentAdminException(400, "请求体不能为空");
        Long tenantId = resolveWriteTenant(req.tenantId(), tokenTenantId, platformAdmin);
        if (req.enabled() == null && !notBlank(req.timeZone()) && req.messageRetentionDays() == null) {
            throw new AgentAdminException(400, "至少需要提交 enabled / time_zone / message_retention_days 之一");
        }
        if (req.messageRetentionDays() != null && req.messageRetentionDays() < 1) {
            throw new AgentAdminException(400, "message_retention_days 必须为正整数");
        }
        StringBuilder sql = new StringBuilder("UPDATE sys_tenant_agent_config SET ");
        java.util.List<Object> args = new java.util.ArrayList<>();
        if (req.enabled() != null) {
            sql.append("enabled = ?, ");
            args.add(req.enabled() ? 1 : 0);
        }
        if (notBlank(req.timeZone())) {
            sql.append("time_zone = ?, ");
            args.add(req.timeZone().trim());
        }
        if (req.messageRetentionDays() != null) {
            sql.append("message_retention_days = ?, ");
            args.add(req.messageRetentionDays());
        }
        sql.setLength(sql.length() - 2);
        sql.append(" WHERE tenant_id = ?");
        args.add(tenantId);
        int rows = mainJdbc.update(sql.toString(), args.toArray());
        if (rows == 0) throw new AgentAdminException(404, "该租户尚未配置智能客服渠道");
        evictDictCache(tenantId);
        return true;
    }

    // ================================================================== 会话 / 工单

    public List<ConversationView> listConversations(Long tokenTenantId, boolean platformAdmin,
                                                    Long filterTenantId, String externalUserid) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        StringBuilder sql = new StringBuilder(
                "SELECT tenant_id, external_userid, channel, msg_id, intent, reply_status, created_at " +
                        "FROM message_log WHERE " + scopeWhere(scope, "tenant_id"));
        java.util.List<Object> args = new java.util.ArrayList<>(scopeArgs(scope));
        if (notBlank(externalUserid)) {
            sql.append(" AND external_userid = ?");
            args.add(externalUserid.trim());
        }
        sql.append(" ORDER BY created_at DESC, log_id DESC LIMIT 500");
        // 在 Java 侧按会话聚合，lastIntent / lastReplyStatus 严格取最新一条，不用 MAX 近似
        java.util.Map<String, ConversationView> grouped = new java.util.LinkedHashMap<>();
        agentJdbc.query(sql.toString(), rs -> {
            String tenant = String.valueOf(rs.getLong("tenant_id"));
            String ext = rs.getString("external_userid") == null ? "" : rs.getString("external_userid");
            String channel = rs.getString("channel");
            String key = tenant + "|" + ext + "|" + channel;
            ConversationView cur = grouped.get(key);
            LocalDateTime at = toLocalDateTime(rs.getTimestamp("created_at"));
            if (cur == null) {
                grouped.put(key, new ConversationView(rs.getLong("tenant_id"), rs.getString("external_userid"),
                        channel, 1, rs.getString("intent"), rs.getString("reply_status"), at));
            } else {
                grouped.put(key, new ConversationView(cur.tenantId(), cur.externalUserid(), cur.channel(),
                        cur.msgCount() + 1, cur.lastIntent(), cur.lastReplyStatus(), cur.lastAt()));
            }
        }, args.toArray());
        return grouped.values().stream().limit(100).toList();
    }

    public List<TicketView> listTickets(Long tokenTenantId, boolean platformAdmin,
                                        Long filterTenantId, String status) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        StringBuilder sql = new StringBuilder(
                "SELECT ticket_id, tenant_id, external_userid, student_id, intent, reason, status, " +
                        "assignee, notify_wecom_status, notify_inbox_status, created_at, closed_at " +
                        "FROM handoff_ticket WHERE " + scopeWhere(scope, "tenant_id"));
        java.util.List<Object> args = new java.util.ArrayList<>(scopeArgs(scope));
        if (notBlank(status)) {
            sql.append(" AND status = ?");
            args.add(status.trim());
        }
        sql.append(" ORDER BY created_at DESC LIMIT 100");
        return agentJdbc.query(sql.toString(), TICKET_ROW_MAPPER, args.toArray());
    }

    public boolean takeoverTicket(String ticketId, String assignee, Long tokenTenantId, boolean platformAdmin) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, null);
        String who = notBlank(assignee) ? assignee.trim() : String.valueOf(tokenTenantId);
        int rows = agentJdbc.update(
                "UPDATE handoff_ticket SET status = 'processing', assignee = ? " +
                        "WHERE ticket_id = ? AND " + scopeWhere(scope, "tenant_id") + " AND status <> 'closed'",
                prependArgs(who, ticketId, scope));
        if (rows == 0) throw new AgentAdminException(404, "工单不存在、已关闭或无权操作");
        return true;
    }

    public boolean replyTicket(String ticketId, String content, Long tokenTenantId, boolean platformAdmin) {
        if (!notBlank(content)) throw new AgentAdminException(400, "回复内容不能为空");
        TicketView ticket = requireTicket(ticketId, tokenTenantId, platformAdmin);
        // 只写脱敏摘要与哈希，不把坐席原文写入无加密保护的表；实际消息发送由 Agent 出站器完成
        String msgId = ticket.ticketId() + ":" + UUID.randomUUID();
        agentJdbc.update(
                "INSERT INTO message_log (tenant_id, msg_id, channel, external_userid, direction, " +
                        "content_hash, intent, reply_status) VALUES (?, ?, 'wecom_group', ?, 'outbound', ?, ?, 'handoff')",
                ticket.tenantId(), msgId, ticket.externalUserid(), sha256Hex(content), "agent_human_reply");
        return true;
    }

    public boolean closeTicket(String ticketId, Long tokenTenantId, boolean platformAdmin) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, null);
        int rows = agentJdbc.update(
                "UPDATE handoff_ticket SET status = 'closed', closed_at = NOW() " +
                        "WHERE ticket_id = ? AND " + scopeWhere(scope, "tenant_id"),
                scopeArgsWithFirst(ticketId, scope));
        if (rows == 0) throw new AgentAdminException(404, "工单不存在或无权操作");
        return true;
    }

    private TicketView requireTicket(String ticketId, Long tokenTenantId, boolean platformAdmin) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, null);
        String sql = "SELECT ticket_id, tenant_id, external_userid, student_id, intent, reason, status, " +
                "assignee, notify_wecom_status, notify_inbox_status, created_at, closed_at " +
                "FROM handoff_ticket WHERE ticket_id = ? AND " + scopeWhere(scope, "tenant_id") + " LIMIT 1";
        List<TicketView> rows = agentJdbc.query(sql, TICKET_ROW_MAPPER, scopeArgsWithFirst(ticketId, scope));
        if (rows.isEmpty()) throw new AgentAdminException(404, "工单不存在或无权操作");
        return rows.get(0);
    }

    // ================================================================== 绑定审核（2C）

    public List<BindingView> listBindings(Long tokenTenantId, boolean platformAdmin,
                                          Long filterTenantId, String status) {
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        StringBuilder sql = new StringBuilder(
                "SELECT binding_id, tenant_id, external_userid, wx_openid, wx_unionid, student_id, " +
                        "student_name, verified, bind_source, status, created_at " +
                        "FROM parent_binding WHERE " + scopeWhere(scope, "tenant_id"));
        java.util.List<Object> args = new java.util.ArrayList<>(scopeArgs(scope));
        if (notBlank(status)) {
            sql.append(" AND status = ?");
            args.add(status.trim());
        }
        sql.append(" ORDER BY created_at DESC LIMIT 200");
        return agentJdbc.query(sql.toString(), (rs, i) -> new BindingView(
                rs.getLong("binding_id"), rs.getLong("tenant_id"), rs.getString("external_userid"),
                rs.getString("wx_openid"), rs.getString("wx_unionid"), rs.getString("student_id"),
                rs.getString("student_name"), rs.getInt("verified") == 1, rs.getString("bind_source"),
                rs.getString("status"), toLocalDateTime(rs.getTimestamp("created_at"))), args.toArray());
    }

    /**
     * 2C 人工审核：approve 必须先经现网业务库手机号归属核对（verifyGuardian），
     * 不匹配绝不置 verified=1；所有动作写 binding_audit 留痕。
     */
    public BindingAuditResult auditBinding(BindingAuditRequest req, Long tokenTenantId,
                                           boolean platformAdmin, String reviewer) {
        if (req == null || req.bindingId() == null || !notBlank(req.action())) {
            throw new AgentAdminException(400, "binding_id / action 必填");
        }
        String action = req.action().trim();
        if (!List.of("approve", "reject", "rebind", "unbind").contains(action)) {
            throw new AgentAdminException(400, "action 仅支持 approve / reject / rebind / unbind");
        }
        Long scope = resolveScope(tokenTenantId, platformAdmin, null);
        List<BindingRow> found = agentJdbc.query(
                "SELECT binding_id, tenant_id, external_userid, student_id, guardian_phone, status " +
                        "FROM parent_binding WHERE binding_id = ? AND " + scopeWhere(scope, "tenant_id") + " LIMIT 1",
                (rs, i) -> new BindingRow(rs.getLong("binding_id"), rs.getLong("tenant_id"),
                        rs.getString("external_userid"), rs.getString("student_id"),
                        rs.getString("guardian_phone"), rs.getString("status")),
                scopeArgsWithFirst(req.bindingId(), scope));
        if (found.isEmpty()) throw new AgentAdminException(404, "绑定记录不存在或无权审核");
        BindingRow row = found.get(0);

        boolean phoneMatched = false;
        String targetStudent = notBlank(req.studentId()) ? req.studentId().trim() : row.studentId();
        if ("approve".equals(action) || "rebind".equals(action)) {
            if (!notBlank(row.guardianPhone())) {
                throw new AgentAdminException(400, "该绑定缺少监护人手机号，需教务线下核验后重新提交");
            }
            AgentQueryDTO.QueryRequest verifyReq = new AgentQueryDTO.QueryRequest();
            verifyReq.setTenantId(row.tenantId());
            verifyReq.setStudentId(targetStudent);
            verifyReq.setPhoneHmac(CryptoUtil.extractIndex(row.guardianPhone()));
            phoneMatched = readonlyService.verifyGuardian(verifyReq).matched();
            if (!phoneMatched) {
                writeBindingAudit(row, "reject", reviewer, 0,
                        notBlank(req.reason()) ? req.reason() : "手机号归属核对不通过（自动驳回）");
                return new BindingAuditResult(false, false, "手机号与业务库学生记录不匹配，已自动驳回并留痕");
            }
        }

        int rows;
        if ("approve".equals(action) || "rebind".equals(action)) {
            rows = agentJdbc.update(
                    "UPDATE parent_binding SET student_id = ?, verified = 1, bind_source = 'admin_audit', " +
                            "status = 'active' WHERE binding_id = ? AND tenant_id = ?",
                    targetStudent, row.bindingId(), row.tenantId());
        } else if ("reject".equals(action)) {
            rows = agentJdbc.update(
                    "UPDATE parent_binding SET verified = 0, status = 'unbound' " +
                            "WHERE binding_id = ? AND tenant_id = ?", row.bindingId(), row.tenantId());
        } else {
            rows = agentJdbc.update(
                    "UPDATE parent_binding SET verified = 0, status = 'unbound' " +
                            "WHERE binding_id = ? AND tenant_id = ?", row.bindingId(), row.tenantId());
        }
        if (rows == 0) throw new AgentAdminException(404, "绑定记录更新失败");
        writeBindingAudit(row, action, reviewer,
                ("approve".equals(action) || "rebind".equals(action)) ? 1 :
                        (req.phoneMatch() == null ? null : (req.phoneMatch() ? 1 : 0)),
                req.reason());
        return new BindingAuditResult(true, phoneMatched, "审核完成：" + action);
    }

    private void writeBindingAudit(BindingRow row, String action, String reviewer,
                                   Integer phoneMatch, String reason) {
        agentJdbc.update(
                "INSERT INTO binding_audit (tenant_id, binding_id, student_id, external_userid, " +
                        "action, reviewer, phone_match, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                row.tenantId(), row.bindingId(), row.studentId(), row.externalUserid(),
                action, reviewer == null ? "" : reviewer, phoneMatch,
                reason == null ? "" : reason);
    }

    // ================================================================== helpers

    private void evictDictCache(Long tenantId) {
        try {
            redisTemplate.delete("agent:dict:" + tenantId);
        } catch (Exception ignore) {
            // 缓存失效失败不影响配置落库；TTL 5min 兜底
        }
    }

    private static String scopeWhere(Long scope, String column) {
        return scope == null ? "tenant_id > 0" : column + " = ?";
    }

    private static List<Object> scopeArgs(Long scope) {
        return scope == null ? List.of() : List.of(scope);
    }

    private static Object[] scopeArgsWithFirst(Object first, Long scope) {
        return scope == null ? new Object[]{first} : new Object[]{first, scope};
    }

    private static Object[] prependArgs(Object first, Object second, Long scope) {
        return scope == null ? new Object[]{first, second} : new Object[]{first, second, scope};
    }

    private static Long resolveScope(Long tokenTenantId, boolean platformAdmin, Long requested) {
        if (platformAdmin) {
            return requested != null && requested > 0 ? requested : null;
        }
        if (requested != null && !requested.equals(tokenTenantId)) {
            throw new AgentAdminException(403, "租户管理员只能访问本租户数据");
        }
        if (tokenTenantId == null || tokenTenantId <= 0) {
            throw new AgentAdminException(403, "登录态缺少有效租户");
        }
        return tokenTenantId;
    }

    private static Long resolveWriteTenant(Long requested, Long tokenTenantId, boolean platformAdmin) {
        if (!platformAdmin) {
            if (requested != null && !requested.equals(tokenTenantId)) {
                throw new AgentAdminException(403, "租户管理员只能维护本租户配置");
            }
            return tokenTenantId;
        }
        return requested != null && requested > 0 ? requested : tokenTenantId;
    }

    private static boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }

    private static Integer nullableInt(ResultSet rs, String col) throws SQLException {
        int v = rs.getInt(col);
        return rs.wasNull() ? null : v;
    }

    private static LocalDateTime toLocalDateTime(Timestamp ts) {
        return ts == null ? null : ts.toLocalDateTime();
    }

    private static String sha256Hex(String text) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (byte b : digest) {
                sb.append(Character.forDigit((b >> 4) & 0xF, 16));
                sb.append(Character.forDigit(b & 0xF, 16));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("摘要计算失败", e);
        }
    }

    private static final RowMapper<TicketView> TICKET_ROW_MAPPER = (rs, i) -> new TicketView(
            rs.getString("ticket_id"), rs.getLong("tenant_id"), rs.getString("external_userid"),
            rs.getString("student_id"), rs.getString("intent"), rs.getString("reason"),
            rs.getString("status"), rs.getString("assignee"), rs.getString("notify_wecom_status"),
            rs.getString("notify_inbox_status"), toLocalDateTime(rs.getTimestamp("created_at")),
            toLocalDateTime(rs.getTimestamp("closed_at")));

    private record BindingRow(Long bindingId, Long tenantId, String externalUserid,
                              String studentId, String guardianPhone, String status) {
    }

    /** 管理端点业务异常，由 Controller 映射为 Result.fail(code, message)。 */
    public static class AgentAdminException extends RuntimeException {
        private final int code;

        public AgentAdminException(int code, String message) {
            super(message);
            this.code = code;
        }

        public int getCode() {
            return code;
        }
    }
}
