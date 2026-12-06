/**
 * engine-mesh.js —— 原生 WebRTC（MESH）引擎
 *
 * 浏览器两两直连，不依赖任何媒体服务器（STUN/TURN 只做穿透）。
 * 这是默认引擎，也是所有商用引擎失败后的兜底路径。
 *
 * 协商规则：新成员广播 rtc-peer-join，userId 字典序较大的一方发 offer，
 * 避免双方同时 offer 造成 glare。ICE 候选走 WS 单播（to=对端 userId）。
 *
 * 人数上限：达到 maxPeers 后，新对端仍建连但**不加入本地音视频轨道**——
 * 即真正的「只收不发」：他看得到/听得到你，你看不到/听不到他。
 * （浏览器上行是 N-1 路，硬顶就这么多；硬撑只会让所有人一起卡，
 *  但完全不建连会让人在新课堂里"凭空消失"，比降级体验更差。）
 */
(function () {
  function MeshRtcEngine(ctx, cfg) {
    this.name = 'native-mesh';
    this.topology = 'MESH';
    this.ctx = ctx || {};
    this.cfg = cfg || {};
    this.localStream = null;
    this.peers = {};          // userId -> RTCPeerConnection
    this.remoteStreams = {};  // userId -> MediaStream
    this.mediaOk = false;     // 兼容旧调用方：任一可用即 true
    this.audioOk = false;     // 拆分状态：麦克风是否可用
    this.videoOk = false;     // 拆分状态：摄像头是否可用
    this.joined = false;
    this.maxPeers = (cfg && cfg.maxPeers) ? cfg.maxPeers : 6;
    // peerId -> true：该对端只收不发（超出上行上限，未加入本地轨道）。
    // 不能只看 peers 数量：重建连接时会先 _closePeer 再 _peer，
    // 数量瞬间少 1 就会误判为"不超限"从而把轨道加进去，导致发布状态来回抖。
    this._recvOnly = {};
    this._capNotified = false;
    // 页面刷新宽限（2026-12-06）：pagehide 发出的 rtc-peer-leave 与新页 rtc-peer-join
    // 可能乱序到达；收到 leave 就删 tile 会让全班摄像头网格瞬间重排。
    // _pendingLeaves 按 uid 挂起真正删除，_lastJoinAt 用于识别「join 先到、leave 后到」的反向乱序。
    this._pendingLeaves = {};
    this._lastJoinAt = {};
    // 刷新宽限从 1000ms 提到 3000ms（2026-12-06）：1s 接不住「pagehide → 页面卸载 →
    // 新页加载 → WS 握手 → join 广播」整条链路，网格会白重排一次。3s 覆盖绝大多数重连；
    // 不能再大，否则真离场时 tile 会残留太久，让人以为对方还在。
    this.leaveGraceMs = 3000;
    // [REFRESH-PROBE] 临时埋点：只服务日志量测，不参与宽限判定。
    // 记下每个 uid 的 leave 到达时刻，join 回来时算出间隔，验证 3000ms 是否真够用。
    this._probeLeaveAt = {};
    this.iceServers = (cfg && cfg.iceServers && cfg.iceServers.length)
      ? cfg.iceServers
      : [{ urls: ['stun:stun.l.google.com:19302'] }];
  }

  /**
   * @param {boolean} [isRejoin] 由门面重建引擎（LIVE 恢复/引擎回落）发起，
   *        广播的 join 会带 rejoin 标记，让对端无条件重建连接（旧的已随旧引擎作废）。
   */
  MeshRtcEngine.prototype.join = function (isRejoin) {
    var self = this;
    window.RtcTiles.local(this.ctx.userName);
    return this._startLocalMedia().then(function () {
      self.joined = true;
      self._broadcastJoin(false, isRejoin);
    });
  };

  /**
   * 采集本地音视频。
   * 与旧版差别：
   *  1. 音视频【分离】请求，任一设备缺失/被占用不再连累另一路（旧版一个 Promise 全废）；
   *  2. 应用课前准备页保存的设备偏好（deviceId exact，失效自动回退默认）；
   *  3. 错误按 NotAllowedError / NotFoundError / NotReadableError 等翻成中文自救提示；
   *  4. audioOk / videoOk 拆分，mediaOk 仅作兼容。
   */
  MeshRtcEngine.prototype._startLocalMedia = function () {
    var self = this;
    var MD = window.ClassroomMediaDevices;
    if (!MD || !MD.supported()) {
      this.audioOk = false; this.videoOk = false; this.mediaOk = false;
      window.RtcTiles.showVideo('local', false);
      this._toast(MD && !MD.isSecure()
        ? '当前页面不是 HTTPS/localhost，无法采集音视频'
        : '当前浏览器不支持音视频采集，已切换为仅观看');
      return Promise.resolve();
    }

    var prefs = MD.readPrefs();
    return MD.capture(prefs, { audio: true, video: true })
      .then(function (r) {
        self.localStream = r.stream;
        self.audioOk = r.audioOk;
        self.videoOk = r.videoOk;
        self.mediaOk = r.audioOk || r.videoOk;
        self._bindLocalVideo();
        window.RtcTiles.showVideo('local', r.videoOk);
        (r.errors || []).forEach(function (e) { self._toast(e.message); });
        if (!self.mediaOk) self._toast('未检测到可用的麦克风或摄像头，已切换为仅观看');
      });
  };

  /** 把合并后的本地流挂到预览 video（切换设备后 srcObject 不变，无需重挂） */
  MeshRtcEngine.prototype._bindLocalVideo = function () {
    var video = document.getElementById('vt-local-video');
    if (video && this.localStream && video.srcObject !== this.localStream) {
      video.srcObject = this.localStream;
    }
  };

  /**
   * 运行中切换指定设备：重新采集单路 + 对所有 RTCPeerConnection 做 replaceTrack，
   * 不触发 SDP 重协商（对端无感）。本地流对象保持不变，录制模块取到的 srcObject 也不断。
   */
  MeshRtcEngine.prototype.switchDevice = function (kind, deviceId) {
    var self = this;
    var MD = window.ClassroomMediaDevices;
    if (!MD || !MD.supported() || !this.localStream) return Promise.resolve(false);
    var isAudio = (kind === 'audio' || kind === 'audioinput');
    var labelKey = isAudio ? 'audioLabel' : 'videoLabel';
    var idKey = isAudio ? 'audioInputId' : 'videoInputId';

    var p = MD.readPrefs();
    p[idKey] = deviceId || '';
    p[labelKey] = '';
    return MD.enumerate().then(function (dev) {
      var list = isAudio ? (dev.audioinput || []) : (dev.videoinput || []);
      for (var i = 0; i < list.length; i++) {
        if (list[i].deviceId === deviceId) { p[labelKey] = list[i].label || ''; break; }
      }
      MD.writePrefs(p);
      var one = {};
      if (isAudio) one.audioInputId = deviceId || '';
      else one.videoInputId = deviceId || '';
      return MD.capture(one, isAudio ? { audio: true, video: false } : { audio: false, video: true });
    }).then(function (r) {
      var tracks = isAudio ? r.stream.getAudioTracks() : r.stream.getVideoTracks();
      if (!tracks.length) {
        (r.errors || []).forEach(function (e) { self._toast(e.message); });
        return false;
      }
      var oldTracks = isAudio ? self.localStream.getAudioTracks() : self.localStream.getVideoTracks();
      // 继承原轨道的 enabled 状态：用户已关麦/关摄像头时切换设备不应把它们重新打开
      var wasEnabled = oldTracks.length ? oldTracks[0].enabled : true;
      oldTracks.forEach(function (t) { self.localStream.removeTrack(t); try { t.stop(); } catch (e) {} });
      tracks.forEach(function (t) { t.enabled = wasEnabled; self.localStream.addTrack(t); });

      // 逐个 peer 找到对应 kind 的 sender 并 replaceTrack（不重协商）
      Object.keys(self.peers || {}).forEach(function (pid) {
        var pc = self.peers[pid];
        if (!pc || !pc.getSenders) return;
        (pc.getSenders() || []).forEach(function (sender) {
          var t = sender.track;
          if (!t) return;
          var same = isAudio ? (t.kind === 'audio') : (t.kind === 'video');
          if (same && sender.replaceTrack) {
            try { sender.replaceTrack(tracks[0]); } catch (e) { console.warn('[RTC] replaceTrack failed', e); }
          }
        });
      });

      if (isAudio) self.audioOk = true; else self.videoOk = true;
      self.mediaOk = self.audioOk || self.videoOk;
      if (!isAudio) {
        self._bindLocalVideo();
        window.RtcTiles.showVideo('local', true);
      }
      return true;
    }).catch(function (e) {
      self._toast('切换设备失败：' + ((e && e.message) || e));
      return false;
    });
  };

  MeshRtcEngine.prototype._broadcastJoin = function (reply, rejoin) {
    if (!window.ClassroomWS || !this.ctx.scheduleId) return false;
    // 重建标记要「跨补发」保留：若这条 join 因 WS 未就绪被丢弃，onOpen 补发时必须
    // 仍然带上 rejoin，否则对端会以为我没事、继续用旧 PC，等于重建白做。
    if (rejoin) this._rejoinMark = true;
    // 规范化：以 displayName 为权威字段（与 enter/rest/getMembers 一致）；
    // 同时保留 name 以兼容旧接收端（后端对 rtc-peer-join 是透传，原样转发）。
    // 返回值告诉调用方「这条 join 有没有真的发出去」，false 表示 WS 未就绪、已被丢弃，
    // 需要由 broadcastJoin() 在 onOpen 后补发。
    var sent = window.ClassroomWS.sendSignal(this.ctx.scheduleId, {
      type: 'rtc-peer-join',
      from: this.ctx.userId,
      name: this.ctx.userName,
      displayName: this.ctx.userName,
      role: this.ctx.role,
      reply: !!reply,                    // true = 对别人 join 的应答，收到后不再回，防无限回环
      rejoin: !!this._rejoinMark         // true = 我重建了媒体会话，我的旧连接已作废，请无条件重建
    });
    if (sent) this._rejoinMark = false;  // 真发出去了才清，否则留给补发
    return sent;
  };

  /**
   * WS 信令就绪后补发 join（2026-11-16 C）。
   * 采集/进房可能早于 WS 握手完成，此时 join 被静默丢弃 → 对方不知道我存在 → 没人发 offer。
   * 门面在 WS 三通道 onOpen 时调用这里补一次，保证握手后必达。
   */
  MeshRtcEngine.prototype.broadcastJoin = function () {
    if (!this.joined) return false;   // 采集还没完，join() 完成时会自行广播（那时 WS 已通）
    return this._broadcastJoin();
  };

  /**
   * 重连/重协商卡住时补发本地描述（2026-12-03 二次修正）。
   *
   * <p>不能只依赖 _unsentOffers 缓存：日志实证 offer 在 WS=OPEN 时 sendSignal 返回 true，
   * 但服务端在处理这条大 SDP 时抛异常关了连接，消息实际没到对端，PC 停在 have-local-offer；
   * 这种「发出去了却丢了」的情况不会进 _unsentOffers，缓存方案完全救不回来。
   * 现在改为按 PC 的 signalingState 主动判定：只要卡在 have-local-offer / have-local-answer，
   * 就把本地已有的那份 localDescription 原样重发。</p>
   *
   * <p>必须是原样重发同一份 SDP，不能重新 createOffer/createAnswer——本地已在
   * have-local-* 时重新创建会抛 InvalidStateError，且 sdp session-version 不匹配会让
   * 对端 setRemoteDescription 失败。重发是幂等的：对端若已回过 answer，会忽略这份旧 offer。</p>
   *
   * @param {string} [peerId] 只补发这一个 peer；不传则遍历所有卡住的 PC
   */
  MeshRtcEngine.prototype.resendPendingOffers = function (peerId) {
    var self = this;
    var ids = peerId ? [peerId] : Object.keys(this.peers || {});
    ids.forEach(function (id) {
      var pc = self.peers[id];
      if (!pc) return;
      var state = pc.signalingState;
      // 只有卡在「已设本地描述、等对端回」的状态才需要补发；stable 说明协商已完成，
      // have-remote-* 说明在等对端而非我在等，都不该重发。
      if (state !== 'have-local-offer' && state !== 'have-local-answer') return;
      var sdp = null;
      try { sdp = pc.localDescription; } catch (e) { return; }
      if (!sdp || !sdp.sdp) return;
      var type = state === 'have-local-offer' ? 'rtc-offer' : 'rtc-answer';
      // 重发仍走 sendSignal：这次若 WS 又不通，下次重连/resync 会再次扫到同一状态并重发，
      // 直到真正回到 stable，所以不在这里删 _unsentOffers 之外的任何状态。
      var ok = window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
        type: type, from: self.ctx.userId, to: id, sdp: sdp
      });
      console.log('[RTC] 补发卡住的 ' + type + ' ' + id + ' (' + state + ') 发送=' + ok);
      if (ok !== false && self._unsentOffers) delete self._unsentOffers[id];
    });
    // answer 发出后 PC 已是 stable，状态扫描覆盖不到；这里按显式标记补发。
    // 重发是安全的：对端若已收到旧 answer 并回到 stable，_onAnswer 里的状态判断会忽略它。
    var answers = self._unsentAnswers || {};
    Object.keys(answers).forEach(function (id) {
      var item = answers[id];
      var pc = self.peers[id];
      if (!item || !pc || item.pc !== pc) { delete answers[id]; return; }
      var sdp = null;
      try { sdp = pc.localDescription; } catch (e) { delete answers[id]; return; }
      if (!sdp || !sdp.sdp) { delete answers[id]; return; }
      var ok = window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
        type: 'rtc-answer', from: self.ctx.userId, to: id, sdp: sdp
      });
      console.log('[RTC] 补发 answer ' + id + ' 发送=' + ok);
      if (ok !== false) delete answers[id];
    });
  };

  MeshRtcEngine.prototype.onSignal = function (msg) {
    if (!msg || !msg.type) return;
    switch (msg.type) {
      case 'rtc-peer-join': this._onPeerJoin(msg); break;
      case 'rtc-peer-leave': this._onPeerLeave(msg); break;
      case 'rtc-offer': this._onOffer(msg); break;
      case 'rtc-answer': this._onAnswer(msg); break;
      case 'rtc-ice': this._onIce(msg); break;
      default: break;
    }
  };

  /** 仍在「发布」（把本地音视频发出去）的对端数——超出 maxPeers 的那些不算 */
  MeshRtcEngine.prototype._publishedCount = function () {
    var self = this;
    var n = 0;
    Object.keys(this.peers).forEach(function (id) {
      if (!self._recvOnly[id]) n++;
    });
    return n;
  };

  MeshRtcEngine.prototype._peer = function (peerId, name, role) {
    if (this.peers[peerId]) return this.peers[peerId];
    if (!window.RTCPeerConnection) return null;
    var self = this;
    // 上行熔断：超出 maxPeers 后不再加入本地轨道，但连接照建——
    // 这样降级的是「我的声音/画面出不去」，不是我整个人从课堂里消失。
    var overLimit = this._publishedCount() >= this.maxPeers;
    var pc = new RTCPeerConnection({ iceServers: this.iceServers });
    this.peers[peerId] = pc;
    // 新连接建立：清掉「已自动重建过」的标记，让后续真有问题时还能再兜一次
    if (this._autoRebuild) delete this._autoRebuild[peerId];
    if (overLimit) {
      this._recvOnly[peerId] = true;
      if (!this._capNotified) {
        this._capNotified = true;
        this._toast('已在线上限（' + this.maxPeers + ' 路上行），你的麦克风与摄像头暂不外发；'
          + '你仍能看到其他人的画面，有人离开后会自动恢复');
      }
      console.info('[RTC] 超过 P2P 上限，该对端按只收不发建立:', peerId);
    } else {
      if (this.localStream) {
        this.localStream.getTracks().forEach(function (t) { pc.addTrack(t, self.localStream); });
      }
      // 共享期间新建的 peer 也必须拿到屏幕画面：_publishToPeers 只在「开共享那一刻」
      // 遍历当时已有的 peers，之后加入 / 刷新重进的学生会漏掉这一路。
      // 交给共享模块统一处理：有摄像头 sender 时用 replaceTrack 复用那条 m-line
      // （零重协商，对端不会出现「两条视频轨分不清哪条是屏幕」），否则才新增轨。
      var ss = window.ClassroomScreenShare;
      if (ss && ss.sharing && ss.screenStream) {
        if (typeof ss._publishToPc === 'function') {
          try { ss._publishToPc(pc, peerId); } catch (e) {
            console.warn('[RTC] 新 peer 下发屏幕轨失败', e);
          }
        } else {
          ss.screenStream.getTracks().forEach(function (t) {
            try { pc.addTrack(t, ss.screenStream); } catch (e) { /* 已加过或连接已关闭 */ }
          });
        }
        // 与共享模块 _log() 同一时间格式（毫秒级）：这条是建连下发屏幕轨的关键时序点，
        // 不带时间戳会和 [SS] 其余日志对不上，无法判断「轨先到还是信令先到」。
        var _d = new Date();
        var _ts = ('0' + _d.getHours()).slice(-2) + ':' + ('0' + _d.getMinutes()).slice(-2)
          + ':' + ('0' + _d.getSeconds()).slice(-2) + '.' + ('000' + _d.getMilliseconds()).slice(-3);
        console.log('[SS] ' + _ts + ' 新 peer', peerId, '建连时下发屏幕画面');
      }
    }
    pc.onicecandidate = function (e) {
      if (e.candidate && window.ClassroomWS) {
        window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
          type: 'rtc-ice', from: self.ctx.userId, to: peerId, candidate: e.candidate
        });
      }
    };
    pc.ontrack = function (e) {
      var stream = (e.streams && e.streams[0]) ? e.streams[0] : null;
      // 某些重协商 / 老浏览器路径下 e.streams 为空，只给 track。
      // 之前这里直接 return，整路画面被丢掉——表现为「教师视频有时不更新」。
      // 用触发本次回调的轨现组一份流，保证摄像头与共享屏都能继续渲染。
      if (!stream && e.track) {
        try { stream = new MediaStream(); stream.addTrack(e.track); } catch (e3) { stream = null; }
      }
      if (!stream) return;
      // 屏幕共享流走独立观看窗，不与摄像头画面互相覆盖。
      // 第三个参数 e.track.id 来自 SDP msid，与发送端 track.id 一致；
      // 重建 PC 后 stream.id 全变，它是唯一稳定的屏幕流标识。
      if (window.ClassroomScreenShare && typeof window.ClassroomScreenShare.onTrack === 'function') {
        try {
          // 第四个参数是 transceiver.mid：SDP 协商产物，收发两端一致，是双流分流的权威依据。
          // 第五个参数传 transceiver 本体：mid 在个别重协商路径下会晚于 ontrack 才就绪，
          // 接收端需要回读它做按 mid 复核，不能只用 ontrack 当时的快照。
          if (window.ClassroomScreenShare.onTrack(stream, peerId,
              (e.track && e.track.id) || '', (e.transceiver && e.transceiver.mid) || '',
              e.transceiver || null)) return;
        } catch (e2) { console.warn('[RTC] screen ontrack failed', e2); }
      }
      // 音频轨（或 audio-only 的兜底流）绝不能写进 <video>：后来的音频 ontrack
      // 会把刚设置好的摄像头画面覆盖成空白，表现为「教师摄像头也没图像」。
      var hasVideo = false;
      try {
        hasVideo = !!(stream.getVideoTracks && stream.getVideoTracks().length);
      } catch (e4) { hasVideo = false; }
      if (!hasVideo) {
        self.remoteStreams[peerId] = stream;
        window.RtcTiles.remote(peerId, name, role);
        return;   // 只建格子占位，不碰 vt-video-<peerId> 的 srcObject
      }
      // 屏幕候选（还没拿到 mid / 已在观看窗）不能写进摄像头格子：
      // 写进去会覆盖教师画面，等 bind 到达再清格子，摄像头就永久黑了。
      // 2026-12-03：必须把 e.track 一并传下去。dual 模式两条 m-line 可能共用同一个
      // remote MediaStream，只传 stream 的话接收端无法区分本次事件是摄像头还是屏幕，
      // 会因为「这条流里有屏幕轨」把摄像头也拦在格子外，表现为共享后摄像头空白。
      if (window.ClassroomScreenShare
          && typeof window.ClassroomScreenShare.shouldRenderInCameraTile === 'function'
          && !window.ClassroomScreenShare.shouldRenderInCameraTile(peerId, stream, e.track)) {
        self.remoteStreams[peerId] = stream;
        window.RtcTiles.remote(peerId, name, role);
        return;
      }
      self.remoteStreams[peerId] = stream;
      window.RtcTiles.remote(peerId, name, role);
      var video = document.getElementById('vt-video-' + peerId);
      if (video) { video.srcObject = stream; video.style.display = ''; }
      window.RtcTiles.showVideo(peerId, true);
    };
    return pc;
  };

  MeshRtcEngine.prototype._onPeerJoin = function (msg) {
    var peerId = msg.from;
    if (!peerId || peerId === this.ctx.userId) return;
    // 宽限期内收到 join = 对方只是刷新，不是真离场：撤销挂起的删除定时器。
    // tile 从头到尾没被删过，RtcTiles.remote 对已存在 tile 是直接 return，
    // 不会 append 新节点、不触发 MutationObserver → 摄像头网格零重绘。
    var joinAt = Date.now();
    this._lastJoinAt[peerId] = joinAt;
    // [REFRESH-PROBE] 临时埋点：leave→join 间隔 = 对方刷新到重回的实测耗时，
    // graceHit=false 说明 3s 窗口没接住，网格会重排一次，需要据此再调 leaveGraceMs。
    if (this._probeLeaveAt && this._probeLeaveAt[peerId] != null) {
      var leftAt = this._probeLeaveAt[peerId];
      delete this._probeLeaveAt[peerId];
      console.info('[REFRESH-PROBE] leave→join uid=' + peerId + ' gapMs=' + (joinAt - leftAt)
        + ' graceHit=' + ((joinAt - leftAt) <= this.leaveGraceMs));
    }
    if (this._pendingLeaves[peerId]) {
      clearTimeout(this._pendingLeaves[peerId]);
      delete this._pendingLeaves[peerId];
      console.info('[RTC] 刷新宽限期内收到 join，撤销离场:', peerId);
    }
    var peerName = msg.displayName || msg.name;
    window.RtcTiles.remote(peerId, peerName, msg.role);
    // 补发机制（broadcastJoin / reply join）会让同一对端发来多条 join，这里必须幂等：
    //  - msg.rejoin：对端重建了媒体会话，它的旧 PC 已作废 → 我这边无条件拆掉重建；
    //  - 连接健康（new/connecting/connected 且已有协商动作）→ 直接返回，别打断在途 offer；
    //  - 死连接（failed/closed/disconnected）→ 清掉重建；
    //  - 空转态（PC 建了但没发出 offer：new + stable）→ 也清掉重建，
    //    否则一次 createOffer 失败会让这对端永久卡死、再也不会重试。
    var existing = this.peers[peerId];
    if (existing) {
      var connSt = existing.connectionState || existing.iceConnectionState;
      var sigSt = existing.signalingState;
      var dead = (connSt === 'failed' || connSt === 'closed' || connSt === 'disconnected');
      // idle：PC 建好但 offer 还没落定（new + stable）。正在 createOffer 途中时它也是这个
      // 状态，所以要排除 negotiating，否则重复 join 会把在途协商拆掉。
      var negotiating = !!(this._offering && this._offering[peerId]);
      var idle = (connSt === 'new' && sigSt === 'stable' && !negotiating);
      if (msg.rejoin || dead || idle) {
        this._closePeer(peerId);   // 对端已重建 / 死连接 / 空转 → 拆掉重来
      } else {
        return;                    // 健康或在途协商 → 忽略重复 join
      }
    }
    if ((this.ctx.userId || '') > peerId) {
      // 字典序较大的一方发起 offer，避免双方同时发起
      this._createOffer(peerId, peerName, msg.role);
    } else if (!msg.reply) {
      // 我是字典序较小的一方：按规则不发 offer，但对方可能并不知道我存在
      // （他先进房，我课前那条 join 已被服务端门禁丢弃）。回一条 join 告诉他我在，
      // 由他发 offer 完成协商。带 reply 标记，对方收到后不会再回，不会无限回环。
      this._broadcastJoin(true);
    }
  };

  MeshRtcEngine.prototype._onPeerLeave = function (msg) {
    var peerId = msg.from;
    if (!peerId || peerId === this.ctx.userId) return;
    var now = Date.now();
    // [REFRESH-PROBE] 临时埋点：只记到达时刻，不改任何控制流。
    this._probeLeaveAt[peerId] = now;
    // 反向乱序保护：新页 join 可能早于旧页 pagehide 的 leave 到达，
    // 这种情况下宽限期内不会再有第二条 join；照单全收会把刚重建的 PC 和 tile 一起毁掉。
    if (this._lastJoinAt[peerId] && (now - this._lastJoinAt[peerId]) < this.leaveGraceMs) {
      // [REFRESH-PROBE] 反向乱序：join 先到、leave 后到，gap 同样是刷新重连耗时的样本。
      console.info('[REFRESH-PROBE] join→leave 反向乱序 uid=' + peerId
        + ' gapMs=' + (now - this._lastJoinAt[peerId]));
      console.info('[RTC] 忽略刷新乱序的 leave（近 3s 已收到 join）:', peerId);
      return;
    }
    // 媒体层必须立即释放，不能跟着延迟：旧 PC 若留着，_onPeerJoin 会因连接仍 healthy
    // 直接 return 不重建，新会话永远建不起来（宽限到期后会变成真正的黑屏）。
    // 但 tile 先保留——CSS Grid 少一个子节点就会让全班画面瞬间重排。
    this._closePeer(peerId);
    var self = this;
    if (this._pendingLeaves[peerId]) clearTimeout(this._pendingLeaves[peerId]);
    this._pendingLeaves[peerId] = setTimeout(function () {
      delete self._pendingLeaves[peerId];
      // [REFRESH-PROBE] 宽限到期仍未收到 join：这是「真离场」样本，waitedMs 恒为 leaveGraceMs。
      // 若这里紧接着又来 join，说明重连超过了窗口、3s 仍不够，需要继续调 leaveGraceMs。
      if (self._probeLeaveAt && self._probeLeaveAt[peerId] != null) {
        console.info('[REFRESH-PROBE] leave 宽限到期未恢复 uid=' + peerId
          + ' waitedMs=' + (Date.now() - self._probeLeaveAt[peerId]));
        delete self._probeLeaveAt[peerId];
      }
      // 窗口内没有 join：确认真离场，此刻才删格子（网格只重排一次）。
      window.RtcTiles.remove(peerId);
      // 名单与网格同步延迟：由这里统一通知主模块移除参与者行。
      if (window.ClassroomMain && typeof window.ClassroomMain.onPeerLeft === 'function') {
        window.ClassroomMain.onPeerLeft(peerId);
      }
    }, this.leaveGraceMs);
  };

  MeshRtcEngine.prototype._createOffer = function (peerId, name, role) {
    var self = this;
    // 补发/回执可能在同一时刻再触发一次：已有本地 offer 或正在协商时直接跳过，
    // 否则重复 createOffer 会抛 InvalidStateError 并把在途协商搅乱。
    if (this._offering && this._offering[peerId]) return;
    var pc = this._peer(peerId, name, role);
    if (!pc) return;
    if (pc.signalingState !== 'stable') {
      // 协商进行中：不能直接放弃。这里之前是 return，导致「协商途中 addTrack 的新轨
      // （屏幕共享轨）永远进不了 SDP」—— 表现为信令到了、窗口弹了、里面永远没画面。
      // 改为排队：回到 stable 后补发一次，并用定时器兜底防止 signalingstatechange 丢失。
      this._queueOffer(peerId, pc);
      return;
    }
    this._offering = this._offering || {};
    this._offering[peerId] = true;
    pc.createOffer()
      .then(function (offer) { return pc.setLocalDescription(offer); })
      .then(function () {
        // 2026-12-03 修正：sendSignal 在 WS 非 OPEN 时静默丢弃并返回 false（ classroom-ws.js
        // 的 sendSignal）。日志实证：教师 createOffer → setLocalDescription 成功后 WS 断开，
        // offer 丢失、PC 卡在 have-local-offer，对端永远收不到屏幕 m-line；重连后
        // broadcastJoin 只补 join 不补 offer，这条 PC 就永久卡死。
        // 这里检查返回值，把已生成的 offer 缓存下来，WS 重连后原样重发（不是重新
        // createOffer——本地描述已经在，重发同一份 SDP 即可让对端回 answer）。
        var sent = window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
          type: 'rtc-offer', from: self.ctx.userId, to: peerId, sdp: pc.localDescription
        });
        if (sent === false) {
          self._unsentOffers = self._unsentOffers || {};
          self._unsentOffers[peerId] = { pc: pc, at: Date.now() };
          console.warn('[RTC] offer 发送失败（WS 未就绪），已缓存待重连补发', peerId);
        } else if (self._unsentOffers) {
          delete self._unsentOffers[peerId];
        }
      })
      .catch(function (e) { console.warn('[RTC] createOffer failed', e); })
      .then(function () { delete self._offering[peerId]; });
  };

  /**
   * 把「协商中暂时发不出的 offer」排队，等回到 stable 再补发。
   *
   * <p>场景：教师开屏幕共享 → addTrack → 恰好此时该 peer 正在收/发 offer。
   * 旧实现直接 return，新加的轨道就永远没机会进入 SDP，对端 ontrack 永远不触发，
   * 表现就是「共享通知收到了、窗口弹出来了、画面一直没有」。</p>
   *
   * <p>同一个 peer 只排一次，避免多次 rejoin 叠加成协商风暴。</p>
   */
  MeshRtcEngine.prototype._queueOffer = function (peerId, pc) {
    var self = this;
    this._pendingOffer = this._pendingOffer || {};
    if (this._pendingOffer[peerId]) return;
    this._pendingOffer[peerId] = true;
    console.log('[RTC] createOffer 排队：协商中(' + pc.signalingState + ')，回到 stable 后补发', peerId);
    var fired = false;
    var retry = function (reason) {
      if (fired) return;
      fired = true;
      try { pc.removeEventListener('signalingstatechange', onStable); } catch (e) {}
      if (self._pendingOffer) delete self._pendingOffer[peerId];
      // 对端已经重建/关闭：这条 PC 作废，改为让对端重建
      if (self.peers[peerId] !== pc) return;
      if (reason === 'timeout' && pc.signalingState !== 'stable') {
        // 卡死在非 stable（offer 或 answer 丢了）：重置这条连接，交给 rejoin 重建。
        // 但同一个 peer 只允许自动重建一次 —— 无限重建会让学生端接收计数被反复清零，
        // 表现为「一条轨都收不到」，比不修更糟。
        self._autoRebuild = self._autoRebuild || {};
        if (self._autoRebuild[peerId]) {
          console.warn('[RTC] 协商长时间不稳定且已自动重建过，停止重建', peerId, pc.signalingState);
          return;
        }
        self._autoRebuild[peerId] = true;
        console.warn('[RTC] 协商超时未回到 stable，自动重建一次', peerId, pc.signalingState);
        self._closePeer(peerId);
        if (window.ClassroomWS) {
          window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
            type: 'rtc-peer-join', from: self.ctx.userId,
            displayName: self.ctx.userName, role: self.ctx.role, rejoin: true,
            to: peerId   // 同上：自动重建也只影响这一条 PC
          });
        }
        return;
      }
      // 上一次 offer 还在途中：不要丢掉这次重试，稍后重新排队，
      // 否则新加的轨（屏幕共享）会因为 _offering 标记永久卡住发不出去。
      if (self._offering && self._offering[peerId]) {
        setTimeout(function () {
          if (self.peers[peerId] === pc) self._queueOffer(peerId, pc);
        }, 300);
        return;
      }
      self._createOffer(peerId);
    };
    var onStable = function () {
      if (pc.signalingState === 'stable') retry('stable');
    };
    pc.addEventListener('signalingstatechange', onStable);
    // 兜底：signalingstatechange 可能因浏览器差异不触发，4 秒后强制处理一次
    setTimeout(function () { retry('timeout'); }, 4000);
  };

  MeshRtcEngine.prototype._onOffer = function (msg) {
    // 服务端对 rtc-* 是**房间广播**（ClassroomSignalHandler 对未知类型统一 broadcastSignalExcept），
    // 不是按 to 单播。不收 to 过滤的话：3 人以上课堂里 A→B 的 offer C 也会接下并回 answer，
    // A 可能把 C 的 answer 套到发给 C 的会话上 → SDP 错配、某人黑屏或反复重建。
    if (msg.to && msg.to !== this.ctx.userId) return;
    var self = this;
    var peerId = msg.from;
    var peerName = msg.displayName || msg.name;
    var pc = this._peer(peerId, peerName, msg.role);
    if (!pc) return;
    window.RtcTiles.remote(peerId, peerName, msg.role);
    pc.setRemoteDescription(new RTCSessionDescription(msg.sdp))
      .then(function () { return pc.createAnswer(); })
      .then(function (answer) { return pc.setLocalDescription(answer); })
      .then(function () {
        // answer 也要标记待补发：回完 answer 后 PC 立刻变 stable，不能靠 signalingState
        // 判断它是否送达。日志实证大 SDP 会让 WS 在发送瞬间被服务端关掉，sendSignal
        // 可能返回 true 却没到对端。教师端卡在 have-local-offer 时也会重发 offer 带动
        // 这里重新回 answer，双保险。重连后 resendPendingOffers 会扫这个标记补发。
        self._unsentAnswers = self._unsentAnswers || {};
        self._unsentAnswers[peerId] = { pc: pc, sdp: pc.localDescription };
        var ok = window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
          type: 'rtc-answer', from: self.ctx.userId, to: peerId, sdp: pc.localDescription
        });
        if (ok === false) {
          console.warn('[RTC] answer 发送失败（WS 未就绪），待重连补发', peerId);
        }
      })
      .catch(function (e) { console.warn('[RTC] onOffer failed', e); });
  };

  MeshRtcEngine.prototype._onAnswer = function (msg) {
    // 同 _onOffer：answer 也是房间广播，必须只认发给自己的那条，
    // 否则会把别人的 answer 塞进本地的 setRemoteDescription。
    if (msg.to && msg.to !== this.ctx.userId) return;
    var pc = this.peers[msg.from];
    if (pc && pc.signalingState !== 'stable') {
      pc.setRemoteDescription(new RTCSessionDescription(msg.sdp))
        .catch(function (e) { console.warn('[RTC] onAnswer failed', e); });
    }
  };

  MeshRtcEngine.prototype._onIce = function (msg) {
    if (msg.to && msg.to !== this.ctx.userId) return;
    var pc = this.peers[msg.from];
    if (pc && msg.candidate) {
      pc.addIceCandidate(new RTCIceCandidate(msg.candidate))
        .catch(function () { /* 候选早于远端描述到达时忽略 */ });
    }
  };

  MeshRtcEngine.prototype._closePeer = function (peerId) {
    var pc = this.peers[peerId];
    if (pc) { try { pc.close(); } catch (e) { /* 已关闭 */ } }
    delete this.peers[peerId];
    delete this.remoteStreams[peerId];
    delete this._recvOnly[peerId];
    // 协商中途被关闭时要清掉在途标记，否则该对端后续所有 _createOffer 都会被挡掉
    if (this._offering) delete this._offering[peerId];
    if (this._pendingOffer) delete this._pendingOffer[peerId];
    // 2026-12-03：PC 都关了，缓存的 offer 属于旧会话，留着会在重连后补发出去
    // 套到新会话上（SDP 的 ufrag/ice-pwd 对不上，answer 直接被拒）。
    if (this._unsentOffers) delete this._unsentOffers[peerId];
    // 同上：answer 标记也属于旧会话，PC 重建后必须清掉，不能补发到新会话上
    if (this._unsentAnswers) delete this._unsentAnswers[peerId];
    // 重建后接收轨会重新到达：让共享模块把该 peer 的视频轨计数与已挂流复位，
    // 否则「第 2 条视频轨 = 屏幕轨」的结构判定会因为计数不清零而错位。
    if (window.ClassroomScreenShare && typeof window.ClassroomScreenShare.onPeerClosed === 'function') {
      try { window.ClassroomScreenShare.onPeerClosed(peerId); } catch (e) { /* 忽略 */ }
    }
    // 走了一个人 → 上行名额空出来了，把「只收不发」的对端升级回正常发布。
    // 必须异步：当前可能正处于 _onPeerJoin 的重建流程里（先 close 再 _peer）。
    var self = this;
    setTimeout(function () { self._restorePublishing(); }, 0);
  };

  /**
   * 把超出上限而降级为「只收不发」的对端升级回正常发布。
   *
   * <p>升级必须重新协商：轨道是 SDP 的一部分，仅 addTrack 不会让对方收到新轨。
   * 发起方向仍遵守字典序（大的一方 createOffer），小的一方发一条 rejoin
   * 让对方重建连接后再发 offer，避免两边同时 offer 造成 glare。</p>
   */
  MeshRtcEngine.prototype._restorePublishing = function () {
    var self = this;
    Object.keys(this._recvOnly).forEach(function (id) {
      if (self._publishedCount() >= self.maxPeers) return;
      var pc = self.peers[id];
      delete self._recvOnly[id];
      if (!pc || !self.localStream) return;
      var hasTrack = false;
      try {
        hasTrack = pc.getSenders().some(function (s) { return !!s.track; });
      } catch (e) { hasTrack = false; }
      if (!hasTrack) {
        self.localStream.getTracks().forEach(function (t) {
          try { pc.addTrack(t, self.localStream); } catch (e) { /* 连接已关闭 */ }
        });
      }
      if ((self.ctx.userId || '') > id) {
        self._createOffer(id);
      } else if (window.ClassroomWS) {
        window.ClassroomWS.sendSignal(self.ctx.scheduleId, {
          type: 'rtc-peer-join', from: self.ctx.userId,
          displayName: self.ctx.userName, role: self.ctx.role, rejoin: true
        });
      }
      self._toast('课堂人数已回落，你的麦克风与摄像头恢复对外发送');
    });
  };

  MeshRtcEngine.prototype.setMicEnabled = function (on) {
    if (this.localStream) {
      this.localStream.getAudioTracks().forEach(function (t) { t.enabled = !!on; });
    }
    var m = document.getElementById('vt-local-muted');
    if (m) m.style.display = on ? 'none' : '';
    return !!on;
  };

  MeshRtcEngine.prototype.setCamEnabled = function (on) {
    if (this.localStream) {
      this.localStream.getVideoTracks().forEach(function (t) { t.enabled = !!on; });
    }
    var tile = document.getElementById('vt-local');
    if (tile) tile.classList.toggle('cam-off', !on);
    return !!on;
  };

  MeshRtcEngine.prototype.isJoined = function () {
    return this.joined;
  };

  /**
   * @param {boolean} [silent] 重建引擎（rejoin）时用：不要广播 rtc-peer-leave。
   *        否则这条 leave 可能晚于新引擎的 join 到达对端，把刚重建好的连接又拆掉。
   *        新引擎的 join 带 rejoin 标记，对端会据此主动重建，无需 leave 参与。
   */
  MeshRtcEngine.prototype.leave = function (silent) {
    var self = this;
    // 退出/重建引擎时清掉挂起定时器：否则旧课堂的定时器会在新会话里删同名 tile，
    // 或把刚重建好的参与者名单又移除一次。
    Object.keys(this._pendingLeaves).forEach(function (pid) {
      clearTimeout(self._pendingLeaves[pid]);
    });
    this._pendingLeaves = {};
    this._lastJoinAt = {};
    // [REFRESH-PROBE] 跟随其它宽限状态一起清，避免退出后残留样本串到下一次量测。
    this._probeLeaveAt = {};
    // [AV-PROBE] 临时：离房前把探针替换掉的收发轨还原，否则 canvas 角标轨与脉冲轨
    // 会残留到下一段会话（新引擎拿到的是旧 senders，对端会一直看到角标）。
    if (window.ClassroomAvProbe && window.ClassroomAvProbe.enabled && window.ClassroomAvProbe.clockOn) {
      try { window.ClassroomAvProbe._restoreSenders(); } catch (e) { /* 探针清理失败不影响离房 */ }
    }
    if (!silent && window.ClassroomWS && this.ctx.scheduleId) {
      window.ClassroomWS.sendSignal(this.ctx.scheduleId, {
        type: 'rtc-peer-leave', from: this.ctx.userId
      });
    }
    Object.keys(this.peers).forEach(function (pid) { self._closePeer(pid); });
    if (this.localStream) {
      this.localStream.getTracks().forEach(function (t) { t.stop(); });
      this.localStream = null;
    }
    this.joined = false;
    this.mediaOk = false;
    this.audioOk = false;
    this.videoOk = false;
  };

  MeshRtcEngine.prototype._toast = function (msg) {
    if (typeof window.clToast === 'function') window.clToast(msg);
    else console.log('[RTC]', msg);
  };

  window.MeshRtcEngine = MeshRtcEngine;
})();
