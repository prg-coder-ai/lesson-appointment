package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.adapter.DictCacheService;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.dto.AgentAdminDTO.BindingSubmitRequest;
import com.reservation.agent.dto.AgentAdminDTO.BindingView;
import com.reservation.agent.service.*;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** 2C 绑定提交入口与三字段身份解析契约（P0/P1 收口）。 */
class AgentBindingFlowTest {

    private static final String STUDENT_UUID = "11111111-2222-3333-4444-555555555555";
    private static final String PHONE_COMPOSITE = "a".repeat(64) + ":base64cipher";
    private static final String DICT_JSON = "{\"teachers\":[],\"courses\":[],\"intents\":[]}";

    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void bindGuardianIntentRecognizedByRulesAndWinsOverMySchedule() throws Exception {
        NluService nlu = new NluService(mock(DictCacheService.class), mock(JavaReadonlyClient.class),
                new AgentProperties());
        assertEquals(NluService.BIND_GUARDIAN,
                nlu.classifyByRules("我要绑定孩子", mapper.readTree(DICT_JSON)).intent);
        assertEquals(NluService.BIND_GUARDIAN,
                nlu.classifyByRules("绑定我家孩子", mapper.readTree(DICT_JSON)).intent);
        assertTrue(NluService.VALID_INTENTS.contains(NluService.BIND_GUARDIAN));
    }

    @Test
    void identityResolvesChildrenByAnyOfThreeFields() {
        AgentDbService db = mock(AgentDbService.class);
        when(db.listActiveChildren(7L, null, "union-1", null))
                .thenReturn(List.of(Map.of("student_id", STUDENT_UUID, "name", "小明")));
        IdentityService identity = new IdentityService(db);
        List<Map<String, String>> children = identity.resolveChildren(7L, null, "union-1", null);
        assertEquals(1, children.size());
        assertEquals(STUDENT_UUID, children.get(0).get("student_id"));
    }

    private AgentPipelineService pipeline(JavaReadonlyClient client, NluService nlu,
                                          BindingSubmissionService bindingSubmission) {
        return new AgentPipelineService(new AgentProperties(), client, nlu,
                mock(IdentityService.class), mock(AgentDbService.class),
                mock(ContentStoreService.class), mock(WecomOutboundService.class),
                mock(StringRedisTemplate.class), mapper, mock(ChannelRegistryService.class),
                bindingSubmission);
    }

    private NluService bindGuardianNlu() {
        NluService nlu = mock(NluService.class);
        NluService.IntentResult intent = new NluService.IntentResult();
        intent.intent = NluService.BIND_GUARDIAN;
        when(nlu.classify(anyString(), eq(7L))).thenReturn(intent);
        return nlu;
    }

    @Test
    void pipelineGuidesToStaffWhenNoSignedBindingGrant() {
        JavaReadonlyClient client = mock(JavaReadonlyClient.class);
        when(client.resolveTenantId(7L)).thenReturn(7L);
        BindingSubmissionService bindingSubmission = mock(BindingSubmissionService.class);

        AgentPipelineService pipeline = pipeline(client, bindGuardianNlu(), bindingSubmission);
        AgentPipelineService.Reply reply = pipeline.handle("ext-1", "我要绑定孩子", 7L);
        assertTrue(reply.handoff);
        assertTrue(reply.text.contains("教务"));
        verifyNoInteractions(bindingSubmission);
    }

    @Test
    void pipelineSubmitsPendingWhenSignedPayloadPresent() {
        JavaReadonlyClient client = mock(JavaReadonlyClient.class);
        when(client.resolveTenantId(7L)).thenReturn(7L);
        BindingSubmissionService bindingSubmission = mock(BindingSubmissionService.class);
        when(bindingSubmission.submit(any(BindingSubmitRequest.class)))
                .thenReturn(new BindingView(1L, 7L, "ext-1", null, null,
                        STUDENT_UUID, "小明", false, "pending_audit", "active", LocalDateTime.now()));

        AgentPipelineService pipeline = pipeline(client, bindGuardianNlu(), bindingSubmission);
        AgentPipelineService.Reply reply = pipeline.handle("ext-1", "我要绑定孩子", 7L,
                null, null, STUDENT_UUID, PHONE_COMPOSITE);
        assertFalse(reply.handoff);
        assertTrue(reply.text.contains("等待教务老师核对"));
        ArgumentCaptor<BindingSubmitRequest> captor = ArgumentCaptor.forClass(BindingSubmitRequest.class);
        verify(bindingSubmission).submit(captor.capture());
        assertEquals(STUDENT_UUID, captor.getValue().studentId());
        assertEquals(PHONE_COMPOSITE, captor.getValue().guardianPhone());
    }
}
