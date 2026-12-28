package com.reservation.agent.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.reservation.agent.adapter.JavaReadonlyClient;
import com.reservation.agent.config.AgentProperties;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** 会话编排 + 出站 + 1C + 4D 留痕；事实只来自 Java 只读问答 API，失败一律 fail-closed 转人工。 */
@Service
public class AgentPipelineService {
    public static class OutboundError extends RuntimeException {
        public final Map<String, Object> replySnapshot;
        public OutboundError(String message, Map<String, Object> snapshot) {
            super(message);
            this.replySnapshot = snapshot;
        }
    }

    public static class Reply {
        public String text = "";
        public boolean handoff;
        public String ticketId;
        public String handoffReason;
        public List<Map<String, Object>> rows = new ArrayList<>();
    }

    private static final Set<String> SENSITIVE = Set.of(
            "phone", "guardian_phone", "phone_hmac", "guardian_phone_hmac",
            "student_name", "child_name", "raw", "text", "content");
    private static final Pattern PHONE_RE = Pattern.compile("1[3-9]\\d{9}");

    private final AgentProperties props;
    private final JavaReadonlyClient client;
    private final NluService nlu;
    private final IdentityService identity;
    private final AgentDbService db;
    private final ContentStoreService contentStore;
    private final WecomOutboundService wecom;
    private final StringRedisTemplate redis;
    private final com.fasterxml.jackson.databind.ObjectMapper mapper;
    private final ChannelRegistryService channels;
    private final BindingSubmissionService bindingSubmission;

    public AgentPipelineService(AgentProperties props, JavaReadonlyClient client, NluService nlu,
                                IdentityService identity, AgentDbService db,
                                ContentStoreService contentStore, WecomOutboundService wecom,
                                StringRedisTemplate redis,
                                com.fasterxml.jackson.databind.ObjectMapper mapper,
                                ChannelRegistryService channels,
                                BindingSubmissionService bindingSubmission) {
        this.props = props;
        this.client = client;
        this.nlu = nlu;
        this.identity = identity;
        this.db = db;
        this.contentStore = contentStore;
        this.wecom = wecom;
        this.redis = redis;
        this.mapper = mapper;
        this.channels = channels;
        this.bindingSubmission = bindingSubmission;
    }

    public Map<String, Object> process(Map<String, Object> payload) {
        long started = System.nanoTime();
        long tid = parseLong(payload.get("tenant_id"), props.defaultTenantId);
        String msgId = str(payload.get("msg_id"));
        String fromUser = str(payload.get("from_user"));
        String text = str(payload.get("text"));
        String channel = str(payload.get("channel"), "wecom_group");
        String corpId = str(payload.get("corp_id"));
        String agentId = str(payload.get("agent_id"));
        String secret = ""; // 渠道 secret 不落队列；出站时按 (corp_id, agent_id) 解析（3B）
        try {
            CallbackService.ChannelConfig ch = channels.resolve(corpId, agentId);
            if (ch != null) {
                secret = ch.secret == null ? "" : ch.secret;
                if (corpId.isEmpty()) corpId = ch.corpId == null ? "" : ch.corpId;
                if (agentId.isEmpty()) agentId = ch.agentId == null ? "" : ch.agentId;
            }
        } catch (Exception ignore) {
            // 渠道解析异常时退回全局 SECRET/CORP_ID，出站仍由 WecomOutboundService 校验
        }

        recordLogSafe(tid, msgId, "inbound", text, channel, fromUser, "", "", null);

        Object cached = payload.get("_cached_reply");
        Reply reply;
        if (cached instanceof Map<?, ?> map) {
            reply = new Reply();
            reply.text = str(map.get("text"));
            reply.handoff = Boolean.TRUE.equals(map.get("handoff"));
            reply.ticketId = str(map.get("ticket_id"));
            reply.handoffReason = str(map.get("handoff_reason"));
        } else {
            // 平台下发字段仅来自已验签回调构造的 payload，绝不从消息文本解析
            reply = handle(fromUser, text, tid,
                    str(payload.get("unionid")), str(payload.get("openid")),
                    str(payload.get("student_id")), str(payload.get("guardian_phone")));
        }
        String replyStatus = reply.handoff ? "handoff" : "auto";

        String outbound = wecom.sendToUser(tid, fromUser, reply.text, corpId, agentId, secret);
        if ("failed".equals(outbound)) {
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("text", reply.text);
            snapshot.put("handoff", reply.handoff);
            snapshot.put("ticket_id", reply.ticketId);
            snapshot.put("handoff_reason", reply.handoffReason);
            throw new OutboundError("企微出站失败: tenant=" + tid + " msg=" + msgId, snapshot);
        }
        int latencyMs = (int) ((System.nanoTime() - started) / 1_000_000L);
        String outMsgId = msgId.isEmpty() ? java.util.UUID.randomUUID().toString().replace("-", "") : msgId + ":out";
        recordLogSafe(tid, outMsgId, "outbound", reply.text, channel, fromUser,
                "", replyStatus, latencyMs);

        Map<String, String> notify = null;
        if (reply.handoff && reply.ticketId != null && !reply.ticketId.isEmpty()) {
            notify = wecom.notifyHandoffTicket(tid, reply.ticketId,
                    reply.handoffReason.isEmpty() ? "人工接入" : reply.handoffReason, fromUser,
                    corpId, agentId, secret);
            try {
                db.updateTicketNotifyStatus(tid, reply.ticketId, notify.get("wecom"), notify.get("inbox"));
            } catch (Exception ignored) { }
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("reply_status", replyStatus);
        result.put("outbound", outbound);
        result.put("notify", notify);
        return result;
    }

    public Reply handle(String externalUserid, String text, long tenantId) {
        return handle(externalUserid, text, tenantId, null, null, null, null);
    }

    /**
     * 2C 会话流：bind_guardian 仅接受已验签回调携带的平台下发手机号授权密文与学生 UUID；
     * 缺平台授权时引导教务登记并转人工，绝不从聊天文本收集明文手机号或伪造身份。
     */
    public Reply handle(String externalUserid, String text, long tenantId,
                        String unionid, String openid, String studentId, String guardianPhone) {
        long tid;
        try {
            tid = client.resolveTenantId(tenantId);
        } catch (JavaReadonlyClient.JavaQueryError e) {
            Reply r = new Reply();
            r.text = "抱歉，服务尚未完成租户配置，已为您转人工跟进。";
            r.handoff = true;
            return r;
        }
        NluService.IntentResult result;
        try {
            result = nlu.classify(text, tid);
        } catch (JavaReadonlyClient.JavaQueryError e) {
            return handoff(tid, externalUserid, "查询服务暂不可用", Map.of("intent", "degraded"));
        }
        if (result.intent.equals(NluService.TEACHER_SCHEDULE) && result.candidates.size() > 1) {
            int count = bumpClarify(tid, externalUserid);
            if (count >= Math.max(1, props.clarifyLimit)) {
                clearClarify(tid, externalUserid);
                return handoff(tid, externalUserid, "多次澄清未确认老师",
                        Map.of("intent", result.intent, "clarify_count", String.valueOf(count)));
            }
            Reply r = new Reply();
            StringBuilder sb = new StringBuilder("机构有多位同名老师：");
            for (int i = 0; i < result.candidates.size(); i++) {
                if (i > 0) sb.append("、");
                Map<String, String> c = result.candidates.get(i);
                sb.append(c.get("name"));
                if (!c.get("subject").isEmpty() || !c.get("campus").isEmpty()) {
                    sb.append("（").append(c.get("subject")).append("·").append(c.get("campus")).append("）");
                }
            }
            r.text = sb.append("。请问您想查哪一位？").toString();
            return r;
        }
        clearClarify(tid, externalUserid);

        if (result.intent.equals(NluService.BIND_GUARDIAN)) {
            boolean hasIdentity = !str(externalUserid).isEmpty()
                    || !str(unionid).isEmpty() || !str(openid).isEmpty();
            if (hasIdentity && !str(studentId).isEmpty() && !str(guardianPhone).isEmpty()) {
                try {
                    bindingSubmission.submit(
                            new com.reservation.agent.dto.AgentAdminDTO.BindingSubmitRequest(
                                    tid, emptyToNull(externalUserid), emptyToNull(openid),
                                    emptyToNull(unionid), studentId, "", guardianPhone));
                    Reply r = new Reply();
                    r.text = "绑定申请已提交，请等待教务老师核对手机号归属后生效；审核通过前暂不能查询个人安排。";
                    return r;
                } catch (AgentConsoleService.AgentAdminException e) {
                    if (e.getCode() == 409) {
                        Reply r = new Reply();
                        r.text = e.getMessage();
                        return r;
                    }
                    return handoff(tid, externalUserid, "绑定申请提交失败", Map.of("intent", result.intent));
                }
            }
            return handoff(tid, externalUserid, "绑定孩子",
                    Map.of("intent", result.intent, "guide", "请联系教务登记绑定，审核通过后即可查询孩子安排"));
        }

        if (result.intent.equals(NluService.CHANGE_REQUEST)
                || result.intent.equals(NluService.COMPLAINT)
                || result.intent.equals(NluService.ENROLL_REQUEST)) {
            String reason = result.intent.equals(NluService.CHANGE_REQUEST) ? "请假/调课"
                    : result.intent.equals(NluService.COMPLAINT) ? "投诉建议" : "报名咨询";
            return handoff(tid, externalUserid, reason, Map.of("intent", result.intent));
        }

        if (result.intent.equals(NluService.MY_SCHEDULE)) {
            List<Map<String, String>> children = identity.resolveChildren(tid, externalUserid, unionid, openid);
            if (children.isEmpty()) {
                Reply r = new Reply();
                r.text = "为保护孩子信息，请先完成手机号绑定并等待教务审核后再查询个人安排。";
                return r;
            }
            try {
                List<String> ids = new ArrayList<>();
                for (Map<String, String> c : children) ids.add(c.get("student_id"));
                JsonNode grouped = client.queryStudentSchedule(tid, ids, result.start, result.end);
                return formatMy(grouped);
            } catch (JavaReadonlyClient.JavaQueryError e) {
                return handoff(tid, externalUserid, "个人安排查询暂不可用", Map.of("intent", result.intent));
            }
        }

        if (result.intent.equals(NluService.TEACHER_SCHEDULE) || result.intent.equals(NluService.COURSE_SCHEDULE)) {
            try {
                String teacherId = result.teacherId;
                if (teacherId == null && result.teacherName != null && !result.teacherName.isEmpty()) {
                    JsonNode matches = client.queryTeachers(tid, result.teacherName);
                    if (matches.isArray() && matches.size() == 1) {
                        teacherId = matches.get(0).path("teacherId").asText("");
                    }
                }
                if (result.intent.equals(NluService.TEACHER_SCHEDULE) && (teacherId == null || teacherId.isEmpty())) {
                    return formatSchedule("相关课程", List.of());
                }
                JsonNode rows = client.queryPublicSchedule(tid,
                        result.intent.equals(NluService.TEACHER_SCHEDULE) ? teacherId : null,
                        result.intent.equals(NluService.COURSE_SCHEDULE) ? result.courseName : null,
                        result.start, result.end);
                String title = result.teacherName != null ? result.teacherName
                        : result.courseName != null ? result.courseName : "相关课程";
                List<JsonNode> rowList = new ArrayList<>();
                if (rows != null && rows.isArray()) rows.forEach(rowList::add);
                return formatSchedule(title, rowList);
            } catch (JavaReadonlyClient.JavaQueryError e) {
                return handoff(tid, externalUserid, "课表查询暂不可用", Map.of("intent", result.intent));
            }
        }

        if (result.intent.equals(NluService.CHITCHAT)) {
            Reply r = new Reply();
            r.text = "您好，我可以查询老师课表、课程时间与地点，有问题请直接说明。";
            return r;
        }
        return handoff(tid, externalUserid, "暂时无法回答您的问题", Map.of("intent", result.intent));
    }

    private Reply formatSchedule(String title, List<JsonNode> rows) {
        Reply r = new Reply();
        if (rows.isEmpty()) {
            r.text = "暂未查询到相关安排，可能是该时段课表尚未公布；您也可以回复「转人工」由老师确认。";
            r.handoff = true;
            return r;
        }
        StringBuilder sb = new StringBuilder("已为您查询到").append(title).append("的安排：");
        for (JsonNode row : rows) {
            Map<String, Object> item = rowNode(row);
            r.rows.add(item);
            sb.append("\n· ").append(fmtTime(str(item.get("startLocal")), str(item.get("endLocal"))))
                    .append("　").append(str(item.get("courseName")));
            String room = str(item.get("scheduleName"));
            if (!room.isEmpty()) sb.append("　").append(room);
            sb.append("　").append(str(item.get("teacherName")));
        }
        r.text = sb.toString();
        return r;
    }

    private Reply formatMy(JsonNode grouped) {
        Reply r = new Reply();
        if (grouped == null || !grouped.isArray() || grouped.isEmpty()) {
            r.text = "暂未查询到您名下孩子的课程安排；如需核实，回复「转人工」由教务老师确认。";
            r.handoff = true;
            return r;
        }
        StringBuilder out = new StringBuilder();
        boolean hasRows = false;
        for (JsonNode group : grouped) {
            JsonNode rowsNode = group.path("rows");
            if (!rowsNode.isArray() || rowsNode.isEmpty()) continue;
            hasRows = true;
            if (out.length() > 0) out.append("\n\n");
            out.append("孩子（").append(group.path("studentName").asText("")).append("）：");
            for (JsonNode row : rowsNode) {
                Map<String, Object> item = rowNode(row);
                r.rows.add(item);
                out.append("\n· ").append(fmtTime(str(item.get("startLocal")), str(item.get("endLocal"))))
                        .append("　").append(str(item.get("courseName")));
                String room = str(item.get("scheduleName"));
                if (!room.isEmpty()) out.append("　").append(room);
                out.append("　").append(str(item.get("teacherName")));
            }
        }
        if (!hasRows) {
            r.text = "暂未查询到您名下孩子的课程安排；如需核实，回复「转人工」由教务老师确认。";
            r.handoff = true;
        } else {
            r.text = out.toString();
        }
        return r;
    }

    private Reply handoff(long tenantId, String externalUserid, String reason, Map<String, String> context) {
        String ticketId = null;
        try {
            ticketId = db.createTicket(tenantId, context.getOrDefault("intent", "unknown"),
                    reason, sanitizeContext(context), externalUserid);
        } catch (IllegalStateException ignored) { }
        Reply r = new Reply();
        r.handoff = true;
        r.handoffReason = reason;
        r.ticketId = ticketId;
        r.text = ticketId == null
                ? "好的，" + reason + "已转人工，教务老师会尽快联系您。"
                : "好的，" + reason + "已为您登记（工单编号：" + ticketId + "），教务老师会在工作时间内联系您，请留意消息。";
        return r;
    }

    private void recordLogSafe(long tenantId, String msgId, String direction, String content,
                               String channel, String externalUserid, String intent,
                               String replyStatus, Integer latencyMs) {
        if (!db.isEnabled()) return;
        try {
            long logId = db.logMessage(tenantId, msgId, direction, content, channel,
                    externalUserid, replyStatus, latencyMs);
            if (logId > 0) contentStore.saveEncryptedContent(tenantId, logId, content);
        } catch (Exception ignored) { }
    }

    private int bumpClarify(long tenantId, String user) {
        if (!props.redisEnabled) return props.clarifyLimit;
        String key = "agent:session:" + tenantId + ":" + user;
        try {
            String raw = redis.opsForValue().get(key);
            int count = 0;
            if (raw != null && !raw.isEmpty()) {
                JsonNode node = mapper.readTree(raw);
                if (node != null) count = node.path("clarify_count").asInt(0);
            }
            count++;
            redis.opsForValue().set(key, "{\"clarify_count\":" + count + "}", Duration.ofSeconds(1800));
            return count;
        } catch (Exception e) {
            return props.clarifyLimit;
        }
    }

    private void clearClarify(long tenantId, String user) {
        if (!props.redisEnabled) return;
        try { redis.delete("agent:session:" + tenantId + ":" + user); } catch (Exception ignored) { }
    }

    private static Map<String, Object> rowNode(JsonNode row) {
        Map<String, Object> item = new LinkedHashMap<>();
        item.put("startLocal", row.path("startLocal").asText(""));
        item.put("endLocal", row.path("endLocal").asText(""));
        item.put("courseName", row.path("courseName").asText(""));
        item.put("teacherName", row.path("teacherName").asText(""));
        item.put("scheduleName", row.path("scheduleName").asText(""));
        return item;
    }

    private static String fmtTime(String start, String end) {
        String s = safe(start).replace('T', ' ');
        String e = safe(end).replace('T', ' ');
        return (s.length() >= 16 ? s.substring(5, 16) : s) + "–"
                + (e.length() >= 16 ? e.substring(11, 16) : e);
    }

    private String sanitizeContext(Map<String, ?> context) {
        Map<String, String> safe = new LinkedHashMap<>();
        if (context != null) {
            context.forEach((k, v) -> {
                if (SENSITIVE.contains(k)) return;
                String text = PHONE_RE.matcher(safe(String.valueOf(v))).replaceAll("[手机号]");
                safe.put(k, text.substring(0, Math.min(200, text.length())));
            });
        }
        try {
            return mapper.writeValueAsString(safe);
        } catch (Exception e) {
            return "{}";
        }
    }

    private static long parseLong(Object value, long fallback) {
        if (value == null) return fallback;
        try { return Long.parseLong(String.valueOf(value)); } catch (Exception e) { return fallback; }
    }
    private static String str(Object value) { return value == null ? "" : String.valueOf(value); }
    private static String str(Object value, String fallback) {
        String s = str(value);
        return s.isEmpty() ? fallback : s;
    }
    private static String emptyToNull(String s) { return s == null || s.isEmpty() ? null : s; }
    private static String safe(String s) { return s == null ? "" : s; }
}
