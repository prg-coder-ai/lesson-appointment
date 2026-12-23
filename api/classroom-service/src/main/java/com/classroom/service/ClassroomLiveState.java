package com.classroom.service;

import com.classroom.entity.ClassroomRuntimeState;
import com.classroom.mapper.ClassroomRuntimeStateMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.Collections;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 课堂实时运行时态（内存权威态 + 部分落库）。
 *
 * <p><b>P1 教学闭环的核心状态机</b>：把原本只存在前端、刷新即丢的「全员禁言 / 举手 / 摄像头 / 白板协作授权 /
 * 白板快照」收拢为服务端权威态。新成员进房时由对应 handler 把当前态下发，彻底消除
 * 「迟到者/刷新者收不到禁言与摄像头状态」的 bug。</p>
 *
 * <p>设计取舍：高频变更态（举手/摄像头/白板）放内存，审计轨迹写入 {@code classroom_session_record.event_log}；
 * 只有「全员禁言」做 DB 落库（{@code classroom_runtime_state}），因为它的语义最重、且需要重启后恢复。</p>
 */
@Slf4j
@Service
public class ClassroomLiveState {

    private final ClassroomRuntimeStateMapper rtMapper;

    /** scheduleId -> 全员禁言 */
    private final Map<String, Boolean> muteAll = new ConcurrentHashMap<>();
    /** scheduleId -> (userId -> 是否举手) */
    private final Map<String, Map<String, Boolean>> handRaised = new ConcurrentHashMap<>();
    /** scheduleId -> 已被教师批准开麦的学生 userId 集合（F4-14，放下手自动撤销） */
    private final Map<String, Set<String>> micGranted = new ConcurrentHashMap<>();
    /** scheduleId -> (userId -> 摄像头是否关闭) */
    private final Map<String, Map<String, Boolean>> cameraOff = new ConcurrentHashMap<>();
    /** scheduleId -> 被授权编辑白板的学生 userId 集合 */
    private final Map<String, Set<String>> wbGrants = new ConcurrentHashMap<>();
    /** scheduleId -> 当前白板快照(JSON)，用于重连下发与落盘 */
    private final Map<String, String> wbSnapshot = new ConcurrentHashMap<>();
    /** scheduleId -> 当前屏幕共享者（仅教师可发布；内存态，进房补发用） */
    private final Map<String, ScreenShareState> screenShare = new ConcurrentHashMap<>();

    public ClassroomLiveState(ClassroomRuntimeStateMapper rtMapper) {
        this.rtMapper = rtMapper;
    }

    // ------------------------------------------------------------------
    // 全员禁言（内存 + 落库）
    // ------------------------------------------------------------------

    /** 进房/重连时加载 DB 中已持久化的禁言态，保证重启后可恢复 */
    public void ensureMuteLoaded(String scheduleId) {
        if (muteAll.containsKey(scheduleId)) return;
        try {
            ClassroomRuntimeState r = rtMapper.selectById(scheduleId);
            muteAll.put(scheduleId, r != null && Boolean.TRUE.equals(r.getMuteAll()));
        } catch (Exception e) {
            muteAll.put(scheduleId, false);
        }
    }

    public boolean isMuted(String scheduleId) {
        return muteAll.getOrDefault(scheduleId, false);
    }

    public void setMuted(String scheduleId, boolean muted) {
        muteAll.put(scheduleId, muted);
        try {
            ClassroomRuntimeState r = rtMapper.selectById(scheduleId);
            if (r == null) {
                r = new ClassroomRuntimeState();
                r.setScheduleId(scheduleId);
                r.setMuteAll(muted);
                r.setUpdatedAt(LocalDateTime.now());
                rtMapper.insert(r);
            } else {
                r.setMuteAll(muted);
                r.setUpdatedAt(LocalDateTime.now());
                rtMapper.updateById(r);
            }
        } catch (Exception e) {
            log.warn("全员禁言落库失败(内存态仍生效): scheduleId={}, muted={}", scheduleId, muted);
        }
    }

    // ------------------------------------------------------------------
    // 举手
    // ------------------------------------------------------------------

    public void setHand(String scheduleId, String userId, boolean raised) {
        Map<String, Boolean> m = handRaised.computeIfAbsent(scheduleId, k -> new ConcurrentHashMap<>());
        if (raised) m.put(userId, true);
        else m.remove(userId);
    }

    public Map<String, Boolean> hands(String scheduleId) {
        return handRaised.getOrDefault(scheduleId, Collections.emptyMap());
    }

    // ------------------------------------------------------------------
    // 批准开麦（举手期间有效，放下手自动撤销）
    // ------------------------------------------------------------------

    public void grantMic(String scheduleId, String userId) {
        micGranted.computeIfAbsent(scheduleId, k -> ConcurrentHashMap.newKeySet()).add(userId);
    }

    public void revokeMic(String scheduleId, String userId) {
        Set<String> s = micGranted.get(scheduleId);
        if (s != null) s.remove(userId);
    }

    public boolean isMicGranted(String scheduleId, String userId) {
        return micGranted.getOrDefault(scheduleId, Collections.emptySet()).contains(userId);
    }

    public Map<String, Boolean> micGrants(String scheduleId) {
        Map<String, Boolean> m = new ConcurrentHashMap<>();
        micGranted.getOrDefault(scheduleId, Collections.emptySet()).forEach(u -> m.put(u, true));
        return m;
    }

    /**
     * 撤销本课次全部开麦授权（全员静音 / 结束课用），返回被撤销的 userId 列表。
     *
     * <p>调用方需按返回值逐个广播 {@code mic:grant{granted:false}}——只清内存不广播，
     * 各端图标会停在「发言中」而不自知。</p>
     */
    public java.util.List<String> revokeAllMicGrants(String scheduleId) {
        Set<String> s = micGranted.remove(scheduleId);
        return (s == null || s.isEmpty()) ? Collections.emptyList() : new java.util.ArrayList<>(s);
    }

    // ------------------------------------------------------------------
    // 摄像头
    // ------------------------------------------------------------------

    public void setCamera(String scheduleId, String userId, boolean off) {
        Map<String, Boolean> m = cameraOff.computeIfAbsent(scheduleId, k -> new ConcurrentHashMap<>());
        if (off) m.put(userId, true);
        else m.remove(userId);
    }

    public Map<String, Boolean> cameras(String scheduleId) {
        return cameraOff.getOrDefault(scheduleId, Collections.emptyMap());
    }

    // ------------------------------------------------------------------
    // 白板协作授权
    // ------------------------------------------------------------------

    public void grantWhiteboard(String scheduleId, String userId) {
        wbGrants.computeIfAbsent(scheduleId, k -> ConcurrentHashMap.newKeySet()).add(userId);
    }

    public void revokeWhiteboard(String scheduleId, String userId) {
        Set<String> s = wbGrants.get(scheduleId);
        if (s != null) s.remove(userId);
    }

    public boolean canEditWhiteboard(String scheduleId, String userId, boolean isTeacher) {
        return isTeacher || wbGrants.getOrDefault(scheduleId, Collections.emptySet()).contains(userId);
    }

    /** 仅看该用户是否已被授予白板编辑权（进房下发用，不含教师默认权） */
    public boolean isWhiteboardGranted(String scheduleId, String userId) {
        return wbGrants.getOrDefault(scheduleId, Collections.emptySet()).contains(userId);
    }

    // ------------------------------------------------------------------
    // 白板快照
    // ------------------------------------------------------------------

    public String getWhiteboardSnapshot(String scheduleId) {
        return wbSnapshot.get(scheduleId);
    }

    public void setWhiteboardSnapshot(String scheduleId, String snapshot) {
        wbSnapshot.put(scheduleId, snapshot);
    }

    // ------------------------------------------------------------------
    // 屏幕共享（仅教师发布，服务端权威当前共享者）
    // ------------------------------------------------------------------

    public void setScreenShare(String scheduleId, String userId, String displayName,
                               boolean withAudio, String trackId, String streamId, String mode,
                               String epoch, int seq, String bindings, String traceId) {
        screenShare.put(scheduleId,
                new ScreenShareState(userId, displayName, withAudio, trackId, streamId, mode,
                        epoch, seq, bindings, traceId));
    }

    public ScreenShareState screenShare(String scheduleId) {
        return screenShare.get(scheduleId);
    }

    /**
     * 用教师单播的 {@code screen:bind} 更新权威 mid 映射。
     *
     * <p>bindings 是 per-peer 数据，不能随 screen-state 全房广播；服务端保存合并后的
     * 整份映射，只为「刷新 / 迟到的那个学生」补发他自己的那一条。</p>
     */
    public void updateScreenBindings(String scheduleId, int seq, String bindings) {
        screenShare.computeIfPresent(scheduleId, (key, cur) -> new ScreenShareState(
                cur.getUserId(), cur.getDisplayName(), cur.isWithAudio(),
                cur.getTrackId(), cur.getStreamId(), cur.getMode(),
                cur.getEpoch(), seq, bindings, cur.getTraceId()));
    }

    public void clearScreenShare(String scheduleId) {
        screenShare.remove(scheduleId);
    }

    /** 当前屏幕共享者；只由服务端 screen-state 通道写入，前端不能自行指定。 */
    public static final class ScreenShareState {
        private final String userId;
        private final String displayName;
        private final boolean withAudio;
        // 跨端标识兜底项：实测 track.id / stream.id 在接收端会重生成，且与 SDP msid 对不上，
        // 只留给旧客户端 / 降级路径使用，不再是权威判据。
        private final String trackId;
        private final String streamId;
        // 下发方式：dual = 双 m-line（推荐，按 transceiver.mid 分流）；
        //           replace = 复用摄像头 m-line；add = 新增单条轨（旧兼容路径）。
        private final String mode;
        // 本轮共享的应用层唯一 id，替代 trackId 作为「是否新一轮共享」的权威判据。
        private final String epoch;
        // 同一 epoch 内 mid 映射的单调递增版本；重协商后 mid 变化时递增。
        private final int seq;
        // per-peer 的 mid 映射 JSON 数组字符串：[{peerId,camera,mid,screen,mid}]。
        // 每个 PC 的 mid 独立编号，学生只取 peerId 等于自己 userId 的那一项。
        private final String bindings;
        // 2026-12-03：教师上报的 traceId 随权威态一起保存，迟到/刷新学生补发
        // screen-state / screen:bind 时也带上，避免补发链路在日志里「断头」。
        // 不参与任何业务判定，只用于可观测性。
        private final String traceId;

        private ScreenShareState(String userId, String displayName, boolean withAudio,
                                 String trackId, String streamId, String mode,
                                 String epoch, int seq, String bindings, String traceId) {
            this.userId = userId;
            this.displayName = displayName;
            this.withAudio = withAudio;
            this.trackId = trackId == null ? "" : trackId;
            this.streamId = streamId == null ? "" : streamId;
            this.mode = (mode == null || mode.isEmpty()) ? "add" : mode;
            this.epoch = epoch == null ? "" : epoch;
            this.seq = seq;
            this.bindings = bindings == null ? "" : bindings;
            this.traceId = traceId == null ? "" : traceId;
        }

        public String getUserId() { return userId; }        public String getDisplayName() { return displayName; }
        public boolean isWithAudio() { return withAudio; }
        public String getTrackId() { return trackId; }
        public String getStreamId() { return streamId; }
        public String getMode() { return mode; }
        public String getEpoch() { return epoch; }
        public int getSeq() { return seq; }
        public String getBindings() { return bindings; }
        public String getTraceId() { return traceId; }
    }

    // ------------------------------------------------------------------
    // 课次收尾
    // ------------------------------------------------------------------

    /**
     * 清空某个课次的全部内存态（下课/关课时调用）。
     *
     * <p>不清会导致两类问题：① 同一 scheduleId 长跑内存只增不减；② 课次复用（重开/补课）
     * 时把上一节的举手、授权、白板授权串过来。全员禁言随 DB 走，这里一并移除，
     * 下次 {@link #ensureMuteLoaded} 会从 {@code classroom_runtime_state} 重新读回。</p>
     */
    public void clearSession(String scheduleId) {
        if (scheduleId == null) return;
        muteAll.remove(scheduleId);
        handRaised.remove(scheduleId);
        micGranted.remove(scheduleId);
        cameraOff.remove(scheduleId);
        wbGrants.remove(scheduleId);
        wbSnapshot.remove(scheduleId);
        screenShare.remove(scheduleId);
        log.debug("课堂实时态已清空: scheduleId={}", scheduleId);
    }
}
