package com.classroom.service;

import com.classroom.common.RoleConst;
import com.classroom.metrics.BizMetrics;
import com.classroom.ws.WsRoomRegistry;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 课堂信令子类型路由（服务端强控核心）。
 *
 * <p>课堂 WebSocket 的 {@code /signal} 通道原先是「无差别透明转发」，业务语义全在前端，导致
 * 点名/举手批准/全员禁言/摄像头状态/聊天禁言都落不了服务端权威闭环。本服务在
 * {@link com.classroom.ws.ClassroomSignalHandler} 收到消息时按 {@code type} 路由，统一做三件事：
 * <ol>
 *   <li>变更服务端权威态（{@link ClassroomLiveState}）；</li>
 *   <li>向房间广播「权威消息」——客户端只认权威消息，不再依赖各自本地的伪实现；</li>
 *   <li>把事件写入教学环节流水（{@link TeachingSessionService#appendEvent}，F4-18）。</li>
 * </ol>
 *
 * <p>已知类型：hand（举手）/ hand:approve（批准开麦）/ mute-all（全员禁言）/ cam-state（摄像头状态）/
 * chat（聊天，服务端强制禁言拦截）/ wb:grant（白板协作授权）/ screen-state（屏幕共享，仅教师发布）/
 * screen:bind（per-peer mid 映射，仅教师发布、只单播目标学生）/ screen:resync（请教师重发）。
 * 未知类型由 handler 兜底转发。</p>
 */
@Slf4j
@Service
public class ClassroomSignalService {

    private final WsRoomRegistry registry;
    /** 业务指标（按 type 分桶，用于看"哪类信令异常多"） */
    private final BizMetrics metrics;
    private final ClassroomLiveState liveState;
    private final TeachingSessionService teachingSession;
    private final ObjectMapper objectMapper;

    // [REFRESH-PROBE] 临时埋点，验证完前端宽限（当前 3000ms）后可整段删除。
    // leave/join 各自记到达时刻：正向算 leave→join 间隔，反向算 join→leave 乱序间隔。
    // 5 分钟 TTL：上下课/换课堂的旧样本不能混进下一次量测。
    private static final Map<String, Long> REFRESH_LEAVE_AT = new ConcurrentHashMap<>();
    private static final Map<String, Long> REFRESH_JOIN_AT = new ConcurrentHashMap<>();
    private static final long REFRESH_PROBE_TTL_MS = 300_000L;

    public ClassroomSignalService(WsRoomRegistry registry, ClassroomLiveState liveState,
                                 TeachingSessionService teachingSession, ObjectMapper objectMapper,
                                BizMetrics metrics) {
        this.registry = registry;
        this.liveState = liveState;
        this.teachingSession = teachingSession;
        this.objectMapper = objectMapper;
        this.metrics = metrics;
    }

    /** 判断该 payload 是否本服务已知业务类型（避免无差别转发已知类型造成双发） */
    public boolean isKnownType(String payload) {
        try {
            JsonNode node = objectMapper.readTree(payload);
            if (!node.isObject()) return false;
            String type = node.path("type").asText(null);
            return type != null && KNOWN.contains(type);
        } catch (Exception e) {
            return false;
        }
    }

    private static final java.util.Set<String> KNOWN = java.util.Set.of(
            "hand", "hand:approve", "mute-all", "cam-state", "chat", "wb:grant", "screen-state",
            "screen:bind", "screen:resync", "rtc-peer-join");

    public void handleIncoming(String scheduleId, String userId, String role, String payload, String sessionId) {
        try {
            JsonNode node = objectMapper.readTree(payload);
            String type = node.path("type").asText(null);
            if (type == null) return;
            metrics.signal(type);
            // [REFRESH-PROBE] 放在路由前统一记到达时刻：rtc-peer-leave 走 default 广播、
            // rtc-peer-join 走 handlePeerJoin，分开记会漏掉「join 到了但被门禁拦掉」的样本。
            probeRefreshSignal(scheduleId, node, type);
            switch (type) {
                case "hand" -> handleHand(scheduleId, userId, node);
                case "hand:approve" -> handleHandApprove(scheduleId, role, node);
                case "mute-all" -> handleMuteAll(scheduleId, role, node);
                case "cam-state" -> handleCamState(scheduleId, userId, node);
                case "chat" -> handleChat(scheduleId, userId, role, node);
                case "wb:grant" -> handleWbGrant(scheduleId, role, node);
                case "screen-state" -> handleScreenState(scheduleId, userId, role, node);
                case "screen:bind" -> handleScreenBind(scheduleId, userId, role, node);
                case "screen:resync" -> handleScreenResync(scheduleId, userId, node);
                case "rtc-peer-join" -> handlePeerJoin(scheduleId, payload, node, sessionId);
                default -> registry.broadcastSignalExcept(scheduleId, payload, sessionId);
            }
        } catch (Exception e) {
            log.warn("信令路由处理异常: scheduleId={}, type=?, err={}", scheduleId, e.getMessage());
        }
    }

    /**
     * [REFRESH-PROBE] 临时埋点：记录 rtc-peer-leave / rtc-peer-join 的到达时刻并输出间隔。
     * 只写日志，不改权威态、不改转发，验证完 1s 网格宽限后可整段删除。
     * withinGrace 的 3000 与前端 MeshRtcEngine.leaveGraceMs 对齐，改窗口时这里同步改。
     */
    private void probeRefreshSignal(String scheduleId, JsonNode node, String type) {
        if (!"rtc-peer-leave".equals(type) && !"rtc-peer-join".equals(type)) return;
        String from = node.path("from").asText("");
        if (from.isEmpty()) return;
        String key = scheduleId + "|" + from;
        long now = System.currentTimeMillis();
        if ("rtc-peer-leave".equals(type)) {
            Long joinAt = REFRESH_JOIN_AT.remove(key);
            if (joinAt != null && now - joinAt >= 0 && now - joinAt <= REFRESH_PROBE_TTL_MS) {
                log.info("[REFRESH-PROBE] join→leave 反向乱序(信令) scheduleId={}, uid={}, gapMs={}",
                        scheduleId, from, now - joinAt);
            }
            REFRESH_LEAVE_AT.entrySet().removeIf(e -> now - e.getValue() > REFRESH_PROBE_TTL_MS);
            REFRESH_LEAVE_AT.put(key, now);
        } else {
            Long leaveAt = REFRESH_LEAVE_AT.remove(key);
            if (leaveAt != null && now - leaveAt >= 0 && now - leaveAt <= REFRESH_PROBE_TTL_MS) {
                long gapMs = now - leaveAt;
                log.info("[REFRESH-PROBE] leave→join(信令) scheduleId={}, uid={}, gapMs={}, withinGrace={}",
                        scheduleId, from, gapMs, gapMs <= 3000);
            }
            REFRESH_JOIN_AT.entrySet().removeIf(e -> now - e.getValue() > REFRESH_PROBE_TTL_MS);
            REFRESH_JOIN_AT.put(key, now);
        }
    }

    // ------------------------------------------------------------------
    // 各类型处理
    // ------------------------------------------------------------------

    private void handleHand(String scheduleId, String userId, JsonNode node) {
        boolean raised = node.path("raised").asBoolean(false);
        String name = node.path("displayName").asText(userId);
        boolean wasGranted = liveState.isMicGranted(scheduleId, userId);
        liveState.setHand(scheduleId, userId, raised);
        String msg = json("hand:state", scheduleId, userId, name, "raised", raised);
        registry.broadcastSignal(scheduleId, msg);
        teachingSession.appendEvent(scheduleId, "hand", Map.of("userId", userId, "raised", raised));
        // 放下手 = 撤销开麦批准：服务端权威态 + 广播，确保所有端图标一致
        if (!raised && wasGranted) {
            liveState.revokeMic(scheduleId, userId);
            registry.broadcastSignal(scheduleId, grantMsg(userId, false, "hand_down"));
            teachingSession.appendEvent(scheduleId, "mic_revoke", Map.of("userId", userId, "reason", "hand_down"));
        }
    }

    /**
     * 批准 / 撤回开麦（教师端「批准开麦」与「已批准」是同一个按钮的两种动作）。
     *
     * <p>{@code granted=false} 是「教师撤回」：撤销发言权**并**取消该生的举手，
     * 让他回到完全未举手的默认态（教师端该行按钮整体消失，需重新举手再批准）。</p>
     */
    private void handleHandApprove(String scheduleId, String role, JsonNode node) {
        if (!isTeacherOrManager(role)) return;
        String target = node.path("userId").asText(null);
        if (target == null) return;
        boolean granted = node.path("granted").asBoolean(true);

        if (granted) {
            // 只批准仍在举手的学生——学生已放下手后迟到的批准一律忽略，避免"幽灵授权"
            if (!Boolean.TRUE.equals(liveState.hands(scheduleId).get(target))) return;
            if (liveState.isMicGranted(scheduleId, target)) return;   // 幂等：重复点击不重复广播
            liveState.grantMic(scheduleId, target);
            registry.broadcastSignal(scheduleId, grantMsg(target, true, "teacher_approve"));
            teachingSession.appendEvent(scheduleId, "hand_approve", Map.of("userId", target));
            return;
        }

        // 撤回：先撤授权再清举手，两条广播都要发（只发一条会让某一端图标停在错状态）
        liveState.revokeMic(scheduleId, target);
        liveState.setHand(scheduleId, target, false);
        registry.broadcastSignal(scheduleId, grantMsg(target, false, "teacher_revoke"));
        registry.broadcastSignal(scheduleId, json("hand:state", scheduleId, target, null, "raised", false));
        teachingSession.appendEvent(scheduleId, "hand_revoke", Map.of("userId", target, "by", "teacher"));
    }

    private void handleMuteAll(String scheduleId, String role, JsonNode node) {
        if (!isTeacherOrManager(role)) return;
        boolean muted = node.path("muted").asBoolean(true);
        liveState.setMuted(scheduleId, muted);
        String msg = json("mute:state", scheduleId, null, null, "muted", muted);
        registry.broadcastSignal(scheduleId, msg);
        teachingSession.appendEvent(scheduleId, "mute_all", Map.of("muted", muted));
        // 全员静音 = 收回所有发言权（举手保留 → 学生回「等待批准」，解除静音后需重新批准）。
        // 只清内存不广播的话，各端会停在「发言中」红色态却一句话也发不出去。
        if (muted) {
            liveState.revokeAllMicGrants(scheduleId).forEach(u -> {
                registry.broadcastSignal(scheduleId, grantMsg(u, false, "mute_all"));
                teachingSession.appendEvent(scheduleId, "mic_revoke", Map.of("userId", u, "reason", "mute_all"));
            });
        }
    }

    private void handleCamState(String scheduleId, String userId, JsonNode node) {
        boolean on = node.path("on").asBoolean(true);
        // silent：进房默认关闭摄像头/批量同步时只更新标记，不弹「XX 摄像头已关闭」
        boolean silent = node.path("silent").asBoolean(false);
        liveState.setCamera(scheduleId, userId, !on);
        String msg = "{\"type\":\"cam:state\",\"userId\":" + q(userId) + ",\"on\":" + on
                + (silent ? ",\"silent\":true" : "") + "}";
        registry.broadcastSignal(scheduleId, msg);
        teachingSession.appendEvent(scheduleId, "camera", Map.of("userId", userId, "on", on));
    }

    private void handleChat(String scheduleId, String userId, String role, JsonNode node) {
        // 服务端强制禁言：被全员禁言且非教师/管理员，直接拦截并回拒
        if (liveState.isMuted(scheduleId) && !isTeacherOrManager(role)) {
            String rejected = "{\"type\":\"chat:rejected\",\"reason\":\"muted\"}";
            registry.sendSignalToUser(scheduleId, userId, rejected);
            teachingSession.appendEvent(scheduleId, "chat_blocked", Map.of("userId", userId));
            return;
        }
        String text = node.path("text").asText("");
        if (text.isBlank()) return;
        String name = node.path("displayName").asText(userId);
        long ts = System.currentTimeMillis();
        String msg = "{\"type\":\"chat:msg\",\"userId\":" + q(userId)
                + ",\"displayName\":" + q(name) + ",\"text\":" + q(text) + ",\"ts\":" + ts + "}";
        registry.broadcastSignal(scheduleId, msg);
        teachingSession.appendEvent(scheduleId, "chat", Map.of("userId", userId));
    }

    private void handleWbGrant(String scheduleId, String role, JsonNode node) {
        if (!isTeacherOrManager(role)) return;
        String target = node.path("userId").asText(null);
        boolean grant = node.path("grant").asBoolean(true);
        if (target == null) return;
        if (grant) liveState.grantWhiteboard(scheduleId, target);
        else liveState.revokeWhiteboard(scheduleId, target);
        String msg = "{\"type\":\"wb:grant:state\",\"userId\":" + q(target) + ",\"grant\":" + grant + "}";
        registry.broadcastSignal(scheduleId, msg);
        teachingSession.appendEvent(scheduleId, "wb_grant", Map.of("userId", target, "grant", grant));
    }

    /**
     * 屏幕共享状态（2026-11-30 方案 B）：仅教师可发布，服务端维护唯一当前共享者。
     * 非教师即便伪造 payload，也会被 ClassroomPublishGuard + 这里的角色复核双重拦下。
     */
    private void handleScreenState(String scheduleId, String userId, String role, JsonNode node) {
        if (!RoleConst.isTeacher(role)) {
            log.warn("screen-state 被拒（非教师）: scheduleId={}, userId={}, role={}", scheduleId, userId, role);
            return;
        }
        boolean on = node.path("on").asBoolean(false);
        boolean withAudio = node.path("withAudio").asBoolean(false);
        String displayName = node.path("displayName").asText(userId);
        // 两重跨端标识 + 下发方式随 screen-state 下发：
        //   trackId  = 屏幕视频轨原生 id（SDP msid 的 track 部分，部分浏览器接收端会重生成）
        //   streamId = 发送端 screenStream.id
        //   mode     = replace（复用摄像头 m-line，接收端不会收到新 ontrack）
        //              / add（新增视频轨，需要识别）
        String trackId = node.path("trackId").asText("");
        String streamId = node.path("streamId").asText("");
        String mode = node.path("mode").asText("add");
        // 双流语义映射：epoch 标识本轮共享，seq 单调递增，bindings 为 per-peer mid 映射。
        // trackId / streamId 保留给旧客户端降级，不再是权威判据。
        String epoch = node.path("epoch").asText("");
        int seq = node.path("seq").asInt(0);
        String bindings = normalizeBindings(node.path("bindings").asText(""));
        // 2026-12-03：教师发的 state / bind / 学生发的 resync 共用同一 traceId。
        // 之前服务端只打 seq/epoch，学生端「没收到」时无法判断是没发、被 seq 校验
        // 丢掉，还是根本没到客户端；统一 trace 后一次日志即可定位断点。
        String traceId = node.path("traceId").asText("");
        log.info("screen-state: scheduleId={}, userId={}, on={}, mode={}, epoch={}, seq={}, trace={}, bindings={}, withAudio={}",
                scheduleId, userId, on, mode, epoch, seq, traceId, bindings, withAudio);
        ClassroomLiveState.ScreenShareState current = liveState.screenShare(scheduleId);
        if (on) {
            // 同一轮共享里，旧 seq 的重协商结果不能覆盖新的 mid 映射
            if (current != null && !epoch.isEmpty() && epoch.equals(current.getEpoch())
                    && seq < current.getSeq()) {
                // 这条丢弃会让权威 state 停在旧值、学生端 screenOwner 也可能定不下来；
                // 必须把 trace 和双方 seq 打出来，否则只见「学生没画面」查不到根因。
                log.warn("screen-state 丢弃过期 seq: scheduleId={}, trace={}, current={}, got={}",
                        scheduleId, traceId, current.getSeq(), seq);
                return;
            }
            liveState.setScreenShare(scheduleId, userId, displayName, withAudio,
                    trackId, streamId, mode, epoch, seq, bindings, traceId);
            registry.broadcastSignal(scheduleId,
                    screenStateMsg(userId, displayName, true, withAudio,
                            trackId, streamId, mode, epoch, seq, bindings, traceId));
            teachingSession.appendEvent(scheduleId, "screen:state",
                    Map.of("userId", userId, "on", true, "withAudio", withAudio, "mode", mode));
            return;
        }
        if (current == null || !userId.equals(current.getUserId())) return;
        liveState.clearScreenShare(scheduleId);
        registry.broadcastSignal(scheduleId,
                screenStateMsg(userId, current.getDisplayName(), false, false, "", "", "",
                        current.getEpoch(), current.getSeq(), "[]", traceId));
        teachingSession.appendEvent(scheduleId, "screen:state", Map.of("userId", userId, "on", false));
    }

    /**
     * 教师把某个 peer 的 mid 映射单播给它。
     *
     * <p>以前 bindings 随 screen-state 全房广播，一个学生刷新引发的重协商会让所有学生
     * 都去复核 / 重挂流，表现为「一端刷新，其他端的画面也跟着闪」。现在只做三件事：
     * 教师身份复核、合并进权威 bindings（供迟到/刷新者补发）、只发给 to 指定的人。</p>
     */
    private void handleScreenBind(String scheduleId, String userId, String role, JsonNode node) {
        // 2026-12-03：这几道校验过去都是静默 return，学生端只看到「没有权威映射」，
        // 无法分辨是教师没发、被 seq 拦下，还是发了但客户端没收到。统一打 trace
        // 和具体原因，和教师端 [SS] 日志、学生端 [SS] 日志用同一个 id 对齐。
        String traceId = node.path("traceId").asText("");
        String epoch = node.path("epoch").asText("");
        int seq = node.path("seq").asInt(0);
        String to = node.path("to").asText("");
        if (!RoleConst.isTeacher(role)) {
            rejectBind("非教师", scheduleId, traceId, userId, to, seq, epoch);
            return;
        }
        if (to.isEmpty() || to.equals(userId)) {
            rejectBind("to 为空或发给自己", scheduleId, traceId, userId, to, seq, epoch);
            return;
        }
        ClassroomLiveState.ScreenShareState current = liveState.screenShare(scheduleId);
        if (current == null || !userId.equals(current.getUserId())) {
            rejectBind("不是当前共享者", scheduleId, traceId, userId, to, seq, epoch);
            return;
        }
        if (!epoch.isEmpty() && !epoch.equals(current.getEpoch())) {
            rejectBind("上一轮迟到映射", scheduleId, traceId, userId, to, seq, epoch);
            return;
        }
        // resync 重发时教师端会递增 seq，正是靠这条校验放行；旧 seq 不能覆盖新映射。
        if (seq <= 0 || seq < current.getSeq()) {
            log.warn("screen:bind 丢弃过期 seq: reason=旧版本不能覆盖, scheduleId={}, trace={}, "
                            + "from={}, to={}, seq={}, current={}",
                    scheduleId, traceId, userId, to, seq, current.getSeq());
            return;
        }
        String camera = node.path("camera").asText("");
        String screen = node.path("screen").asText("");
        if (screen.isEmpty()) {
            rejectBind("没有屏幕 m-line", scheduleId, traceId, userId, to, seq, epoch);
            return;
        }
        // 方案 A（2026-12-03）：系统音 mid 随 bind 透传。audio 可为空（浏览器不支持/教师
        // 未勾选系统音），空值时学生端不建播放链路，画面行为完全不变。
        String audio = node.path("audio").asText("");
        String bindings = mergeBinding(current.getBindings(), to, camera, screen, audio);
        liveState.updateScreenBindings(scheduleId, seq, bindings);
        String msg = screenBindMsg(userId, to, epoch.isEmpty() ? current.getEpoch() : epoch,
                seq, camera, screen, audio, traceId);
        registry.sendSignalToUser(scheduleId, to, msg);
        log.info("screen:bind: scheduleId={}, from={}, to={}, camera={}, screen={}, audio={}, seq={}, trace={}",
                scheduleId, userId, to, camera, screen, audio, seq, traceId);
    }

    /** screen:bind 拒绝原因统一出口：便于按 trace 一次串起教师重发与学生未收到。 */
    private void rejectBind(String reason, String scheduleId, String traceId,
                            String userId, String to, int seq, String epoch) {
        log.warn("screen:bind 丢弃: reason={}, scheduleId={}, trace={}, from={}, to={}, seq={}, epoch={}",
                reason, scheduleId, traceId, userId, to, seq, epoch);
    }

    /** 合并单个 peer 的 mid 映射进权威数组；新项覆盖同 peerId 的旧项。 */
    private String mergeBinding(String raw, String peerId, String camera, String screen, String audio) {
        com.fasterxml.jackson.databind.node.ArrayNode arr = objectMapper.createArrayNode();
        try {
            JsonNode parsed = objectMapper.readTree(raw == null ? "" : raw);
            if (parsed != null && parsed.isArray()) {
                for (JsonNode item : parsed) {
                    if (item != null && item.isObject()
                            && !peerId.equals(item.path("peerId").asText(""))) arr.add(item);
                }
            }
        } catch (Exception e) {
            // 权威态里的 bindings 损坏：以本次单播为起点重建，不让坏数据阻断共享
        }
        com.fasterxml.jackson.databind.node.ObjectNode item = arr.addObject();
        item.put("peerId", peerId);
        item.put("camera", camera);
        item.put("screen", screen);
        // 方案 A：audio mid 存进权威 bindings，迟到学生进入课堂时 bindingFor()
        // 才能把它一并补发；否则只有实时 bind 带 audio，刷新后系统音永远丢失。
        item.put("audio", audio == null ? "" : audio);
        try {
            return objectMapper.writeValueAsString(arr);
        } catch (Exception e) {
            return "[]";
        }
    }

    /** 从权威 bindings 里取指定用户的那一条；没有 mid 时返回 null。 */
    private JsonNode bindingFor(String raw, String peerId) {
        try {
            JsonNode parsed = objectMapper.readTree(raw == null ? "" : raw);
            if (parsed == null || !parsed.isArray()) return null;
            for (JsonNode item : parsed) {
                if (item != null && item.isObject()
                        && peerId.equals(item.path("peerId").asText(""))) return item;
            }
        } catch (Exception e) {
            return null;
        }
        return null;
    }

    /**
     * WebRTC rejoin：带 {@code to} 时只单播给目标 peer，不带则维持原来的房间广播。
     *
     * <p>教师因为某一条 PC 卡住而重建时，必须只让那一个学生拆 PC。若广播 rejoin，
     * 全班学生都会重建并清空本地 mid 状态，但教师只为一条连接标脏并重发 bind，
     * 其余学生就会「共享区空、摄像头也可能被重建时序挡掉」。</p>
     */
    private void handlePeerJoin(String scheduleId, String payload, JsonNode node, String sessionId) {
        String to = node.path("to").asText("");
        if (!to.isEmpty()) {
            registry.sendSignalToUser(scheduleId, to, payload);
            log.info("rtc-peer-join 单播: scheduleId={}, to={}", scheduleId, to);
        } else {
            registry.broadcastSignalExcept(scheduleId, payload, sessionId);
        }
    }

    /** 规范化 per-peer mid 映射：只接受数组，重序列化后再拼进下行 JSON，避免注入。 */
    private String normalizeBindings(String raw) {
        if (raw == null || raw.isEmpty()) return "[]";
        try {
            JsonNode arr = objectMapper.readTree(raw);
            if (!arr.isArray() || arr.size() > 32) return "[]";
            return objectMapper.writeValueAsString(arr);
        } catch (Exception e) {
            return "[]";
        }
    }

    // ------------------------------------------------------------------
    // 工具
    // ------------------------------------------------------------------

    /**
     * 接收端等不到屏幕画面时的「请重发屏幕轨」请求。
     *
     * <p>不是权威状态，只做两件事：把 {@code from} 换成连接身份（防伪造，
     * 否则任何成员都能让教师去重建与任意 peer 的连接）、只单播给当前共享者
     * （避免房间里每个人都触发一次重建）。</p>
     */
    private void handleScreenResync(String scheduleId, String userId, JsonNode node) {
        String to = node.path("to").asText("");
        // 学生请求重发时带上本轮 bind 的 traceId，服务端原样转给教师；
        // 教师重发的 bind 沿用同一 id，三段日志才能证明「请求 → 重发 → 收到」。
        String traceId = node.path("traceId").asText("");
        if (to.isEmpty() || to.equals(userId)) return;
        ClassroomLiveState.ScreenShareState current = liveState.screenShare(scheduleId);
        if (current == null || !to.equals(current.getUserId())) return;   // 目标不是当前共享者
        registry.sendSignalToUser(scheduleId, to,
                "{\"type\":\"screen:resync\",\"from\":" + q(userId) + ",\"to\":" + q(to)
                        + ",\"traceId\":" + q(traceId) + "}");
        log.info("screen:resync: scheduleId={}, from={}, to={}, trace={}", scheduleId, userId, to, traceId);
    }

    private boolean isTeacherOrManager(String role) {
        return "teacher".equals(role) || "manager".equals(role) || "admin".equals(role);
    }

    private String json(String type, String scheduleId, String userId, String name, String flag, boolean value) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"type\":").append(q(type));
        if (userId != null) sb.append(",\"userId\":").append(q(userId));
        if (name != null) sb.append(",\"displayName\":").append(q(name));
        if (flag != null) sb.append(",\"").append(flag).append("\":").append(value);
        sb.append("}");
        return sb.toString();
    }

    private String q(String s) {
        return "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }

    /** 服务端权威屏幕共享状态：带 role，客户端按成员表复核，不信任前端自带 role。 */
    private String screenStateMsg(String userId, String displayName, boolean on,
                                  boolean withAudio, String trackId, String streamId, String mode,
                                  String epoch, int seq, String bindings, String traceId) {
        return "{\"type\":\"screen-state\",\"on\":" + on
                + ",\"userId\":" + q(userId)
                + ",\"displayName\":" + q(displayName == null ? userId : displayName)
                + ",\"withAudio\":" + withAudio
                + ",\"trackId\":" + q(trackId == null ? "" : trackId)
                + ",\"streamId\":" + q(streamId == null ? "" : streamId)
                + ",\"mode\":" + q(mode == null ? "add" : mode)
                + ",\"epoch\":" + q(epoch == null ? "" : epoch)
                + ",\"seq\":" + seq
                // 透传 trace 给学生端日志；老客户端忽略未知字段，不影响兼容。
                + ",\"traceId\":" + q(traceId == null ? "" : traceId)
                + ",\"bindings\":" + (bindings == null || bindings.isEmpty() ? "[]" : bindings)
                + ",\"role\":\"teacher\"}";
    }

    /** per-peer mid 映射：服务端权威单播，客户端按 to 过滤且不弹窗。 */
    private String screenBindMsg(String from, String to, String epoch, int seq,
                                 String camera, String screen, String audio, String traceId) {
        return "{\"type\":\"screen:bind\",\"from\":" + q(from)
                + ",\"to\":" + q(to)
                + ",\"epoch\":" + q(epoch == null ? "" : epoch)
                + ",\"seq\":" + seq
                + ",\"traceId\":" + q(traceId == null ? "" : traceId)
                + ",\"camera\":" + q(camera == null ? "" : camera)
                + ",\"screen\":" + q(screen == null ? "" : screen)
                // 方案 A：新增 audio 字段，老客户端忽略未知字段即可，兼容不受影响。
                + ",\"audio\":" + q(audio == null ? "" : audio)
                + ",\"role\":\"teacher\"}";
    }

    /**
     * 开麦授权/撤销的权威消息。
     * {@code reason} 让客户端能给对文案（教师撤回 / 全员静音 / 自己放下手），不必靠猜。
     */
    private String grantMsg(String userId, boolean granted, String reason) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"type\":\"mic:grant\",\"userId\":").append(q(userId));
        sb.append(",\"granted\":").append(granted);
        if (reason != null) sb.append(",\"reason\":").append(q(reason));
        sb.append("}");
        return sb.toString();
    }

    /**
     * 新成员进房时，把当前服务端权威态推给它——消除「迟到/刷新者收不到禁言/摄像头/举手/授权」的 bug。
     */
    public void pushInitialState(String scheduleId, String userId) {
        liveState.ensureMuteLoaded(scheduleId);
        boolean muted = liveState.isMuted(scheduleId);
        registry.sendSignalToUser(scheduleId, userId, "{\"type\":\"mute:state\",\"muted\":" + muted + "}");
        liveState.cameras(scheduleId).forEach((u, off) ->
                registry.sendSignalToUser(scheduleId, userId, "{\"type\":\"cam:state\",\"userId\":" + q(u) + ",\"on\":" + !off + "}"));
        liveState.hands(scheduleId).forEach((u, raised) ->
                registry.sendSignalToUser(scheduleId, userId, "{\"type\":\"hand:state\",\"userId\":" + q(u) + ",\"raised\":" + raised + "}"));
        // 重连/刷新恢复「已批准开麦」：静默下发，避免刷新后弹 toast。
        // 带 hand 校验：授权必须蕴含举手（不变式），孤儿授权顺手清掉，否则刷新后会出现
        // 「学生没举手却显示发言中、麦克风还开着」的鬼状态。
        Map<String, Boolean> hands = liveState.hands(scheduleId);
        liveState.micGrants(scheduleId).forEach((u, granted) -> {
            if (!hands.containsKey(u)) {
                liveState.revokeMic(scheduleId, u);
                return;
            }
            registry.sendSignalToUser(scheduleId, userId, "{\"type\":\"mic:grant\",\"userId\":" + q(u)
                    + ",\"granted\":true,\"silent\":true}");
        });
        boolean granted = liveState.isWhiteboardGranted(scheduleId, userId);
        if (granted) {
            registry.sendSignalToUser(scheduleId, userId, "{\"type\":\"wb:grant:state\",\"userId\":" + q(userId) + ",\"grant\":true}");
        }
        // 迟到/刷新学生补上教师当前共享状态（与讲稿 /materials/current 同语义）
        ClassroomLiveState.ScreenShareState screen = liveState.screenShare(scheduleId);
        if (screen != null) {
            registry.sendSignalToUser(scheduleId, userId,
                    screenStateMsg(screen.getUserId(), screen.getDisplayName(), true,
                            screen.isWithAudio(), screen.getTrackId(), screen.getStreamId(),
                            screen.getMode(), screen.getEpoch(), screen.getSeq(),
                            screen.getBindings(), screen.getTraceId()));
            // 迟到 / 刷新的学生只补自己那一条 mid 映射，不广播给房间里的其他人。
            JsonNode bind = bindingFor(screen.getBindings(), userId);
            if (bind != null && !bind.path("screen").asText("").isEmpty()) {
                registry.sendSignalToUser(scheduleId, userId,
                        screenBindMsg(screen.getUserId(), userId, screen.getEpoch(), screen.getSeq(),
                                bind.path("camera").asText(""), bind.path("screen").asText(""),
                                // 方案 A：迟到补发也带上系统音 mid，否则刷新进课堂的学生
                                // 只拿到画面、拿不到声音，且服务端权威态里明明存着。
                                bind.path("audio").asText(""), screen.getTraceId()));
                log.info("screen:bind 补发: scheduleId={}, to={}, seq={}, trace={}",
                        scheduleId, userId, screen.getSeq(), screen.getTraceId());
            }
        }
    }

    /** 小工具：构造事件 data（避免重复 import Map 写法） */
    private static java.util.Map<String, Object> Map(Object... kv) {
        java.util.Map<String, Object> m = new java.util.LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }
}
