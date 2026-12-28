package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.service.SeatDirectoryService;
import com.reservation.agent.service.WecomOutboundService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** 1C 双通道坐席名单：显式配置优先，缺省为本租户全部管理员。 */
class WecomOutboundServiceSeatTest {

    private AgentProperties props;
    private JavaReadonlyClient client;
    private SeatDirectoryService seats;
    private WecomOutboundService outbound;
    private final ObjectMapper mapper = new ObjectMapper();

    @BeforeEach
    void setUp() {
        props = new AgentProperties();
        StringRedisTemplate redis = mock(StringRedisTemplate.class);
        client = mock(JavaReadonlyClient.class);
        seats = mock(SeatDirectoryService.class);
        outbound = new WecomOutboundService(props, redis, client, seats);
    }

    @Test
    void defaultsToAllTenantAdminsForBothChannels() {
        when(seats.tenantAdminAccounts(5L)).thenReturn(List.of("acc1", "acc2"));
        when(seats.tenantAdminUserIds(5L)).thenReturn(List.of("u1", "u2"));

        assertEquals(List.of("acc1", "acc2"), outbound.resolveWecomSeatUserids(5L));
        assertEquals(List.of("u1", "u2"), outbound.resolveInboxSeatUserids(5L));
    }

    @Test
    void explicitGlobalConfigOverridesTenantAdminDefault() {
        props.wecomAgentUserids = "env1, env2";
        props.messageCenterInboxUserids = "inbox1,inbox2";

        assertEquals(List.of("env1", "env2"), outbound.resolveWecomSeatUserids(5L));
        assertEquals(List.of("inbox1", "inbox2"), outbound.resolveInboxSeatUserids(5L));
        verifyNoInteractions(seats);
    }

    @Test
    void perTenantOverrideBeatsGlobalAndDefault() throws Exception {
        props.wecomAgentUserids = "global1";
        props.wecomAgentUseridsByTenant = "{\"5\":\"t5a,t5b\"}";
        when(client.parse(anyString())).thenAnswer(inv -> mapper.readTree(inv.getArgument(0, String.class)));
        when(seats.tenantAdminAccounts(6L)).thenReturn(List.of("acc6"));

        assertEquals(List.of("t5a", "t5b"), outbound.resolveWecomSeatUserids(5L));
        // 其他租户未在 JSON 里：全局配置优先于管理员缺省
        assertEquals(List.of("global1"), outbound.resolveWecomSeatUserids(6L));
    }

    @Test
    void perTenantEmptyStringExplicitlyDisablesWecomSeats() throws Exception {
        props.wecomAgentUserids = "global1";
        props.wecomAgentUseridsByTenant = "{\"5\":\"\"}";
        when(client.parse(anyString())).thenAnswer(inv -> mapper.readTree(inv.getArgument(0, String.class)));

        assertTrue(outbound.resolveWecomSeatUserids(5L).isEmpty());
        verifyNoInteractions(seats);
    }

    @Test
    void noAdminAndNoConfigYieldsEmptySeats() {
        when(seats.tenantAdminAccounts(9L)).thenReturn(List.of());
        when(seats.tenantAdminUserIds(9L)).thenReturn(List.of());

        assertTrue(outbound.resolveWecomSeatUserids(9L).isEmpty());
        assertTrue(outbound.resolveInboxSeatUserids(9L).isEmpty());
    }
}
