package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.adapter.DictCacheService;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.service.NluService;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NluServiceTest {
    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void ruleClassificationAndDegradedFallback() throws Exception {
        JavaReadonlyClient client = mock(JavaReadonlyClient.class);
        DictCacheService dictCache = mock(DictCacheService.class);
        AgentProperties props = new AgentProperties();
        NluService nlu = new NluService(dictCache, client, props);
        when(client.parse(anyString())).thenAnswer(inv -> mapper.readTree((String) inv.getArgument(0)));
        when(dictCache.getDict(1L)).thenReturn(mapper.readTree(
                "{\"teachers\":[{\"id\":\"t1\",\"name\":\"张敏\",\"aliases\":[\"张老师\"]}],"
                        + "\"courses\":[{\"name\":\"少儿编程\"}],\"intents\":[]}"));

        NluService.IntentResult teacher = nlu.classify("请问张老师下周有课吗", 1L);
        assertEquals(NluService.TEACHER_SCHEDULE, teacher.intent);
        assertEquals("t1", teacher.teacherId);
        assertTrue(teacher.start.matches("\\d{4}-\\d{2}-\\d{2}"));

        assertEquals(NluService.CHANGE_REQUEST, nlu.classify("我想请假调课", 1L).intent);
        assertEquals(NluService.MY_SCHEDULE, nlu.classify("查一下我家孩子课表", 1L).intent);
        assertEquals(NluService.COURSE_SCHEDULE, nlu.classify("少儿编程什么时候上课", 1L).intent);
        assertEquals(NluService.CHITCHAT, nlu.classify("你好", 1L).intent);
        assertEquals(NluService.UNKNOWN, nlu.classify("今天天气怎么样", 1L).intent);

        when(dictCache.getDict(2L)).thenThrow(new JavaReadonlyClient.JavaQueryError("API down"));
        NluService.IntentResult degraded = nlu.classify("查一下我家孩子下周的课表", 2L);
        assertEquals(NluService.UNKNOWN, degraded.intent);
        assertEquals("degraded", degraded.source);
    }
}
