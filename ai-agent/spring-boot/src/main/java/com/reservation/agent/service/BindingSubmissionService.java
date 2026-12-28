package com.reservation.agent.service;

import com.reservation.agent.dto.AgentAdminDTO.BindingSubmitRequest;
import com.reservation.agent.dto.AgentAdminDTO.BindingView;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.stereotype.Service;

import java.sql.PreparedStatement;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/**
 * 2C 家长绑定申请写接口（与 Python binding.py submit_binding 同契约）。
 *
 * <p>身份仅来自已验签回调；新绑定一律 {@code verified=0}、{@code bind_source='pending_audit'}，
 * 未经教务审核不可查个人安排；同一学生已被其他微信身份绑定时报 409 冲突；
 * 提交写 {@code binding_audit} 留痕，拒绝明文手机号。
 */
@Service
public class BindingSubmissionService {

    private static final Pattern UUID_RE = Pattern.compile(
            "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$");
    private static final Pattern PLAIN_PHONE_RE = Pattern.compile("(?<!\\d)1[3-9]\\d{9}(?!\\d)");

    private final AgentDbService db;

    public BindingSubmissionService(AgentDbService db) {
        this.db = db;
    }

    public BindingView submit(BindingSubmitRequest req) {
        if (!db.isEnabled()) {
            throw new AgentConsoleService.AgentAdminException(503, "Agent 自有库未启用");
        }
        if (req == null || req.tenantId() == null || req.tenantId() <= 0) {
            throw new AgentConsoleService.AgentAdminException(400, "tenant_id 必须为正整数");
        }
        String studentId = req.studentId() == null ? "" : req.studentId().trim();
        if (!UUID_RE.matcher(studentId).matches()) {
            throw new AgentConsoleService.AgentAdminException(400, "student_id 必须为业务库 UUID（36 位）");
        }
        String phone = req.guardianPhone() == null ? "" : req.guardianPhone().trim();
        int sep = phone.indexOf(':');
        if (sep <= 0 || sep == phone.length() - 1 || PLAIN_PHONE_RE.matcher(phone).find()) {
            throw new AgentConsoleService.AgentAdminException(400, "监护人手机号须为 <hmac>:<aes> 复合密文，禁止明文");
        }
        JdbcTemplate jdbc = db.jdbc();
        IdentityWhere where = identityWhere(req.externalUserid(), req.openid(), req.unionid());
        if (where.clauses.isEmpty()) {
            throw new AgentConsoleService.AgentAdminException(400, "缺少微信身份标识（external_userid / openid / unionid）");
        }

        String existingSql = "SELECT binding_id, tenant_id, external_userid, wx_openid, wx_unionid, " +
                "student_id, student_name, verified, bind_source, status, created_at " +
                "FROM parent_binding WHERE tenant_id = ? AND status = 'active' AND student_id = ? AND ("
                + String.join(" OR ", where.clauses) + ") LIMIT 1";
        List<Object> existingArgs = new ArrayList<>();
        existingArgs.add(req.tenantId());
        existingArgs.add(studentId);
        existingArgs.addAll(where.args);
        List<BindingView> existing = jdbc.query(existingSql, BINDING_ROW_MAPPER, existingArgs.toArray());
        if (!existing.isEmpty()) {
            return existing.get(0);
        }

        String conflictsSql = "SELECT binding_id, external_userid, wx_openid, wx_unionid " +
                "FROM parent_binding WHERE tenant_id = ? AND student_id = ? AND status = 'active'";
        List<String[]> conflicts = jdbc.query(conflictsSql,
                (rs, i) -> new String[]{rs.getString("external_userid"), rs.getString("wx_openid"),
                        rs.getString("wx_unionid")}, req.tenantId(), studentId);
        for (String[] cur : conflicts) {
            boolean same = eq(cur[0], req.externalUserid()) && eq(cur[2], req.unionid()) && eq(cur[1], req.openid());
            if (!same) {
                throw new AgentConsoleService.AgentAdminException(409,
                        "学生 " + (req.studentName() == null || req.studentName().isBlank() ? studentId : req.studentName())
                                + " 已绑定其他微信身份，请教务老师核对后人工解绑或改绑");
            }
        }

        // MySQL INSERT 必须用 executeUpdate；GeneratedKeyHolder 原子取 last_insert_id
        KeyHolder key = new GeneratedKeyHolder();
        jdbc.update(con -> {
            PreparedStatement ps = con.prepareStatement(
                    "INSERT INTO parent_binding (tenant_id, external_userid, wx_openid, wx_unionid, " +
                            "student_id, student_name, guardian_phone, verified, bind_source, status) " +
                            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'pending_audit', 'active')",
                    Statement.RETURN_GENERATED_KEYS);
            ps.setObject(1, req.tenantId());
            ps.setObject(2, trimToNull(req.externalUserid()));
            ps.setObject(3, trimToNull(req.openid()));
            ps.setObject(4, trimToNull(req.unionid()));
            ps.setString(5, studentId);
            ps.setString(6, req.studentName() == null ? "" : req.studentName());
            ps.setString(7, phone);
            return ps;
        }, key);
        Number generated = key.getKey();
        long bindingId = generated == null ? 0L : generated.longValue();
        jdbc.update("INSERT INTO binding_audit (tenant_id, binding_id, student_id, external_userid, " +
                        "action, reviewer, phone_match, reason) VALUES (?, ?, ?, ?, 'submit', 'wecom_callback', NULL, ?)",
                req.tenantId(), bindingId, studentId, req.externalUserid(),
                "家长提交绑定申请，待教务审核");
        return new BindingView(bindingId, req.tenantId(), req.externalUserid(), req.openid(), req.unionid(),
                studentId, req.studentName() == null ? "" : req.studentName(), false,
                "pending_audit", "active", LocalDateTime.now());
    }

    private static IdentityWhere identityWhere(String externalUserid, String openid, String unionid) {
        List<String> clauses = new ArrayList<>();
        List<Object> args = new ArrayList<>();
        if (notBlank(externalUserid)) {
            clauses.add("external_userid = ?");
            args.add(externalUserid.trim());
        }
        if (notBlank(unionid)) {
            clauses.add("wx_unionid = ?");
            args.add(unionid.trim());
        }
        if (notBlank(openid)) {
            clauses.add("wx_openid = ?");
            args.add(openid.trim());
        }
        return new IdentityWhere(clauses, args);
    }

    private record IdentityWhere(List<String> clauses, List<Object> args) {
    }

    private static boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }

    private static String trimToNull(String s) {
        if (s == null) return null;
        String t = s.trim();
        return t.isEmpty() ? null : t;
    }

    private static boolean eq(String a, String b) {
        return (a == null ? "" : a).equals(b == null ? "" : b);
    }

    private static final org.springframework.jdbc.core.RowMapper<BindingView> BINDING_ROW_MAPPER = (rs, i) -> {
        Timestamp ts = rs.getTimestamp("created_at");
        return new BindingView(rs.getLong("binding_id"), rs.getLong("tenant_id"),
                rs.getString("external_userid"), rs.getString("wx_openid"), rs.getString("wx_unionid"),
                rs.getString("student_id"), rs.getString("student_name"), rs.getInt("verified") == 1,
                rs.getString("bind_source"), rs.getString("status"),
                ts == null ? null : ts.toLocalDateTime());
    };
}
