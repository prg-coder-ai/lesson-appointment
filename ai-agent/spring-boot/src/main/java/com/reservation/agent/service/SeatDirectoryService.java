package com.reservation.agent.service;

import com.reservation.agent.config.AgentProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;

/**
 * 教务坐席名单目录：显式配置缺省时，**本租户全部管理员**即为缺省坐席名单。
 *
 * <p>口径与主库 {@code user} 表一致：
 * <ul>
 *   <li>{@code tenant_id = 当前租户}（平台管理员 tenant_id=0 不计入别的租户）；</li>
 *   <li>{@code role = 'admin'}（租户管理员，不含 student / teacher / platform_admin）；</li>
 *   <li>{@code status = 'active'}（冻结/待审核账号不接收转人工提醒）；</li>
 *   <li>按 {@code create_time, user_id} 升序稳定输出，最多 200 人。</li>
 * </ul>
 *
 * <p>主库未启用（{@code AGENT_MAIN_DB_ENABLED=false}）或查询异常时返回空列表，由调用方
 * 回退为 {@code skipped_config}，不阻断回调与 Worker。仅执行只读 {@code SELECT}。
 */
@Service
public class SeatDirectoryService {
    private static final Logger log = LoggerFactory.getLogger(SeatDirectoryService.class);

    static final String TENANT_ADMIN_SQL =
            "SELECT user_id, account FROM `user` WHERE tenant_id = ? AND role = 'admin' "
                    + "AND status = 'active' ORDER BY create_time ASC, user_id ASC LIMIT 200";

    private final AgentProperties props;
    private final JdbcTemplate mainJdbc;

    public SeatDirectoryService(AgentProperties props,
                                @Qualifier("agentMainJdbcTemplate") JdbcTemplate mainJdbc) {
        this.props = props;
        this.mainJdbc = mainJdbc;
    }

    /** 单个坐席：{@code userId} 用于 8090 站内留痕收件人，{@code account} 约定为企微 userid。 */
    public record Seat(String userId, String account) {
    }

    /** 本租户全部管理员（缺省坐席名单）。 */
    public List<Seat> tenantAdmins(long tenantId) {
        if (!props.mainDbEnabled) return List.of();
        try {
            List<Seat> rows = mainJdbc.query(TENANT_ADMIN_SQL, (rs, i) -> new Seat(
                    trim(rs.getString("user_id")), trim(rs.getString("account"))), tenantId);
            return rows == null ? List.of() : rows;
        } catch (Exception e) {
            log.warn("查询本租户管理员坐席失败（tenant={}），按空名单处理: {}", tenantId, e.getMessage());
            return List.of();
        }
    }

    /** 站内留痕收件人：管理员 {@code user_id} 列表（去空、去重、保序）。 */
    public List<String> tenantAdminUserIds(long tenantId) {
        List<String> out = new ArrayList<>();
        for (Seat seat : tenantAdmins(tenantId)) {
            String id = trim(seat.userId());
            if (!id.isEmpty() && !out.contains(id)) out.add(id);
        }
        return out;
    }

    /** 企微应用消息收件人：管理员 {@code account}（约定与企微 userid 对齐）列表（去空、去重、保序）。 */
    public List<String> tenantAdminAccounts(long tenantId) {
        List<String> out = new ArrayList<>();
        for (Seat seat : tenantAdmins(tenantId)) {
            String account = trim(seat.account());
            if (!account.isEmpty() && !out.contains(account)) out.add(account);
        }
        return out;
    }

    private static String trim(String s) {
        return s == null ? "" : s.trim();
    }
}
