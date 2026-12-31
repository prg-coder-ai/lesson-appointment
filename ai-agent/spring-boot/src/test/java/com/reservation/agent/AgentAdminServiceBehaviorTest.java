package com.reservation.agent;

import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.dto.AgentAdminDTO.*;
import com.reservation.agent.security.AdminJwtService.AdminPrincipal;
import com.reservation.agent.service.AgentConsoleService;
import com.reservation.agent.service.AgentConsoleService.AgentAdminException;
import com.reservation.agent.service.AgentDbService;
import com.reservation.agent.service.BindingSubmissionService;
import com.reservation.agent.service.ChannelRegistryService;
import com.reservation.agent.util.AgentCredentialCrypto;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.PreparedStatementCreator;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.support.KeyHolder;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** 管理端核心行为：凭据加密、租户隔离、2C 审核手机号强制核对与自动驳回、pending_audit 提交。 */
class AgentAdminServiceBehaviorTest {

    private static final String KEY_B64 = Base64.getEncoder().encodeToString(
            "0123456789abcdef0123456789abcdef".getBytes(StandardCharsets.UTF_8));
    private static final String STUDENT_UUID = "11111111-2222-3333-4444-555555555555";
    private static final String PHONE_COMPOSITE = "a".repeat(64) + ":base64cipher";

    private AgentProperties props;
    private JdbcTemplate mainJdbc;
    private JdbcTemplate agentJdbc;
    private AgentDbService agentDb;
    private AgentCredentialCrypto crypto;
    private JavaReadonlyClient readonlyClient;
    private StringRedisTemplate redis;
    private ChannelRegistryService channelRegistry;
    private AgentConsoleService console;

    @BeforeEach
    void setUp() {
        props = new AgentProperties();
        props.mainDbEnabled = true;
        props.agentContentEncryptKey = KEY_B64;
        mainJdbc = mock(JdbcTemplate.class);
        agentJdbc = mock(JdbcTemplate.class);
        agentDb = mock(AgentDbService.class);
        when(agentDb.isEnabled()).thenReturn(true);
        when(agentDb.jdbc()).thenReturn(agentJdbc);
        crypto = new AgentCredentialCrypto(props);
        readonlyClient = mock(JavaReadonlyClient.class);
        redis = mock(StringRedisTemplate.class);
        channelRegistry = mock(ChannelRegistryService.class);
        console = new AgentConsoleService(props, mainJdbc, agentDb, crypto, readonlyClient, redis, channelRegistry);
    }

    private AdminPrincipal platform() {
        return new AdminPrincipal("ops", "platform_admin", 1L);
    }

    private AdminPrincipal tenantAdmin() {
        return new AdminPrincipal("t-ops", "admin", 5L);
    }

    private void stubInsertBinding(long bindingId) {
        when(agentJdbc.update(any(PreparedStatementCreator.class), any(KeyHolder.class)))
                .thenAnswer(inv -> {
                    ((KeyHolder) inv.getArgument(1)).getKeyList().add(Map.of("binding_id", bindingId));
                    return 1;
                });
    }

    @Test
    void saveChannelEncryptsCredentialsAndInvalidatesDictCache() {
        when(mainJdbc.update(anyString(), any(Object[].class))).thenReturn(1);
        ChannelSaveRequest req = new ChannelSaveRequest(null, 5L, "wecom_group", "ww123", "1000002",
                "plain-token", "plain-aes-key", "Asia/Shanghai", "active", true, 30, "plain-secret");
        assertTrue(console.saveChannel(req, platform()));

        ArgumentCaptor<Object[]> captor = ArgumentCaptor.forClass(Object[].class);
        verify(mainJdbc).update(contains("INSERT INTO sys_tenant_agent_config"), captor.capture());
        Object[] args = captor.getValue();
        String encToken = (String) args[4];
        String encAesKey = (String) args[5];
        String encSecret = (String) args[6];
        assertNotEquals("plain-token", encToken);
        assertNotEquals("plain-aes-key", encAesKey);
        assertEquals("plain-token", crypto.decrypt(encToken));
        assertEquals("plain-aes-key", crypto.decrypt(encAesKey));
        // secret 与 token/aes 同样加密落库，不落明文
        assertNotNull(encSecret);
        assertNotEquals("plain-secret", encSecret);
        assertEquals("plain-secret", crypto.decrypt(encSecret));
        verify(redis).delete("agent:dict:5");
        // 3B 热生效：保存渠道后必须失效回调侧渠道缓存
        verify(channelRegistry).evict("ww123", "1000002");
    }

    @Test
    void saveChannelKeepsExistingSecretWhenBlankOnUpdate() {
        when(mainJdbc.query(contains("SELECT corp_id, agent_id FROM sys_tenant_agent_config"),
                any(RowMapper.class), eq(7L), eq(5L)))
                .thenReturn(java.util.Collections.<String[]>singletonList(new String[]{"ww123", "1000002"}));
        when(mainJdbc.update(contains("UPDATE sys_tenant_agent_config"), any(Object[].class))).thenReturn(1);
        ChannelSaveRequest req = new ChannelSaveRequest(7L, 5L, "wecom_group", "ww123", "1000002",
                "plain-token", "plain-aes-key", "Asia/Shanghai", "active", true, null, "  ");
        assertTrue(console.saveChannel(req, platform()));

        ArgumentCaptor<Object[]> captor = ArgumentCaptor.forClass(Object[].class);
        verify(mainJdbc).update(contains("UPDATE sys_tenant_agent_config"), captor.capture());
        // secret 留空传 null，SQL 用 COALESCE(?, secret) 保留库中原密文
        assertNull(captor.getValue()[5]);
    }

    @Test
    void tenantScopeRejectsCrossTenantAccess() {
        assertEquals(403, assertThrows(AgentAdminException.class,
                () -> AgentConsoleService.resolveScope(5L, false, 6L)).getCode());
        assertEquals(403, assertThrows(AgentAdminException.class,
                () -> AgentConsoleService.resolveWriteTenant(6L, tenantAdmin())).getCode());
        assertEquals(5L, AgentConsoleService.resolveScope(5L, false, null));
        assertNull(AgentConsoleService.resolveScope(1L, true, null));
        assertEquals(6L, AgentConsoleService.resolveScope(1L, true, 6L));
    }

    @SuppressWarnings("unchecked")
    private void stubBindingRow() {
        when(agentJdbc.query(contains("FROM parent_binding"), any(RowMapper.class), any(Object[].class)))
                .thenReturn(List.of(new AgentConsoleService.BindingRow(
                        99L, 5L, "ext-1", STUDENT_UUID, PHONE_COMPOSITE, "active")));
    }

    @Test
    void approveAutoRejectsWhenGuardianPhoneDoesNotMatch() {
        stubBindingRow();
        when(readonlyClient.verifyGuardian(5L, STUDENT_UUID, "a".repeat(64))).thenReturn(false);

        BindingAuditResult result = console.auditBinding(
                new BindingAuditRequest(99L, "approve", null, null, ""), tenantAdmin());
        assertFalse(result.approved());
        assertFalse(result.phoneMatched());
        verify(agentJdbc).update(contains("INSERT INTO binding_audit"), any(Object[].class));
        verify(agentJdbc, never()).update(contains("verified = 1"), any(Object[].class));
    }

    @Test
    void approveSucceedsOnlyAfterGuardianPhoneMatch() {
        stubBindingRow();
        when(readonlyClient.verifyGuardian(5L, STUDENT_UUID, "a".repeat(64))).thenReturn(true);
        when(agentJdbc.update(contains("verified = 1"), any(Object[].class))).thenReturn(1);

        BindingAuditResult result = console.auditBinding(
                new BindingAuditRequest(99L, "approve", null, null, ""), tenantAdmin());
        assertTrue(result.approved());
        assertTrue(result.phoneMatched());
        verify(readonlyClient).verifyGuardian(5L, STUDENT_UUID, "a".repeat(64));
        verify(agentJdbc).update(contains("bind_source = 'admin_audit'"), any(Object[].class));
    }

    @Test
    void bindingSubmitRejectsPlainPhoneAndAlwaysStartsPendingAudit() {
        BindingSubmissionService submit = new BindingSubmissionService(agentDb);
        BindingSubmitRequest plain = new BindingSubmitRequest(5L, "ext-1", "open-1", "union-1",
                STUDENT_UUID, "小明", "13800138000");
        assertEquals(400, assertThrows(AgentAdminException.class, () -> submit.submit(plain)).getCode());

        when(agentJdbc.query(contains("FROM parent_binding"), any(RowMapper.class), any(Object[].class)))
                .thenReturn(List.of());
        stubInsertBinding(101L);
        BindingView view = submit.submit(new BindingSubmitRequest(5L, "ext-1", "open-1", "union-1",
                STUDENT_UUID, "小明", PHONE_COMPOSITE));
        assertFalse(view.verified());
        assertEquals("pending_audit", view.bindSource());
        assertEquals(101L, view.bindingId());
        verify(agentJdbc).update(any(PreparedStatementCreator.class), any(KeyHolder.class));
        verify(agentJdbc).update(contains("INSERT INTO binding_audit"), any(Object[].class));
    }

    @Test
    void submitBindingEnforcesTenantScopeAndStartsPendingAudit() {
        BindingSubmitRequest cross = new BindingSubmitRequest(7L, "ext-1", null, null,
                STUDENT_UUID, "小明", PHONE_COMPOSITE);
        assertEquals(403, assertThrows(AgentAdminException.class,
                () -> console.submitBinding(cross, tenantAdmin())).getCode());

        when(agentJdbc.query(contains("FROM parent_binding"), any(RowMapper.class), any(Object[].class)))
                .thenReturn(List.of());
        stubInsertBinding(202L);
        BindingView view = console.submitBinding(new BindingSubmitRequest(null, "ext-1", null, null,
                STUDENT_UUID, "小明", PHONE_COMPOSITE), tenantAdmin());
        assertEquals(202L, view.bindingId());
        assertEquals(5L, view.tenantId());
        assertFalse(view.verified());
        assertEquals("pending_audit", view.bindSource());
        verify(mainJdbc).update(contains("INSERT INTO audit_log"), any(Object[].class));
    }

    @Test
    void rebindExclusivelyUnbindsOtherActiveBindings() {
        stubBindingRow();
        when(readonlyClient.verifyGuardian(5L, STUDENT_UUID, "a".repeat(64))).thenReturn(true);
        when(agentJdbc.update(anyString(), any(Object[].class))).thenReturn(1);
        BindingAuditResult result = console.auditBinding(
                new BindingAuditRequest(99L, "rebind", null, STUDENT_UUID, ""), tenantAdmin());
        assertTrue(result.approved());
        verify(agentJdbc).update(contains("SET status = 'unbound', verified = 0"), any(Object[].class));
    }

    @Test
    void approvalFailsClosedWhenGuardianVerificationUnavailable() {
        stubBindingRow();
        when(readonlyClient.verifyGuardian(5L, STUDENT_UUID, "a".repeat(64)))
                .thenThrow(new RuntimeException("upstream down"));
        AgentAdminException ex = assertThrows(AgentAdminException.class, () -> console.auditBinding(
                new BindingAuditRequest(99L, "approve", null, null, ""), tenantAdmin()));
        assertEquals(503, ex.getCode());
        verify(agentJdbc, never()).update(contains("verified = 1"), any(Object[].class));
    }
}
