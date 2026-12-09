/**
 * 桌面壳「捕获源选择」增强（2026-11-30）
 * ==================================================================
 * 只在 Electron 桌面壳（window.classroomDesktop.listCaptureSources 存在）且当前用户是教师时生效：
 *   · 在屏幕共享弹窗里插入「可共享窗口/屏幕」列表，点选后经 preload 告诉主进程；
 *   · 主进程的 setDisplayMediaRequestHandler 用这个 id 精确给源（见 desktop/main.js）。
 *
 * 学生端「共享屏幕」是只读查看教师画面，不采集本机屏幕，因此绝不枚举本机窗口。
 * web/iOS/Android 完全没有 classroomDesktop，本脚本直接 no-op —— 前端源码零改动。
 * 不调 getDisplayMedia、不碰流，只做「告诉主进程用哪个源」，因此不破坏用户手势链路。
 *
 * classic script + IIFE，零顶层标识符污染；重复加载幂等。
 */
(function (global) {
  'use strict';

  var bridge = global.classroomDesktop;
  if (!bridge || typeof bridge.listCaptureSources !== 'function'
      || typeof bridge.setCaptureSource !== 'function') return;

  // 仅教师是发布端：学生/管理员不枚举本机窗口，避免隐私语义错位。
  // 用 localStorage 登录态而不是 URL role，防止 URL 参数伪造绕过学生只读口径。
  function currentRole() {
    try {
      var u = JSON.parse(global.localStorage.getItem('currentUser') || 'null');
      return (u && u.role) || '';
    } catch (e) { return ''; }
  }
  if (currentRole() !== 'teacher') return;

  var DOC = global.document;
  if (!DOC || global.__appCaptureSourceInstalled) return;
  global.__appCaptureSourceInstalled = true;

  var selectedId = '';
  var listEl = null;
  var hintEl = null;
  var lastWantAudio = false;

  function log(msg) {
    if (global.console && console.warn) console.warn('[app-capture-source] ' + msg);
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  /** 选中某一源：写入主进程，同时更新高亮与提示 */
  function select(id, name) {
    selectedId = id || '';
    listEl && Array.prototype.forEach.call(listEl.querySelectorAll('[data-source-id]'), function (el) {
      el.classList.toggle('active', el.getAttribute('data-source-id') === selectedId);
    });
    if (hintEl) hintEl.textContent = '已选：' + (name || '（默认第一个可用源）')
      + '。点「开始共享」后按此源采集；教学区域录制也用这个源。';
    try {
      Promise.resolve(bridge.setCaptureSource(selectedId, lastWantAudio)).catch(function (e) {
        log('setCaptureSource 失败：' + (e && e.message || e));
      });
    } catch (e) { log('setCaptureSource 抛错：' + (e && e.message || e)); }
  }

  /** 每次打开弹窗都刷新列表（窗口可能已关闭/新开） */
  function refresh() {
    if (!listEl) return;
    listEl.innerHTML = '<div class="app-source-loading">正在读取可共享窗口…</div>';
    Promise.resolve(bridge.listCaptureSources()).then(function (r) {
      if (!r || !r.ok || !Array.isArray(r.sources)) throw new Error((r && r.error) || '返回格式不对');
      var sources = r.sources;
      if (!sources.length) {
        listEl.innerHTML = '<div class="app-source-empty">没有可共享的窗口，先打开要共享的程序再试。</div>';
        return;
      }
      listEl.innerHTML = '';
      sources.forEach(function (s) {
        var b = DOC.createElement('button');
        b.type = 'button';
        b.className = 'app-source-item' + (s.id === selectedId ? ' active' : '');
        b.setAttribute('data-source-id', s.id);
        b.innerHTML = '<i class="fas fa-window-maximize"></i><span>' + esc(s.name) + '</span>';
        b.addEventListener('click', function () { select(s.id, s.name); });
        listEl.appendChild(b);
      });
      // 选中项已消失 → 回落第一个，并同步给主进程
      if (!sources.some(function (s) { return s.id === selectedId; })) {
        select(sources[0].id, sources[0].name);
      }
    }).catch(function (e) {
      listEl.innerHTML = '<div class="app-source-empty">读取窗口失败：' + esc(e && e.message || e) + '</div>';
      log('listCaptureSources 失败：' + (e && e.message || e));
    });
  }

  /** 建 DOM：塞在共享弹窗的引导文案之前 */
  function ensureDom() {
    if (listEl) return true;
    var box = DOC.querySelector('#screen-share-modal .ss-body');
    if (!box) return false;

    var title = DOC.createElement('p');
    title.className = 'ss-hint-title app-source-title';
    title.textContent = '选择要共享的窗口（桌面版）';

    listEl = DOC.createElement('div');
    listEl.className = 'app-source-list';

    hintEl = DOC.createElement('p');
    hintEl.className = 'ss-hint app-source-hint';

    var anchor = DOC.getElementById('ss-hint');
    if (anchor) {
      box.insertBefore(title, anchor);
      box.insertBefore(listEl, anchor);
      box.insertBefore(hintEl, anchor);
    } else {
      box.appendChild(title); box.appendChild(listEl); box.appendChild(hintEl);
    }
    return true;
  }

  /** 包装 openPanel：每次打开刷新；同时把音频勾选状态带过去 */
  function patchScreenshare() {
    var ss = global.ClassroomScreenShare;
    if (!ss || ss.__captureSourceWrapped) return;
    ss.__captureSourceWrapped = true;

    var origOpen = ss.openPanel;
    ss.openPanel = function () {
      var r = origOpen.apply(this, arguments);
      if (ensureDom()) refresh();
      return r;
    };

    var origAudio = ss.setAudio;
    ss.setAudio = function (on) {
      lastWantAudio = !!on;
      if (selectedId) {
        try { Promise.resolve(bridge.setCaptureSource(selectedId, lastWantAudio)).catch(function () {}); }
        catch (e) { /* 忽略 */ }
      }
      return origAudio.apply(this, arguments);
    };
  }

  // screenshare.js 在本脚本之后加载（head 注入 vs body 末尾），等 DOM 就绪再包装。
  function boot() {
    patchScreenshare();
    // 兜底：若此时 screenshare 尚未就绪，短轮询几次（页面初始化只有几十毫秒）
    if (!global.ClassroomScreenShare || !global.ClassroomScreenShare.__captureSourceWrapped) {
      var n = 0;
      var t = setInterval(function () {
        patchScreenshare();
        if (++n >= 20 || (global.ClassroomScreenShare && global.ClassroomScreenShare.__captureSourceWrapped)) {
          clearInterval(t);
        }
      }, 100);
    }
  }

  if (DOC.readyState === 'loading') DOC.addEventListener('DOMContentLoaded', boot);
  else boot();
})(typeof window !== 'undefined' ? window : this);
