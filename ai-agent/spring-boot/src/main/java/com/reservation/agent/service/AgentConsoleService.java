package com.reservation.agent.service;

import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.dto.AgentAdminDTO.*;
import com.reservation.agent.security.AdminJwtService.AdminPrincipal;
import com.reservation.agent.util.AgentCredentialCrypto;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * 智能客服 Agent 管理端运营服务（阶段 3 余下工作，契约对齐现网 WP3 AgentConsoleService）。
 *
 * <p>两张库显式分工：
 * <ul>
 *   <li>{@code lesson_appointment}（{@code agentMainJdbcTemplate}）：仅读写
 *       {@code sys_tenant_agent_config} 与写 {@code audit_log}，不经租户插件；</li>
 *   <li>{@code agent_center}（复用 {@link AgentDbService#jdbc()}）：读写
 *       {@code parent_binding} / {@code binding_audit} / {@code handoff_ticket} / {@code message_log}。</li>
 * </ul>
 *
 * <p>租户边界：租户管理员强制锁定当前登录租户（传其它 tenant_id 即 403）；
 * 平台管理员可跨租户查看/维护。所有 SQL 参数化绑定，出参经白名单 DTO，
 * 审计统一 {@code logParams=false}，绝不外泄凭据、手机号密文与消息原文。
 */
@Service
public class AgentConsoleService {

    private static final Logger log = LoggerFactory.getLogger(AgentConsoleService.class);

    private final AgentProperties props;
    private final JdbcTemplate mainJdbc;
    private final AgentDbService agentDb;
    private final AgentCredentialCrypto crypto;
    private final JavaReadonlyClient readonlyClient;
    private final StringRedisTemplate redisTemplate;
    private final ChannelRegistryService channelRegistry;
    private final BindingSubmissionService bindingSubmission;

    public AgentConsoleService(AgentProperties props,
                               @Qualifier("agentMainJdbcTemplate") JdbcTemplate mainJdbc,
                               AgentDbService agentDb,
                               AgentCredentialCrypto crypto,
                               JavaReadonlyClient readonlyClient,
                               StringRedisTemplate redisTemplate,
                               ChannelRegistryService channelRegistry) {
        this(props, mainJdbc, agentDb, crypto, readonlyClient, redisTemplate,
                channelRegistry, new BindingSubmissionService(agentDb));
    }

    @org.springframework.beans.factory.annotation.Autowired
    public AgentConsoleService(AgentProperties props,
                               @Qualifier("agentMainJdbcTemplate") JdbcTemplate mainJdbc,
                               AgentDbService agentDb,
                               AgentCredentialCrypto crypto,
                               JavaReadonlyClient readonlyClient,
                               StringRedisTemplate redisTemplate,
                               ChannelRegistryService channelRegistry,
                               BindingSubmissionService bindingSubmission) {
        this.props = props;
        this.mainJdbc = mainJdbc;
        this.agentDb = agentDb;
        this.crypto = crypto;
        this.readonlyClient = readonlyClient;
        this.redisTemplate = redisTemplate;
        this.channelRegistry = channelRegistry;
        this.bindingSubmission = bindingSubmission;
    }

    /** 管理端点业务异常，由 Controller 映射为 AdminResult.fail(code, message)。 */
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

    // ================================================================== 显隐配置

    /** 菜单显隐唯一判据：enabled 与 sys_tenant_agent_config.enabled 同源。 */
    public AgentConfigView getConfig(Long tenantId) {
        requireMainDb();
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
        requireMainDb();
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        String sql = "SELECT config_id, tenant_id, channel_type, corp_id, agent_id, time_zone, " +
                "status, enabled, message_retention_days, token, encoding_aes_key, secret, created_at " +
                "FROM sys_tenant_agent_config WHERE " + scopeWhere(scope, "tenant_id") +
                " ORDER BY tenant_id, config_id LIMIT 200";
        List<Object> args = scopeArgs(scope);
        return mainJdbc.query(sql, (rs, i) -> new ChannelView(
                rs.getLong("config_id"), rs.getLong("tenant_id"), rs.getString("channel_type"),
                rs.getString("corp_id"), rs.getString("agent_id"), rs.getString("time_zone"),
                rs.getString("status"), rs.getInt("enabled") == 1,
                nullableInt(rs, "message_retention_days"),
                notBlank(rs.getString("token")) && notBlank(rs.getString("encoding_aes_key")),
                toLocalDateTime(rs.getTimestamp("created_at")),
                notBlank(rs.getString("secret"))), args.toArray());
    }

    public boolean saveChannel(ChannelSaveRequest req, AdminPrincipal principal) {
        requireMainDb();
        if (req == null || !notBlank(req.corpId()) || !notBlank(req.agentId())
                || !notBlank(req.channelType()) || !notBlank(req.token()) || !notBlank(req.encodingAesKey())) {
            throw new AgentAdminException(400, "corp_id / agent_id / channel_type / token / encoding_aes_key 必填");
        }
        if (!"wecom_group".equals(req.channelType()) && !"wecom_kf".equals(req.channelType())) {
            throw new AgentAdminException(400, "channel_type 仅支持 wecom_group / wecom_kf");
        }
        Long tenantId = resolveWriteTenant(req.tenantId(), principal);
        String status = notBlank(req.status()) ? req.status() : "active";
        if (!"active".equals(status) && !"disabled".equals(status)) {
            throw new AgentAdminException(400, "status 仅支持 active / disabled");
        }
        int enabled = Boolean.TRUE.equals(req.enabled()) ? 1 : 0;
        String zone = notBlank(req.timeZone()) ? req.timeZone().trim() : "Asia/Shanghai";
        String encToken;
        String encAesKey;
        String encSecret = null;
        try {
            encToken = crypto.encrypt(req.token().trim());
            encAesKey = crypto.encrypt(req.encodingAesKey().trim());
            // secret 可选：留空表示「不修改」（编辑）或「未配置」（新增），解析时回退 CALLBACK_CHANNELS / SECRET
            if (notBlank(req.secret())) encSecret = crypto.encrypt(req.secret().trim());
        } catch (IllegalStateException e) {
            throw new AgentAdminException(500, "凭据加密密钥未配置或非法（AGENT_CONTENT_ENCRYPT_KEY）");
        }
        // 记录变更前的 (corp_id, agent_id)，保存后同时失效新旧渠道缓存
        String oldCorp = null;
        String oldAgent = null;
        if (req.configId() != null && req.configId() > 0) {
            List<String[]> old = mainJdbc.query(
                    "SELECT corp_id, agent_id FROM sys_tenant_agent_config WHERE config_id = ? AND tenant_id = ?",
                    (rs, i) -> new String[]{rs.getString(1), rs.getString(2)},
                    req.configId(), tenantId);
            if (!old.isEmpty()) {
                oldCorp = old.get(0)[0];
                oldAgent = old.get(0)[1];
            }
        }
        try {
            if (req.configId() != null && req.configId() > 0) {
                int rows = mainJdbc.update(
                        "UPDATE sys_tenant_agent_config SET channel_type = ?, corp_id = ?, agent_id = ?, " +
                                "token = ?, encoding_aes_key = ?, secret = COALESCE(?, secret), time_zone = ?, " +
                                "status = ?, enabled = ?, message_retention_days = ? " +
                                "WHERE config_id = ? AND tenant_id = ?",
                        req.channelType().trim(), req.corpId().trim(), req.agentId().trim(),
                        encToken, encAesKey, encSecret, zone, status, enabled, req.messageRetentionDays(),
                        req.configId(), tenantId);
                if (rows == 0) throw new AgentAdminException(404, "渠道配置不存在或不属于当前租户");
            } else {
                mainJdbc.update(
                        "INSERT INTO sys_tenant_agent_config " +
                                "(tenant_id, channel_type, corp_id, agent_id, token, encoding_aes_key, secret, " +
                                "time_zone, status, enabled, message_retention_days) " +
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        tenantId, req.channelType().trim(), req.corpId().trim(), req.agentId().trim(),
                        encToken, encAesKey, encSecret, zone, status, enabled, req.messageRetentionDays());
            }
        } catch (DataIntegrityViolationException e) {
            throw new AgentAdminException(409, "同一 (corp_id, agent_id) 已存在渠道配置");
        }
        evictDictCache(tenantId);
        // 3B 热生效：管理端保存渠道后立即失效回调侧缓存，无需重启
        channelRegistry.evict(req.corpId().trim(), req.agentId().trim());
        if (oldCorp != null) channelRegistry.evict(oldCorp, oldAgent);
        writeAudit(principal, "AGENT_CHANNEL_SAVE", "sys_tenant_agent_config",
                req.configId() == null ? null : String.valueOf(req.configId()), "POST /agent/api/v1/agent/channels/save");
        return true;
    }

    public boolean updateConfig(ConfigUpdateRequest req, AdminPrincipal principal) {
        requireMainDb();
        if (req == null) throw new AgentAdminException(400, "请求体不能为空");
        Long tenantId = resolveWriteTenant(req.tenantId(), principal);
        if (req.enabled() == null && !notBlank(req.timeZone()) && req.messageRetentionDays() == null) {
            throw new AgentAdminException(400, "至少需要提交 enabled / time_zone / message_retention_days 之一");
        }
        if (req.messageRetentionDays() != null && req.messageRetentionDays() < 1) {
            throw new AgentAdminException(400, "message_retention_days 必须为正整数");
        }
        StringBuilder sql = new StringBuilder("UPDATE sys_tenant_agent_config SET ");
        List<Object> args = new ArrayList<>();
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
        writeAudit(principal, "AGENT_CONFIG_UPDATE", "sys_tenant_agent_config",
                String.valueOf(tenantId), "POST /agent/api/v1/agent/config/update");
        return true;
    }

    // ================================================================== 会话 / 工单

    public List<ConversationView> listConversations(Long tokenTenantId, boolean platformAdmin,
                                                    Long filterTenantId, String externalUserid) {
        requireAgentDb();
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        StringBuilder sql = new StringBuilder(
                "SELECT tenant_id, external_userid, channel, msg_id, intent, reply_status, created_at " +
                        "FROM message_log WHERE " + scopeWhere(scope, "tenant_id"));
        List<Object> args = new ArrayList<>(scopeArgs(scope));
        if (notBlank(externalUserid)) {
            sql.append(" AND external_userid = ?");
            args.add(externalUserid.trim());
        }
        sql.append(" ORDER BY created_at DESC, log_id DESC LIMIT 500");
        // Java 侧按会话聚合，lastIntent / lastReplyStatus 严格取最新一条
        Map<String, ConversationView> grouped = new LinkedHashMap<>();
        agentDb.jdbc().query(sql.toString(), rs -> {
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
        requireAgentDb();
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        StringBuilder sql = new StringBuilder(
                "SELECT ticket_id, tenant_id, external_userid, student_id, intent, reason, status, " +
                        "assignee, notify_wecom_status, notify_inbox_status, created_at, closed_at " +
                        "FROM handoff_ticket WHERE " + scopeWhere(scope, "tenant_id"));
        List<Object> args = new ArrayList<>(scopeArgs(scope));
        if (notBlank(status)) {
            sql.append(" AND status = ?");
            args.add(status.trim());
        }
        sql.append(" ORDER BY created_at DESC LIMIT 100");
        return agentDb.jdbc().query(sql.toString(), TICKET_ROW_MAPPER, args.toArray());
    }

    public boolean takeoverTicket(String ticketId, String assignee, AdminPrincipal principal) {
        requireAgentDb();
        Long scope = resolveScope(principal.tenantId(), principal.isPlatformAdmin(), null);
        String who = notBlank(assignee) ? assignee.trim() : principal.userId();
        int rows = agentDb.jdbc().update(
                "UPDATE handoff_ticket SET status = 'processing', assignee = ? " +
                        "WHERE ticket_id = ? AND " + scopeWhere(scope, "tenant_id") + " AND status <> 'closed'",
                prependArgs(who, ticketId, scope));
        if (rows == 0) throw new AgentAdminException(404, "工单不存在、已关闭或无权操作");
        writeAudit(principal, "AGENT_TICKET_TAKEOVER", "handoff_ticket", ticketId,
                "POST /agent/api/v1/agent/tickets/" + ticketId + "/takeover");
        return true;
    }

    public boolean replyTicket(String ticketId, String content, AdminPrincipal principal) {
        requireAgentDb();
        if (!notBlank(content)) throw new AgentAdminException(400, "回复内容不能为空");
        TicketView ticket = requireTicket(ticketId, principal);
        // 只写脱敏摘要与 SHA-256，不把坐席原文写入无加密保护的表
        String msgId = ticket.ticketId() + ":" + UUID.randomUUID();
        agentDb.jdbc().update(
                "INSERT INTO message_log (tenant_id, msg_id, channel, external_userid, direction, " +
                        "content_hash, intent, reply_status) VALUES (?, ?, 'wecom_group', ?, 'outbound', ?, ?, 'handoff')",
                ticket.tenantId(), msgId, ticket.externalUserid(), sha256Hex(content), "agent_human_reply");
        writeAudit(principal, "AGENT_TICKET_REPLY", "handoff_ticket", ticketId,
                "POST /agent/api/v1/agent/tickets/" + ticketId + "/reply");
        return true;
    }

    public boolean closeTicket(String ticketId, AdminPrincipal principal) {
        requireAgentDb();
        Long scope = resolveScope(principal.tenantId(), principal.isPlatformAdmin(), null);
        int rows = agentDb.jdbc().update(
                "UPDATE handoff_ticket SET status = 'closed', closed_at = NOW() " +
                        "WHERE ticket_id = ? AND " + scopeWhere(scope, "tenant_id"),
                scopeArgsWithFirst(ticketId, scope));
        if (rows == 0) throw new AgentAdminException(404, "工单不存在或无权操作");
        writeAudit(principal, "AGENT_TICKET_CLOSE", "handoff_ticket", ticketId,
                "POST /agent/api/v1/agent/tickets/" + ticketId + "/close");
        return true;
    }

    private TicketView requireTicket(String ticketId, AdminPrincipal principal) {
        Long scope = resolveScope(principal.tenantId(), principal.isPlatformAdmin(), null);
        String sql = "SELECT ticket_id, tenant_id, external_userid, student_id, intent, reason, status, " +
                "assignee, notify_wecom_status, notify_inbox_status, created_at, closed_at " +
                "FROM handoff_ticket WHERE ticket_id = ? AND " + scopeWhere(scope, "tenant_id") + " LIMIT 1";
        List<TicketView> rows = agentDb.jdbc().query(sql, TICKET_ROW_MAPPER, scopeArgsWithFirst(ticketId, scope));
        if (rows.isEmpty()) throw new AgentAdminException(404, "工单不存在或无权操作");
        return rows.get(0);
    }

    // ================================================================== 绑定审核（2C）

    /**
     * 2C 阶段 0 绑定申请登记入口（管理端 JWT，替代公网可伪造身份的写接口）。
     * 身份由教务基于已验签企微渠道核对后录入；恒以 pending_audit 落库，
     * verified=1 只能由 auditBinding 在 verifyGuardian 通过后置位。
     */
    public BindingView submitBinding(BindingSubmitRequest req, AdminPrincipal principal) {
        requireAgentDb();
        if (req == null) throw new AgentAdminException(400, "请求体不能为空");
        Long tenantId = resolveWriteTenant(req.tenantId(), principal);
        if (tenantId == null || tenantId <= 0) throw new AgentAdminException(400, "tenant_id 必须为正整数");
        BindingSubmitRequest scoped = new BindingSubmitRequest(
                tenantId, req.externalUserid(), req.openid(), req.unionid(),
                req.studentId(), req.studentName(), req.guardianPhone());
        BindingView view = bindingSubmission.submit(scoped);
        writeAudit(principal, "AGENT_BINDING_SUBMIT", "parent_binding",
                String.valueOf(view.bindingId()), "POST /agent/api/v1/agent/bindings/submit");
        return view;
    }

    public List<BindingView> listBindings(Long tokenTenantId, boolean platformAdmin,
                                          Long filterTenantId, String status) {
        requireAgentDb();
        Long scope = resolveScope(tokenTenantId, platformAdmin, filterTenantId);
        StringBuilder sql = new StringBuilder(
                "SELECT binding_id, tenant_id, external_userid, wx_openid, wx_unionid, student_id, " +
                        "student_name, verified, bind_source, status, created_at " +
                        "FROM parent_binding WHERE " + scopeWhere(scope, "tenant_id"));
        List<Object> args = new ArrayList<>(scopeArgs(scope));
        if (notBlank(status)) {
            sql.append(" AND status = ?");
            args.add(status.trim());
        }
        sql.append(" ORDER BY created_at DESC LIMIT 200");
        return agentDb.jdbc().query(sql.toString(), (rs, i) -> new BindingView(
                rs.getLong("binding_id"), rs.getLong("tenant_id"), rs.getString("external_userid"),
                rs.getString("wx_openid"), rs.getString("wx_unionid"), rs.getString("student_id"),
                rs.getString("student_name"), rs.getInt("verified") == 1, rs.getString("bind_source"),
                rs.getString("status"), toLocalDateTime(rs.getTimestamp("created_at"))), args.toArray());
    }

    /**
     * 2C 人工审核：approve / rebind 必须先经只读问答 API 的 verifyGuardian 核对手机号归属，
     * 不匹配绝不置 verified=1；所有动作写 binding_audit 留痕。
     */
    public BindingAuditResult auditBinding(BindingAuditRequest req, AdminPrincipal principal) {
        requireAgentDb();
        if (req == null || req.bindingId() == null || !notBlank(req.action())) {
            throw new AgentAdminException(400, "binding_id / action 必填");
        }
        String action = req.action().trim();
        if (!List.of("approve", "reject", "rebind", "unbind").contains(action)) {
            throw new AgentAdminException(400, "action 仅支持 approve / reject / rebind / unbind");
        }
        Long scope = resolveScope(principal.tenantId(), principal.isPlatformAdmin(), null);
        List<BindingRow> found = agentDb.jdbc().query(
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
            String phoneHmac = AgentCredentialCrypto.extractIndex(row.guardianPhone());
            if (!notBlank(phoneHmac)) {
                throw new AgentAdminException(400, "该绑定缺少监护人手机号，需教务线下核验后重新提交");
            }
            try {
                phoneMatched = readonlyClient.verifyGuardian(row.tenantId(), targetStudent, phoneHmac);
            } catch (Exception e) {
                throw new AgentAdminException(503, "手机号归属核对服务不可用，已拒绝审核");
            }
            if (!phoneMatched) {
                writeBindingAudit(row, "reject", principal.userId(), 0,
                        notBlank(req.reason()) ? req.reason() : "手机号归属核对不通过（自动驳回）");
                writeAudit(principal, "AGENT_BINDING_AUDIT", "parent_binding",
                        String.valueOf(row.bindingId()), "POST /agent/api/v1/agent/bindings/audit");
                return new BindingAuditResult(false, false, "手机号与业务库学生记录不匹配，已自动驳回并留痕");
            }
        }

        int rows;
        if ("approve".equals(action) || "rebind".equals(action)) {
            if ("rebind".equals(action)) {
                // 与 Python audit_binding 对齐：改绑时排他解绑新旧学生下的其他已核对绑定
                agentDb.jdbc().update(
                        "UPDATE parent_binding SET status = 'unbound', verified = 0 " +
                                "WHERE tenant_id = ? AND status = 'active' AND binding_id <> ? " +
                                "AND (student_id = ? OR student_id = ?)",
                        row.tenantId(), row.bindingId(), targetStudent, row.studentId());
            }
            rows = agentDb.jdbc().update(
                    "UPDATE parent_binding SET student_id = ?, verified = 1, bind_source = 'admin_audit', " +
                            "status = 'active' WHERE binding_id = ? AND tenant_id = ?",
                    targetStudent, row.bindingId(), row.tenantId());
        } else {
            rows = agentDb.jdbc().update(
                    "UPDATE parent_binding SET verified = 0, status = 'unbound' " +
                            "WHERE binding_id = ? AND tenant_id = ?", row.bindingId(), row.tenantId());
        }
        if (rows == 0) throw new AgentAdminException(404, "绑定记录更新失败");
        writeBindingAudit(row, action, principal.userId(),
                ("approve".equals(action) || "rebind".equals(action)) ? 1 :
                        (req.phoneMatch() == null ? null : (req.phoneMatch() ? 1 : 0)),
                req.reason());
        writeAudit(principal, "AGENT_BINDING_AUDIT", "parent_binding",
                String.valueOf(row.bindingId()), "POST /agent/api/v1/agent/bindings/audit");
        return new BindingAuditResult(true, phoneMatched, "审核完成：" + action);
    }

    private void writeBindingAudit(BindingRow row, String action, String reviewer,
                                   Integer phoneMatch, String reason) {
        agentDb.jdbc().update(
                "INSERT INTO binding_audit (tenant_id, binding_id, student_id, external_userid, " +
                        "action, reviewer, phone_match, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                row.tenantId(), row.bindingId(), row.studentId(), row.externalUserid(),
                action, reviewer == null ? "" : reviewer, phoneMatch,
                reason == null ? "" : reason);
    }

    /** 审计写入与现网 @Audit(logParams=false) 等价：不记录请求参数，避免凭据与消息原文落表。 */
    private void writeAudit(AdminPrincipal principal, String action, String resourceType,
                            String resourceId, String requestUrl) {
        if (!props.mainDbEnabled) return;
        try {
            mainJdbc.update(
                    "INSERT INTO audit_log (tenant_id, log_id, user_id, user_role, action, resource_type, " +
                            "resource_id, request_url, http_method, request_params, result_status) " +
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', 'success')",
                    principal.tenantId() == null ? 0L : principal.tenantId(), UUID.randomUUID().toString(),
                    principal.userId(), principal.role(), action, resourceType, resourceId,
                    requestUrl, "POST");
        } catch (Exception e) {
            log.warn("管理端审计写入失败（不影响业务）: {}", e.getMessage());
        }
    }

    // ================================================================== helpers

    private void requireMainDb() {
        if (!props.mainDbEnabled) {
            throw new AgentAdminException(503, "主库连接未启用（AGENT_MAIN_DB_ENABLED=false）");
        }
    }

    private void requireAgentDb() {
        if (!agentDb.isEnabled()) {
            throw new AgentAdminException(503, "Agent 自有库未启用（AGENT_DB_ENABLED=false）");
        }
    }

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

    public static Long resolveScope(Long tokenTenantId, boolean platformAdmin, Long requested) {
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

    public static Long resolveWriteTenant(Long requested, AdminPrincipal principal) {
        if (!principal.isPlatformAdmin()) {
            if (requested != null && !requested.equals(principal.tenantId())) {
                throw new AgentAdminException(403, "租户管理员只能维护本租户配置");
            }
            return principal.tenantId();
        }
        return requested != null && requested > 0 ? requested : principal.tenantId();
    }

    static boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }

    private static Integer nullableInt(java.sql.ResultSet rs, String col) throws java.sql.SQLException {
        int v = rs.getInt(col);
        return rs.wasNull() ? null : v;
    }

    private static LocalDateTime toLocalDateTime(Timestamp ts) {
        return ts == null ? null : ts.toLocalDateTime();
    }

    static String sha256Hex(String text) {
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

    public record BindingRow(Long bindingId, Long tenantId, String externalUserid,
                             String studentId, String guardianPhone, String status) {
    }
}
