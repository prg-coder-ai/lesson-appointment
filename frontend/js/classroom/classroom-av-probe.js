/**
 * classroom-av-probe.js —— 音视频性能探针【临时代码，验证完按 [AV-PROBE] 整段删除】
 *
 * 需求与口径见 doc-develop/08-电子课堂/在线课堂音视频性能探针需求分析-20261206-1616.md。
 *
 * 两层测量：
 *   1) 代理层（?avprobe=1）：1s 遍历 MeshRtcEngine.peers 调 getStats()，给出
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
  // 开关解析：不带 avprobe=1 时整个模块不启动，正常课堂零开销。
  var PARAMS = new URLSearchParams(window.location.search);
  var ENABLED = PARAMS.get('avprobe') === '1';
  var CLOCK_ON = ENABLED && PARAMS.get('avclock') === '1';

  var PREFIX = '[AV-PROBE]';
  var CLOCK_PREFIX = '[AV-PROBE-CLOCK]';
  var SAMPLE_MS = 1000;      // getStats 采样周期
  var WINDOW_MS = 10000;     // 浮层 P50/P95 的滑动窗口
  var PULSE_MS = 5000;       // 音频脉冲周期（整 5 秒）
  var CODE_MOD = 65536;      // 角标编码 16 位墙钟毫秒低 16 位

  var AvProbe = {
    enabled: ENABLED,
    clockOn: CLOCK_ON,
    timer: null,
    panel: null,
    panelBody: null,
    collapsed: false,
    samples: {},             // uid -> [{t, e2eEst, rtt, jitter, loss, fps, syncProxy, e2eReal, lipSync}]
    prevStats: {},           // uid -> 上次累计值，用于算 10s 窗口增量
    e2eReal: null,
    lipSync: null,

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
        + ' clock=' + this.clockOn);
      this._createPanel();
      // 引擎可能是异步建的（_fetchConfig 之后），这里先起采样循环，循环内每次取当前 engine。
      this.timer = setInterval(function () { self._sample(); }, SAMPLE_MS);
      this._sample();
      // 引擎就绪后绑精确层：门面会在 _buildEngine 末尾调用 onEngineReady。
      if (this.clockOn) this._syncClock();
      window.addEventListener('pagehide', function () { self.stop(); });
      return this;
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
      this._restoreSenders();
      this._releaseClockResources();
      this._boundEngine = null;
      if (this.panel && this.panel.parentNode) this.panel.parentNode.removeChild(this.panel);
      this.panel = null;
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
      // e2eEst = RTT/2 + 平均抖动缓冲 + 平均解码耗时；任一项缺失就标 n/a，不拿 0 冒充。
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
        syncProxy: syncProxy, e2eReal: this.e2eReal, lipSync: this.lipSync
      };
      var arr = this.samples[uid] || (this.samples[uid] = []);
      arr.push(s);
      while (arr.length && s.t - arr[0].t > WINDOW_MS) arr.shift();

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
        if (!document.getElementById(vid)) delete self._frameCbs[vid];
      });
      var videos = document.querySelectorAll('video[id^="vt-video-"]');
      Array.prototype.forEach.call(videos, function (v) {
        if (self._frameCbs[v.id] || typeof v.requestVideoFrameCallback !== 'function') return;
        var cb = function () {
          if (!self.clockOn) return;
          var code = self._decodeClock(v);
          if (code != null) {
            var d = ((Date.now() % CODE_MOD) - code + CODE_MOD) % CODE_MOD;
            // 取模后 > 32s 说明落在上一周期，这里只关心传输延迟量级，钳到负区间便于观察。
            if (d > CODE_MOD / 2) d -= CODE_MOD;
            self.e2eReal = d;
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
              self.lipSync = (self.e2eReal != null) ? Math.round(off - self.e2eReal) : null;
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
      p.innerHTML =
        '<div class="av-probe-head" id="av-probe-toggle">'
        + '<b>AV PROBE</b>'
        + '<span class="av-probe-mode">' + (this.clockOn ? 'proxy+clock' : 'proxy') + '</span>'
        + '<span class="av-probe-fold">−</span></div>'
        + '<div class="av-probe-body" id="av-probe-body">等待对端…</div>';
      document.body.appendChild(p);
      this.panel = p;
      this.panelBody = document.getElementById('av-probe-body');
      var self = this;
      p.querySelector('#av-probe-toggle').addEventListener('click', function () {
        self.collapsed = !self.collapsed;
        p.classList.toggle('collapsed', self.collapsed);
        p.querySelector('.av-probe-fold').textContent = self.collapsed ? '+' : '−';
      });
    },

    _render: function () {
      if (!this.panelBody) return;
      var uids = Object.keys(this.samples);
      if (!uids.length) { this.panelBody.textContent = '等待对端…'; return; }
      var self = this;
      var html = '<div class="av-probe-row av-probe-th">uid | e2eEst | jitter | loss | fps | sync</div>';
      uids.forEach(function (uid) {
        var arr = self.samples[uid];
        if (!arr.length) return;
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
      this.panelBody.innerHTML = html;
    }
  };

  window.ClassroomAvProbe = AvProbe;
  if (ENABLED) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () { AvProbe.init(); });
    } else {
      AvProbe.init();
    }
  }
})();
