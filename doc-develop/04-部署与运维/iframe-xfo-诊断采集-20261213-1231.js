/* =============================================================================
 * iframe XFO 诊断采集脚本 —— 在**父页面**的 Chrome Console 里整段粘贴执行
 *
 * 背景（2026-12-13）：云端 nginx 已确认 `/promo.html?...` 返回 SAMEORIGIN，
 * 但 Console 报 `Refused to display 'http://152.136.254.127/' in a frame because
 * it set 'X-Frame-Options' to 'deny'`。根 = login.html（nginx index），带 DENY
 * 是刻意设计。需要证实「iframe 内被导航到登录页」是哪条路径触发的。
 *
 * 为什么必须跑在浏览器里：localStorage 会话态、iframe 内的 fetch/XHR、iframe
 * 导航链只存在于该浏览器上下文，本机 curl / Node 脚本一律读不到。
 *
 * 自动采集三项：
 *   ① 请求链（含 iframe 内 `/api/v1/...` 状态码、静态页加载时序、iframe 导航）
 *   ② 关键响应头（同源 fetch 主动探测，补上 JS 无法读取 iframe 导航响应头的缺口）
 *   ③ localStorage 会话态（token / currentUser.tenantCode）
 *
 * 用法：
 *   1. 打开主框架页（admin.html 等），F12 → Console，整段粘贴回车
 *   2. 看到「▶ 现在去点『我的推广』」后去点菜单
 *   3. 30 秒后（或检测到登录跳转后 2 秒）自动把 JSON 打印到 Console 并复制到剪贴板
 *   4. 直接 Ctrl+V 回贴 JSON 即可
 *
 * 为什么不做自动下载（2026-12-13 12:37 修）：HTTP 页面用 blob: URL 触发下载会被
 * Chrome 判为不安全下载（"loaded over an insecure connection"）并可能直接拦掉，
 * 文件根本不落盘，还会在 Console 多发一条看着像故障的警告。改为只走剪贴板 + 打印。
 *   随时手动导出： __xfoDiag.dump()     停止： __xfoDiag.stop()
 * ========================================================================== */
(function () {
  'use strict';

  // 幂等：重复粘贴时先卸载上一轮的 hook 与定时器，避免记录叠加
  if (window.__xfoDiag && typeof window.__xfoDiag.stop === 'function') {
    window.__xfoDiag.stop();
  }

  var START = Date.now();
  var MAX_MS = 30000;
  var events = [];
  var frames = [];
  var hooked = new WeakSet();
  var dumped = false;
  var earlyTimer = null;
  // 钩子时机决定能不能抓到 iframe 内的 API：150ms 轮询会漏掉 promo.html 在
  // DOMContentLoaded 里立刻发出的请求，改成 MutationObserver 微任务 + 50ms 轮询双保险。
  var timer = setInterval(scanFrames, 50);
  var mo = new MutationObserver(function () { scanFrames(); });
  mo.observe(document.documentElement || document.body, { childList: true, subtree: true });
  var endTimer = setTimeout(function () { dump('超时自动结束'); }, MAX_MS);

  var INTERESTING = /promo\.html|login\.html|\/api\/v1\/promo|\/api\/v1\/auth|^\/$|\/\?/i;

  function ts() { return Date.now() - START; }
  function log(kind, data) {
    var e = { t: ts(), kind: kind };
    for (var k in data) if (Object.prototype.hasOwnProperty.call(data, k)) e[k] = data[k];
    events.push(e);
    if (events.length > 600) events.shift();
    // 一旦看到 iframe 被导航到登录页/根，提前收尾（留 2 秒让后续请求落地）
    if ((kind === 'iframe-nav' || kind === 'iframe-src') && /login\.html|\/\s*$|^\/$/.test(String(e.url || ''))) {
      if (!earlyTimer) earlyTimer = setTimeout(function () { dump('检测到登录跳转，提前收尾'); }, 2000);
    }
  }

  /** 把一个请求记下来；fetch/XHR 的响应头只能拿到同源且非 opaque 的部分 */
  function recordReq(win, method, url, status, respHeader, note) {
    var u = String(url || '');
    if (!INTERESTING.test(u) && !/api\/v1/.test(u) && note !== 'hook') return;
    log('request', {
      frame: frameLabel(win), method: method, url: u,
      status: status == null ? null : status,
      xFrameOptions: respHeader || null,
      note: note || ''
    });
  }

  function frameLabel(win) {
    try {
      if (win === window.top) return 'top';
      return 'iframe:' + (win.location.pathname + win.location.search).slice(0, 120);
    } catch (e) { return 'iframe(cross-origin)'; }
  }

  /** 给某个 window 装 fetch/XHR hook（含父页面与后续出现的同源 iframe） */
  function installHooks(win) {
    if (!win || hooked.has(win)) return;
    hooked.add(win);
    try {
      var tag = win.__xfoDiagHooked;
      if (tag) return;
      Object.defineProperty(win, '__xfoDiagHooked', { value: true, configurable: true, writable: true });
    } catch (e) { return; }

    try {
      var origFetch = win.fetch;
      if (typeof origFetch === 'function') {
        win.fetch = function () {
          var args = arguments;
          var url = (args[0] && typeof args[0] === 'object' && args[0].url) ? args[0].url : args[0];
          var method = (args[1] && args[1].method) || (args[0] && args[0].method) || 'GET';
          return origFetch.apply(this, args).then(function (res) {
            var xfo = null;
            try { xfo = res.headers.get('x-frame-options'); } catch (e) {}
            recordReq(win, method, url, res.status, xfo, 'hook');
            return res;
          }, function (err) {
            recordReq(win, method, url, 'NETWORK_ERROR', null, 'hook');
            throw err;
          });
        };
      }
    } catch (e) { /* 某些上下文 fetch 只读，忽略 */ }

    try {
      var P = win.XMLHttpRequest && win.XMLHttpRequest.prototype;
      if (P) {
        var origOpen = P.open, origSend = P.send;
        P.open = function (m, u) { this.__xfo_m = m; this.__xfo_u = u; return origOpen.apply(this, arguments); };
        P.send = function () {
          var self = this;
          this.addEventListener('loadend', function () {
            var xfo = null;
            try { xfo = self.getResponseHeader('x-frame-options'); } catch (e) {}
            recordReq(win, self.__xfo_m || 'GET', self.__xfo_u, self.status, xfo, 'hook');
          });
          return origSend.apply(this, arguments);
        };
      }
    } catch (e) { /* XHR 原型可能不可写 */ }
  }

  /** 同源 iframe 的 JS 在自己的 window 里跑，父页面 hook 不到 —— 必须轮询补装 */
  function scanFrames() {
    var list = document.querySelectorAll('iframe');
    for (var i = 0; i < list.length; i++) {
      var f = list[i];
      var w;
      try { w = f.contentWindow; } catch (e) { continue; }
      if (!w) continue;
      installHooks(w);
      var loc = null;
      try { loc = w.location.href; } catch (e) { loc = 'cross-origin'; }
      var existing = null;
      for (var j = 0; j < frames.length; j++) if (frames[j].el === f) { existing = frames[j]; break; }
      if (!existing) {
        existing = { el: f, lastLoc: null, lastSrc: null };
        frames.push(existing);
        log('iframe-added', { src: f.getAttribute('src'), title: f.getAttribute('title') });
        f.addEventListener('load', function () {
          // 新文档的 window 与 about:blank 阶段不是同一个，必须重新装一次 hook；
          // PromoPage.init() 的 API 在 DOMContentLoaded 之后仍会陆续发出，此刻补装仍有效。
          installHooks(this.contentWindow);
          var l = null;
          try { l = this.contentWindow.location.href; } catch (e) { l = 'cross-origin'; }
          log('iframe-load', { url: l });
        });
      }
      var src = f.getAttribute('src');
      if (src !== existing.lastSrc) { existing.lastSrc = src; log('iframe-src', { url: src }); }
      if (loc !== existing.lastLoc) { existing.lastLoc = loc; log('iframe-nav', { url: loc }); }
    }
  }

  /** 同源 fetch 能读响应头，用来补齐「iframe 导航响应头 JS 读不到」的缺口 */
  function probeHeaders() {
    var out = [];
    var targets = ['/promo.html?tCode=TENANT_B&embed=1', '/login.html', '/'];
    return Promise.all(targets.map(function (p) {
      return fetch(p, { method: 'HEAD', cache: 'no-store' }).then(function (r) {
        out.push({
          url: p, status: r.status, xFrameOptions: r.headers.get('x-frame-options'),
          cacheControl: r.headers.get('cache-control'), etag: r.headers.get('etag')
        });
      }).catch(function (e) { out.push({ url: p, error: String(e && e.message || e) }); });
    })).then(function () { return out; });
  }

  function session() {
    var out = { hasToken: null, tokenLen: null, currentUser: null, tenantCode: null, role: null, authRedirect: null };
    try {
      var t = localStorage.getItem('token');
      out.hasToken = !!t; out.tokenLen = t ? t.length : 0;
      var cu = JSON.parse(localStorage.getItem('currentUser') || 'null');
      out.currentUser = cu;
      out.tenantCode = cu && cu.tenantCode != null ? cu.tenantCode : null;
      out.role = cu && cu.role != null ? cu.role : null;
      out.authRedirect = localStorage.getItem('auth_redirect_info');
    } catch (e) { out.error = String(e && e.message || e); }
    return out;
  }

  /** 各 frame 的 resource timing：能补上 hook 装晚了漏掉的资源 */
  function resources(win) {
    var out = [];
    try {
      var rs = win.performance.getEntriesByType('resource');
      for (var i = 0; i < rs.length; i++) {
        var r = rs[i];
        if (INTERESTING.test(r.name) || /api\/v1/.test(r.name)) {
          out.push({ name: r.name, initiatorType: r.initiatorType, duration: Math.round(r.duration), frame: frameLabel(win) });
        }
      }
    } catch (e) {}
    return out;
  }

  function verdict(s, hdrs, evs) {
    var v = [];
    var promo = hdrs.filter(function (h) { return /promo\.html/.test(h.url); })[0];
    var root = hdrs.filter(function (h) { return h.url === '/'; })[0];
    var login = hdrs.filter(function (h) { return /login\.html/.test(h.url); })[0];
    v.push(promo && String(promo.xFrameOptions).toLowerCase() === 'sameorigin'
      ? 'promo.html 已放行 SAMEORIGIN → XFO/缓存配置无问题'
      : 'promo.html 不是 SAMEORIGIN → 检查 conf 是否上传/reload');
    if (root && String(root.xFrameOptions).toLowerCase() === 'deny') {
      v.push('根 / 仍是 DENY（= login.html，刻意保留）→ 报错 URL 指向根，说明 iframe 被导航到登录页');
    }
    var api401 = evs.filter(function (e) { return e.kind === 'request' && (e.status === 401 || e.status === 403); });
    if (api401.length) v.push('发现 ' + api401.length + ' 个 401/403 请求 → 高度可能命中 utility_request.js 的 401 拦截跳登录');
    var nav = evs.filter(function (e) { return (e.kind === 'iframe-nav' || e.kind === 'iframe-src') && /login\.html|^\/$|https?:\/\/[^/]+\/$/.test(String(e.url || '')); });
    if (nav.length) v.push('捕获到 iframe 导航到登录页/根 ' + nav.length + ' 次 → 已锁定「框中跳登录」');
    if (s.hasToken === false) v.push('localStorage 无 token → guardPromoPage / forceEntryLogin 会直接跳登录');
    if (s.tenantCode && s.tenantCode !== 'TENANT_B') v.push('tenantCode=' + s.tenantCode + ' 与 iframe URL 的 tCode=TENANT_B 不一致 → guardEntryPage 第 3 条会 forceEntryLogin');
    if (!api401.length && !nav.length && s.hasToken) v.push('仍未捕获到 401 或登录导航 → 把完整 JSON 回贴（events/resourceTimings 会说明钩子是否装晚）；若 events 为空，改用 Network → Export HAR 导出');
    return v;
  }

  function dump(reason) {
    if (dumped) return;
    dumped = true;
    clearInterval(timer); clearTimeout(endTimer); clearTimeout(earlyTimer); mo.disconnect();
    scanFrames();
    var s = session();
    var wins = [window];
    try {
      var list = document.querySelectorAll('iframe');
      for (var i = 0; i < list.length; i++) if (list[i].contentWindow) wins.push(list[i].contentWindow);
    } catch (e) {}
    var res = [];
    wins.forEach(function (w) { res = res.concat(resources(w)); });

    probeHeaders().then(function (hdrs) {
      var report = {
        collectedAt: new Date().toISOString(),
        reason: reason,
        page: { href: location.href, title: document.title },
        session: s,
        headerProbes: hdrs,
        events: events,
        resourceTimings: res,
        verdict: verdict(s, hdrs, events)
      };
      var text = JSON.stringify(report, null, 2);
      console.log('%c[XFO-DIAG] 采集完成，JSON 已复制到剪贴板（直接 Ctrl+V 回贴）', 'color:#0a0;font-weight:bold');
      console.log(text);
      try {
        if (typeof copy === 'function') copy(text);
        else if (navigator.clipboard) navigator.clipboard.writeText(text);
      } catch (e) {
        console.warn('[XFO-DIAG] 剪贴板写入失败，请手动选中上面这段 JSON 复制：', e);
      }
      console.log('%c[XFO-DIAG] 结论：', 'font-weight:bold', report.verdict);
    });
  }

  installHooks(window);
  scanFrames();
  window.__xfoDiag = {
    dump: function () { dump('手动调用'); },
    stop: function () { clearInterval(timer); clearTimeout(endTimer); clearTimeout(earlyTimer); mo.disconnect(); },
    events: events
  };
  console.log('%c[XFO-DIAG] 已启动 ▶ 现在去点「我的推广」；30 秒内自动导出 JSON', 'color:#06c;font-weight:bold');
})();
