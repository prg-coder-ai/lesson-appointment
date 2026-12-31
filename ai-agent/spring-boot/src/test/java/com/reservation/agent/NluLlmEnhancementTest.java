package com.reservation.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.adapter.DictCacheService;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.adapter.LlmClient;
import com.reservation.agent.config.AgentProperties;
import com.reservation.agent.service.NluService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.*;

/** 验证 LLM 意图增强的白名单/置信度/词典/日期/一致性校验与规则兜底。 */
class NluLlmEnhancementTest {
    private final ObjectMapper mapper = new ObjectMapper();
    private DictCacheService dictCache;
    private JavaReadonlyClient client;
    private AgentProperties props;
    private AtomicReference<String> llmOutput;
    private AtomicInteger llmCalls;
    private NluService nlu;

    @BeforeEach
    void setUp() throws Exception {
        dictCache = mock(DictCacheService.class);
        client = mock(JavaReadonlyClient.class);
        when(client.parse(anyString())).thenAnswer(inv -> mapper.readTree((String) inv.getArgument(0)));
        when(dictCache.getDict(anyLong())).thenReturn(mapper.readTree(
                "{\"teachers\":[{\"id\":\"t1\",\"name\":\"张敏\",\"aliases\":[\"张老师\"]}],"
                        + "\"courses\":[{\"name\":\"少儿编程\"}],\"intents\":[]}"));
        props = new AgentProperties();
        props.llmBaseUrl = "https://api.example.com/v1";
        props.llmApiKey = "sk-test";
        props.llmModel = "demo-model";
        llmOutput = new AtomicReference<>("{}");
        llmCalls = new AtomicInteger(0);
        LlmClient llm = new LlmClient(props, mapper, (url, body) -> {
            llmCalls.incrementAndGet();
            return "{\"choices\":[{\"message\":{\"content\":" + mapper.writeValueAsString(llmOutput.get()) + "}}]}";
        });
        nlu = new NluService(dictCache, client, props, llm);
    }

    private void setLlm(String json) {
        llmOutput.set(json);
    }

    @Test
    void validLlmOutputWithDictionaryVerifiedSlotsWins() {
        setLlm("{\"intent\":\"teacher_schedule\",\"confidence\":0.92,"
                + "\"slots\":{\"teacher_name\":\"张老师\",\"course_name\":null,\"campus\":null,"
                + "\"child_name\":null,\"time_range\":{\"start\":\"2026-12-30\",\"end\":\"2027-01-05\"}}}");
        NluService.IntentResult r = nlu.classify("想问张老师下周三的课", 1L);
        assertEquals(NluService.TEACHER_SCHEDULE, r.intent);
        assertEquals("llm", r.source);
        assertEquals(0.92, r.confidence);
        assertEquals("t1", r.teacherId);
        assertEquals("张敏", r.teacherName);
        assertEquals("2026-12-30", r.start);
        assertEquals("2027-01-05", r.end);
    }

    @Test
    void fabricatedTeacherOrCourseIsRejectedAndFallsBackToRules() {
        setLlm("{\"intent\":\"teacher_schedule\",\"confidence\":0.99,"
                + "\"slots\":{\"teacher_name\":\"火星老师\"}}");
        NluService.IntentResult r = nlu.classify("火星老师有课吗", 1L);
        assertEquals("rules", r.source);
        assertEquals(NluService.UNKNOWN, r.intent);

        setLlm("{\"intent\":\"course_schedule\",\"confidence\":0.99,"
                + "\"slots\":{\"course_name\":\"不存在的课程\"}}");
        assertEquals("rules", nlu.classify("课程安排", 1L).source);
    }

    @Test
    void lowConfidenceUnknownIntentAndMissingSlotsFallBackToRules() {
        setLlm("{\"intent\":\"complaint\",\"confidence\":0.3,\"slots\":{}}");
        assertEquals("rules", nlu.classify("拖堂太久了", 1L).source);

        setLlm("{\"intent\":\"book_flight\",\"confidence\":0.99,\"slots\":{}}");
        assertEquals("rules", nlu.classify("你好", 1L).source);

        setLlm("{\"intent\":\"teacher_schedule\",\"confidence\":0.9,\"slots\":{}}");
        assertEquals("rules", nlu.classify("请问有课吗", 1L).source);
    }

    @Test
    void invalidDateFallsBackToWeekRangeWhileKeepingLlmIntent() {
        setLlm("{\"intent\":\"course_schedule\",\"confidence\":0.85,"
                + "\"slots\":{\"course_name\":\"少儿编程\","
                + "\"time_range\":{\"start\":\"2026/12/30\",\"end\":\"not-a-date\"}}}");
        NluService.IntentResult r = nlu.classify("下周少儿编程", 1L);
        assertEquals("llm", r.source);
        assertEquals("少儿编程", r.courseName);
        assertTrue(r.start.matches("\\d{4}-\\d{2}-\\d{2}"));
        assertTrue(r.end.matches("\\d{4}-\\d{2}-\\d{2}"));
    }

    @Test
    void degradedDictionarySkipsLlmAndTurnsFactualIntentsUnknown() throws Exception {
        when(dictCache.getDict(2L)).thenThrow(new JavaReadonlyClient.JavaQueryError("API down"));
        setLlm("{\"intent\":\"teacher_schedule\",\"confidence\":0.99,"
                + "\"slots\":{\"teacher_name\":\"张老师\"}}");
        int before = llmCalls.get();
        NluService.IntentResult r = nlu.classify("查一下我家孩子下周的课表", 2L);
        assertEquals(before, llmCalls.get(), "词典降级时不应调用 LLM");
        assertEquals(NluService.UNKNOWN, r.intent);
        assertEquals("degraded", r.source);
        assertEquals(0.0, r.confidence);
    }

    @Test
    void llmDisabledUsesRulesOnly() {
        props.llmApiKey = "";
        int before = llmCalls.get();
        NluService.IntentResult r = nlu.classify("请问张老师下周有课吗", 1L);
        assertEquals(before, llmCalls.get());
        assertEquals("rules", r.source);
        assertEquals(NluService.TEACHER_SCHEDULE, r.intent);
    }
}
