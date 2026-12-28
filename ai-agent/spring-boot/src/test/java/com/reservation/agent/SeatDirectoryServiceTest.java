package com.reservation.agent;

import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.service.SeatDirectoryService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

import java.sql.ResultSet;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** 缺省坐席名单 = 本租户全部管理员（user.tenant_id=? AND role='admin' AND status='active'）。 */
class SeatDirectoryServiceTest {

    private AgentProperties props;
    private JdbcTemplate mainJdbc;
    private SeatDirectoryService seats;

    @BeforeEach
    void setUp() {
        props = new AgentProperties();
        props.mainDbEnabled = true;
        mainJdbc = mock(JdbcTemplate.class);
        seats = new SeatDirectoryService(props, mainJdbc);
    }

    @Test
    @SuppressWarnings("unchecked")
    void mapsTenantAdminRowsToUserIdAndAccount() throws Exception {
        doAnswer(inv -> {
            RowMapper<SeatDirectoryService.Seat> mapper = inv.getArgument(1);
            ResultSet rs = mock(ResultSet.class);
            when(rs.getString("user_id")).thenReturn("u-1");
            when(rs.getString("account")).thenReturn("  ww_admin_1  ");
            return List.of(mapper.mapRow(rs, 0));
        }).when(mainJdbc).query(contains("FROM `user`"), any(RowMapper.class), eq(5L));

        List<SeatDirectoryService.Seat> rows = seats.tenantAdmins(5L);
        assertEquals(1, rows.size());
        assertEquals("u-1", rows.get(0).userId());
        assertEquals("ww_admin_1", rows.get(0).account());

        // SQL 口径固定：本租户 + role='admin' + status='active'
        verify(mainJdbc).query(argThat(sql -> sql.contains("tenant_id = ?")
                && sql.contains("role = 'admin'")
                && sql.contains("status = 'active'")), any(RowMapper.class), eq(5L));
        assertEquals(List.of("u-1"), seats.tenantAdminUserIds(5L));
        assertEquals(List.of("ww_admin_1"), seats.tenantAdminAccounts(5L));
    }

    @Test
    @SuppressWarnings("unchecked")
    void skipsBlankAndDuplicatedAccountsAndUserIds() {
        when(mainJdbc.query(contains("FROM `user`"), any(RowMapper.class), eq(7L))).thenReturn(List.of(
                new SeatDirectoryService.Seat("u-1", "acc1"),
                new SeatDirectoryService.Seat("u-1", "acc1"),
                new SeatDirectoryService.Seat("u-2", "  "),
                new SeatDirectoryService.Seat(" ", "acc3")));

        assertEquals(List.of("u-1", "u-2"), seats.tenantAdminUserIds(7L));
        assertEquals(List.of("acc1", "acc3"), seats.tenantAdminAccounts(7L));
    }

    @Test
    void mainDbDisabledReturnsEmptyWithoutQuery() {
        props.mainDbEnabled = false;
        assertTrue(seats.tenantAdmins(5L).isEmpty());
        assertTrue(seats.tenantAdminUserIds(5L).isEmpty());
        assertTrue(seats.tenantAdminAccounts(5L).isEmpty());
        verifyNoInteractions(mainJdbc);
    }

    @Test
    @SuppressWarnings("unchecked")
    void queryFailureDegradesToEmptySeatList() {
        when(mainJdbc.query(contains("FROM `user`"), any(RowMapper.class), eq(5L)))
                .thenThrow(new org.springframework.dao.DataAccessResourceFailureException("db down"));
        assertTrue(seats.tenantAdmins(5L).isEmpty());
        assertTrue(seats.tenantAdminAccounts(5L).isEmpty());
    }
}
