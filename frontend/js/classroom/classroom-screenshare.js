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
 * mid 映射的下发（2026-12-01 再修正）：bindings 是 **per-peer** 数据，不能随 screen-state
 * 全 room 广播——否则一个学生刷新引发的重协商，会让所有学生都去复核映射、重挂流。
 * 现在 screen-state 只广播「谁在共享 / mode / epoch / seq」，mid 映射走 `screen:bind`
 * 由教师按 peerId 单播给对应学生；服务端仅向目标用户转发，并在其刷新重进时补发。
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
    screenTrackId: null,      // 服务端权威下发的屏幕视频轨 id（部分浏览器接收端会重生成）
    publisherStreamId: null,  // 服务端权威下发的发送端 screenStream.id（SDP msid，跨端最稳定）
    publisherUser: null,      // 下发这两个标识的教师 userId，用于校验归属
    _screenTrackId: null,     // 教师端本次共享的视频轨原生 id，随 screen-state 上报
    _screenStreamIdPub: null, // 教师端本次共享的 screenStream.id，随 screen-state 上报
    viewerVisible: false,     // 共享观看窗当前是否可见（自动显示时同步更新）
    _dismissed: false,        // 学生手动关掉本次共享：本次不再自动弹，教师重新共享时重置
    cameraStreamIds: {},      // peerId -> 已确认的摄像头流 id，避免共享期间把摄像头误判为屏幕
    _rxVideoCount: {},        // peerId -> 已收到该 peer 的视频轨条数（结构判定用）
    _rxStreams: {},           // peerId -> 收到的全部视频流引用（画面全黑时改挂另一条用）
    _rxMeta: {},              // peerId -> [{stream, mid, trackId}]，mid 是 SDP 协商值、两端一致
    _midMap: {},              // 共享者 userId -> {camera:mid, screen:mid, epoch}（从权威 bind 取自己那条）
    _midStale: {},            // peerId -> true：PC 重建后旧 mid 映射不可再用，等新 screen:bind 洗白
    _traceId: '',             // 本轮共享的跨端追踪 id：教师 bind/state → 服务端校验 → 学生接收共用一条，
                              // 用来一次定位「发没发 / 服务端丢没丢 / 收没收」；旧端缺省为空，完全兼容
    pendingByMid: {},         // peerId -> {mid: MediaStream}：mid 映射早于媒体/信令时的暂存
    epoch: null,              // 本轮共享的应用层唯一 id，替代 trackId 判定「新一轮」
    seq: 0,                   // 同一 epoch 内 mid 映射的单调递增版本
    _bindingsList: [],        // per-peer mid 映射：[{peerId, camera, screen, audio}]
    _screenTx: {},            // peerId -> 本端屏幕轨所在的 RTCRtpTransceiver
    _screenAudioTx: {},       // peerId -> 本端系统声音轨所在的 RTCRtpTransceiver（方案 A：独立 m-line）
    _stageAudio: null,        // 接收端播放系统声音的隐藏 <audio> 元素（只建一次）
    _pendingAudioByMid: {},   // peerId -> {mid: track}：音频 ontrack 早于 bind 时按 mid 暂存，等权威 audioMid 补挂
    _midRetryTimer: null,     // mid 未就绪时的定时重试（新建 transceiver 的 mid 要等协商完成）
    _midRetryCount: 0,        // 已重试次数，上限 10（500ms × 10 = 5 秒）
    _bindDirty: {},           // peerId -> true：该 peer 的 PC 重建过，bind 必须重发（即使 mid 没变）
    _autoHealed: false,       // 本轮共享是否已做过「黑帧自动改挂」
    _resyncTimer: null,       // 收到共享通知后迟迟没画面的重发定时器
    _resyncCount: 0,          // 本轮共享已请求重发次数（上限 2，防止和无画面互相放大）
    _diagTimer: null,         // 共享窗口内实时诊断条的刷新定时器
    pendingScreenStreams: {},  // peerId -> MediaStream：owner 未确认前缓存，信令到达补挂
    stageBound: false,        // 独立浮窗的拖动/缩放/关闭事件只绑一次
    sharing: false,
    shareMode: 'dual',        // dual（双 m-line，按 mid 分流，首选）/ replace / add（旧兼容路径）
    _replaced: [],            // replaceTrack 记录，停止共享时按原样换回摄像头轨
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

    /**
     * 引擎重建（rejoin / SDK 回落）后重新取引用。
     *
     * <p>2026-12-01 修正：旧逻辑是「共享中则 stop(true)」，但页面级重进房会频繁触发引擎重建，
     * 导致教师每次一开始共享就被自己的重连打掉，mid 也来不及上报。现在改为**保留共享意图**：
     * 新引擎就绪后重新走 _publishToPc 下发屏幕 m-line，并重新读 mid 上报。</p>
     */
    refreshEngine: function () {
      var next = (window.ClassroomRTC && window.ClassroomRTC.engine) || null;
      if (next === this.engine) return;
      var self = this;
      var keepSharing = this.sharing && !!this.screenStream;
      this.engine = next;
      if (!keepSharing) return;
      this._log('引擎重建：保留共享意图，向新引擎重新下发屏幕轨');
      // 旧 PC 的 transceiver 引用已失效，清掉后重新上报新的 mid 映射
      this._screenTx = {};
      this._screenAudioTx = {};
      this._bindingsList = [];
      this._bindDirty = {};
      this.seq = 1;
      this._clearMidRetry();
      setTimeout(function () {
        if (!self.sharing || !self.screenStream) return;
        self._publishToPeers();
        self._syncBindings();
      }, 300);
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
     * 共享窗显隐（2026-12-01 改为自动显示）：
     * 教师一开始共享，所有端自动弹出观看窗；学生可手动关闭，本次共享不再自动弹，
     * 教师重新开始共享（新 trackId）时再弹一次。按钮保留为手动入口。
     * 仍然只读：不采集本机屏幕、不推流、不发 screen-state。
     */
    toggleView: function () {
      if (this.screenOwner) {
        // 有共享：切换隐藏/显示，并记住本次选择（_dismissed）
        this._dismissed = !this._dismissed;
      } else {
        // 老师还没共享：只切换「等待」占位窗，不影响后续自动弹出
        this.viewerVisible = !this.viewerVisible;
      }
      this._applyViewerVisibility();
      return this.viewerVisible;
    },

    _shouldShowScreen: function () {
      // 自动显示：教师一开始共享就弹窗；学生手动关掉后本次不再弹
      return !!this.screenOwner && !this._dismissed;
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

    /** 统一控制浮窗显隐：有共享时按「自动显示 + 手动关闭」判定，无共享时只认手动打开的占位窗 */
    _applyViewerVisibility: function (peerId) {
      var owner = peerId || this.screenOwner;
      var wants = owner
        ? this._shouldShowScreen()
        : !!(this.ctx && this.ctx.role === 'student' && this.viewerVisible);
      this._showStage(wants);
      this.viewerVisible = !!wants;
      this._setViewButtonActive(!!wants, !!owner);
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

      // 让轨 label 带可识别前缀仅作为同端调试标记。
      // 注意：绝对不要再改 tagged.id —— SDP 的 msid 用的是 MediaStream 原生 id，
      // defineProperty 只改 JS 属性、改不动 SDP，会把「上报给对端的 streamId」变成
      // 一个对端永远拿不到的值，导致按 streamId 匹配全部失效。
      var tagged = new MediaStream();
      stream.getTracks().forEach(function (t) {
        try {
          if (!t.label || t.label.indexOf(SCREEN_STREAM_PREFIX) !== 0) {
            Object.defineProperty(t, 'label', {
              value: SCREEN_STREAM_PREFIX + (t.kind || 'track') + '-' + (self.ctx.userId || 'local'),
              configurable: true
            });
          }
        } catch (e) { /* label 只读：识别交给 trackId / streamId / 结构三重判定 */ }
        tagged.addTrack(t);
      });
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
      // 先决定下发方式，再广播：接收端要知道是「新增轨」还是「复用摄像头轨」，
      // 才知道该去 ontrack 里找屏幕流，还是直接把摄像头格子的画面搬到观看窗。
      this.shareMode = this._decideMode();
      // 双流方案：epoch 是应用层的「本轮共享唯一 id」，服务端与接收端都用它判定新一轮，
      // 不再依赖跨端不可靠的 trackId。seq 随每次 mid 映射更新递增。
      this.epoch = (this.ctx.userId || 'local') + '-' + Date.now();
      // traceId 带短随机后缀：同一 epoch 内会因 resync 多次重发 bind，靠它区分
      // 「原始上报」和「重发」，服务端拒绝原因与学生端日志才能对上同一条链路。
      this._traceId = this.epoch + '-' + Math.random().toString(36).slice(2, 8);
      this.seq = 1;
      this._bindingsList = [];
      this._bindDirty = {};
      this._clearMidRetry();
      this._screenTx = {};
      this._midMap = {};
      this._midStale = {};
      this.pendingByMid = {};
      this._broadcastState(true);
      this._publishToPeers();
      this._setButtonActive(true);
      this.toast('屏幕共享已开始' + (this.sendingAudio ? '（含系统声音）' : ''));
    },

    /**
     * 判断本次共享用哪种下发方式（必须在广播 screen-state 之前算好）。
     *
     * <p><b>dual</b>（首选）：摄像头与屏幕各占一条独立的 transceiver / m-line。
     * 两条轨的语义由 SDP 协商出的 transceiver.mid 标识，mid 在收发两端是同一个值，
     * 因此接收端不需要靠 track.id / stream.id / 发布顺序去猜。教师「先共享后开摄像头」
     * 造成轨顺序颠倒时也不受影响。</p>
     *
     * <p>replace / add 作为旧客户端兼容路径保留，不再主动选择。</p>
     *
     * @returns {string} 'dual' | 'replace' | 'add'
     */
    _decideMode: function () {
      return 'dual';
    },

    /** 把屏幕轨下发到单个 peer：dual 用独立 transceiver，旧模式保留 replace/add */
    _publishToPc: function (pc, pid) {
      if (!pc || !this.screenStream) return false;
      var vt = this.screenStream.getVideoTracks()[0];
      if (!vt) return false;
      // 方案 A（2026-12-03）：系统声音与屏幕视频分两条独立 m-line。
      // getDisplayMedia 的 audio 轨已在 _onStream 里随 getTracks() 进了 screenStream，
      // 之前 _publishToPc 只取视频轨，系统声音从未上 PC——不是没采集，是没推流。
      var at = null;
      try { at = this.screenStream.getAudioTracks()[0] || null; } catch (eA) { at = null; }
      var txs = [];
      try { txs = pc.getTransceivers ? pc.getTransceivers() : []; } catch (e) { txs = []; }

      if (this.shareMode === 'dual') {
        // 幂等：视频/音频各自找承载本条轨的 m-line，已存在就不重复添加。
        // 不能只看视频就 return：若音频 m-line 后来才补建，会漏掉一路系统声音。
        var videoTx = null, audioTx = null;
        for (var i = 0; i < txs.length; i++) {
          var sx = txs[i] && txs[i].sender;
          if (!sx) continue;
          if (sx.track === vt) videoTx = txs[i];
          if (at && sx.track === at) audioTx = txs[i];
        }
        if (videoTx) this._screenTx[pid] = videoTx;
        if (audioTx) this._screenAudioTx[pid] = audioTx;
        var changed = false;
        if (!videoTx) {
          // 首选：显式建一条独立 m-line。mid 是 SDP 协商产物，收发两端读到同一个值，
          // 接收端据此精确分流，不再依赖 track.id / stream.id / 发布顺序。
          try {
            videoTx = pc.addTransceiver(vt, {
              direction: 'sendonly', streams: [this.screenStream]
            });
            this._screenTx[pid] = videoTx;
            changed = true;
          } catch (e2) {
            this._log('✗ peer', pid, 'addTransceiver 失败:', (e2 && e2.message) || e2);
            return false;
          }
        }
        if (at && !audioTx) {
          // 必须用只含音频轨的独立 MediaStream：若沿用 screenStream（含视频轨），
          // 接收端 e.streams[0] 会同时含音视频，被 onTrack 当视频处理/播进 <video>，
          // 重蹈前六轮「共用 stream 导致两条轨分不清」的覆辙。
          // 音频 mid 与视频 mid 分别进 bindings.audio / bindings.screen，互不干扰。
          try {
            var audioOnly = new MediaStream([at]);
            audioTx = pc.addTransceiver(at, {
              direction: 'sendonly', streams: [audioOnly]
            });
            this._screenAudioTx[pid] = audioTx;
            changed = true;
          } catch (eA2) {
            this._log('✗ peer', pid, '系统声音 addTransceiver 失败:', (eA2 && eA2.message) || eA2);
          }
        }
        this._bindMidListener(pc);
        if (changed) {
          // 2026-12-03：主动读一次 + 启动定时重试，不把 mid 上报全押在
          // signalingstatechange 上。该事件在 WS 断线/重协商路径里可能丢失或不达
          // stable（见 _bindMidListener 注释），而 mid 早于 stable 就已分配。
          // 读不到时 _syncBindings 内部会按 500ms×10 次重试，绝不无声放弃。
          this._syncBindings();
          this._log('peer', pid, '→ dual 模式屏幕 m-line 就绪',
            '视频=' + !!videoTx, '系统声音=' + !!audioTx);
          return false;   // 新增 m-line 必须重协商
        }
        return true;      // 视频与音频 m-line 都已就位，无需重协商
      }

      // ---- 旧客户端兼容路径：replace / add ----
      // 幂等：已存在承载本条屏幕轨的 m-line，不再重复添加
      for (var j = 0; j < txs.length; j++) {
        var sxj = txs[j] && txs[j].sender;
        if (sxj && sxj.track === vt) { this._screenTx[pid] = txs[j]; return true; }
      }
      var list = [];
      try { list = pc.getSenders ? pc.getSenders() : []; } catch (e3) { list = []; }
      var sender = null;
      for (var k = 0; k < list.length; k++) {
        var t = list[k] && list[k].track;
        if (t && t.kind === 'video' && !this._isScreenTrack(t)) { sender = list[k]; break; }
      }
      if (sender) {
        try {
          sender.replaceTrack(vt);
          this._replaced.push({ sender: sender, original: sender.track });
          this._log('peer', pid, '→ replaceTrack 复用摄像头 sender（旧模式）');
          return true;
        } catch (e4) {
          this._log('peer', pid, 'replaceTrack 失败，退回 addTrack:', (e4 && e4.message) || e4);
        }
      }
      try {
        pc.addTrack(vt, this.screenStream);
        this._log('peer', pid, '→ addTrack 新增屏幕轨（旧模式，需重协商）');
      } catch (e5) {
        this._log('✗ peer', pid, 'addTrack 失败:', (e5 && e5.message) || e5);
      }
      return false;
    },

    /** 监听协商状态变化读取 mid 并上报；同一 PC 只注册一次 */
    _bindMidListener: function (pc) {
      var self = this;
      if (!pc || pc.__ssMidBound) return;
      pc.__ssMidBound = true;
      try {
        pc.addEventListener('signalingstatechange', function () {
          if (!self.sharing) return;
          // 2026-12-03 修正：不再只在 stable 时才读 mid。日志实证 offer 在 WS 断线窗口
          // 丢失后，PC 永久停在 have-local-offer，stable 永不到达；而 mid 其实在
          // setLocalDescription 时就已经分配好了，读它根本不需要等协商完成。
          // 死等 stable 导致整段教师端日志一次「读 mid」都没有、screen:bind 永不发出。
          self._syncBindings();
        });
      } catch (e) { /* 老浏览器无 addEventListener：addTransceiver 后主动读一次 + 定时重试 */ }
    },

    /**
     * 从每个 PC 的 getTransceivers() 读出摄像头 / 屏幕两条 m-line 的 mid，
     * 组成 per-peer 映射单播。每个 PC 的 mid 独立编号，学生只收 peerId 等于自己的那项。
     *
     * <p>不要再把整份 bindings 塞进 screen-state 广播：那会让无关学生跟着复核 / 重挂，
     * 表现为「一个学生刷新，其他学生的画面也闪一下」。</p>
     */
    _syncBindings: function (force) {
      this._log('syncBindings', force);
      if (!this.sharing || this.shareMode !== 'dual') return;
      var eng = this.engine;
      if (!eng || !eng.peers) return;
      var self = this;
      var list = [];
      var probe = [];
      Object.keys(eng.peers).forEach(function (pid) {
        var pc = eng.peers[pid];
        if (!pc) return;
        var camMid = '', screenMid = '', audioMid = '';
        var txs = [];
        // 读取所有 transceiver，包括旧模式的 replace/add, 新模式的 dual-line, 以及可能的其他 m-line, 例如屏幕轨
        //getTransceivers() 会返回所有 transceiver，包括 replace/add, 以及 dual-line
        try { txs = pc.getTransceivers ? pc.getTransceivers() : []; } catch (e) { return; }
        var audioTx = self._screenAudioTx[pid] || null;
        var detail = [];
        txs.forEach(function (tx) {
          var mid = tx.mid || '';
          var tr = tx.sender && tx.sender.track;
          var isScr = !!(tr && self._isScreenTrack(tr));
          // 方案 A：系统音 mid 只认 _publishToPc 存的独立音频 transceiver，
          // 绝不能把麦克风 audio 轨的 mid 当系统音——那会把教师说话误播成共享音。
          var isSysAudio = !!(audioTx && tx === audioTx && tr && tr.kind === 'audio');
          detail.push('mid=' + (mid || '(空)') + ' kind=' + ((tr && tr.kind) || '-')
            + (isScr ? '[屏幕]' : '') + (isSysAudio ? '[系统音]' : ''));
          if (isSysAudio) { if (mid) audioMid = mid; return; }
          if (!mid || !tr || tr.kind !== 'video') return;
          if (isScr) screenMid = mid;
          else if (!camMid) camMid = mid;
        });
        probe.push(pid.slice(0, 6) + '{' + detail.join(' | ') + '}');
        if (!screenMid) return;
        list.push({ peerId: pid, camera: camMid, screen: screenMid, audio: audioMid });

      });
      // 诊断：每次读 mid 都打印 transceiver 详情，日志能直接区分
      // 「没有 transceiver」/「有但 mid 还是 null」/「mid 已就绪但没识别为屏幕轨」。
      this._log('读 mid', 'sharing=' + this.sharing, 'mode=' + this.shareMode,
        '重试=' + this._midRetryCount, '有效=' + list.length, probe.join(' ; '));
        this._log('读 mid', list);
      if (!list.length) {
        this._scheduleMidRetry();
        return;
      }
      this._clearMidRetry();
      // per-peer 增量：只发给「映射变了」或「PC 重建过（_bindDirty）」的 peer。
      // 不能整份列表按 JSON 去重：学生刷新后映射通常不变，去重会导致它永远
      // 收不到 bind，stale 永远洗不白，表现就是共享区一直没有画面。
      var oldMap = {};
      (this._bindingsList || []).forEach(function (b) { oldMap[b.peerId] = JSON.stringify(b); });
      var sendList = list.filter(function (b) {
        return force || self._bindDirty[b.peerId]
          || JSON.stringify(b) !== (oldMap[b.peerId] || '');
      });
      this._bindingsList = list;
      if (!sendList.length) return;
      this.seq++;
      sendList.forEach(function (b) { delete self._bindDirty[b.peerId]; });
      this._log('✓ mid 映射已确定，按 peerId 单播 screen:bind',
        'seq=' + this.seq, '发送=' + sendList.length + '/' + list.length,
        JSON.stringify(sendList));
      this._sendBindings(sendList);
    },

    /**
     * WS 重连后补发屏幕共享的权威状态与 bind（2026-12-03）。
     *
     * <p>screen-state / screen:bind 都走 signal 通道，断线窗口里被静默丢弃后，
     * 学生端只知道「有人在共享」却拿不到 mid 映射，共享窗一直空。重连成功后
     * 教师端按当前权威态重广播一次 state，并把 bind 的 seq 递增（服务端按 seq
     * 做版本校验，必须大于旧值才会放行），让所有 peer 重新拿到映射。</p>
     */
    resendBindAfterReconnect: function () {
      if (!this.sharing || !this._isTeacher()) return;
      var self = this;
      this._broadcastState(true);
      var list = this._bindingsList || [];
      if (!list.length) {
        this._log('重连补发 bind：本地还没有 mid 映射，等 _syncBindings 读出后再发');
        return;
      }
      this.seq++;
      list.forEach(function (b) { self._bindDirty[b.peerId] = true; });
      this._log('✓ 重连后补发权威 state + bind', 'seq=' + this.seq, 'peers=' + list.length);
      this._sendBindings(list);
    },

    /**
     * 把每个 peer 自己的 mid 映射单播给它（服务端也只转发给 to 指定的人）。
     *
     * <p>seq / epoch 与 screen-state 同源：服务端用它做权威态版本校验，迟到学生由
     * pushInitialState 补发自己那一条。这里不广播 screen-state，避免无关端重跑
     * _applyBindings / _recheckByMid，也避免重置别人的 _dismissed。</p>
     */
    _sendBindings: function (list) {
      if (!window.ClassroomWS || !this.ctx || !this.ctx.scheduleId) return;
      var self = this;
      var seq = this.seq;
      var epoch = this.epoch || '';
      (list || []).forEach(function (b) {
        if (!b || !b.peerId || !b.screen) return;
        var sent = window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
          type: 'screen:bind', from: self.ctx.userId, to: b.peerId,
          epoch: epoch, seq: seq,
          traceId: self._traceId || '',
          camera: b.camera || '', screen: b.screen || '',
          // 方案 A：系统音 mid 随 bind 单播，学生端据此把音频轨挂进独立 <audio>。
          // 旧端忽略这个字段即可，画面链路完全不受影响。
          audio: b.audio || '', role: 'teacher'
        });
        // 2026-12-03：WS 断线窗口里 sendSignal 静默丢弃返回 false。原实现不看返回值
        // 还照样打「✓ 单播」日志，让人误以为映射已送达；实际学生端永远收不到 bind。
        // 这里如实打失败，并把该 peer 标脏，等下一次 mid 同步/重连时重发。
        if (sent === false) {
          self._bindDirty[b.peerId] = true;
          self._log('✗ screen:bind 单播失败（WS 未就绪），待重发',
            'to=' + b.peerId.slice(0, 6), 'seq=' + seq);
          return;
        }
        self._log('→ screen:bind 单播', 'to=' + b.peerId.slice(0, 6),
          'camera=' + (b.camera || '(无)'), 'screen=' + b.screen,
          'audio=' + (b.audio || '(无)'), 'seq=' + seq,
          'trace=' + (self._traceId || '(无)'));
      });
    },

    /**
     * 新建 transceiver 后按 500ms 轮询读 mid，最多 10 次。
     * 2026-12-03：原注释写「要等 SDP 协商完成」，但实测 mid 在 setLocalDescription
     * 时就有值，且协商可能因 offer 丢失永远停在 have-local-offer。轮询读本地 mid
     * 不依赖协商结果，是断线场景下仍能发出 bind 的关键。
     */
    _scheduleMidRetry: function () {
      if (this._midRetryTimer || this._midRetryCount >= 10) {
        if (this._midRetryCount >= 10) {
          this._log('✗ mid 重试已用尽（5 秒），仍读不到屏幕 m-line');
        }
        return;
      }
      var self = this;
      this._log('mid 未就绪，' + (500 * (this._midRetryCount + 1)) + 'ms 后重试');
      this._midRetryTimer = setTimeout(function () {
        self._midRetryTimer = null;
        self._midRetryCount++;
        if (!self.sharing || self.shareMode !== 'dual') 
        { 
          return;
        }
        self._syncBindings();
      }, 500);
    },

    _clearMidRetry: function () {
      if (this._midRetryTimer) clearTimeout(this._midRetryTimer);
      this._midRetryTimer = null;
      this._midRetryCount = 0;
    },

    /** 把共享轨下发到所有已建立的 peer */
    _publishToPeers: function () {
      var self = this;
      var eng = this.engine;
      // init 可能早于 RTC 引擎就绪：这里补一次取引用，避免共享直接因为 engine=null 静默失败
      if (!eng && window.ClassroomRTC && window.ClassroomRTC.engine) {
        eng = this.engine = window.ClassroomRTC.engine;
        this._log('engine 为空，已从门面重新取引用');
      }
      if (!eng || !eng.peers || !this.screenStream) {
        this._log('✗ 未发布屏幕轨：引擎/peers/流 不可用',
          'eng=' + !!eng, 'peers=' + !!(eng && eng.peers), 'stream=' + !!this.screenStream);
        this.toast('屏幕共享已开始，但音视频连接未就绪，画面可能晚几秒才送达');
        return;
      }
      var peerIds = Object.keys(eng.peers);
      this._log('发布屏幕轨: peers=' + peerIds.length,
        'mode=' + (this.shareMode || '(未定)'),
        'trackId=', this._screenTrackId || '(无)');
      if (!peerIds.length) {
        this._log('⚠ 当前没有任何 peer 连接：屏幕轨等学生建连时由 engine._peer() 补发');
        return;
      }
      peerIds.forEach(function (pid) {
        if (eng._recvOnly && eng._recvOnly[pid]) {
          self._log('peer', pid, '被标记为只收不发，跳过');
          return;
        }
        var pc = eng.peers[pid];
        if (!pc) return;
        var byReplace = self._publishToPc(pc, pid);
        // replaceTrack 只换内容、不改 SDP，不需要重协商；只有新增轨才要
        if (!byReplace) self._forceRenegotiate(eng, pid);
      });
    },

    /**
     * 确保屏幕轨真的进入 SDP。
     *
     * <p>只 addTrack 不够：轨道是 SDP 的一部分，必须重新协商对端才会 ontrack。</p>
     *
     * <p>两条路：</p>
     * <ul>
     *   <li>连接 stable 且按字典序该由我发 offer → 直接 createOffer，最省事；</li>
     *   <li>否则（协商在途，或该由对方发 offer）→ 走 {@link _republishToPeer}
     *       让双方同步重建，由新会话把屏幕轨带上。</li>
     * </ul>
     */
    _forceRenegotiate: function (eng, pid) {
      var pc = eng.peers[pid];
      if (!pc) return;
      var iAmOfferer = (this.ctx.userId || '') > pid;
      if (pc.signalingState === 'stable' && iAmOfferer) {
        if (typeof eng._createOffer === 'function') {
          eng._createOffer(pid);
          this._log('peer', pid, '→ stable 且由我发起，createOffer');
        }
        return;
      }
      this._log('peer', pid, '协商中(' + pc.signalingState + ') 或应由对方发起，走同步重建');
      this._republishToPeer(pid);
    },

    /**
     * 让这条连接双方同步重建以重发屏幕轨。
     *
     * <p><b>绝不能只关自己一侧</b>：单方面 `_closePeer` 会让两端 SDP 状态错位——
     * 对端 PC 还停在旧会话上，新 offer 套不进去、ICE 也不会重启，结果一条轨都收不到
     * （实测诊断条直接掉到「视频轨 0 条」）。</p>
     *
     * <p>必须：本地关连接 + 发 `rejoin`，让对端也把自己的连接关掉重建；随后按字典序
     * 规则由一方发 offer，双方在新会话上重新协商，屏幕轨才会随新 PC 一起下发。</p>
     */
    _republishToPeer: function (peerId) {
      if (!peerId || !this.screenStream) return;
      var eng = this.engine;
      if (!eng || !eng.peers || !eng.peers[peerId]) {
        this._log('重建：目标 peer 不存在（可能已断开），等它重新加入时由 _peer() 补轨');
        return;
      }
      this._log('重建与', peerId, '的连接以重发屏幕轨（双方同步重建）');
      // 学生端重建 PC 时会清掉本地 _midMap；onPeerClosed() 已把该 peer 标进
      // _bindDirty，协商回 stable 后 _syncBindings() 会单独重发它那一条 bind。
      try {
        if (typeof eng._closePeer === 'function') eng._closePeer(peerId);
      } catch (e) { /* 连接已关闭 */ }
      if (window.ClassroomWS) {
        window.ClassroomWS.sendSignal(this.ctx.scheduleId, {
          type: 'rtc-peer-join', from: this.ctx.userId,
          displayName: this.ctx.userName, role: this.ctx.role, rejoin: true,
          to: peerId   // 只重建目标学生那一条 PC，不能让全班都 stale 却拿不到新 bind
        });
      }
    },

    /** 停止共享：mesh 移除轨道重协商 / SDK 走 stopScreenShare → 广播状态 */
    stop: function (silent) {
      if (!this.sharing) return;
      var self = this;
      var eng = this.engine;
      if (eng && !this._isMesh() && typeof eng.stopScreenShare === 'function') {
        try { eng.stopScreenShare(); } catch (e) { console.warn('[ScreenShare] SDK stop failed', e); }
      }
      // ① 先把 replaceTrack 换上去的屏幕轨换回原摄像头轨：这一步只改 sender 内容，
      //    不动 SDP，所以不需要重协商；而且必须放在 removeTrack 之前，
      //    否则会被下面「移除屏幕 sender」的逻辑把整条视频 m-line 拆掉。
      (this._replaced || []).forEach(function (item) {
        try {
          if (item && item.sender) item.sender.replaceTrack(item.original || null);
        } catch (e) { /* sender 所属连接已关闭 */ }
      });
      this._replaced = [];
      // ② 只有 addTrack 模式才有需要移除的屏幕 sender（replace 模式此时已恢复成摄像头轨）
      if (eng && eng.peers && this._isMesh()) {
        Object.keys(eng.peers).forEach(function (pid) {
          var pc = eng.peers[pid];
          if (!pc || !pc.getSenders) return;
          var removed = false;
          (pc.getSenders() || []).forEach(function (sender) {
            var t = sender.track;
            if (!t || !self._isScreenTrack(t)) return;
            try { pc.removeTrack(sender); removed = true; } catch (e) {}
          });
          if (!removed) return;   // replace 模式：无需重协商
          if ((self.ctx.userId || '') > pid) {
            if (typeof eng._createOffer === 'function') eng._createOffer(pid);
          } else if (window.ClassroomWS) {
            window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
              type: 'rtc-peer-join', from: self.ctx.userId,
              displayName: self.ctx.userName, role: self.ctx.role, rejoin: true,
              to: pid   // 停止共享时重建也只影响这一条 PC
            });
          }
        });
      }
      if (this.screenStream) {
        try { this.screenStream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
      }
      // 方案 A：停止共享时把接收端播放系统音的 <audio> 也清掉。
      // 教师自己不播放系统音，但同一页面可能先当学生看过别人共享；残留 srcObject
      // 会在下次共享时继续出声，且 audio 元素不会自动跟随 PC 关闭而静音。
      this._stopStageAudio();
      this.screenStream = null;
      this.sharing = false;
      this.sendingAudio = false;
      this._screenTrackId = null;
      this._screenStreamIdPub = null;
      this.epoch = null;
      this.seq = 0;
      this._bindingsList = [];
      this._bindDirty = {};
      this._clearMidRetry();
      this._screenTx = {};
      this._screenAudioTx = {};
      this._midMap = {};
      this._midStale = {};
      this.pendingByMid = {};
      this._pendingAudioByMid = {};
      this._rxMeta = {};
      this._clearResyncTimer();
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
      if (!window.ClassroomWS || !this.ctx || !this.ctx.scheduleId) {
        this._log('✗ screen-state 未发送：WS 或 ctx 未就绪');
        return;
      }
      this._screenStreamIdPub = (this.screenStream && this.screenStream.id) || '';
      // bindings 是 per-peer 数据：screen-state 只发布「谁在共享」这一房间级事实，
      // 具体的 mid 映射由 _sendBindings() 走 screen:bind 单播（字段保留为 [] 兼容旧端）。
      var bindings = '[]';
      this._log('发送 screen-state', on ? 'on' : 'off',
        'mode=', this.shareMode || 'add',
        'epoch=', this.epoch || '(无)', 'seq=', this.seq,
        'trace=' + (this._traceId || '(无)'),
        'bindings=单播(screen:bind)');
      window.ClassroomWS.sendSignal(this.ctx.scheduleId, {
        type: 'screen-state', on: !!on, userId: this.ctx.userId,
        displayName: this.ctx.userName || this.ctx.userId,
        withAudio: !!this.sendingAudio,
        trackId: on ? (this._screenTrackId || '') : '',
        streamId: on ? (this._screenStreamIdPub || '') : '',
        mode: on ? (this.shareMode || 'add') : '',
        epoch: on ? (this.epoch || '') : '',
        seq: on ? this.seq : 0,
        // traceId 随权威广播下行：学生端收到 state / bind 时打印同一个值，
        // 与服务端日志同一条 trace，避免多处 seq/epoch 各自猜是哪一轮。
        traceId: this._traceId || '',
        bindings: bindings,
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
      if (!msg || !msg.type) return;
      // 接收端等不到画面时的重发请求：只有正在共享的教师需要响应，且只认发给自己的那条
      if (msg.type === 'screen:resync') {
        if (msg.to && msg.to !== (this.ctx && this.ctx.userId)) return;
        if (!this._isTeacher() || !this.sharing) return;
        this._log('收到 screen:resync', 'from=' + (msg.from || '(空)'),
          'trace=' + (msg.traceId || '(无)'));
        // resync 必须是幂等补发，不能每次都重建 PC（2026-12-03 二次修正）。
        // 日志实证：旧逻辑每收到一次 resync 就 _republishToPeer → 双方 closePeer + rejoin，
        // 学生端 onPeerClosed 把接收轨计数清零；新 PC 若因 SDP 超限/offer 丢失没协商成功，
        // 学生端就一条轨都收不到 → 8 秒后再发 resync → 再次重建 → 无限循环、轨数永远 0。
        // 现在：已经有该 peer 的 mid 映射就只重发权威 bind（seq 递增过服务端版本校验），
        // 让 stale 洗白、学生端复核已收到的流；只有确实没有映射/没有 PC 时才走重建兜底。
        var eng = this.engine;
        var hasPc = !!(eng && eng.peers && eng.peers[msg.from]);
        var mine = (this._bindingsList || []).filter(function (b) {
          return b && b.peerId === msg.from && b.screen;
        });
        if (mine.length && hasPc) {
          this.seq++;
          this._bindDirty[msg.from] = true;
          this._sendBindings(mine);
          this._log('✓ resync 幂等重发当前 bind，不重建 PC',
            'to=' + String(msg.from).slice(0, 6), 'seq=' + this.seq);
          // PC 还卡在 have-local-offer/answer 时，光补 bind 不够：对端收不到 SDP，
          // 媒体轨永远不到。把卡住的本地描述重发一次（同一份 SDP，不重新 createOffer）。
          if (eng && typeof eng.resendPendingOffers === 'function') {
            eng.resendPendingOffers(msg.from);
          }
        } else {
          // 没有映射或 PC 已不在：重建是唯一能让屏幕轨重新进入 SDP 的路径。
          this._log('resync 无映射/无 PC，走重建兜底',
            'to=' + String(msg.from).slice(0, 6), '映射=' + mine.length, 'PC=' + hasPc);
          this._republishToPeer(msg.from);
        }
        return;
      }
      // per-peer mid 映射：服务端只单播给 to 指定的人。学生端只更新映射 + 复核已收流，
      // 不弹窗、不改 _dismissed / viewerVisible，避免一个学生刷新牵连其他人。
      if (msg.type === 'screen:bind') {
        var myId = this.ctx && this.ctx.userId;
        if (!msg.to || msg.to !== myId) return;
        var bindFrom = msg.from || msg.userId || '';
        if (!bindFrom || bindFrom === myId) return;
        if (this._peerRole(bindFrom, msg.role) !== 'teacher') return;
        if (this.epoch && msg.epoch && msg.epoch !== this.epoch) return;   // 上一轮共享的迟到映射
        var bindSeq = Number(msg.seq || 0);
        var oldBind = this._midMap[bindFrom] || {};
        if (bindSeq < (oldBind.seq || 0)) return;
        var nextBind = {
          camera: msg.camera || '', screen: msg.screen || '',
          // 方案 A：系统音 mid 与摄像头/屏幕 mid 一并落权威映射，供音频 ontrack 比对。
          audio: msg.audio || '',
          // 记住 bind 所属 epoch：screen-state 新一轮到达时要靠它判断这条映射
          // 是不是「早到、但仍属于本轮」，不能无条件清掉（清掉后教师去重不再重发）。
          epoch: msg.epoch || '', traceId: msg.traceId || ''
        };
        if (!nextBind.screen) return;
        var bindUnchanged = nextBind.camera === oldBind.camera
          && nextBind.screen === oldBind.screen && bindSeq === (oldBind.seq || 0);
        this._midMap[bindFrom] = nextBind;
        // 即使映射值与上一轮相同，也要洗白 stale：这正是 rejoin 后旧 PC 映射被
        // 标记失效、教师又原样重发 bind 的场景，先 return 会让 stale 永远留着。
        delete this._midStale[bindFrom];
        // 方案 A：bind 晚于系统音轨到达时，按新落定的 audioMid 补挂暂存轨。
        this._recheckPendingAudio(bindFrom);
        if (bindUnchanged) {
          if (this.screenOwner === bindFrom) this._recheckByMid(bindFrom);
          return;
        }
        this._log('✓ 收到 screen:bind 单播', 'from=' + bindFrom.slice(0, 6),
          'camera=' + (nextBind.camera || '(无)'), 'screen=' + nextBind.screen,
          'seq=' + bindSeq, 'epoch=' + (msg.epoch || '(无)'),
          'trace=' + (msg.traceId || '(无)'));
        // 只有共享者已确认时才复核；bind 早于 screen-state 时先存映射，
        // 等 screen-state 到达后由它自己的 _recheckByMid 命中。
        if (this.screenOwner === bindFrom) this._recheckByMid(bindFrom);
        return;
      }
      if (msg.type !== 'screen-state' || !msg.userId) return;
      if (msg.userId === (this.ctx && this.ctx.userId)) return;   // 自己的回执忽略
      // 服务端已把 screen-state 纳入 KNOWN 并只放行 teacher；前端再按成员表复核一次。
      if (this._peerRole(msg.userId, msg.role) !== 'teacher') {
        this._log('✗ screen-state 被丢弃：发布者不是教师',
          'userId=' + msg.userId, 'role=' + (this._peerRole(msg.userId, msg.role) || '(空)'));
        return;
      }
      if (msg.on) {
        // 新一轮共享优先用应用层 epoch 判定（trackId 跨端会变，不可靠）。
        // 换轮时清掉旧的 mid 映射与关闭标记，让窗口重新自动弹出。
        var sigEpoch = msg.epoch || '';
        var isNewShare = !this.screenOwner
          || (sigEpoch && sigEpoch !== (this.epoch || ''))
          || (!sigEpoch && (msg.trackId || '') !== (this.screenTrackId || ''));
        if (isNewShare) {
          this._dismissed = false; this._resyncCount = 0; this._autoHealed = false;
          // 修复「bind 早于 state 到达」的时序竞争：迟到补发 / WS 重连窗口里
          // screen:bind 可能先写进 _midMap，随后 screen-state 判定为新共享就把
          // 它无条件清掉；服务端 bindings 恒为 []、教师又按 peer 增量去重不再
          // 重发，学生永久拿不到映射，屏幕区与摄像头格子同时空。
          // 只有「明确同 epoch」的映射才保留，epoch 缺失/不一致仍照旧清，
          // 避免把上一轮 mid 当成新一轮权威语义（mid 可能在重建后互换）。
          var savedBind = this._midMap[msg.userId];
          var keepBind = !!(sigEpoch && savedBind && savedBind.epoch === sigEpoch);
          this._midMap = {};
          if (keepBind) {
            this._midMap[msg.userId] = savedBind;
            // 同轮 bind 已被服务端接受，说明 mid 是按当前 PC 算出来的，
            // 这里顺手洗白 stale；否则 onTrack 仍把 binding 当 null，继续两侧空。
            delete this._midStale[msg.userId];
            this._log('保留早到的权威 mid 映射（同 epoch）',
              'screen=' + savedBind.screen, 'seq=' + savedBind.seq,
              'trace=' + (savedBind.traceId || '(无)'));
          }
          // 只清语义映射/暂存，不清 _rxMeta：screen-state 可能晚于 ontrack 到达，
          // 这里一清就把已经收到的摄像头/屏幕流连同 mid 一起丢掉，后面的
          // screen:bind 到达时 _recheckByMid() 无 Meta 可查，两个区域都空。
          this._midStale = {}; this.pendingByMid = {};
        }
        this.epoch = sigEpoch || this.epoch;
        this.seq = msg.seq || this.seq;
        // 权威 mid 映射：per-peer，只取 peerId 等于本端 userId 的那一项。
        this._applyBindings(msg);
        this.screenOwner = msg.userId;
        this.screenPeers[msg.userId] = true;
        this._screenStreamId = null;
        this.screenTrackId = msg.trackId || null;
        this.publisherStreamId = msg.streamId || null;
        this.publisherUser = msg.userId;
        this.shareMode = msg.mode || 'add';
        this._ensureStage(msg.displayName);
        this._setStageHint('已收到共享通知，正在接收画面…');
        this._log('收到 screen-state on', 'userId=' + msg.userId,
          'mode=' + this.shareMode, 'epoch=' + (this.epoch || '(无)'),
          'seq=' + this.seq,
          'trace=' + (msg.traceId || '(无)'),
          'bindings=' + (msg.bindings || '(无)'),
          'trackId=' + (msg.trackId || '(无)'),
          'streamId=' + (msg.streamId || '(无)'),
          '新共享=' + isNewShare);
        // ontrack 早于信令：那条流已被 mesh 当成普通轨渲染到摄像头格子。
        // 复核后再补挂，避免把摄像头黑帧当成屏幕流塞进窗口。
        // dual 模式首选：按权威 mid 精确分流。mid 是 SDP 协商值，收发两端一致，
        // 不依赖跨端生成的 track.id / stream.id，也不依赖轨的先后顺序。
        var byMid = this.shareMode === 'dual' ? this._recheckByMid(msg.userId) : false;
        if (!byMid) {
          // 旧兼容路径：ontrack 早于信令时暂存的流，信令到了再补挂
          var cached = this.pendingScreenStreams[msg.userId];
          if (cached) {
            delete this.pendingScreenStreams[msg.userId];
            var cachedStreamId = '';
            try { cachedStreamId = cached.id || ''; } catch (e) {}
            // dual 路径：暂存流必须经权威 mid 复核。之前只看 _isCam 且登记路径漏标摄像头，
            // 结果「先共享后开摄像头」时把摄像头挂进观看窗。mid 命中优先于 _isCam。
            var mapForCheck = this._midMap[msg.userId] || {};
            var midHit = !!(mapForCheck.screen
              && this._streamHasMid(msg.userId, cached, mapForCheck.screen));
            var midReject = this.shareMode === 'dual' && mapForCheck.screen && !midHit;
            if (!midReject && (midHit || !this._isCam(cachedStreamId))) {
              this._screenStreamId = cachedStreamId;
              var cachedTrack = null;
              var cachedMetas = this._rxMeta[msg.userId] || [];
              for (var cm = 0; cm < cachedMetas.length; cm++) {
                if (cachedMetas[cm] && cachedMetas[cm].stream === cached) {
                  cachedTrack = cachedMetas[cm].videoTrack || null; break;
                }
              }
              this._attachStream(msg.userId, cached, cachedTrack);
              // 兜底路径一：pendingScreenStreams。屏幕流可能与摄像头格子是同一个
              // MediaStream 对象，_hideFromCameraTile() 会把 vt-video-* 清空；这里必须
              // 按 mid=camera 把摄像头流写回，否则共享期间教师摄像头区域一直空白，
              // 直到停止共享触发重建才恢复。
              // 按权威 mid 取屏幕轨再排除：共用 stream 时不能用 stream.id 当排除条件，
              // 否则摄像头 meta 会被一起跳过，格子只清不补。
              var cachedScreenTrack = this._screenTrackOf(msg.userId, cached);
              this._hideFromCameraTile(msg.userId, cached, cachedScreenTrack);
              this._restoreCameraTile(msg.userId, mapForCheck.camera, cached, cachedScreenTrack);
              this._log('✓ 用暂存的屏幕流补挂到观看窗',
                'streamId=' + cachedStreamId, 'midHit=' + midHit);
            } else {
              this._log('✗ 暂存流未通过 dual mid 校验，丢弃',
                'streamId=' + cachedStreamId, 'screenMid=' + (mapForCheck.screen || '(无)'),
                'midReject=' + midReject, 'isCam=' + this._isCam(cachedStreamId));
            }
          }
          if (this.shareMode !== 'replace') this._pickByPublisherStream(msg.userId);
          if (this.shareMode === 'replace') this._attachReplaceStream(msg.userId, 0);
        }
        this._applyViewerVisibility(msg.userId);
        this._armResyncTimer(msg.userId);
        this._startDiag();
      } else {
        if (this.screenOwner === msg.userId) this.screenOwner = null;
        // 方案 A：教师停止共享 → 系统声音必须立即停止，否则音频轨虽已 stop，
        // 最后一个采样缓冲仍会播几秒，学生误以为共享还在继续。
        this._stopStageAudio();
        this._screenStreamId = null;
        this.screenTrackId = null;
        this.publisherStreamId = null;
        this.publisherUser = null;
        this.epoch = null;
        this.seq = 0;
        this._midMap = {};
        this._midStale = {};
        this.pendingByMid = {};
        this._pendingAudioByMid = {};
        this._rxMeta = {};
        this._dismissed = false;      // 本轮结束：下次教师共享重新自动弹
        this.viewerVisible = false;   // 教师停止共享 → 窗口一并收起，不留空占位
        delete this.screenPeers[msg.userId];
        delete this.pendingScreenStreams[msg.userId];
        delete this._rxVideoCount[msg.userId];
        this._clearResyncTimer();
        this._resyncCount = 0;
        this._stopDiag();
        this._dropStage(msg.userId);
        this._applyViewerVisibility();
      }
    },

    /**
     * 解析旧服务端 / 旧教师端随 screen-state 广播的 per-peer mid 映射（兼容路径）。
     * 新路径是 screen:bind 单播、在 onSignal 里直接写 _midMap；每个 PC 的 mid
     * 独立编号，学生只取 peerId 等于自己 userId 的那一项，seq 更大的覆盖旧的。
     */
    _applyBindings: function (msg) {
      if (!msg.bindings) return;
      try {
        var arr = typeof msg.bindings === 'string' ? JSON.parse(msg.bindings) : msg.bindings;
        if (!arr || !arr.length) return;
        var myId = this.ctx && this.ctx.userId;
        var owner = msg.userId;
        for (var i = 0; i < arr.length; i++) {
          var b = arr[i];
          if (!b || b.peerId !== myId) continue;
          var old = this._midMap[owner] || {};
          if ((msg.seq || 0) < (old.seq || 0)) continue;
          this._midMap[owner] = {
            camera: b.camera || '', screen: b.screen || '',
            audio: b.audio || '', seq: msg.seq || 0
          };
          delete this._midStale[owner];
          // 方案 A：兼容路径下同样补挂早到的系统音轨。
          this._recheckPendingAudio(owner);
          this._log('✓ 权威 mid 映射', 'camera=' + (b.camera || '(无)'),
            'screen=' + (b.screen || '(无)'), 'audio=' + (b.audio || '(无)'),
            'seq=' + (msg.seq || 0));
        }
      } catch (e) {
        this._log('✗ bindings 解析失败', (e && e.message) || e);
      }
    },

    /**
     * 读取某条已收流当前真实的 transceiver.mid。
     *
     * <p>ontrack 触发那一刻 mid 可能还没分配完（已在若干重协商路径实测），
     * 如果只用当时保存的快照，权威 bind 到了也永远匹配不上。复核时回读 transceiver，
     * 并顺手把快照更新成最新值。</p>
     */
    _midOfStream: function (peerId, stream, videoTrack) {
      if (!peerId || !stream) return '';
      var list = this._rxMeta[peerId] || [];
      for (var i = 0; i < list.length; i++) {
        var it = list[i];
        if (!it || it.stream !== stream) continue;
        // 同一 remote stream 里可能有摄像头 / 屏幕两条轨：用 videoTrack 区分，
        // 否则按 stream 取第一条会把屏幕轨的 mid 读成摄像头 mid。
        if (videoTrack && it.videoTrack && it.videoTrack !== videoTrack) continue;
        var live = '';
        try { live = (it.transceiver && it.transceiver.mid) || ''; } catch (e) {}
        if (live) it.mid = live;
        return live || it.mid || '';
      }
      return '';
    },

    /** 该 stream 是否至少有一条轨的当前 mid 等于 wanted（用于兜底路径的准入校验） */
    _streamHasMid: function (peerId, stream, wanted) {
      if (!peerId || !stream || !wanted) return false;
      if (this._midStale[peerId]) return false;
      var list = this._rxMeta[peerId] || [];
      for (var i = 0; i < list.length; i++) {
        var it = list[i];
        if (!it || it.stream !== stream) continue;
        var live = '';
        try { live = (it.transceiver && it.transceiver.mid) || ''; } catch (e) {}
        if ((live || it.mid || '') === wanted) return true;
      }
      return false;
    },

    /** 在已收到的所有视频轨里，按权威 mid 精确找出屏幕流并挂到观看窗 */
    _recheckByMid: function (ownerId) {
      if (this._midStale[ownerId]) return false;   // 旧 PC 的映射不可用于新 PC
      var map = this._midMap[ownerId];
      if (!map || !map.screen) return false;
      var list = this._rxMeta[ownerId] || [];
      for (var i = 0; i < list.length; i++) {
        var it = list[i];
        if (!it || !it.stream || !it.stream.getVideoTracks
            || !it.stream.getVideoTracks().length) continue;
        // 关键：用当前 mid，不用 ontrack 时的快照（快照可能还是 ''）。
        var liveMid = this._midOfStream(ownerId, it.stream, it.videoTrack);
        if (!liveMid || liveMid !== map.screen) continue;
        var v = document.getElementById('ss-stage-video');
        if (v && v.srcObject === it.stream) return true;
        if (v && it.videoTrack && v.srcObject && v.srcObject.getVideoTracks
            && v.srcObject.getVideoTracks().length === 1
            && v.srcObject.getVideoTracks()[0] === it.videoTrack) return true;
        this._screenStreamId = it.stream.id || '';
        this._ensureStage(null);
        this._attachStream(ownerId, it.stream, it.videoTrack);
        this._hideFromCameraTile(ownerId, it.stream, it.videoTrack);
        this._restoreCameraTile(ownerId, map.camera, it.stream, it.videoTrack);
        this._log('✓ 按权威 mid 挂上屏幕流', 'mid=' + liveMid,
          '快照mid=' + (it.mid || '(空)'), 'seq=' + (map.seq || 0));
        return true;
      }
      return false;
    },

    /**
     * replace 模式下的挂载：直接取该 peer 摄像头格子里的流。
     *
     * <p>教师用 replaceTrack 把摄像头那条 m-line 的内容换成了屏幕，所以这条流本身
     * 已经是屏幕画面，且不会触发新 ontrack。这是唯一不需要任何识别的地方 ——
     * 永远只有一条视频轨，不存在挂错的可能。</p>
     *
     * <p>需要考虑时序：replace 是异步生效的，且学生的 PC 可能稍后才建好，
     * 所以按 500ms 间隔重试最多 12 次（6 秒）。</p>
     */
    _attachReplaceStream: function (ownerId, tries) {
      var t = tries || 0;
      var tv = document.getElementById('vt-video-' + ownerId);
      // 格子里的流必须没被别的逻辑清掉；有值就说明接收端的轨仍在
      if (tv && tv.srcObject && tv.srcObject.getVideoTracks().length) {
        if (document.getElementById('ss-stage-video').srcObject === tv.srcObject) return true;
        this._screenStreamId = tv.srcObject.id || '';
        this._attachStream(ownerId, tv.srcObject);
        this._log('✓ replace 模式：把已有视频轨搬进观看窗', 'streamId=' + this._screenStreamId);
        return true;
      }
      var self = this;
      if (t < 12) {
        setTimeout(function () {
          if (self.screenOwner === ownerId && self.shareMode === 'replace') {
            self._attachReplaceStream(ownerId, t + 1);
          }
        }, 500);
      } else {
        this._log('✗ replace 模式 6 秒内没等到视频轨，退回通用识别');
      }
      return false;
    },

    /** 该 stream.id 是否已被登记为摄像头流（结构判定时的排除项） */
    _isCam: function (streamId) {
      if (!streamId) return false;
      var keys = Object.keys(this.cameraStreamIds);
      for (var i = 0; i < keys.length; i++) {
        if (this.cameraStreamIds[keys[i]] && this.cameraStreamIds[keys[i]][streamId]) return true;
      }
      return false;
    },

    /**
     * 用服务端权威的 streamId 在该 peer 已收到的流里精确挑出屏幕流并改挂。
     *
     * <p>SDP 的 msid 由发送端写死，接收端 <code>MediaStream.id</code> 与之一致，
     * 是唯一真正跨端稳定的标识。ontrack 侧只能看到一条一条到达的轨，难免判错，
     * 信令到达后用这个标识复核一次，就能把「误挂成摄像头」纠正回来。</p>
     */
    _pickByPublisherStream: function (peerId) {
      var want = this.publisherStreamId || '';
      var list = this._rxStreams[peerId] || [];
      if (!want || !list.length) return false;
      var picked = null;
      for (var i = 0; i < list.length; i++) {
        var sid = '';
        try { sid = (list[i] && list[i].id) || ''; } catch (e) { /* 忽略 */ }
        if (sid && sid === want) { picked = list[i]; break; }
      }
      if (!picked) {
        // 文案修正：接收端 MediaStream.id 被重生成是 WebRTC 常态，dual 共用
        // remote stream 时更必然对不上。这条不是错误，只表示「streamId 兜底
        // 未命中」，权威 mid 路径仍在接管；旧文案让人误判为故障。
        this._log('streamId 兜底未命中（接收端 id 重生成，属正常）→ 交权威 mid 接管',
          '期望=' + want, '实际=' + list.map(function (s) {
            try { return (s.id || '').slice(0, 8); } catch (e) { return '?'; }
          }).join(','));
        // 2026-12-03 修正：这里曾注释掉 return false，picked 为 null 时继续往下
        // 读 picked.id / _streamHasMid(peerId, null, ...) 会抛 TypeError，
        // 使 screen-state 后续处理链（钳制面/自动重发/诊断）整段中断。
        // 接收端 stream.id 重生成是常态，匹配不上就该走权威 mid 路径，不要硬挂。
        return false;
      }
      // 即使发送端 streamId 碰巧命中，也必须用权威 mid 再验一次：
      // 实测接收端 stream.id 会重生成，单靠它改挂仍可能把摄像头塞进观看窗。
      var map = this._midMap[peerId] || {};
      if (this.shareMode === 'dual' && map.screen
          && !this._streamHasMid(peerId, picked, map.screen)) {
        this._log('✗ streamId 命中但 mid 不符，拒绝改挂',
          'screenMid=' + map.screen, 'streamId=' + (picked.id || ''));
        return false;
      }
      var v = document.getElementById('ss-stage-video');
      if (v && v.srcObject === picked) return true;   // 已经是它，不用动
      this._screenStreamId = picked.id || '';
      var pickedTrack = (picked.getVideoTracks && picked.getVideoTracks()[0]) || null;
      this._attachStream(peerId, picked, pickedTrack);
      // 兜底路径二：_pickByPublisherStream（发送端 streamId 复核）。同样会在
      // _hideFromCameraTile() 里清掉摄像头格子，必须紧接着按 mid=camera 恢复；
      // 只清不补会让「共享时摄像头空、停止共享后摄像头恢复」反复出现。
      // 这里 picked 可能同时含摄像头/屏幕两条轨，必须按权威 screen mid 取轨排除，
      // 否则 _restoreCameraTile 会把摄像头 meta 当屏幕一起跳过。
      var pickedScreenTrack = this._screenTrackOf(peerId, picked);
      this._hideFromCameraTile(peerId, picked, pickedScreenTrack);
      this._restoreCameraTile(peerId, map.camera, picked, pickedScreenTrack);
      this._log('✓ 复核命中：按权威 streamId 改挂屏幕流', 'streamId=' + (picked.id || ''));
      return true;
    },

    /**
     * 收到共享通知但迟迟没有画面时，请教师重发一次屏幕轨。
     *
     * <p>8 秒才触发：要给发送端的「重建连接 → 重新协商」留出时间，
     * 太早发请求会和它自己的修复互相打断（实测 3 秒会让双方反复重建）。</p>
     *
     * <p>提示里带上「已收到该 peer 的视频轨条数」，不用开 console 就能判断断点：
     * 0 条＝媒体完全没到（发送端问题）；≥1 条但没画面＝识别或挂载问题。</p>
     */
    _armResyncTimer: function (ownerId) {
      var self = this;
      this._clearResyncTimer();
      this._resyncTimer = setTimeout(function () {
        self._resyncTimer = null;
        if (!self.screenOwner || self.screenOwner !== ownerId) return;
        var v = document.getElementById('ss-stage-video');
        if (v && v.srcObject) return;      // 画面已挂上，无需重发
        var got = self._rxVideoCount[ownerId] || 0;
        self._log('⚠ 8 秒未收到屏幕画面，该 peer 已到视频轨', got, '条，请求教师重发');
        if (self._resyncCount >= 2) {
          self._setStageHint('已收到共享通知，但没收到画面（教师端已重发 2 次）');
          return;
        }
        self._resyncCount++;
        self._setStageHint('还没收到画面（已收到视频轨 ' + got + ' 条），正在请求老师重发…');
        if (!window.ClassroomWS || !self.ctx || !self.ctx.scheduleId) return;
        window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
          type: 'screen:resync', from: self.ctx.userId, to: ownerId,
          // 带上本轮 bind 的 traceId：服务端转发给教师、教师重发 bind 时沿用，
          // 这样「请求重发 → 重发 → 重新收到」三段日志能串成一条。
          traceId: (self._midMap[ownerId] && self._midMap[ownerId].traceId) || ''
        });
      }, 8000);
    },

    _clearResyncTimer: function () {
      if (this._resyncTimer) {
        clearTimeout(this._resyncTimer);
        this._resyncTimer = null;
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
    /**
     * 方案 A：系统声音独立 m-line 的接收处理（2026-12-03）。
     *
     * <p>系统音轨和视频轨走同一条 ontrack 通道，但绝不进 _rxMeta / 视频分流：
     * 它单独挂到隐藏 <audio id="ss-stage-audio">，与教师 MIC（走 <video> 搭车）
     * 完全隔离。两条声音互不覆盖，学生端才能「既听到教师说话、又听到共享音」。</p>
     *
     * <p>判据与视频一致：只认权威 audioMid。MAC 地址/轨 id/流 id 跨端都会变，
     * 唯 SDP mid 两端一致；audioMid 由 screen:bind 的 audio 字段下发。</p>
     *
     * @returns {boolean} true 表示已消费该轨，mesh 不要再建视频格子
     */
    _onAudioTrack: function (stream, peerId, audioTrack, mid, trackId) {
      mid = mid || '';
      var owner = this.screenOwner || peerId;
      var map = this._midMap[owner] || {};
      var want = map.audio || '';
      // 只有权威 audioMid 命中才播：否则把教师 MIC 当成系统音，学生端会
      // 同时从 <video> 和 <audio> 听到两份教师说话，产生回声。
      // 但 audioMid 尚未到达（bind 晚于 ontrack）时先按 mid 暂存，等 bind 补挂，
      // 绝不能无条件 return false——那会让早到的系统音轨永久丢失。
      if (!want || !mid || mid !== want) {
        if (mid && !want) {
          this._pendingAudioByMid[peerId] = this._pendingAudioByMid[peerId] || {};
          this._pendingAudioByMid[peerId][mid] = audioTrack;
          this._log('→ 系统音轨早于 bind，按 mid 暂存', 'peer=' + peerId, 'mid=' + mid);
        }
        return false;
      }
      this._attachStageAudio(audioTrack);
      this._log('✓ 按权威 mid 挂上系统音', 'peer=' + peerId, 'audioMid=' + mid);
      return true;
    },

    /** 隐藏 <audio> 只建一次：与观看窗同生命周期，但不属于 .ss-stage 显隐（声音不随窗口关闭而停）。 */
    _ensureStageAudio: function () {
      if (this._stageAudio && this._stageAudio.isConnected !== false) return this._stageAudio;
      var a = document.getElementById('ss-stage-audio');
      if (!a) {
        a = document.createElement('audio');
        a.id = 'ss-stage-audio';
        a.autoplay = true;
        a.style.display = 'none';
        (document.body || document.documentElement).appendChild(a);
      }
      this._stageAudio = a;
      return a;
    },

    /**
     * 把系统音轨挂到独立 <audio> 并播放。
     *
     * <p>必须 new MediaStream([track]) 只装这一条轨：直接用 ontrack 的 stream 时，
     * 若麦克风音轨也在同一 remote stream，<audio> 会播成两路混合；独立封装后才能
     * 对系统音单独静音/停止，而不影响 MIC。</p>
     */
    _attachStageAudio: function (track) {
      if (!track) return;
      var a = this._ensureStageAudio();
      if (!a) return;
      var next = null;
      try { next = new MediaStream([track]); } catch (e) { return; }
      if (a.srcObject === next) return;
      try { a.srcObject = next; } catch (e2) { return; }
      this._play(a);
    },

    /** 停止共享 / 教师停止时清空系统音：srcObject 必须置 null，仅 pause 会残留尾音。 */
    _stopStageAudio: function () {
      var a = this._stageAudio || document.getElementById('ss-stage-audio');
      if (!a) return;
      try { a.pause(); } catch (e) {}
      try { a.srcObject = null; } catch (e2) {}
      this._log('已停止系统声音播放');
    },

    /**
     * bind 晚于音频 ontrack 到达时按 audioMid 补挂（2026-12-03）。
     *
     * <p>与视频轨的按 mid 暂存同理：ontrack 与 bind 谁先到都不确定。
     * 音频轨到达早于 bind 时存入 _pendingAudioByMid，这里在权威映射落定后补播。</p>
     */
    _recheckPendingAudio: function (ownerId) {
      var map = this._midMap[ownerId] || {};
      var want = map.audio || '';
      if (!want) return;
      var pending = this._pendingAudioByMid[ownerId] || {};
      var track = pending[want];
      if (!track) return;
      delete pending[want];
      this._attachStageAudio(track);
      this._log('✓ bind 晚到，按 audioMid 补挂系统音', 'peer=' + ownerId, 'audioMid=' + want);
    },

    onTrack: function (stream, peerId, trackId, mid, transceiver) {
      if (!stream || !peerId) return false;
      // 音频轨不参与视频分流，也不能计入「第几条视频轨」。
      // 之前这里没拦住音频：教师麦克风轨一到就把 _rxVideoCount 顶到 2，
      // 结构判定立刻把摄像头当屏幕；同时 mesh 会把 audio-only 流塞进 <video>，
      // 表现就是「共享区空、教师摄像头也空」。这是本次回归的直接成因之一。
      // 2026-12-03 修正：绝不能用 stream.getVideoTracks()[0] 当「本次事件的轨」。
      // dual 模式两条 m-line 可能把摄像头/屏幕轨归到同一个 remote MediaStream，
      // 那时 getVideoTracks()[0] 永远是第一条（摄像头）轨：屏幕轨会被误判成摄像头，
      // _restoreCameraTile 按这个错误轨排除时又把摄像头 meta 一起跳过，
      // 结果就是「共享后摄像头格子只清不补、停共享重协商后又恢复」。
      // e.track 只以 id 传进来，这里优先从 transceiver.receiver.track 取回真实轨对象；
      // 老浏览器没有 transceiver 时按 trackId 在 stream 里找，最后才退回第一条。
      var vt0 = null;
      try {
        vt0 = (transceiver && transceiver.receiver && transceiver.receiver.track) || null;
      } catch (eT) { vt0 = null; }
      if (!vt0 && trackId && stream.getTracks) {
        var allTracks = stream.getTracks();
        for (var tk = 0; tk < allTracks.length; tk++) {
          if ((allTracks[tk].id || '') === trackId) { vt0 = allTracks[tk]; break; }
        }
      }
      if (!vt0) vt0 = (stream.getVideoTracks && stream.getVideoTracks()[0]) || null;
      // 方案 A（2026-12-03）：系统声音走独立音频 m-line，必须赶在下面
      // 「非 video 轨直接 return」之前处理，否则音频轨永远被拦掉、学生端听不到共享音。
      // 教师 MIC 不命中 audioMid，仍走原路径，播放方式完全不变。
      if (vt0 && vt0.kind === 'audio') {
        return this._onAudioTrack(stream, peerId, vt0, mid, trackId);
      }
      // 音频轨不参与视频分流：混合流里音频 ontrack 也会带同一个 stream，
      // 用真实轨的 kind 拦住，避免它覆盖刚挂好的摄像头画面。
      if (!vt0 || (vt0.kind && vt0.kind !== 'video')) return false;
      var knownRole = this._peerRole(peerId);
      mid = mid || '';
      // 每来一条远端视频轨先计数。发送端发布顺序固定：先摄像头 localStream、后屏幕
      // screenStream，所以同一 peer 的第 1 条视频轨是摄像头、第 2 条起是屏幕轨。
      // 这条「结构判定」不依赖任何跨端 ID，是 ID 全部失效时的最后一道保险。
      this._rxVideoCount[peerId] = (this._rxVideoCount[peerId] || 0) + 1;
      var vidx = this._rxVideoCount[peerId];
      // 保存该 peer 收到的每一条视频流：判定顺序万一判反（例如教师先共享后开摄像头），
      // 还能靠「亮度采样」自动切回真正有画面的那条。
      this._rxStreams[peerId] = this._rxStreams[peerId] || [];
      if (this._rxStreams[peerId].indexOf(stream) < 0) this._rxStreams[peerId].push(stream);
      // 同步保存 mid 元数据：mid 是 SDP 协商值，收发两端一致；bindings 到达后
      // 可据此在已收到的所有流里精确重挑，不受 ontrack / 信令先后顺序影响。
      this._rxMeta[peerId] = this._rxMeta[peerId] || [];
      // 去重键必须是「流 + 轨」，不能只按 stream：两条视频轨共用同一个 remote stream
      // 对象时，按 stream 去重会把第二条（往往是屏幕轨）连同它的 mid 一起丢掉。
      var seenMid = false;
      for (var mi = 0; mi < this._rxMeta[peerId].length; mi++) {
        var meta = this._rxMeta[peerId][mi];
        if (!meta || meta.stream !== stream) continue;
        if (meta.videoTrack === vt0
            || (!meta.videoTrack && !vt0 && meta.trackId === (trackId || ''))) {
          seenMid = true; break;
        }
      }
      if (!seenMid) {
        this._rxMeta[peerId].push({
          stream: stream, mid: mid, trackId: trackId || '', idx: vidx,
          videoTrack: vt0, transceiver: transceiver || null
        });
      }
      var streamId = '';
      try { streamId = stream.id || ''; } catch (e0) { /* 老浏览器无 id */ }
      var camMap = this.cameraStreamIds[peerId] || {};
      var isOwner = this.screenOwner === peerId;

      if (knownRole && knownRole !== 'teacher') {
        this._log('ontrack#' + vidx, 'peer=' + peerId, '→ 该 peer 不是教师，放行给视频格子');
        return false;
      }

      // ① 权威 mid 判定（dual 模式首选）：mid 是 SDP 协商产物，两端读到同一个值，
      //    不依赖 track.id / stream.id / 发布顺序，两条 m-line 的顺序颠倒也不影响。
      // PC 重建后旧 mid 可能已互换，stale 期间一律当「没有权威映射」处理：
      // 先让摄像头正常进格子，等新的 screen:bind 到了再按新 mid 挂屏幕。
      var binding = this._midStale[peerId] ? null : this._midMap[peerId];
      // 用当前 mid 而不是 ontrack 快照：个别路径下 transceiver.mid 是稍后才分配的。
      // 必须先回读 transceiver 的当前 mid，再退回 ontrack 事件快照。
      // 之前写成 mid || re-read：事件快照可能是重协商前的值，明明 binding.screen
      // 已是新 mid，却仍拿旧快照比对，导致屏幕轨判不出来、摄像头格子也被候选规则拦掉。
      var liveMid = this._midOfStream(peerId, stream, vt0) || mid;
      var isScreen = false;
      var why = '';
      if (binding && liveMid && binding.screen && liveMid === binding.screen) {
        isScreen = true; why = 'mid=screen(权威)';
      } else if (binding && liveMid && binding.camera && liveMid === binding.camera) {
        this._log('ontrack#' + vidx, 'peer=' + peerId, 'mid=' + liveMid,
          '→ mid=camera，放行给视频格子');
        try { this.cameraStreamIds[peerId] = camMap; camMap[streamId] = true; } catch (e4) {}
        return false;
      }

      // ② 旧兼容判据：dual 且有 mid 时**禁止**结构兜底。之前「第 2 条轨就是屏幕」
      //    会把「先共享后开摄像头」的摄像头挂进观看窗；mid 已存在却不用，属于倒退。
      //    只有真正拿不到 mid（无 mid 浏览器 / 旧端）才退回结构判定。
      // 2026-12-03 修正：PC 重建后 _midStale 为真、binding 被当空，dual 模式下若仍
      // 禁止结构兜底，摄像头轨会连同屏幕轨一起被 pendingByMid 暂存且 mesh 不渲染，
      // 表现为「共享窗和摄像头格子同时空白」。stale 期间权威映射本就不可信，
      // 必须按发布顺序（第 1 条摄像头、第 2 条起屏幕）兜底，先保住摄像头画面。
      var allowStructural = (this.shareMode !== 'dual') || (!liveMid && !binding)
        || !!this._midStale[peerId];
      if (!isScreen && !(binding && liveMid) && allowStructural) {
        if (this.screenTrackId && trackId && trackId === this.screenTrackId) {
          isScreen = true; why = 'trackId';
        }
        if (!isScreen && this.publisherStreamId && streamId && streamId === this.publisherStreamId) {
          isScreen = true; why = 'streamId';
        }
        if (!isScreen && vidx >= 2 && !this._screenStreamId) {
          isScreen = true; why = '第' + vidx + '条视频轨(兜底)';
        }
      }
      this._log('ontrack#' + vidx, 'peer=' + peerId,
        'mid=' + (liveMid || '(空)') + (liveMid !== mid ? '(回读)' : ''),
        '映射=' + (binding ? (binding.camera + '/' + binding.screen) : '(无)'),
        'trackId=' + (trackId || '(空)'), '期望=' + (this.screenTrackId || '(无)'),
        'streamId=' + (streamId || '(空)'),
        'owner=' + (isOwner ? '是' : (this.screenOwner || '(未定)')),
        '→ ' + (isScreen ? '屏幕轨(' + why + ')' : '摄像头轨'));
/*
[SS] 收到 screen-state on userId=c2e9f8382fdf4cd6a19d7bb199c1d8e0 mode=dual epoch=c2e9f8382fdf4cd6a19d7bb199c1d8e0-1796225087073 seq=1 bindings= trackId=37f6ff61-8546-410c-8c1e-017a227bfce8 streamId=8125d92c-f9a9-4b1d-8b8a-822716b0f89b 新共享=true
classroom-screenshare.js:1442 [SS] 复核：没有流的 id 与发送端 streamId 一致 期望=8125d92c-f9a9-4b1d-8b8a-822716b0f89b 实际=a813a083
TBD:ceshi 

*/
      if (!isScreen) {
        // dual 模式下 mid 映射还没到：按 mid 暂存，bindings 到达后精确重挑。
        // 第 1 条视频轨按发送顺序一定是摄像头（dual 的屏幕是第 2 条 m-line），
        // 绝不能进 pendingByMid：进去后 shouldRenderInCameraTile 会把它当屏幕候选
        // 拦下，摄像头格子就空了。实测共享前 ontrack#1 mid=1 owner=(未定) 被误存即此因。
        // 「先共享后开摄像头」时第 1 条确实是屏幕轨，但那时 owner 已定、权威 bind
        // 会到，由 mid 判定兜底，不依赖这里的暂存。
        if (this.shareMode === 'dual' && liveMid && !binding
            && vidx >= 2) {
          this.pendingByMid[peerId] = this.pendingByMid[peerId] || {};
          this.pendingByMid[peerId][liveMid] = stream;
          this._log('→ mid 映射未到达，按 mid 暂存', 'mid=' + liveMid);
          return false;
        }
        // 旧路径：结构上已像屏幕轨但 screen-state 还没到，先记账待复核。
        // 这里必须同时登记为摄像头候选：原来漏登记，后面 screen-state 的 _isCam()
        // 会放行这条其实是摄像头的流，把它挂进共享窗。
        if (vidx >= 2 && !this.screenOwner) {
          try { this.cameraStreamIds[peerId] = camMap; camMap[streamId] = true; } catch (e5) {}
          this.pendingScreenStreams[peerId] = stream;
          this._log('→ 疑似屏幕轨但共享者未定，暂存待信令复核（已登记候选）');
          return false;
        }
        try {
          this.cameraStreamIds[peerId] = camMap;
          camMap[streamId] = true;
        } catch (e3) { /* 忽略 */ }
        return false;
      }

      // 确认是屏幕轨：挂到独立观看窗（不进视频格子）
      this._screenStreamId = streamId;
      this._ensureStage(null);
      this._attachStream(peerId, stream, vt0);
      // 此处 liveMid 已确认等于 binding.screen，vt0 就是屏幕那条轨；按轨排除
      // 才能在两条 m-line 共用同一 remote MediaStream 时保住摄像头格子。
      this._hideFromCameraTile(peerId, stream, vt0);
      // 2026-12-03 兜底：教师摄像头 mid 可能还没上报（binding.camera 为空），
      // 此时若跳过恢复，共用 stream 的格子被清后要等下一次 ontrack 才补得回来，
      // 表现就是「共享后摄像头空一会儿甚至一直空」。传空 cameraMid 让内部按
      // 「非屏幕轨」挑一条恢复，bind 到达后带正确 mid 的复核会再纠正一次。
      this._restoreCameraTile(peerId, (binding && binding.camera) || '', stream, vt0);
      this._applyViewerVisibility(peerId);
      return true;
    },

    /**
     * mesh 是否应把这条流渲染到摄像头格子。
     *
     * <p>ontrack 返回 false 只代表「不是屏幕」，但共享模块可能只是「还没拿到 mid、
     * 先按 mid 暂存」。这类流若被 mesh 当摄像头渲染，会把教师摄像头格子覆盖成屏幕；
     * 等 bind 到达再把屏幕搬进观看窗、清掉格子，摄像头就永久空了。</p>
     */
    shouldRenderInCameraTile: function (peerId, stream, videoTrack) {
      if (!stream) return false;
      try {
        if (!stream.getVideoTracks || !stream.getVideoTracks().length) return false;
      } catch (e) { return false; }
      // 2026-12-03 修正：判定必须落到「本次事件的轨」。两条 m-line 共用同一个
      // remote MediaStream 时，摄像头轨和屏幕轨的 stream 是同一个对象，
      // 只看 stream 会把摄像头也判成「这条流里有屏幕轨」而拦下 → 共享后摄像头空白。
      // 第三个参数由 engine-mesh.js 的 ontrack 传入 e.track；老调用点没传时退回
      // 原来的 stream 级判定，保持兼容。
      var liveMid = '';
      if (videoTrack) {
        try { liveMid = this._midOfStream(peerId, stream, videoTrack); } catch (e0) { liveMid = ''; }
      }
      var stale = !!this._midStale[peerId];
      var map = stale ? null : this._midMap[peerId];
      // stale 期间没有权威 mid，pendingByMid 可能同时收了摄像头轨。按发布顺序
      // （第 1 条摄像头、第 2 条起屏幕）放行摄像头，绝不能因为「在暂存表里」就拦掉。
      if (stale) {
        var smetas = this._rxMeta[peerId] || [];
        for (var si = 0; si < smetas.length; si++) {
          if (smetas[si] && smetas[si].stream === stream
              && (!videoTrack || !smetas[si].videoTrack
                  || smetas[si].videoTrack === videoTrack)) {
            return (smetas[si].idx || 1) <= 1;
          }
        }
        return true;
      }
      // 有权威 mid 时按轨精确判：只有本次轨就是屏幕 mid 才拦；摄像头 mid 必须放行。
      if (videoTrack && liveMid && map && map.screen) {
        if (liveMid === map.screen) return false;
        if (map.camera && liveMid === map.camera) return true;
        return true;   // 未知 mid 也放行，交给 ontrack 的 isScreen 结果兜底
      }
      if (this.pendingScreenStreams[peerId] === stream) return false;
      var pending = this.pendingByMid[peerId] || {};
      var keys = Object.keys(pending);
      for (var i = 0; i < keys.length; i++) {
        if (pending[keys[i]] !== stream) continue;
        // 先按发送顺序兜底：第 1 条视频轨是摄像头，必须放行。之前把这条判断放在
        // mid 暂存判定之后，而 mid=1 恰好被 onTrack 误存进 pendingByMid，于是
        // 摄像头被「在暂存表里」这条规则拦下 → 共享前/共享中摄像头格子全空。
        var metas = this._rxMeta[peerId] || [];
        for (var j = 0; j < metas.length; j++) {
          if (metas[j] && metas[j].stream === stream
              && (!videoTrack || !metas[j].videoTrack || metas[j].videoTrack === videoTrack)) {
            if ((metas[j].idx || 1) <= 1) return true;
            break;
          }
        }
        // 第 2 条起：mid 在暂存表里且不是摄像头 mid → 屏幕候选，拦下。
        if (videoTrack && liveMid && keys.indexOf(liveMid) >= 0
            && !(map && map.camera && liveMid === map.camera)) return false;
        return true;
      }
      if (map && map.screen && this._streamHasMid(peerId, stream, map.screen)) return false;
      return true;
    },

    /** peer connection 重建时复位该 peer 的接收计数与已挂流，避免结构判定错位 */
    onPeerClosed: function (peerId) {
      if (!peerId) return;
      delete this._rxVideoCount[peerId];
      delete this._rxStreams[peerId];
      delete this._rxMeta[peerId];
      delete this.pendingByMid[peerId];
      delete this._screenTx[peerId];
      // 方案 A：PC 重建后旧音频轨对象失效，暂存必须清掉；否则新 PC 的 ontrack
      // 还没到，bind 补挂时会把旧轨挂上，学生端听到的是断断续续的残留声音。
      delete this._pendingAudioByMid[peerId];
      delete this._screenAudioTx[peerId];
      if (this.screenOwner === peerId) this._stopStageAudio();
      // 注意：_midMap[peerId] 不能在这里删。它是服务端 screen:bind 下发、按整轮共享
      // 生效的权威语义映射，不属于某一条 PC。PC 重建后 mid 往往不变，教师端
      // _syncBindings() 会因去重不再重发；本地一删就再也拿不到映射，只能靠结构兜底，
      // 结果把摄像头挂进共享窗。这里只清「随 PC 失效」的接收缓存。
      // 但旧映射不能立刻拿来判新 PC：mid 编号可能在重建后互换，先标记 stale，
      // 收到新的 screen:bind 再洗白，避免「摄像头 mid 恰好等于旧 screen mid」被误挂。
      this._midStale[peerId] = true;
      // 教师侧：该 peer 的 PC 被重建过 → 标记 dirty，协商回 stable 后单独重发它那一条
      // bind。即使 mid 没变也要发，否则学生端 stale 永远洗不白。
      if (this.sharing && this.shareMode === 'dual') this._bindDirty[peerId] = true;
      delete this.cameraStreamIds[peerId];
      delete this.pendingScreenStreams[peerId];
      if (this._screenStreamId && this.screenOwner === peerId) {
        this._screenStreamId = null;
        this._detachStream();
        // 重建后会重新 ontrack 并补挂：提示不要退回「等待老师共享」，
        // 否则学生以为共享被取消了。
        this._setStageHint('连接重建中，正在重新接收画面…');
      }
    },

    /**
     * 取某条 stream 上「权威 screen mid 对应的那条轨」。
     *
     * <p>两条 m-line 可能把摄像头/屏幕轨归到同一个 remote MediaStream；此时
     * 必须按 mid 找到屏幕轨本身，才能从摄像头候选里精确排除它。找不到时返回
     * null，调用方退回老的「按 stream 整体排除」行为，避免把正常路径改坏。</p>
     */
    _screenTrackOf: function (peerId, stream) {
      var map = this._midMap[peerId];
      if (!stream || !map || !map.screen) return null;
      var list = this._rxMeta[peerId] || [];
      for (var i = 0; i < list.length; i++) {
        var it = list[i];
        if (!it || it.stream !== stream || !it.videoTrack) continue;
        if (this._midOfStream(peerId, stream, it.videoTrack) === map.screen) return it.videoTrack;
      }
      return null;
    },

    /**
     * 屏幕流搬进观看窗后，把摄像头格子恢复成 mid=camera 的那条流。
     *
     * <p>之前 _hideFromCameraTile() 只做「清掉屏幕流」，如果格子早先被屏幕候选占用，
     * 清完就永久空了；表现为共享窗有画面但教师摄像头格子黑着。</p>
     *
     * <p>2026-12-03 修正：排除条件原来是 it.stream === excludeStream，但两条 m-line
     * 共用同一个 remote MediaStream 时摄像头 meta 的 stream 也等于它，会被一起跳过，
     * cam 始终为 null → 格子只清不补。改为按 videoTrack 身份排除，只跳过屏幕那一条轨。</p>
     */
    _restoreCameraTile: function (peerId, cameraMid, excludeStream, excludeVideoTrack) {
      if (!peerId) return;
      var list = this._rxMeta[peerId] || [];
      var cam = null;
      var camTrack = null;
      for (var i = 0; i < list.length; i++) {
        var it = list[i];
        if (!it || !it.stream) continue;
        // 按轨排除优先：共用 stream 时只有屏幕轨该被跳过，摄像头必须留下来恢复格子。
        // 没有可靠轨对象时才退回按 stream 排除（旧端/旧路径行为不变）。
        if (excludeVideoTrack && it.videoTrack === excludeVideoTrack) continue;
        if (!excludeVideoTrack && excludeStream && it.stream === excludeStream) continue;
        var m = this._midOfStream(peerId, it.stream, it.videoTrack);
        // cameraMid 为空 = 教师还没上报摄像头 mid：按「排除掉屏幕轨后剩下的那条」
        // 兜底恢复。不这么做时格子被清后只能等下次 ontrack，共享期间一直空。
        var isCam = cameraMid ? (m === cameraMid) : !!it.videoTrack;
        if (isCam) { cam = it.stream; camTrack = it.videoTrack; break; }
      }
      if (!cam) return;
      // 共用 stream 时原流里同时有摄像头和屏幕两条轨，<video> 只渲染第一条，
      // 可能是屏幕轨。只取摄像头轨重组，保证恢复出来的格子仍是教师本人画面。
      if (camTrack && cam.getVideoTracks && cam.getVideoTracks().length > 1) {
        try { cam = new MediaStream([camTrack]); } catch (eMix) { /* 老浏览器不支持则保留原流 */ }
      }
      var v = document.getElementById('vt-video-' + peerId);
      if (!v || v.srcObject === cam) return;
      v.srcObject = cam;
      v.style.display = '';
      this._log('✓ 恢复教师摄像头格子（mid=' + cameraMid + '）');
    },

    /**
     * 只清掉「被误挂到摄像头格子的屏幕流」，绝不碰正常的教师摄像头画面。
     *
     * <p>必须传屏幕流做比对：之前的实现无条件清空 {@code vt-video-<peerId>}，
     * 会把原本正常的摄像头画面也一起清掉，表现就是「教师视频有时不更新/黑掉」。</p>
     *
     * @param {string} peerId 对端 id
     * @param {MediaStream} screenStream 当前挂到观看窗的屏幕流
     * @param {MediaStreamTrack} [screenTrack] 屏幕轨；共用 stream 时用它识别「只含屏幕轨的重组流」
     */
    _hideFromCameraTile: function (peerId, screenStream, screenTrack) {
      if (!screenStream) return;
      try {
        var v = document.getElementById('vt-video-' + peerId);
        if (!v || !v.srcObject) return;
        var attached = v.srcObject;
        // 修复：只按 stream 相等判定会漏掉 _attachStream() 为观看窗重组出的
        // 「只含屏幕轨」的流，格子里的屏幕画面清不掉；补一条按轨识别。
        // 共用原 stream（含摄像头+屏幕两条轨）时仍照旧清空，紧随其后的
        // _restoreCameraTile() 会按 cameraMid 重挂只含摄像头轨的流，不会留空格子。
        var attachedIsScreenOnly = false;
        if (screenTrack && attached.getVideoTracks) {
          var ts = attached.getVideoTracks();
          attachedIsScreenOnly = ts.length === 1 && ts[0] === screenTrack;
        }
        // 只有摄像头格子里挂的正是这条屏幕流时才清：说明是 ontrack 早到时被误渲染过去的
        if (attached === screenStream || attachedIsScreenOnly) {
          v.srcObject = null;
          v.style.display = 'none';
          this._log('已把误渲染到摄像头格子的屏幕流收回');
        }
      } catch (e) {}
    },

    /** 共享链路统一日志前缀：console 里过滤 [SS] 即可看清「发出 → 信令 → 接到 → 挂载」 */
    _log: function () {
      try {
        var args = Array.prototype.slice.call(arguments);
        // 2026-12-03 补毫秒时间戳：ontrack / screen-state / screen:bind 的到达顺序
        // 是「信令先到还是轨先到」这类时序竞争的直接证据。console 自带时间精度只到秒，
        // 部分浏览器折叠日志时不显示时间，无法对齐教师端/学生端两条时间线。
        // 保留 [SS] 在最前：现有诊断流程靠过滤 [SS] 看全链路，前缀不能破坏。
        var d = new Date();
        var ts = ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2)
          + ':' + ('0' + d.getSeconds()).slice(-2) + '.' + ('000' + d.getMilliseconds()).slice(-3);
        args[0] = '[SS] ' + ts + ' ' + args[0];
        console.log.apply(console, args);
      } catch (e) { /* console 不可用时忽略，不影响课堂 */ }
    },

    /** 观看窗内的进度提示：不用开 console 也能看出卡在「信令」还是「画面」 */
    _setStageHint: function (text) {
      var p = document.querySelector('#ss-stage-empty p');
      if (p) p.textContent = text;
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

    _attachStream: function (peerId, stream, videoTrack) {
      // 只有带视频轨的流才允许进观看窗：audio-only 流挂进 <video> 会表现为「窗口空白」，
      // 同时还会被误当成屏幕流去清摄像头格子。
      var stageStream = stream;
      var only = videoTrack || null;
      // 两条视频轨共用同一个 remote MediaStream 时，<video srcObject=stream> 只会渲染
      // 流里的第一条轨（通常是摄像头）。这种情况必须只取屏幕那条轨重组一个流，
      // 否则「共享窗显示摄像头」会一直复现。
      if (only && stream && stream.getVideoTracks
          && stream.getVideoTracks().length > 1) {
        try { stageStream = new MediaStream([only]); } catch (eMix) { stageStream = stream; }
      }
      var hasVideo = false;
      try {
        hasVideo = !!(stageStream && stageStream.getVideoTracks
          && stageStream.getVideoTracks().length);
      } catch (e) {}
      if (!hasVideo) {
        this._log('✗ 拒绝把无视频轨的流挂到观看窗', 'peer=' + (peerId || '-'));
        return;
      }
      var self = this;
      var stage = this._ensureStage(null);
      if (!stage) return;
      var v = document.getElementById('ss-stage-video');
      var empty = document.getElementById('ss-stage-empty');
      if (!v) return;
      // 幂等：同一条流 / 同一条轨重复 ontrack（重协商常见）不要再挂一次，否则事件监听会叠加
      if (v.srcObject === stageStream && v.readyState >= 2) return;
      if (only && v.srcObject && v.srcObject.getVideoTracks
          && v.srcObject.getVideoTracks().length === 1
          && v.srcObject.getVideoTracks()[0] === only) return;
      try { v.srcObject = stageStream; } catch (e) {
        this._log('✗ 挂载屏幕流失败', (e && e.message) || e);
        return;
      }
      // 必须写成 'block'，不能写成 ''：样式表里 `#ss-stage-video { display:none }`，
      // 置空只会清掉内联样式，随后又退回样式表的 none —— 流挂上了却完全看不见。
      v.style.display = 'block';
      v.removeAttribute('data-play-pending');
      // 静音是自动播放的前提：带音轨的非静音流会被 Chrome 的自动播放策略拦下，
      // 表现为「流已挂上、画面一直是黑的」。共享画面优先，声音不影响观看。
      try { v.muted = true; v.setAttribute('muted', 'muted'); } catch (e) {}
      if (empty) empty.classList.add('hidden');
      this._play(v);
      this._startDiag();             // 共享期间显示实时诊断条，定位断点不用开 console
      this._clearResyncTimer();      // 画面已挂上，撤销「重发」定时器
      this._log('已把屏幕流挂到观看窗 video，等待首帧…');
      // 元数据到达＝真的解出了画面，用来区分「流到了但没帧」与「根本没流」
      if (typeof v.addEventListener === 'function') {
        v.addEventListener('loadedmetadata', function () {
          self._log('✓ 屏幕视频元数据就绪', v.videoWidth + 'x' + v.videoHeight);
          if (empty) empty.classList.add('hidden');
        });
        v.addEventListener('resize', function () {
          self._log('✓ 屏幕视频尺寸', v.videoWidth + 'x' + v.videoHeight);
        });
      }
      // 老师在系统 picker 里点「停止共享」时轨会 ended：不等信令先回到占位态
      (stageStream.getTracks ? stageStream.getTracks() : []).forEach(function (t) {
        if (t && typeof t.addEventListener === 'function') {
          t.addEventListener('ended', function () {
            if (self.screenOwner === peerId) self._detachStream();
          });
        }
      });
    },

    /**
     * 共享窗口内的实时诊断条。
     *
     * <p>把「信令 → 视频轨 → 挂载 → 首帧」每一环的真实值直接画在窗口上，
     * 不需要开 console 就能看出卡在哪：</p>
     * <ul>
     *   <li>{@code owner=无} → screen-state 没到</li>
     *   <li>{@code 视频轨=0} → 媒体没到；{@code 视频轨=教师:2} → 两条都到了</li>
     *   <li>{@code src=空} → 没挂上；{@code src=有 size=0x0} → 挂上了但没出帧</li>
     *   <li>{@code paused=true} → 被自动播放策略拦了</li>
     * </ul>
     */
    _startDiag: function () {
      var self = this;
      if (this._diagTimer) return;
      this._diagTimer = setInterval(function () { self._renderDiag(); }, 1000);
      this._renderDiag();
    },

    _stopDiag: function () {
      if (this._diagTimer) {
        clearInterval(this._diagTimer);
        this._diagTimer = null;
      }
      var box = document.getElementById('ss-stage-diag');
      if (box && box.parentNode) box.parentNode.removeChild(box);
    },

    _renderDiag: function () {
      var stage = this._stage();
      if (!stage) return;
      var box = document.getElementById('ss-stage-diag');
      if (!box) {
        box = document.createElement('div');
        box.id = 'ss-stage-diag';
        // 只作诊断用：绝对定位在底部、不拦截鼠标事件、限高避免挡住画面
        box.style.cssText = 'position:absolute;left:6px;right:6px;bottom:6px;z-index:9;'
          + 'font:11px/1.45 ui-monospace,Consolas,monospace;color:#ffe08a;'
          + 'background:rgba(0,0,0,.8);padding:3px 6px;border-radius:4px;'
          + 'white-space:pre-wrap;word-break:break-all;max-height:9em;overflow:hidden;'
          + 'pointer-events:none;';
        stage.appendChild(box);
      }
      var v = document.getElementById('ss-stage-video');
      var cnt = this._rxVideoCount || {};
      var keys = Object.keys(cnt);
      var tracks = keys.length ? (keys[0].slice(0, 6) + ':' + cnt[keys[0]]) : '无';
      // 连接层信息：区分「压根没连上」和「连上了但没轨」——两者修法完全不同
      var eng = this.engine || (window.ClassroomRTC && window.ClassroomRTC.engine) || null;
      var peerIds = (eng && eng.peers) ? Object.keys(eng.peers) : [];
      var pst = '-';
      if (eng && this.screenOwner && eng.peers && eng.peers[this.screenOwner]) {
        var pc = eng.peers[this.screenOwner];
        pst = pc.connectionState || pc.iceConnectionState || '-';
      }
      var owner = this.screenOwner ? this.screenOwner.slice(0, 6) : '无';
      var src = (v && v.srcObject) ? '有' : '空';
      var size = v ? ((v.videoWidth || 0) + 'x' + (v.videoHeight || 0)) : '-';
      var rs = v ? v.readyState : '-';
      var paused = v ? (v.paused ? '是' : '否') : '-';
      // 元素实际渲染尺寸：区分「有画面但元素 0 尺寸（CSS/布局问题）」与「挂错流」
      var el = v ? (v.clientWidth + 'x' + v.clientHeight) : '-';
      // 挂载的是哪条轨：label + 流内轨数，用来判断挂到的是屏幕轨还是摄像头黑帧
      var trackInfo = '-';
      try {
        var gv = (v && v.srcObject && v.srcObject.getVideoTracks) ? v.srcObject.getVideoTracks() : [];
        var gtrack = gv[0];
        trackInfo = (gtrack ? ('label=' + String(gtrack.label || '').slice(0, 14)
          + ' en=' + (gtrack.enabled ? '1' : '0')
          + ' rs=' + (typeof gtrack.readyState === 'string' ? gtrack.readyState : '?')) : '无视频轨')
          + ' /流内' + gv.length + '轨';
      } catch (e7) { trackInfo = '读取失败'; }
      // 当前挂的流是否等于发送端 screenStream 的 msid：这是判断「挂对没挂对」的直接依据
      var match = '-';
      if (this.publisherStreamId && v && v.srcObject) {
        try { match = (v.srcObject.id === this.publisherStreamId) ? '是' : '否'; } catch (e8) { match = '?'; }
      }
      var bind = this._midMap[this.screenOwner] || {};
      var curMid = '-';
      if (v && v.srcObject) {
        // 回读 transceiver.mid：诊断条必须显示「当前真实 mid」，不能是 ontrack 时的旧快照。
        // 观看窗可能挂的是「只含屏幕轨」的重组流，所以要按 videoTrack 反查 meta。
        var stageTrack = (v.srcObject.getVideoTracks && v.srcObject.getVideoTracks()[0]) || null;
        var dmetas = this._rxMeta[this.screenOwner] || [];
        for (var dm = 0; dm < dmetas.length; dm++) {
          if (dmetas[dm] && stageTrack && dmetas[dm].videoTrack === stageTrack) {
            curMid = this._midOfStream(this.screenOwner, dmetas[dm].stream, stageTrack) || '(空)';
            break;
          }
        }
        if (curMid === '-') {
          curMid = this._midOfStream(this.screenOwner, v.srcObject) || '(空)';
        }
      }
      box.textContent = 'owner=' + owner + '  peers=' + peerIds.length + '  连接=' + pst
        + '  mode=' + (this.shareMode || 'add')
        + '  epoch=' + String(this.epoch || '-').slice(-8) + '  seq=' + this.seq
        + '  视频轨=' + tracks + '\n'
        + 'mid映射=' + (bind.camera || '-') + '/' + (bind.screen || '-')
        + '  当前mid=' + curMid + '\n'
        + 'src=' + src + '  size=' + size + '  rs=' + rs + '  paused=' + paused
        + '  resync=' + (this._resyncCount || 0) + '\n'
        + '元素=' + el + '  流匹配=' + match + '  亮度=' + this._sampleBrightness(v);
      this._autoHealIfBlack(v);
    },

    /**
     * 挂在窗口里的画面全黑时自动改挂另一条视频轨。
     *
     * <p>触发场景：结构判定把「教师摄像头（已关闭＝黑帧）」当成了屏幕轨。
     * 黑帧与真画面的区别只在像素内容，分辨率 / readyState / paused 全都一样，
     * 所以只能靠采样亮度判断。每轮共享只纠正一次，避免反复横跳。</p>
     */
    _autoHealIfBlack: function (v) {
      if (this._autoHealed || !this.screenOwner || !v || !v.srcObject) return;
      var br = Number(this._sampleBrightness(v));
      if (!isFinite(br) || br >= 8) return;          // 有内容，不用管
      var list = this._rxStreams[this.screenOwner] || [];
      if (list.length < 2) return;                   // 只有一条流，没得换
      var other = null;
      var map = this._midMap[this.screenOwner] || {};
      // 优先挑 mid 权威指定的屏幕流；没有映射时才退回「另一条」。
      // 之前盲选另一条，在「先共享后开摄像头」时会从摄像头黑帧换到另一条摄像头，
      // 看起来像自愈没生效，实际是换错了对象。
      for (var i = 0; i < list.length; i++) {
        var s = list[i];
        if (!s || s === v.srcObject) continue;
        if (map.screen && this._streamHasMid(this.screenOwner, s, map.screen)) {
          other = s; break;
        }
      }
      if (!other) {
        for (var j = 0; j < list.length; j++) {
          if (list[j] && list[j] !== v.srcObject) { other = list[j]; break; }
        }
      }
      if (!other) return;
      this._autoHealed = true;
      this._screenStreamId = other.id || '';
      this._log('⚠ 画面全黑（亮度 ' + br + '），自动改挂视频轨',
        map.screen ? ('mid=' + map.screen) : '(无权威 mid，回退另一条)');
      var otherTrack = (other.getVideoTracks && other.getVideoTracks()[0]) || null;
      this._attachStream(this.screenOwner, other, otherTrack);
    },

    /**
     * 采样 video 当前帧的平均亮度（0~255）。
     *
     * <p>这是区分「挂到教师摄像头的黑帧」和「真的收到屏幕画面」的唯一可靠手段：
     * 摄像头被关闭时分辨率照旧、readyState 照旧、paused 也是 false，唯一区别就是画面全黑。</p>
     *
     * @returns {string} 亮度值；无法采样时返回 '-' 或 'err'
     */
    _sampleBrightness: function (v) {
      if (!v || !v.videoWidth || v.readyState < 2) return '-';
      try {
        var c = this._diagCanvas;
        if (!c) {
          c = this._diagCanvas = document.createElement('canvas');
          c.width = 8; c.height = 8;
        }
        var ctx = c.getContext('2d');
        if (!ctx) return '-';
        ctx.drawImage(v, 0, 0, 8, 8);
        var d = ctx.getImageData(0, 0, 8, 8).data;
        var sum = 0;
        for (var i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
        return String(Math.round(sum / (8 * 8 * 3)));
      } catch (e) { return 'err'; }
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
      this._setStageHint('等待老师共享…');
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
        // 四宫格焦点/最大化态：矩形由 classroom-quad-focus.js 统一算，
        // 若这里还让浮窗自由拖，拖完就脱离三态管理、其余格子跟着错位。
        if (document.body.classList.contains('cl-quad-focus')
            || document.body.classList.contains('cl-quad-max')) return;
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
        // 四宫格里「复位」= 回整屏 2x2，和另外三块共用一条路径；
        // 非四宫格保留原来的清 inline 行为（交还 CSS 默认浮窗）。
        if (document.body.classList.contains('cl-quad-view')
            && window.ClassroomQuadFocus && typeof window.ClassroomQuadFocus.reset === 'function') {
          window.ClassroomQuadFocus.reset();
          return;
        }
        stage.style.left = ''; stage.style.top = ''; stage.style.right = '';
        stage.style.bottom = ''; stage.style.width = ''; stage.style.height = '';
      });
      if (closeBtn) closeBtn.addEventListener('click', function () {
        // 关闭 = 本次共享不再自动弹（教师重新开始共享时由 onSignal 重置）
        self._dismissed = true;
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
