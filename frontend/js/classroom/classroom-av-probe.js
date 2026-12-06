/**
 * classroom-av-probe.js —— 在线课堂音视频性能诊断（2026-12-06 起为正式功能）
 *
 * 需求与口径见 doc-develop/08-电子课堂/在线课堂音视频性能探针需求分析-20261206-1616.md。
 *
 * 两种入口：
 *   1) 课堂顶部「性能」菜单：零侵入代理层，采样间隔可设，实时列表/曲线，
 *      并批量上报到课堂库供租户管理员回看。默认 5s。
 *   2) URL ?avprobe=1[&avclock=1]：自动启动，兼容原调试用法；avclock 精确层
 *      仍只在 URL 显式开启时生效——它会改对端看到的画面/听到的声音，不进菜单。
 *
 * 两层测量：
 *   1) 代理层：遍历 MeshRtcEngine.peers 调 getStats()，给出
 *      e2eEst=RTT/2+抖动缓冲+解码、音画到达差、缓冲延迟、丢补包、帧率。零侵入。
 *   2) 精确层（?avprobe=1&avclock=1）：本地画面叠墙钟像素角标 + 音频整点脉冲，
 *      接收端用 requestVideoFrameCallback 读角标、AnalyserNode 检测脉冲。
 *
 * 为什么精确层必须用墙钟 Date.now() 而不是 performance.now()：
 *   两端单调时钟零点不同，直接相减会引入不可控常量偏差；墙钟通常已由系统 NTP
 *   同步，课堂延迟量级（几十~几百 ms）下误差可接受。不要"顺手优化"成单调时钟。
 *
 * 为什么精确层要显式开关：角标与脉冲会被所有对端看到/听到，默认开启等于污染课堂。
 * 关闭时 replaceTrack 回原轨并停掉脉冲源，否则对端会永久看到带角标的画面。
 */
(function () {
  // 开关解析：URL 带 avprobe=1 自动启动；否则等用户点顶部「性能」菜单才启动。
  var PARAMS = new URLSearchParams(window.location.search);
  var ENABLED = PARAMS.get('avprobe') === '1';
  var CLOCK_ON = ENABLED && PARAMS.get('avclock') === '1';

  // 端点常量取自 shared/apiPaths.js（经 shared-domain-bridge.js 挂到 window.ApiPaths）。
  // 与 classroom-main.js 同一套 urlOf：EP 自带 /api/v1，不能和 base 直接相加。
  var EP = (window.ApiPaths && window.ApiPaths.ENDPOINTS) || {};
  var urlOf = function (base, path) {
    return typeof window.classroomUrl === 'function'
      ? window.classroomUrl(base, path) : (base || '') + path;
  };

  var PREFIX = '[AV-PROBE]';
  var CLOCK_PREFIX = '[AV-PROBE-CLOCK]';
  // 采样周期只有 intervalMs 一个来源（下方初始化，默认 5000ms）。
  // 早期常量 SAMPLE_MS=1000 在正式化改成可设间隔后已失效，勿再引入第二个周期常量——
  // 两个周期并存会让菜单显示、曲线密度和入库频率互相矛盾。
  var WINDOW_MS = 10000;     // 浮层 P50/P95 的滑动窗口
  var PULSE_MS = 5000;       // 音频脉冲周期（整 5 秒）
  var CODE_MOD = 65536;      // 角标编码 16 位墙钟毫秒低 16 位
  var INTERVALS = [1000, 2000, 5000, 10000, 30000];  // 菜单可选采样/上报间隔
  var COLORS = ['#58a6ff', '#3fb950', '#d2a8ff', '#e3b341', '#f778ba', '#79c0ff'];

  var AvProbe = {
    enabled: ENABLED,
    clockOn: CLOCK_ON,
    timer: null,
    panel: null,
    panelBody: null,
    collapsed: false,
    intervalMs: (function () {
      var v = parseInt(PARAMS.get('avinterval'), 10);
      return INTERVALS.indexOf(v) >= 0 ? v : 5000;
    })(),
    view: 'list',            // list | chart，菜单里切换
    samples: {},             // uid -> [{t, e2eEst, rtt, jitter, loss, fps, syncProxy, e2eReal, lipSync}]
    _pending: {},            // uid -> 本轮待上报样本；上报成功后清空
    _uploadWarned: false,
    prevStats: {},           // uid -> 上次累计值，用于算 10s 窗口增量
    // 精确层结果必须按「观察者 → 远端」分开存。此前用全局单例，多人课堂里
    // 最后一个解码值会被写进所有 peer 的样本，管理端曲线看起来每条流延迟完全
    // 相同，排障结论直接失真。这是按观察者×远端落库的前提，不可回退成单例。
    e2eRealByPeer: {},       // uid -> 端到端实测 ms
    lipSyncByPeer: {},       // uid -> 音画偏移 ms

    // 精确层资源，停止时必须全部释放
    _clockVideo: null,
    _clockCanvas: null,
    _clockStream: null,
    _clockRaf: 0,
    _origSenders: {},        // uid -> [{sender, track}]，关闭时逐条还原
    _pulseCtx: null,
    _pulseTimer: null,
    _pulseDest: null,
    _analysers: {},          // uid -> {ctx, timer, analyser, buf, hot}
    _frameCbs: {},           // video.id -> callbackId
    _boundEngine: null,

    init: function () {
      if (!this.enabled) return this;
      var self = this;
      console.info(PREFIX + ' 已启用 sid=' + ((window.ClassroomRTC && window.ClassroomRTC.ctx.scheduleId) || '?')
        + ' clock=' + this.clockOn + ' intervalMs=' + this.intervalMs);
      this._createPanel();
      // 引擎可能是异步建的（_fetchConfig 之后），循环内每次取当前 engine。
      // 采样周期就是上报周期：菜单里改一次，实时曲线与入库频率同步变化。
      this.timer = setInterval(function () { self._sample(); }, this.intervalMs);
      this._sample();
      // 引擎就绪后绑精确层：门面会在 _buildEngine 末尾调用 onEngineReady。
      if (this.clockOn) this._syncClock();
      if (!this._pagehideBound) {
        this._pagehideBound = true;
        window.addEventListener('pagehide', function () { self.stop(); });
      }
      this._bindMenu();
      return this;
    },

    /** 顶部「性能」菜单：开则起采样，关则停采样并释放精确层资源 */
    toggle: function () {
      if (this.enabled) {
        this.stop();
      } else {
        // 菜单只开代理层：精确层会改对端画面/声音，必须显式 URL 开关。
        this.clockOn = false;
        this.enabled = true;
        this.init();
      }
      this._syncMenuButton();
      return this.enabled;
    },

    /** 菜单改间隔：重建定时器；间隔与写库频率同一口径，避免曲线/库里密度不一致 */
    setSamplingInterval: function (ms) {
      if (INTERVALS.indexOf(ms) < 0) return;
      this.intervalMs = ms;
      if (this.enabled && this.timer) {
        clearInterval(this.timer);
        var self = this;
        this.timer = setInterval(function () { self._sample(); }, ms);
      }
      var sel = document.getElementById('av-probe-interval');
      if (sel) sel.value = String(ms);
      console.info(PREFIX + ' 采样/上报间隔改为 ' + ms + 'ms');
    },

    _syncMenuButton: function () {
      var btn = document.getElementById('btn-av-probe');
      if (!btn) return;
      btn.classList.toggle('active', this.enabled);
      btn.title = this.enabled ? '关闭性能诊断' : '打开性能诊断（采样并上报）';
    },

    _bindMenu: function () {
      if (this._menuBound) return;
      this._menuBound = true;
      var self = this;
      var btn = document.getElementById('btn-av-probe');
      if (btn) btn.addEventListener('click', function () { self.toggle(); });
      this._syncMenuButton();
    },

    /** 门面在引擎重建后调用：精确层要重新把自己挂到新的一批 PC 上 */
    onEngineReady: function () {
      if (!this.enabled) return;
      if (this.clockOn) this._syncClock();
    },

    stop: function () {
      if (this.timer) { clearInterval(this.timer); this.timer = null; }
      Object.keys(this._analysers).forEach(function (uid) {
        var a = this._analysers[uid];
        if (a.timer) clearInterval(a.timer);
        if (a.ctx) { try { a.ctx.close(); } catch (e) {} }
      }, this);
      this._analysers = {};
      Object.keys(this._frameCbs).forEach(function (vid) {
        var v = document.getElementById(vid);
        if (v && v.cancelVideoFrameCallback && this._frameCbs[vid]) {
          try { v.cancelVideoFrameCallback(this._frameCbs[vid]); } catch (e) {}
        }
      }, this);
      this._frameCbs = {};
      // 精确层实测值随采样一起落库，关探针时也要清空，否则下次打开会把上一段
      // 会话的旧值带进新曲线（samples 与 _pending 已清，这里不能漏）。
      this.e2eRealByPeer = {};
      this.lipSyncByPeer = {};
      this._restoreSenders();
      this._releaseClockResources();
      this._boundEngine = null;
      if (this.panel && this.panel.parentNode) this.panel.parentNode.removeChild(this.panel);
      this.panel = null;
      this.panelBody = null;
      // 停采时丢掉未上报的半批数据：下次打开是新会话，不能把旧样本串进新曲线。
      this._pending = {};
      this.enabled = false;
      this._syncMenuButton();
      console.info(PREFIX + ' 已停止，精确层资源已释放');
    },

    // ------------------------------------------------------------------
    // 代理层：getStats 采样
    // ------------------------------------------------------------------
    _enginePeers: function () {
      var rtc = window.ClassroomRTC;
      var eng = rtc && rtc.engine;
      // 只接 MESH：SFU 引擎没有 peers 表，跳过而不是报错。
      if (!eng || eng.topology !== 'MESH' || !eng.peers) return null;
      return eng.peers;
    },

    _sample: function () {
      var peers = this._enginePeers();
      if (!peers || !Object.keys(peers).length) return;
      var self = this;
      Object.keys(peers).forEach(function (uid) {
        var pc = peers[uid];
        if (!pc || pc.connectionState === 'closed') return;
        try {
          pc.getStats().then(function (report) {
            self._onStats(uid, report);
          }).catch(function (e) {
            // 单次 getStats 失败不能打断整轮采样；只记一次 warn 避免刷屏。
            if (!self._warned) { self._warned = true; console.warn(PREFIX + ' getStats 失败', e); }
          });
        } catch (e) { /* 引擎正关闭，忽略 */ }
      });
      if (this.clockOn) this._syncClock();
      this._render();
      this._flush();
    },

    _onStats: function (uid, report) {
      var video = null, audio = null, pair = null;
      report.forEach(function (s) {
        if (s.type === 'candidate-pair' && s.nominated && s.state === 'succeeded') pair = s;
        if (s.type !== 'inbound-rtp') return;
        if (s.kind === 'video' && !video) video = s;
        if (s.kind === 'audio' && !audio) audio = s;
      });
      var rtt = pair && pair.currentRoundTripTime != null ? Math.round(pair.currentRoundTripTime * 1000) : null;
      var jitter = null, target = null, fps = null, decode = null;
      if (video) {
        if (video.jitterBufferDelay != null && video.jitterBufferEmittedCount) {
          jitter = Math.round(video.jitterBufferDelay / video.jitterBufferEmittedCount * 1000);
        }
        if (video.jitterBufferTargetDelay != null) target = Math.round(video.jitterBufferTargetDelay * 1000);
        if (video.framesPerSecond != null) fps = Math.round(video.framesPerSecond);
        if (video.decodeTime != null && video.framesDecoded) {
          decode = Math.round(video.decodeTime / video.framesDecoded * 1000);
        }
      }
      // e2eEst = RTT/2 + 平均抖动缓冲 + 平均解码耗时；rtt/jitter 缺失就标 n/a，不拿 0 冒充。
      // decode 缺失按 0 计入：浏览器偶发不给 decodeTime，不能因此丢掉整条 e2eEst 趋势。
      var e2eEst = (rtt != null && jitter != null)
        ? Math.round(rtt / 2 + jitter + (decode || 0)) : null;
      // 同步代理：音视频最近包到达差的绝对值。没有标准字段能直接给 lip-sync。
      var syncProxy = null;
      if (video && audio && video.lastPacketReceivedTimestamp && audio.lastPacketReceivedTimestamp) {
        syncProxy = Math.abs(Math.round(video.lastPacketReceivedTimestamp - audio.lastPacketReceivedTimestamp));
      }
      var cur = {
        loss: video ? (video.packetsLost || 0) : 0,
        repaired: video ? (video.packetsRepaired || 0) : 0,
        discarded: video ? (video.packetsDiscarded || 0) : 0
      };
      var prev = this.prevStats[uid];
      var delta = prev ? {
        loss: Math.max(0, cur.loss - prev.loss),
        repaired: Math.max(0, cur.repaired - prev.repaired),
        discarded: Math.max(0, cur.discarded - prev.discarded)
      } : { loss: 0, repaired: 0, discarded: 0 };
      this.prevStats[uid] = cur;

      var s = {
        t: Date.now(), e2eEst: e2eEst, rtt: rtt, jitter: jitter, target: target,
        loss: delta.loss, repaired: delta.repaired, discarded: delta.discarded,
        fps: fps, dropped: video ? (video.framesDropped || 0) : 0,
        syncProxy: syncProxy,
        e2eReal: this.e2eRealByPeer[uid] != null ? this.e2eRealByPeer[uid] : null,
        lipSync: this.lipSyncByPeer[uid] != null ? this.lipSyncByPeer[uid] : null
      };
      var arr = this.samples[uid] || (this.samples[uid] = []);
      arr.push(s);
      // 窗口随间隔放大：30s 间隔时 10s 窗口只装 1 个点，曲线会退化成空图。
      var win = Math.max(WINDOW_MS, this.intervalMs * 6);
      while (arr.length && s.t - arr[0].t > win) arr.shift();
      // 本轮待上报：每个 uid 只留最新一条，轮询周期就是入库周期。
      this._pending[uid] = s;

      var sid = (window.ClassroomRTC && window.ClassroomRTC.ctx.scheduleId) || '?';
      var n = this._n;
      console.info(PREFIX + ' sid=' + sid + ' peer=' + uid
        + ' e2eEst=' + n(s.e2eEst) + 'ms rtt=' + n(s.rtt) + 'ms jitterBuf=' + n(s.jitter)
        + 'ms target=' + n(s.target) + 'ms loss=' + s.loss + '/' + s.repaired + '/' + s.discarded
        + ' fps=' + n(s.fps) + ' dropped=' + s.dropped + ' syncProxy=' + n(s.syncProxy) + 'ms');
      if (this.clockOn && (s.e2eReal != null || s.lipSync != null)) {
        console.info(CLOCK_PREFIX + ' peer=' + uid + ' e2eReal=' + n(s.e2eReal)
          + 'ms lipSync=' + n(s.lipSync) + 'ms clockSkewNote=wall-clock');
      }
    },

    /**
     * 批量上报本轮采样。observerId / tenantId 不发给后端——服务端从登录态取，
     * 浏览器里改 JSON 也伪造不了别人的测量值（见 AvMetricService 注释）。
     */
    _flush: function () {
      var uids = Object.keys(this._pending);
      if (!uids.length) return;
      var rtc = window.ClassroomRTC;
      var sid = rtc && rtc.ctx && rtc.ctx.scheduleId;
      if (!sid || !EP.CLASSROOM_AV_METRIC_BATCH) { this._pending = {}; return; }
      var self = this;
      var samples = uids.map(function (uid) {
        var s = self._pending[uid];
        var p = window.ClassroomMain && window.ClassroomMain.participants
          ? window.ClassroomMain.participants[uid] : null;
        return {
          peerId: uid, role: (p && p.role) || '',
          e2eEst: s.e2eEst, rtt: s.rtt, jitter: s.jitter, target: s.target,
          loss: s.loss, repaired: s.repaired, discarded: s.discarded,
          fps: s.fps, decode: s.decode, syncProxy: s.syncProxy,
          e2eReal: s.e2eReal, lipSync: s.lipSync
        };
      });
      var batch = {
        scheduleId: sid, intervalMs: this.intervalMs,
        clockMode: this.clockOn ? 'clock' : 'proxy', samples: samples
      };
      // 先清再发：发送失败宁可丢这一轮，也不能让失败样本积压到下次一起写库
      // （那会把 5s 间隔的曲线变成一堆同刻重复点）。
      this._pending = {};
      var base = (typeof window.getClassroomApiBaseUrl === 'function')
        ? (window.getClassroomApiBaseUrl() || '') : '';
      window.request({
        url: urlOf(base, EP.CLASSROOM_AV_METRIC_BATCH),
        method: 'post', data: batch,
        customLoading: false, customErrorMsg: false
      }).then(function (saved) {
        console.info(PREFIX + ' 已上报 ' + (saved || 0) + ' 条采样 sid=' + sid);
      }).catch(function (e) {
        if (!self._uploadWarned) {
          self._uploadWarned = true;
          console.warn(PREFIX + ' 上报失败（不影响本地诊断）', e && e.bodyMsg ? e.bodyMsg : e);
        }
      });
    },

    _n: function (v) { return (v == null || isNaN(v)) ? 'n/a' : String(v); },

    _pct: function (arr, key, p) {
      var vals = arr.map(function (s) { return s[key]; }).filter(function (v) { return v != null && !isNaN(v); });
      if (!vals.length) return null;
      vals.sort(function (a, b) { return a - b; });
      return vals[Math.min(vals.length - 1, Math.floor(vals.length * p))];
    },

    // ------------------------------------------------------------------
    // 精确层：墙钟像素角标 + 音频整点脉冲
    // ------------------------------------------------------------------
    _syncClock: function () {
      var eng = window.ClassroomRTC && window.ClassroomRTC.engine;
      if (!eng || eng.topology !== 'MESH' || !eng.localStream) return;
      if (this._boundEngine === eng) {
        // 同一引擎：只补缺失的注入（用户可能在探针开启后才开麦/开摄像头）。
        // 绝不能每 1s 重建 captureStream / AudioContext——那既泄漏资源，
        // 又会让探针自身成为被测延迟的一部分。
        if (!this._clockStream && eng.localStream.getVideoTracks()[0]) this._injectClockVideo(eng);
        if (!this._pulseCtx && eng.localStream.getAudioTracks()[0]) this._injectPulseAudio(eng);
        this._bindFrameProbe();
        this._bindAudioProbe();
        return;
      }
      // 换了引擎（刷新重连 / SDK 回落）：先释放上一套角标与脉冲资源再注入。
      this._restoreSenders();
      this._releaseClockResources();
      this._boundEngine = eng;
      this._injectClockVideo(eng);
      this._injectPulseAudio(eng);
      this._bindFrameProbe();
      this._bindAudioProbe();
    },

    _releaseClockResources: function () {
      if (this._clockRaf) { cancelAnimationFrame(this._clockRaf); this._clockRaf = 0; }
      if (this._pulseTimer) { clearTimeout(this._pulseTimer); this._pulseTimer = null; }
      if (this._pulseCtx) { try { this._pulseCtx.close(); } catch (e) {} this._pulseCtx = null; }
      this._pulseDest = null;
      if (this._clockStream) {
        this._clockStream.getTracks().forEach(function (t) { t.stop(); });
        this._clockStream = null;
      }
      if (this._clockVideo && this._clockVideo.parentNode) {
        this._clockVideo.parentNode.removeChild(this._clockVideo);
      }
      this._clockVideo = null;
      this._clockCanvas = null;
    },

    _injectClockVideo: function (eng) {
      var vt = eng.localStream.getVideoTracks()[0];
      if (!vt) return;   // 摄像头未开：精确层只做音频脉冲，画面角标等下次引擎就绪再补
      var self = this;
      var v = document.createElement('video');
      v.autoplay = true; v.muted = true; v.playsInline = true;
      v.style.cssText = 'position:fixed;left:-9999px;top:-9999px;width:1px;height:1px;opacity:0';
      try { v.srcObject = new MediaStream([vt]); } catch (e) { return; }
      document.body.appendChild(v);
      try { v.play(); } catch (e) {}
      var canvas = document.createElement('canvas');
      canvas.width = 640; canvas.height = 360;
      var ctx = canvas.getContext('2d');
      var stream = canvas.captureStream(30);
      var ct = stream.getVideoTracks()[0];
      this._clockVideo = v;
      this._clockCanvas = canvas;
      this._clockStream = stream;

      var draw = function () {
        if (!self.clockOn || !self._clockStream) return;
        if (v.readyState >= 2) {
          try { ctx.drawImage(v, 0, 0, 640, 360); } catch (e) { ctx.fillStyle = '#222'; ctx.fillRect(0, 0, 640, 360); }
          self._drawClockBar(ctx, 640, 360, Date.now());
        } else {
          ctx.fillStyle = '#222'; ctx.fillRect(0, 0, 640, 360);
          self._drawClockBar(ctx, 640, 360, Date.now());
        }
        self._clockRaf = requestAnimationFrame(draw);
      };
      draw();

      // 只替换摄像头那条 video sender：屏幕共享的 track 不在 localStream 里，
      // 按 track.kind + track.id 双重匹配，绝不碰共享 m-line（mid 分流的既有口径）。
      var localId = vt.id;
      Object.keys(eng.peers).forEach(function (uid) {
        eng.peers[uid].getSenders().forEach(function (sender) {
          if (!sender.track || sender.track.kind !== 'video' || sender.track.id !== localId) return;
          var list = self._origSenders[uid] || (self._origSenders[uid] = []);
          if (list.some(function (x) { return x.sender === sender; })) return;
          list.push({ sender: sender, track: sender.track });
          try { sender.replaceTrack(ct); } catch (e) { console.warn(PREFIX + ' replaceTrack 失败', e); }
        });
      });
    },

    /** 角标：左上角 6 列 x 4 行黑白块。col0=白/col1=黑 作同步头，后 16 块编码墙钟低 16 位。 */
    _drawClockBar: function (ctx, w, h, ts) {
      var block = Math.max(6, Math.round(w * 0.04));
      var code = ts % CODE_MOD;
      ctx.save();
      ctx.imageSmoothingEnabled = false;   // 保持纯黑白，接收端采样中心点才稳
      ctx.fillStyle = '#000'; ctx.fillRect(0, 0, block * 6, block * 4);
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, block, block);
      ctx.fillStyle = '#fff';
      for (var i = 0; i < 16; i++) {
        if (!((code >>> (15 - i)) & 1)) continue;
        var col = 2 + (i % 4), row = Math.floor(i / 4);
        ctx.fillRect(col * block, row * block, block, block);
      }
      ctx.restore();
    },

    _decodeClock: function (video) {
      if (!video.videoWidth || !video.videoHeight) return null;
      // 不能复用发送端的离屏 canvas（它每帧都在画角标），这里单独建一个。
      var probe = document.createElement('canvas');
      probe.width = video.videoWidth; probe.height = video.videoHeight;
      var ctx = probe.getContext('2d', { willReadFrequently: true });
      try { ctx.drawImage(video, 0, 0); } catch (e) { return null; }
      var block = Math.max(6, Math.round(video.videoWidth * 0.04));
      // 一次性读整个角标区域：逐块 getImageData 在 30fps 下会造成明显主线程开销，
      // 探针本身不能成为被测延迟的一部分。
      var img = ctx.getImageData(0, 0, Math.min(block * 6, probe.width), Math.min(block * 4, probe.height));
      var data = img.data, iw = img.width, ih = img.height;
      function bit(col, row) {
        var x = Math.floor((col + 0.5) * block), y = Math.floor((row + 0.5) * block);
        if (x >= iw || y >= ih) return -1;
        var i = (y * iw + x) * 4;
        return ((data[i] + data[i + 1] + data[i + 2]) / 3) > 128 ? 1 : 0;
      }
      if (bit(0, 0) !== 1 || bit(1, 0) !== 0) return null;   // 同步头不符：这一帧不是角标帧
      var code = 0;
      for (var i = 0; i < 16; i++) {
        var b = bit(2 + (i % 4), Math.floor(i / 4));
        if (b < 0) return null;
        code = (code << 1) | b;
      }
      return code;
    },

    _injectPulseAudio: function (eng) {
      var at = eng.localStream.getAudioTracks()[0];
      if (!at) return;   // 学生默认未开麦：没有音频可注入，不影响视频角标
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      var self = this;
      var ctx = new AC();
      if (ctx.state === 'suspended') { try { ctx.resume(); } catch (e) {} }
      var src = ctx.createMediaStreamSource(new MediaStream([at]));
      var dest = ctx.createMediaStreamDestination();
      src.connect(dest);   // 原始声音直通，脉冲只是叠加
      this._pulseCtx = ctx;
      this._pulseDest = dest;
      var pulseTrack = dest.stream.getAudioTracks()[0];
      var localId = at.id;
      Object.keys(eng.peers).forEach(function (uid) {
        eng.peers[uid].getSenders().forEach(function (sender) {
          if (!sender.track || sender.track.kind !== 'audio' || sender.track.id !== localId) return;
          var list = self._origSenders[uid] || (self._origSenders[uid] = []);
          if (list.some(function (x) { return x.sender === sender; })) return;
          list.push({ sender: sender, track: sender.track });
          try { sender.replaceTrack(pulseTrack); } catch (e) { console.warn(PREFIX + ' 音频 replaceTrack 失败', e); }
        });
      });
      // 对齐整 5 秒发一个 120ms/1kHz 脉冲；用递归 setTimeout 而不是 setInterval，
      // 避免定时器漂移让脉冲落在非整点，接收端相位换算就失效。
      var schedule = function () {
        if (!self.clockOn || !self._pulseCtx) return;
        var delay = PULSE_MS - (Date.now() % PULSE_MS);
        self._pulseTimer = setTimeout(function () {
          if (!self.clockOn || !ctx || ctx.state === 'closed') return;
          try {
            var osc = ctx.createOscillator(), g = ctx.createGain();
            osc.frequency.value = 1000;
            g.gain.setValueAtTime(0, ctx.currentTime);
            g.gain.linearRampToValueAtTime(0.12, ctx.currentTime + 0.01);
            g.gain.setValueAtTime(0.12, ctx.currentTime + 0.10);
            g.gain.linearRampToValueAtTime(0, ctx.currentTime + 0.12);
            osc.connect(g); g.connect(dest);
            osc.start(); osc.stop(ctx.currentTime + 0.13);
          } catch (e) { /* 脉冲失败不影响主链路 */ }
          schedule();
        }, delay);
      };
      schedule();
    },

    _restoreSenders: function () {
      var self = this;
      Object.keys(this._origSenders).forEach(function (uid) {
        self._origSenders[uid].forEach(function (x) {
          try { x.sender.replaceTrack(x.track); } catch (e) { /* PC 可能已关闭 */ }
        });
      });
      this._origSenders = {};
    },

    _bindFrameProbe: function () {
      var self = this;
      var eng = window.ClassroomRTC && window.ClassroomRTC.engine;
      if (!eng || !eng.peers) return;
      // tile 被 RtcTiles.remove 删掉后回调表不会自动清；长课堂里会累积，
      // 每次扫描顺手清掉已离场 video 的条目。
      Object.keys(this._frameCbs).forEach(function (vid) {
        if (!document.getElementById(vid)) {
          delete self._frameCbs[vid];
          // tile 被移除后清掉该远端的实测值，否则同一 uid 重连会读到上一会话的旧值。
          delete self.e2eRealByPeer[vid.substring('vt-video-'.length)];
          delete self.lipSyncByPeer[vid.substring('vt-video-'.length)];
        }
      });
      var videos = document.querySelectorAll('video[id^="vt-video-"]');
      Array.prototype.forEach.call(videos, function (v) {
        if (self._frameCbs[v.id] || typeof v.requestVideoFrameCallback !== 'function') return;
        // id 形如 vt-video-<peerId>，前缀固定；peerId 里即使含 '-' 也不会切错。
        var uid = v.id.substring('vt-video-'.length);
        var cb = function () {
          if (!self.clockOn) return;
          var code = self._decodeClock(v);
          if (code != null) {
            var d = ((Date.now() % CODE_MOD) - code + CODE_MOD) % CODE_MOD;
            // 取模后 > 32s 说明落在上一周期，这里只关心传输延迟量级，钳到负区间便于观察。
            if (d > CODE_MOD / 2) d -= CODE_MOD;
            self.e2eRealByPeer[uid] = d;
          }
          self._frameCbs[v.id] = v.requestVideoFrameCallback(cb);
        };
        self._frameCbs[v.id] = v.requestVideoFrameCallback(cb);
      });
    },

    _bindAudioProbe: function () {
      var self = this;
      var eng = window.ClassroomRTC && window.ClassroomRTC.engine;
      if (!eng || !eng.remoteStreams) return;
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      Object.keys(this._analysers).forEach(function (uid) {
        if (eng.remoteStreams[uid]) return;   // 仍在线
        var a = self._analysers[uid];
        if (a.timer) clearInterval(a.timer);
        if (a.ctx) { try { a.ctx.close(); } catch (e) {} }
        delete self._analysers[uid];
        delete self.lipSyncByPeer[uid];
        delete self.e2eRealByPeer[uid];
      }, this);
      Object.keys(eng.remoteStreams).forEach(function (uid) {
        var st = eng.remoteStreams[uid];
        if (!st || !st.getAudioTracks || !st.getAudioTracks().length) return;
        if (self._analysers[uid]) return;
        try {
          var ctx = new AC();
          if (ctx.state === 'suspended') ctx.resume();
          var src = ctx.createMediaStreamSource(st);
          var an = ctx.createAnalyser(); an.fftSize = 256;
          src.connect(an);
          var buf = new Uint8Array(an.fftSize);
          var a = { ctx: ctx, analyser: an, buf: buf, hot: false, timer: null };
          // 用「音频脉冲相对整点的偏移 - 视频实测端到端」作为 lip-sync 代理：
          // 只配对同一个 5s 窗口，无法区分同窗口内的两路帧，精度有限（见需求文档 §5 风险）。
          a.timer = setInterval(function () {
            if (!self.clockOn) return;
            an.getByteTimeDomainData(buf);
            var sum = 0;
            for (var i = 0; i < buf.length; i++) { var d = (buf[i] - 128) / 128; sum += d * d; }
            var rms = Math.sqrt(sum / buf.length);
            var hot = rms > 0.08;
            if (hot && !a.hot) {
              var phase = Date.now() % PULSE_MS;
              var off = Math.min(phase, PULSE_MS - phase);
              // 必须用同一个 uid 的视频实测值配对；用全局 e2eReal 会把 A 的画面
              // 延迟算到 B 的音画偏移上。
              var real = self.e2eRealByPeer[uid];
              self.lipSyncByPeer[uid] = (real != null) ? Math.round(off - real) : null;
            }
            a.hot = hot;
          }, 30);
          self._analysers[uid] = a;
        } catch (e) { /* 远端音频未就绪，下轮再试 */ }
      });
    },

    // ------------------------------------------------------------------
    // 诊断浮层：动态创建，不改 classroom.html 结构，删除时整个移除
    // ------------------------------------------------------------------
    _createPanel: function () {
      if (this.panel) return;
      var p = document.createElement('div');
      p.id = 'av-probe-panel';
      var opts = INTERVALS.map(function (v) {
        return '<option value="' + v + '"' + (v === this.intervalMs ? ' selected' : '') + '>'
          + (v / 1000) + 's</option>';
      }, this).join('');
      p.innerHTML =
        '<div class="av-probe-head" id="av-probe-toggle">'
        + '<b>性能诊断</b>'
        + '<span class="av-probe-mode">' + (this.clockOn ? 'proxy+clock' : 'proxy') + '</span>'
        + '<span class="av-probe-fold">−</span></div>'
        + '<div class="av-probe-body" id="av-probe-body">'
        + '<div class="av-probe-controls">'
        + '<label>间隔 <select id="av-probe-interval">' + opts + '</select></label>'
        + '<button type="button" id="av-probe-view-list" class="active">列表</button>'
        + '<button type="button" id="av-probe-view-chart">曲线</button>'
        + '</div>'
        + '<div id="av-probe-content">等待对端…</div>'
        + '</div>';
      document.body.appendChild(p);
      this.panel = p;
      this.panelBody = document.getElementById('av-probe-content');
      var self = this;
      p.querySelector('#av-probe-toggle').addEventListener('click', function () {
        self.collapsed = !self.collapsed;
        p.classList.toggle('collapsed', self.collapsed);
        p.querySelector('.av-probe-fold').textContent = self.collapsed ? '+' : '−';
      });
      p.querySelector('#av-probe-interval').addEventListener('change', function (e) {
        self.setSamplingInterval(parseInt(e.target.value, 10));
      });
      p.querySelector('#av-probe-view-list').addEventListener('click', function () {
        self.view = 'list'; self._syncViewButtons(); self._render();
      });
      p.querySelector('#av-probe-view-chart').addEventListener('click', function () {
        self.view = 'chart'; self._syncViewButtons(); self._render();
      });
      this._syncViewButtons();
    },

    _syncViewButtons: function () {
      var l = document.getElementById('av-probe-view-list');
      var c = document.getElementById('av-probe-view-chart');
      if (l) l.classList.toggle('active', this.view === 'list');
      if (c) c.classList.toggle('active', this.view === 'chart');
    },

    _render: function () {
      if (!this.panelBody) return;
      var self = this;
      var uids = Object.keys(this.samples).filter(function (uid) { return self.samples[uid].length; });
      if (!uids.length) { this.panelBody.textContent = '等待对端…'; return; }
      this.panelBody.innerHTML = this.view === 'chart'
        ? this._renderChart(uids) : this._renderList(uids);
    },

    _renderList: function (uids) {
      var self = this;
      var html = '<div class="av-probe-row av-probe-th">uid | e2eEst(P50/P95) | jitter | loss | fps | sync</div>';
      uids.forEach(function (uid) {
        var arr = self.samples[uid];
        var last = arr[arr.length - 1];
        html += '<div class="av-probe-row">'
          + '<b>' + uid + '</b> '
          + self._n(self._pct(arr, 'e2eEst', 0.5)) + '/'
          + self._n(self._pct(arr, 'e2eEst', 0.95)) + 'ms '
          + self._n(last.jitter) + 'ms '
          + last.loss + '/' + last.repaired + ' '
          + self._n(last.fps) + ' '
          + self._n(last.syncProxy)
          + (self.clockOn ? ('<br><span class="av-probe-clock">real=' + self._n(last.e2eReal)
            + 'ms lip=' + self._n(last.lipSync) + 'ms</span>') : '')
          + '</div>';
      });
      return html;
    },

    /** 曲线用 SVG polyline：不引第三方库，且缩放不糊；纵轴是 e2eEst(ms)。 */
    _renderChart: function (uids) {
      var self = this;
      var W = 300, H = 110, PAD = 4;
      var all = [];
      uids.forEach(function (uid) { all = all.concat(self.samples[uid]); });
      var max = 0;
      all.forEach(function (s) { if (s.e2eEst != null && s.e2eEst > max) max = s.e2eEst; });
      max = Math.max(200, Math.ceil(max * 1.2 / 50) * 50);
      var minT = Math.min.apply(null, all.map(function (s) { return s.t; }));
      var maxT = Math.max.apply(null, all.map(function (s) { return s.t; }));
      var span = Math.max(1, maxT - minT);
      var svg = '<svg class="av-probe-chart" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none">';
      [0.25, 0.5, 0.75].forEach(function (p) {
        var y = PAD + (H - 2 * PAD) * (1 - p);
        svg += '<line x1="0" y1="' + y + '" x2="' + W + '" y2="' + y + '" stroke="#2b323b"/>';
      });
      uids.forEach(function (uid, i) {
        var pts = self.samples[uid].filter(function (s) { return s.e2eEst != null; }).map(function (s) {
          var x = PAD + (W - 2 * PAD) * (s.t - minT) / span;
          var y = PAD + (H - 2 * PAD) * (1 - Math.min(1, s.e2eEst / max));
          return x.toFixed(1) + ',' + y.toFixed(1);
        });
        if (pts.length) {
          svg += '<polyline fill="none" stroke="' + COLORS[i % COLORS.length]
            + '" stroke-width="1.5" points="' + pts.join(' ') + '"/>';
        }
      });
      svg += '</svg>';
      var legend = uids.map(function (uid, i) {
        return '<span style="color:' + COLORS[i % COLORS.length] + '">● ' + uid + '</span>';
      }).join(' ');
      return '<div class="av-probe-row av-probe-th">e2eEst 走势 0–' + max + 'ms</div>'
        + svg + '<div class="av-probe-legends">' + legend + '</div>';
    }
  };

  window.ClassroomAvProbe = AvProbe;
  // 即使 URL 未开探针也要先绑菜单：用户随时可以从顶部入口打开诊断。
  var boot = function () {
    AvProbe._bindMenu();
    if (ENABLED) AvProbe.init();
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
