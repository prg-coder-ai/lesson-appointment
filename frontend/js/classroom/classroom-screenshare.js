/**
 * classroom-screenshare.js —— 独立屏幕共享（教学投屏）
 * ============================================================================
 * 与「教学区域录制」（classroom-record.js 的 screen 模式）是两件事：
 *   · 录制：getDisplayMedia 的流进 MediaRecorder，只写本地文件；
 *   · 本模块：getDisplayMedia 的流作为**独立视频轨**发进课堂，其他端实时看到。
 *
 * 角色口径（2026-11-30 用户拍板方案 B）：
 *   1. 教师 = 唯一发布端：getDisplayMedia → addTrack → screen-state 广播，只有教师可做；
 *   2. 学生 = 只读接收端：与「讲稿」同语义，只显示教师共享画面，不弹配置面板、
 *      不采集本机屏幕、不推流、不发 screen-state；桌面选源 UI 也只对教师生效；
 *   3. 管理员/其他角色不发布，但可作为观看端收到教师共享画面。
 *
 * 独立共享画面，与摄像头并存 —— 不替换 localStream 的视频轨；
 * 共享流是一份独立的 MediaStream，通过 pc.addTrack(screenTrack, screenStream)
 * 进入每个 peer connection。
 *
 * 接收端识别（2026-12-01 修正）：不能再只靠 stream.id / track.label 的 'screen-' 前缀。
 *   · Object.defineProperty 改的是 JS 层属性，SDP msid 用的是 MediaStream 原生 id；
 *   · 对端 RTCRtpReceiver.track.label 由接收端浏览器生成，不继承发送端 label。
 * 因此改为以「服务端权威 screen-state 认定的当前共享者 userId」为准：
 * 教师先广播 screen-state 再发布媒体，接收端按 peerId 归属把新到的非摄像头流
 * 挂到独立观看窗；ontrack 早于信令时先缓存，信令到达后补挂。
 *
 * 重协商照抄 engine-mesh.js 的 _restorePublishing：
 *   加轨后必须 createOffer 才让对端收到新轨；字典序大的一方发 offer，小的一方
 *   发 rtc-peer-join(rejoin:true) 让对方重建后再发，避免两边同时 offer 造成 glare。
 *
 * 门禁：发布类操作受三重闸 —— 角色仅教师 + ClassroomMain.canPublish() + 本模块自验。
 * 能力：只有教师发布按钮受 getDisplayMedia 能力限制；学生只读查看端不依赖该能力。
 */
(function () {
  'use strict';

  var SCREEN_STREAM_PREFIX = 'screen-';   // 发布侧尽力标记（跨端可能不保留，仅作兜底）

  var ScreenShare = {
    ctx: null,
    engine: null,
    screenStream: null,       // 本端正在共享的流（null = 未共享）
    screenPeers: {},          // peerId -> true：教师正在共享屏幕（由服务端 screen-state 维护）
    screenOwner: null,        // 当前唯一共享者 userId；只认教师
    screenTrackId: null,      // 服务端权威下发的屏幕视频轨 id（跨端稳定，重建 PC 后仍有效）
    _screenTrackId: null,     // 教师端本次共享的视频轨原生 id，随 screen-state 上报
    viewerVisible: false,     // 学生只读查看态（与讲稿 visible 同语义）
    cameraStreamIds: {},      // peerId -> 已确认的摄像头流 id，避免共享期间把摄像头误判为屏幕
    pendingScreenStreams: {},  // peerId -> MediaStream：owner 未确认前缓存，信令到达补挂
    stageBound: false,        // 独立浮窗的拖动/缩放/关闭事件只绑一次
    sharing: false,
    sendingAudio: false,      // 本次共享是否带系统声音
    scope: 'desktop',         // desktop / window / region（仅作 displaySurface 提示）

    init: function (ctx) {
      this.ctx = ctx || {};
      this.engine = (window.ClassroomRTC && window.ClassroomRTC.engine) || null;
      var close = document.getElementById('ss-close');
      if (close) close.addEventListener('click', this.closePanel.bind(this));
      var backdrop = document.querySelector('#screen-share-modal .ss-backdrop');
      if (backdrop) backdrop.addEventListener('click', this.closePanel.bind(this));
      return this;
    },

    /** 引擎重建（rejoin / SDK 回落）后重新取引用；共享中则先停下来，避免轨泄漏 */
    refreshEngine: function () {
      var next = (window.ClassroomRTC && window.ClassroomRTC.engine) || null;
      if (this.sharing && next !== this.engine) {
        try { this.stop(true); } catch (e) { /* 清理失败不阻断新引擎 */ }
      }
      this.engine = next;
    },

    supported: function () {
      var nav = navigator || {};
      var md = nav.mediaDevices || {};
      var appOk = !(window.AppPermissions && window.AppPermissions.platform === 'ios'
        && window.AppPermissions.isNative);
      return !!(typeof md.getDisplayMedia === 'function' && appOk);
    },

    /** 仅教师可发布；管理员/学生都只能看 */
    _isTeacher: function () {
      return !!this.ctx && this.ctx.role === 'teacher';
    },

    canPublish: function () {
      if (!this._isTeacher()) {
        this.toast('仅教师可共享屏幕');
        return false;
      }
      return true;
    },

    /**
     * 学生只读入口（方案 B）：与讲稿 toggle 同语义——点开就显示独立观看窗，再点隐藏。
     * 不采集本机屏幕、不推流、不发 screen-state。老师还没共享时窗口显示占位提示，
     * 不再 toast 拒绝，避免「点了没反应」被误判成功能坏掉。
     */
    toggleView: function () {
      this.viewerVisible = !this.viewerVisible;
      this._applyViewerVisibility();
      return this.viewerVisible;
    },

    _shouldShowScreen: function () {
      // 学生默认隐藏，点只读按钮后才显示；教师/管理员没有该按钮，收到教师共享即自动显示。
      return !this.ctx || this.ctx.role !== 'student' || this.viewerVisible;
    },

    _setViewButtonActive: function (visible, hasScreen) {
      var btn = document.getElementById('ctrl-share-view');
      if (!btn) return;
      btn.classList.toggle('active', !!visible);
      var label = btn.querySelector('span');
      if (label) label.textContent = visible ? '隐藏共享' : '共享屏幕';
      btn.title = hasScreen
        ? (visible ? '隐藏教师共享画面（只读）' : '查看教师共享画面（只读）')
        : '查看教师共享画面（老师还没开始共享）';
    },

    /** 统一控制独立浮窗显隐；老师没共享时，只有学生主动点开才留一个「等待」占位窗 */
    _applyViewerVisibility: function (peerId) {
      var owner = peerId || this.screenOwner;
      var wants = this._shouldShowScreen();
      if (!owner && !(this.ctx && this.ctx.role === 'student' && this.viewerVisible)) {
        wants = false;
      }
      this._showStage(wants);
      this._setViewButtonActive(this.viewerVisible, !!owner);
    },

    /** mesh 走 addTrack+重协商；SDK/SFU 走各家 screen share API；都不支持才提示降级 */
    _isMesh: function () {
      return !!this.engine && this.engine.name === 'native-mesh';
    },

    _engineReady: function () {
      if (!this.engine) {
        this.toast('音视频尚未就绪，请稍后再试');
        return false;
      }
      if (!this._isMesh() && typeof this.engine.startScreenShare !== 'function') {
        this.toast('当前音视频模式不支持屏幕共享，请切换为原生音视频后重试');
        return false;
      }
      return true;
    },

    /**
     * 打开配置面板（范围三选 + 系统声音开关）。真实采集在 start() 里做，
     * 因为 getDisplayMedia 必须由用户手势直接触发，不能在异步回调里调。
     */
    openPanel: function () {
      if (!this.canPublish()) return;
      if (!this.supported()) {
        this.toast('当前浏览器/平台不支持屏幕共享（需 Chrome/Edge 或桌面客户端）');
        return;
      }
      if (!this._engineReady()) return;
      var panel = document.getElementById('screen-share-modal');
      if (panel) {
        panel.classList.remove('hidden');
        this._syncPanel();
      }
    },

    closePanel: function () {
      var panel = document.getElementById('screen-share-modal');
      if (panel) panel.classList.add('hidden');
    },

    _syncPanel: function () {
      var self = this;
      ['desktop', 'window', 'region'].forEach(function (s) {
        var el = document.getElementById('ss-scope-' + s);
        if (el) el.classList.toggle('active', self.scope === s);
      });
      var sw = document.getElementById('ss-audio');
      if (sw) sw.checked = this.sendingAudio;
      var hint = document.getElementById('ss-hint');
      if (hint) {
        hint.textContent = this.scope === 'region'
          ? '区域范围：在下一步弹出的系统选择器里选择「共享区域」，实际可选项以浏览器为准。'
          : (this.scope === 'window'
            ? '应用窗口：在下一步弹出的系统选择器里选择要共享的窗口。'
            : '桌面：在下一步弹出的系统选择器里选择整个屏幕。');
      }
      var startBtn = document.getElementById('ss-start');
      if (startBtn) startBtn.style.display = this.sharing ? 'none' : '';
      var stopBtn = document.getElementById('ss-stop');
      if (stopBtn) stopBtn.style.display = this.sharing ? '' : 'none';
    },

    setScope: function (scope) {
      if (!this._isTeacher()) return;
      if (['desktop', 'window', 'region'].indexOf(scope) < 0) return;
      this.scope = scope;
      this._syncPanel();
    },

    setAudio: function (on) {
      if (!this._isTeacher()) return;
      this.sendingAudio = !!on;
      this._syncPanel();
    },

    /**
     * 开始共享。必须是用户手势直接调用（点按钮 → 这里 → getDisplayMedia），
     * 中间不能插入 await/Promise，否则浏览器会拒绝非手势授权。
     */
    start: function () {
      if (!this.canPublish()) return;
      if (this.sharing) { this.toast('已经在共享屏幕了'); return; }
      if (!this.supported()) { this.toast('当前环境不支持屏幕共享'); return; }
      if (!this._engineReady()) return;
      if (!this._gateAllowed()) return;

      var self = this;

      // SFU/SDK 引擎：屏幕采集由各家 SDK 自己完成（LiveKit setScreenShareEnabled /
      // Agora createScreenVideoTrack / TRTC startScreenShare），这里不重复 getDisplayMedia。
      if (!this._isMesh()) {
        var p = this.engine.startScreenShare(this.sendingAudio);
        return Promise.resolve(p).then(function (ok) {
          if (!ok) { self.toast('当前音视频服务商不支持屏幕共享'); return; }
          self.sharing = true;
          self._broadcastState(true);
          self._setButtonActive(true);
          self.toast('屏幕共享已开始' + (self.sendingAudio ? '（含系统声音）' : ''));
        }).catch(function (e) {
          self.toast('无法共享屏幕：' + ((e && e.message) || e));
        });
      }

      // 2026-11-30：不再传 displaySurface。Chrome 里 'browser' 只匹配标签页，
      // 「教学区域」选不了窗口、picker 的「分享」按钮点不动；'window'/'monitor'
      // 又把可选项限制死。交给系统 picker 全量列出，让用户自己选要共享的窗口/区域。
      var constraints = {
        video: { frameRate: 15 },
        // 用户可选择是否发送系统声音；浏览器 picker 仍可能要求二次确认。
        audio: this.sendingAudio
      };

      // getDisplayMedia 必须同步发起
      var p;
      try {
        p = navigator.mediaDevices.getDisplayMedia(constraints);
      } catch (e) {
        this.toast('无法启动屏幕共享：' + ((e && e.message) || e));
        return;
      }
      p.then(function (stream) { self._onStream(stream); })
        .catch(function (e) {
          var msg = (e && e.name === 'NotAllowedError') ? '已取消共享'
            : ('无法共享屏幕：' + ((e && e.message) || e));
          self.toast(msg);
        });
    },

    _onStream: function (stream) {
      var self = this;
      if (!stream || !stream.getVideoTracks || !stream.getVideoTracks().length) {
        this.toast('没有拿到屏幕画面');
        return;
      }
      if (this.sharing) {
        try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
        return;
      }
      this.screenStream = stream;
      this.sharing = true;
      this.closePanel();

      // 让流 id 带可识别前缀：浏览器给的 id 是只读的，所以新建一份 stream 承载同一批轨。
      var tagged = new MediaStream();
      stream.getTracks().forEach(function (t) {
        // 三重识别标记中的两重：MediaStream.id（可选）+ 轨 label（普遍可写）。
        // 对端 onTrack 只要命中任一即可把流分流到独立格子，避免单一 id 不可覆盖时漏判。
        try {
          if (!t.label || t.label.indexOf(SCREEN_STREAM_PREFIX) !== 0) {
            Object.defineProperty(t, 'label', {
              value: SCREEN_STREAM_PREFIX + (t.kind || 'track') + '-' + (self.ctx.userId || 'local'),
              configurable: true
            });
          }
        } catch (e) { /* label 只读时还有 stream.id 与 screen-state 信令兜底 */ }
        tagged.addTrack(t);
      });
      try {
        Object.defineProperty(tagged, 'id', { value: SCREEN_STREAM_PREFIX + (this.ctx.userId || 'local') + '-' + Date.now() });
      } catch (e) { /* stream.id 不可覆盖：对端走 label / screen-state 识别 */ }
      this.screenStream = tagged;

      // maxPeers 优先级：屏幕共享比摄像头更"值钱"。已达发布上限时临时关掉摄像头轨
      // 给屏幕让路（recover 在 stop 里），避免两路视频互挤导致都卡。
      var eng = this.engine;
      if (this._isMesh() && eng && typeof eng._publishedCount === 'function'
          && typeof eng.maxPeers === 'number' && eng._publishedCount() >= eng.maxPeers
          && eng.localStream) {
        var vts = eng.localStream.getVideoTracks ? eng.localStream.getVideoTracks() : [];
        if (vts.length && vts[0].enabled) {
          this._camYielded = true;
          vts.forEach(function (t) { t.enabled = false; });
          this.toast('已达同时在线上限，共享期间暂时关闭摄像头以优先保证屏幕画面');
        }
      }

      // 用户停止共享（浏览器原生「停止共享」按钮）→ 自动收尾
      var vt = tagged.getVideoTracks()[0];
      // 屏幕视频轨的原生 id 随 SDP msid 原样到对端，是跨端唯一稳定标识，随 screen-state 上报。
      this._screenTrackId = vt ? vt.id : null;
      if (vt && typeof vt.addEventListener === 'function') {
        vt.addEventListener('ended', function () {
          if (self.sharing) self.stop(true);
        });
      }

      // 先广播 screen-state 再触发媒体重协商：让接收端先确定「当前共享者是谁」，
      // 屏幕轨到达时才能按 peerId 归属准确分流（跨端 stream.id / track.label 前缀不可靠）。
      // WS 信令通常早于 offer/answer/ICE 完成，这是「有区域但没画面」的关键修复。
      this._broadcastState(true);
      this._publishToPeers();
      this._setButtonActive(true);
      this.toast('屏幕共享已开始' + (this.sendingAudio ? '（含系统声音）' : ''));
    },

    /** 把共享轨加进每个已建立的 peer connection，并按字典序触发重协商 */
    _publishToPeers: function () {
      var self = this;
      var eng = this.engine;
      if (!eng || !eng.peers || !this.screenStream) return;
      var tracks = this.screenStream.getTracks();
      Object.keys(eng.peers).forEach(function (pid) {
        if (eng._recvOnly && eng._recvOnly[pid]) return;
        var pc = eng.peers[pid];
        if (!pc) return;
        var added = false;
        tracks.forEach(function (t) {
          try { pc.addTrack(t, self.screenStream); added = true; } catch (e) { /* 连接已关闭 */ }
        });
        if (!added) return;
        // 与 _restorePublishing 同一套防 glare 规则
        if ((self.ctx.userId || '') > pid) {
          if (typeof eng._createOffer === 'function') eng._createOffer(pid);
        } else if (window.ClassroomWS) {
          window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
            type: 'rtc-peer-join', from: self.ctx.userId,
            displayName: self.ctx.userName, role: self.ctx.role, rejoin: true
          });
        }
      });
    },

    /** 停止共享：mesh 移除轨道重协商 / SDK 走 stopScreenShare → 广播状态 */
    stop: function (silent) {
      if (!this.sharing) return;
      var self = this;
      var eng = this.engine;
      if (eng && !this._isMesh() && typeof eng.stopScreenShare === 'function') {
        try { eng.stopScreenShare(); } catch (e) { console.warn('[ScreenShare] SDK stop failed', e); }
      }
      if (eng && eng.peers && this._isMesh()) {
        Object.keys(eng.peers).forEach(function (pid) {
          var pc = eng.peers[pid];
          if (!pc || !pc.getSenders) return;
          (pc.getSenders() || []).forEach(function (sender) {
            var t = sender.track;
            if (!t || !self._isScreenTrack(t)) return;
            try { pc.removeTrack(sender); } catch (e) {}
          });
          if ((self.ctx.userId || '') > pid) {
            if (typeof eng._createOffer === 'function') eng._createOffer(pid);
          } else if (window.ClassroomWS) {
            window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
              type: 'rtc-peer-join', from: self.ctx.userId,
              displayName: self.ctx.userName, role: self.ctx.role, rejoin: true
            });
          }
        });
      }
      if (this.screenStream) {
        try { this.screenStream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
      }
      this.screenStream = null;
      this.sharing = false;
      this.sendingAudio = false;
      this._screenTrackId = null;
      // 恢复因 maxPeers 让路而临时关闭的摄像头轨（仍需遵守用户原本的摄像头开关）
      if (this._camYielded && eng && eng.localStream && eng.localStream.getVideoTracks) {
        var shouldCamOn = !!(window.ClassroomRTC && window.ClassroomRTC.camEnabled);
        eng.localStream.getVideoTracks().forEach(function (t) { t.enabled = shouldCamOn; });
        this._camYielded = false;
      }
      this._broadcastState(false);
      this._setButtonActive(false);
      if (!silent) this.toast('屏幕共享已停止');
    },

    _isScreenTrack: function (track) {
      if (!this.screenStream || !track) return false;
      return this.screenStream.getTracks().indexOf(track) >= 0;
    },

    _broadcastState: function (on) {
      if (!this._isTeacher()) return;
      if (!window.ClassroomWS || !this.ctx || !this.ctx.scheduleId) return;
      window.ClassroomWS.sendSignal(this.ctx.scheduleId, {
        type: 'screen-state', on: !!on, userId: this.ctx.userId,
        displayName: this.ctx.userName || this.ctx.userId,
        withAudio: !!this.sendingAudio,
        trackId: on ? (this._screenTrackId || '') : '',
        role: 'teacher'
      });
    },

    /** 服务端成员表优先，避免用 screen-state 自带 role 伪造教师身份 */
    _peerRole: function (peerId, declaredRole) {
      var p = (window.ClassroomMain && window.ClassroomMain.participants)
        ? window.ClassroomMain.participants[peerId] : null;
      return (p && p.role) || declaredRole || '';
    },

    /** 对端信令：只认教师的 screen-state；确认 owner 后开窗并把缓存的屏幕流补挂上去 */
    onSignal: function (msg) {
      if (!msg || msg.type !== 'screen-state' || !msg.userId) return;
      if (msg.userId === (this.ctx && this.ctx.userId)) return;   // 自己的回执忽略
      // 服务端已把 screen-state 纳入 KNOWN 并只放行 teacher；前端再按成员表复核一次。
      if (this._peerRole(msg.userId, msg.role) !== 'teacher') return;
      if (msg.on) {
        this.screenOwner = msg.userId;
        this.screenPeers[msg.userId] = true;
        this._screenStreamId = null;
        this.screenTrackId = msg.trackId || null;
        this._ensureStage(msg.displayName);
        // ontrack 早于信令：那条流已被 mesh 当成普通轨渲染到摄像头格子。
        // 用权威 trackId 复核后再补挂，避免把摄像头黑帧当成屏幕流塞进窗口。
        var cached = this.pendingScreenStreams[msg.userId];
        if (cached) {
          delete this.pendingScreenStreams[msg.userId];
          var cachedTrackId = '';
          try { cachedTrackId = (cached.getVideoTracks()[0] || {}).id || ''; } catch (e) {}
          if (!this.screenTrackId || cachedTrackId === this.screenTrackId) {
            this._screenStreamId = cached.id || '';
            this._attachStream(msg.userId, cached);
            this._hideFromCameraTile(msg.userId);
          }
        }
        this._applyViewerVisibility(msg.userId);
      } else {
        if (this.screenOwner === msg.userId) this.screenOwner = null;
        this._screenStreamId = null;
        this.screenTrackId = null;
        delete this.screenPeers[msg.userId];
        delete this.pendingScreenStreams[msg.userId];
        this._dropStage(msg.userId);
        this._applyViewerVisibility();
      }
    },

    /**
     * mesh 的 pc.ontrack 会把每条远端流先问一次这里。
     *
     * 第一优先是服务端 screen-state 权威下发的 trackId（= SDP msid 里的 track id，
     * 与发送端 MediaStreamTrack.id 一致）。rejoin / 重建 PC 后所有 stream.id 都会变，
     * 只有 trackId 稳定；不按它匹配就会把教师默认关闭的摄像头黑帧当屏幕流挂进窗口，
     * 而真正的屏幕流反而被当摄像头流——「窗口没画面 + 教师视频不更新」同时出现。
     *
     * 旧服务端/旧教师端没下发 trackId 时，退回前缀 + peerId 归属兜底。
     * 只要 owner 还没确认就先缓存并返回 false，让 mesh 暂时按普通轨渲染，
     * 等权威 screen-state 到达再复核搬运。
     */
    onTrack: function (stream, peerId, trackId) {
      if (!stream || !peerId) return false;
      var knownRole = this._peerRole(peerId);
      if (knownRole && knownRole !== 'teacher') return false;
      var streamId = '';
      try { streamId = stream.id || ''; } catch (e0) { /* 老浏览器无 id */ }
      var camMap = this.cameraStreamIds[peerId] || {};

      // 权威 trackId 已在手：非屏幕轨一律放行给摄像头格子，绝不塞进共享窗口
      if (this.screenTrackId && peerId === this.screenOwner) {
        if ((trackId || '') === this.screenTrackId) {
          this._screenStreamId = streamId;
          this._ensureStage(null);
          this._attachStream(peerId, stream);
          this._applyViewerVisibility(peerId);
          return true;
        }
        this.cameraStreamIds[peerId] = camMap;
        camMap[streamId] = true;
        return false;
      }

      // ---- 以下为无 trackId 时的旧兜底 ----
      if (camMap[streamId]) return false;   // 已确认是摄像头流
      if (this._screenStreamId && streamId !== this._screenStreamId
          && this.screenOwner === peerId) {
        this.cameraStreamIds[peerId] = camMap;
        camMap[streamId] = true;
        return false;
      }
      var isScreen = (this.screenOwner === peerId);
      if (!isScreen) {
        try { isScreen = /^screen-/.test(streamId); } catch (e) {}
      }
      if (!isScreen) {
        try {
          var tracks = stream.getTracks ? stream.getTracks() : [];
          for (var i = 0; i < tracks.length; i++) {
            if (/^screen-/.test(tracks[i].label || '')) { isScreen = true; break; }
          }
        } catch (e2) { /* label 不可读 */ }
      }
      if (!isScreen && this.screenPeers[peerId]) isScreen = !camMap[streamId];
      if (!isScreen) {
        try {
          this.cameraStreamIds[peerId] = camMap;
          camMap[streamId] = true;
        } catch (e3) {}
        return false;
      }
      if (this.screenOwner !== peerId) {
        this.pendingScreenStreams[peerId] = stream;
        return false;   // 等权威 screen-state 到达再开窗挂流
      }
      this._screenStreamId = streamId;
      this._ensureStage(null);
      this._attachStream(peerId, stream);
      this._applyViewerVisibility(peerId);
      return true;
    },

    /** 只清掉 ontrack 早到时被 mesh 覆盖到摄像头格子的那一帧，不碰正常摄像头画面 */
    _hideFromCameraTile: function (peerId) {
      try {
        var v = document.getElementById('vt-video-' + peerId);
        if (v && v.srcObject) { v.srcObject = null; v.style.display = 'none'; }
      } catch (e) {}
    },

    // ------------------------------------------------------------------
    // 独立观看窗：显隐 / 挂流 / 拖动 / 缩放 / 关闭 / 复位
    // ------------------------------------------------------------------
    _stage: function () { return document.getElementById('screen-share-stage'); },

    _ensureStage: function (ownerName) {
      var stage = this._stage();
      if (!stage) return null;
      if (!this.stageBound) { this._bindStage(); this.stageBound = true; }
      if (ownerName) {
        var label = document.getElementById('ss-stage-owner');
        if (label) label.textContent = '（' + ownerName + '）';
      }
      return stage;
    },

    _showStage: function (on) {
      var stage = this._stage();
      if (!stage) return;
      stage.classList.toggle('hidden', !on);
      if (on) {
        this._ensureStage(null);
        var v = document.getElementById('ss-stage-video');
        if (v && v.srcObject) this._play(v);   // 窗口重新显示时恢复播放
      }
    },

    _attachStream: function (peerId, stream) {
      var self = this;
      var stage = this._ensureStage(null);
      if (!stage) return;
      var v = document.getElementById('ss-stage-video');
      var empty = document.getElementById('ss-stage-empty');
      if (!v) return;
      try { v.srcObject = stream; } catch (e) { return; }
      v.style.display = '';
      v.removeAttribute('data-play-pending');
      if (empty) empty.classList.add('hidden');
      this._play(v);
      // 老师在系统 picker 里点「停止共享」时轨会 ended：不等信令先回到占位态
      (stream.getTracks ? stream.getTracks() : []).forEach(function (t) {
        if (t && typeof t.addEventListener === 'function') {
          t.addEventListener('ended', function () {
            if (self.screenOwner === peerId) self._detachStream();
          });
        }
      });
    },

    _play: function (v) {
      if (!v || typeof v.play !== 'function') return;
      try {
        var p = v.play();
        if (p && typeof p.catch === 'function') {
          p.catch(function () {
            // 自动播放被拦（常见于带系统声音的非静音流）：点一下画面即可恢复，不弹错误打断课堂
            v.setAttribute('data-play-pending', '1');
          });
        }
      } catch (e) { v.setAttribute('data-play-pending', '1'); }
    },

    _detachStream: function () {
      var v = document.getElementById('ss-stage-video');
      var empty = document.getElementById('ss-stage-empty');
      if (v) { try { v.srcObject = null; } catch (e) {} v.style.display = 'none'; }
      if (empty) empty.classList.remove('hidden');
    },

    _dropStage: function (peerId) {
      this._detachStream();
      var label = document.getElementById('ss-stage-owner');
      if (label) label.textContent = '';
      // 显隐交给随后的 _applyViewerVisibility：学生开着窗时保留「等待」占位
    },

    /** pointer 事件实现拖动 / 缩放；不复用 classroom-panels.js，避免第四块面板挤占布局记忆 */
    _bindStage: function () {
      var self = this;
      var stage = this._stage();
      if (!stage) return;
      var head = stage.querySelector('[data-ss-drag]');
      var grip = stage.querySelector('[data-ss-resize]');
      var video = document.getElementById('ss-stage-video');
      var resetBtn = document.getElementById('ss-stage-reset');
      var closeBtn = document.getElementById('ss-stage-close');

      function isControl(e) {
        return !!(e.target && e.target.closest
          && e.target.closest('button, input, select, textarea, a'));
      }
      function clamp(r) {
        var vw = window.innerWidth || document.documentElement.clientWidth || 1024;
        var vh = window.innerHeight || document.documentElement.clientHeight || 768;
        var w = Math.max(280, Math.min(r.width, vw - 16));
        var h = Math.max(200, Math.min(r.height, vh - 16));
        return {
          width: w, height: h,
          left: Math.max(4, Math.min(r.left, vw - w - 4)),
          top: Math.max(4, Math.min(r.top, vh - h - 4))
        };
      }
      function applyRect(r) {
        var c = clamp(r);
        stage.style.right = 'auto'; stage.style.bottom = 'auto';
        stage.style.left = c.left + 'px'; stage.style.top = c.top + 'px';
        stage.style.width = c.width + 'px'; stage.style.height = c.height + 'px';
      }
      function rectOf(el) {
        var b = el.getBoundingClientRect();
        return { left: b.left, top: b.top, width: b.width, height: b.height };
      }
      function beginDrag(e, mode) {
        if (e.button != null && e.button !== 0) return;
        if (isControl(e)) return;
        e.preventDefault();
        var base = rectOf(stage);
        var sx = e.clientX, sy = e.clientY;
        var pid = e.pointerId;
        function onMove(ev) {
          if (ev.pointerId != null && pid != null && ev.pointerId !== pid) return;
          applyRect(mode === 'resize'
            ? { left: base.left, top: base.top, width: base.width + (ev.clientX - sx), height: base.height + (ev.clientY - sy) }
            : { left: base.left + (ev.clientX - sx), top: base.top + (ev.clientY - sy), width: base.width, height: base.height });
        }
        function onUp() {
          document.removeEventListener('pointermove', onMove);
          document.removeEventListener('pointerup', onUp);
          document.removeEventListener('pointercancel', onUp);
        }
        document.addEventListener('pointermove', onMove);
        document.addEventListener('pointerup', onUp);
        document.addEventListener('pointercancel', onUp);
      }
      if (head) head.addEventListener('pointerdown', function (e) { beginDrag(e, 'move'); });
      if (grip) grip.addEventListener('pointerdown', function (e) { e.stopPropagation(); beginDrag(e, 'resize'); });
      if (resetBtn) resetBtn.addEventListener('click', function () {
        stage.style.left = ''; stage.style.top = ''; stage.style.right = '';
        stage.style.bottom = ''; stage.style.width = ''; stage.style.height = '';
      });
      if (closeBtn) closeBtn.addEventListener('click', function () {
        self.viewerVisible = false;
        self._showStage(false);
        self._setViewButtonActive(false, !!self.screenOwner);
      });
      if (video) video.addEventListener('click', function () {
        if (video.getAttribute('data-play-pending') === '1') {
          video.removeAttribute('data-play-pending');
          self._play(video);
        }
      });
    },

    _setButtonActive: function (on) {
      var btn = document.getElementById('ctrl-share');
      if (btn) btn.classList.toggle('active', !!on);
      var label = btn && btn.querySelector('span');
      if (label) label.textContent = on ? '停止共享' : '屏幕共享';
    },

    _gateAllowed: function () {
      if (window.ClassroomMain && typeof window.ClassroomMain.canPublish === 'function'
          && !window.ClassroomMain.canPublish()) {
        this.toast('当前课堂状态不允许发送屏幕内容');
        return false;
      }
      return true;
    },

    _escape: function (s) {
      return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
      });
    },

    toast: function (msg) {
      if (typeof window.clToast === 'function') window.clToast(msg);
      else console.log('[ScreenShare]', msg);
    }
  };

  window.ClassroomScreenShare = ScreenShare;
})();
