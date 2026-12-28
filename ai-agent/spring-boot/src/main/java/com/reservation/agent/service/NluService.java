package com.reservation.agent.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.reservation.agent.adapter.DictCacheService;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.adapter.LlmClient;
import com.reservation.agent.config.AgentProperties;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 意图识别与槽位抽取：LLM 优先，失败/低置信/编造实体一律回退规则引擎；
 * 事实只来自 Java 只读 API 动态词典，词典降级时事实类意图转人工，绝不编造。
 */
@Service
public class NluService {
    public static final String TEACHER_SCHEDULE = "teacher_schedule";
    public static final String COURSE_SCHEDULE = "course_schedule";
    public static final String MY_SCHEDULE = "my_schedule";
    public static final String CHANGE_REQUEST = "change_request";
    public static final String ENROLL_REQUEST = "enroll_request";
    public static final String COMPLAINT = "complaint";
    public static final String BIND_GUARDIAN = "bind_guardian";
    public static final String CHITCHAT = "chitchat";
    public static final String UNKNOWN = "unknown";

    public static final Set<String> VALID_INTENTS = Set.of(
            TEACHER_SCHEDULE, COURSE_SCHEDULE, MY_SCHEDULE, CHANGE_REQUEST,
            ENROLL_REQUEST, COMPLAINT, BIND_GUARDIAN, CHITCHAT, UNKNOWN);
    private static final Pattern SURNAME_RE = Pattern.compile("([\\u4e00-\\u9fa5])老师");
    private static final Pattern DATE_RE = Pattern.compile("^\\d{4}-\\d{2}-\\d{2}$");

    public static class IntentResult {
        public String intent = UNKNOWN;
        public double confidence = 0.4;
        public String teacherId;
        public String teacherName;
        public String courseName;
        public String campus;
        public String childName;
        public String start;
        public String end;
        public List<Map<String, String>> candidates = List.of();
        public String source = "rules";
    }

    private final DictCacheService dictCache;
    private final JavaReadonlyClient client;
    private final AgentProperties props;
    private final LlmClient llm;

    public NluService(DictCacheService dictCache, JavaReadonlyClient client, AgentProperties props) {
        this(dictCache, client, props, new LlmClient(props, new com.fasterxml.jackson.databind.ObjectMapper()));
    }

    @org.springframework.beans.factory.annotation.Autowired
    public NluService(DictCacheService dictCache, JavaReadonlyClient client,
                      AgentProperties props, LlmClient llm) {
        this.dictCache = dictCache;
        this.client = client;
        this.props = props;
        this.llm = llm;
    }

    public IntentResult classify(String text, long tenantId) {
        String t = text == null ? "" : text.trim();
        JsonNode dictionary;
        boolean degraded;
        try {
            dictionary = dictCache.getDict(tenantId);
            degraded = dictionary != null && dictionary.path("degraded").asBoolean(false);
        } catch (JavaReadonlyClient.JavaQueryError e) {
            dictionary = client.parse("{\"teachers\":[],\"courses\":[],\"intents\":[]}");
            degraded = true;
        }
        if (!degraded) {
            IntentResult llmResult = classifyByLlm(t, dictionary);
            if (llmResult != null) return llmResult;
        }
        IntentResult result = classifyByRules(t, dictionary);
        if (degraded && (result.intent.equals(TEACHER_SCHEDULE)
                || result.intent.equals(COURSE_SCHEDULE) || result.intent.equals(MY_SCHEDULE))) {
            result.intent = UNKNOWN;
            result.confidence = 0.0;
            result.source = "degraded";
        }
        return result;
    }

    public IntentResult classifyByRules(String text, JsonNode dictionary) {
        String t = text == null ? "" : text.trim();
        JsonNode dict = dictionary == null ? client.parse("{}") : dictionary;
        IntentResult result = new IntentResult();
        LocalDate monday = weekMonday(t);
        result.start = monday.toString();
        result.end = monday.plusDays(6).toString();

        List<Map<String, String>> candidates = extractTeachers(t, dict);
        result.candidates = candidates;
        String course = extractCourse(t, dict);

        if (containsAny(t, "拖堂", "投诉", "等太久", "太差", "生气", "不满")) {
            result.intent = COMPLAINT;
        } else if (containsAny(t, "请假", "调课", "换班", "停课", "休假")
                || Pattern.compile("请.{0,3}假").matcher(t).find()) {
            result.intent = CHANGE_REQUEST;
        } else if (containsAny(t, "报名", "名额", "还能报", "试听")) {
            result.intent = ENROLL_REQUEST;
        } else if (containsAny(t, "绑定孩子", "绑定子女", "绑定学生", "绑孩子", "关联孩子", "添加孩子")
                || Pattern.compile("绑定.{0,4}(孩子|子女|学生|娃)").matcher(t).find()) {
            result.intent = BIND_GUARDIAN;
        } else if (containsAny(t, "我家孩子", "我家", "孩子课表", "我家娃")) {
            result.intent = MY_SCHEDULE;
        } else if (course != null) {
            result.intent = COURSE_SCHEDULE;
            result.courseName = course;
        } else if (!candidates.isEmpty()) {
            result.intent = TEACHER_SCHEDULE;
        } else if (containsAny(t, "在吗", "谢谢", "你好", "您好")) {
            result.intent = CHITCHAT;
        } else {
            result.intent = UNKNOWN;
        }

        if (result.intent.equals(TEACHER_SCHEDULE)) {
            if (candidates.size() == 1) {
                result.teacherId = candidates.get(0).get("teacher_id");
                result.teacherName = candidates.get(0).get("name");
            } else if (!candidates.isEmpty()) {
                result.teacherName = candidates.get(0).get("name");
            }
        }
        result.confidence = result.intent.equals(UNKNOWN) ? 0.4 : 0.8;
        return result;
    }

    /** LLM 路径：白名单 + 置信度 + 动态词典/日期/意图-槽位一致性全量校验；任一不满足返回 null 回退规则。 */
    public IntentResult classifyByLlm(String text, JsonNode dictionary) {
        if (llm == null || !llm.isEnabled()) return null;
        if (dictionary != null && dictionary.path("degraded").asBoolean(false)) return null;
        JsonNode raw = llm.extractRaw(text);
        if (raw == null || !raw.isObject()) return null;

        String intent = textOf(raw.get("intent"));
        if (!VALID_INTENTS.contains(intent)) return null;

        JsonNode confNode = raw.get("confidence");
        double confidence;
        try {
            if (confNode == null || confNode.isNull()) confidence = 0.5;
            else if (confNode.isNumber()) confidence = confNode.asDouble();
            else confidence = Double.parseDouble(confNode.asText());
        } catch (Exception e) {
            return null;
        }
        if (!(confidence >= 0.0 && confidence <= 1.0)
                || confidence < props.llmConfidenceThreshold) return null;

        JsonNode slotsRaw = raw.get("slots");
        if (slotsRaw == null || !slotsRaw.isObject()) return null;

        IntentResult result = new IntentResult();
        result.intent = intent;
        result.confidence = confidence;
        result.source = "llm";
        LocalDate monday = weekMonday(text);
        result.start = monday.toString();
        result.end = monday.plusDays(6).toString();

        // 教师校验：仅接受动态词典内可匹配的教师名；编造名丢弃
        String teacherName = textOf(slotsRaw.get("teacher_name"));
        List<Map<String, String>> candidates = teacherName.isEmpty()
                ? List.of() : extractTeachers(teacherName, dictionary);
        if (!candidates.isEmpty()) {
            result.candidates = candidates;
            result.teacherName = candidates.get(0).get("name");
            if (candidates.size() == 1) result.teacherId = candidates.get(0).get("teacher_id");
        }

        // 课程校验：仅接受动态词典内可匹配的课程名
        String courseText = textOf(slotsRaw.get("course_name"));
        result.courseName = courseText.isEmpty() ? null : extractCourse(courseText, dictionary);

        String campus = textOf(slotsRaw.get("campus"));
        result.campus = campus.isEmpty() ? null : campus;
        String childName = textOf(slotsRaw.get("child_name"));
        result.childName = childName.isEmpty() ? null : childName;

        // 时间范围：模型给出合法 YYYY-MM-DD 日期才采用，否则用规则周范围
        JsonNode tr = slotsRaw.get("time_range");
        if (tr != null && tr.isObject()) {
            String start = textOf(tr.get("start"));
            String end = textOf(tr.get("end"));
            if (validDate(start) && validDate(end)) {
                result.start = start;
                result.end = end;
            }
        }

        // 意图—槽位一致性
        if (intent.equals(TEACHER_SCHEDULE) && candidates.isEmpty()) return null;
        if (intent.equals(COURSE_SCHEDULE) && result.courseName == null) return null;
        return result;
    }

    private static LocalDate weekMonday(String text) {
        LocalDate monday = LocalDate.now().with(java.time.DayOfWeek.MONDAY);
        return text != null && text.contains("下周") ? monday.plusWeeks(1) : monday;
    }

    private static boolean validDate(String value) {
        if (value == null || !DATE_RE.matcher(value).matches()) return false;
        try {
            LocalDate.parse(value);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    private static String textOf(JsonNode node) {
        return node == null || node.isNull() ? "" : node.asText().trim();
    }

    public List<Map<String, String>> extractTeachers(String text, JsonNode dict) {
        List<Map<String, String>> candidates = new ArrayList<>();
        List<Alias> aliases = new ArrayList<>();
        JsonNode teachers = dict == null ? null : dict.path("teachers");
        if (teachers != null && teachers.isArray()) {
            for (JsonNode item : teachers) {
                JsonNode aliasNode = item.path("aliases");
                if (aliasNode.isArray()) {
                    for (JsonNode a : aliasNode) {
                        if (!a.asText("").isEmpty()) aliases.add(new Alias(a.asText(), item));
                    }
                }
                if (!item.path("name").asText("").isEmpty()) {
                    aliases.add(new Alias(item.path("name").asText(), item));
                }
            }
        }
        aliases.sort(Comparator.comparingInt((Alias a) -> a.alias.length()).reversed());
        for (Alias a : aliases) {
            if (text.contains(a.alias)) addCandidate(candidates, a.item);
        }
        Matcher m = SURNAME_RE.matcher(text);
        if (m.find()) {
            String surname = m.group(1);
            for (Alias a : aliases) {
                if (a.item.path("name").asText("").startsWith(surname)) addCandidate(candidates, a.item);
            }
        }
        return candidates;
    }

    private void addCandidate(List<Map<String, String>> out, JsonNode item) {
        String id = item.path("id").asText("");
        if (id.isEmpty()) return;
        for (Map<String, String> c : out) if (id.equals(c.get("teacher_id"))) return;
        Map<String, String> map = new LinkedHashMap<>();
        map.put("teacher_id", id);
        map.put("name", item.path("name").asText(""));
        map.put("subject", "");
        map.put("campus", "");
        out.add(map);
    }

    public String extractCourse(String text, JsonNode dict) {
        if (dict == null || !dict.path("courses").isArray()) return null;
        for (JsonNode c : dict.path("courses")) {
            String name = c.path("name").asText("");
            if (!name.isEmpty() && (text.contains(name) || name.contains(text) && !text.isEmpty())) {
                return name;
            }
        }
        return null;
    }

    private boolean containsAny(String text, String... words) {
        for (String w : words) if (text.contains(w)) return true;
        return false;
    }

    private static class Alias {
        final String alias;
        final JsonNode item;
        Alias(String alias, JsonNode item) { this.alias = alias; this.item = item; }
    }
}
