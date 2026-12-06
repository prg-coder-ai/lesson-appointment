/**
 * classroom-quad-focus.js —— 四宫格面板的「标题聚焦 / 最大化 / 复位」三态（2026-12-06）
 *
 * 为什么不用 CSS Grid 容器重排 DOM：
 *   视频 / 白板 / 讲稿 / 共享四块早就被 classroom-panels.js 改成了 fixed 内联定位，
 *   讲稿和共享还挂在 body 下而不是 #video-whiteboard-area 里。把它们挪进同一个
 *   grid 容器会改变一堆既有 CSS 的继承上下文，且 fixed 子元素根本不吃父级 grid
 *   （除非给容器加 transform，那又会连带影响视频里的 fixed 浮层）。
 *   所以这里沿用现有机制：三态各算一份矩形，交给 ClassroomPanels.applyQuadRects
 *   写进同样的 fixed 面板。视觉行为与视频网格的均分/焦点一致，但不碰 DOM 结构。
 *
 * 三态：
 *   normal    进课堂默认 2x2；点复位、按 Esc 都回这里。
 *   focus     点某块「标题文字」→ 该块占主区，其余三块缩到右侧小图（只看不操作，
 *             点各自标题即可切换焦点）。
 *   maximized 点标题栏「最大化」→ 该块铺满整个视口，其余三块以小浮窗叠在
 *             顶层（z-index 8001，2026-12-06 调整：原实现直接 display:none，
 *             用户看不到缩略图，无法从最大化态直接切到别的面板）。
 *
 * 为什么焦点/最大化要禁用拖动缩放：
 *   格子尺寸由本模块统一计算，若此时还允许 panels.js 把某一块切成自由定位，
 *   拖动完那一块就脱离三态管理，另外几块的矩形也跟着错位。所以两态下
 *   panels.js 和 screenshare.js 的 pointerdown 会直接 return，缩放手柄也隐藏。
 *
 * 为什么要抑制标题点击：
 *   标题栏同时是 data-cl-drag 拖动条，pointerup 后浏览器还会补发一次 click。
 *   不记录 pointerdown 坐标、不比对位移的话，每次拖完标题都会误切成焦点态。
 *   阈值 DRAG_SLOP 内的位移仍算点击。
 *
 * 为什么需要 ResizeObserver：
 *   白板 _resize 与讲稿 PDF 重绘都只监听 window.resize，而三态切换只改内联
 *   fixed 矩形、不会触发 window 事件。这里观察四块尺寸变化并转调 panels 的
 *   notifyResize()（它派发合成 resize 事件），否则缩小成侧栏后画布会模糊、
 *   PDF 会按旧宽度渲染。
 */
(function () {
  'use strict';

  var IDS = ['video', 'whiteboard', 'material', 'screenshare'];
  var NODE_IDS = {
    video: 'video-panel', whiteboard: 'whiteboard-area',
    material: 'material-stage', screenshare: 'screen-share-stage'
  };
  var GAP = 10;
  var DRAG_SLOP = 6;          // 标题按下到松手位移小于它才算「点击标题」
  var SIDE_MIN = 150;         // 焦点态侧栏缩略图最小宽
  var SIDE_MAX = 240;
  var SIDE_RATIO = 0.22;
  // 最大化态改为「主块 + 右侧缩略栏并列」（2026-12-06 22:27 用户拍板）：
  // 缩略图不再浮在主块之上，而是占右侧独立一列，主块让出这部分宽度。
  // 侧栏宽按视口 20% 取并夹在 200~300：太窄看不清内容，太宽会把 16:9 主块
  // 挤得比缩略图还小，并列就失去意义。
  var MAX_SIDE_RATIO = 0.2;
  var MAX_SIDE_MIN = 200;
  var MAX_SIDE_MAX = 300;
  // 窄屏降级：vw < 768 时左右并列会让主块只剩一条竖条，改为上下排——
  // 主块在上，缩略带占下方 20% 高度，三块横向并排。
  var MAX_STACK_BREAK = 768;
  var THUMB_BAND_RATIO = 0.2;
  var EDGE = 4;               // 与 panels.js 的 EDGE 同口径，避免贴边抓不到标题栏

  var state = 'normal';
  var focusId = null;
  var maxId = null;
  var bound = false;
  var downAt = {};            // id -> {x, y}，标题点击的位移基准
  var observer = null;

  function node(id) { return document.getElementById(NODE_IDS[id]); }
  function inQuad() { return document.body.classList.contains('cl-quad-view'); }
  function frozen() { return document.body.classList.contains('cl-quad-focus') || document.body.classList.contains('cl-quad-max'); }

  function baseRect() {
    var main = document.getElementById('video-whiteboard-area');
    var r = main ? main.getBoundingClientRect() : null;
    if (r && r.width > 0 && r.height > 0) {
      return { left: r.left, top: r.top, width: r.width, height: r.height };
    }
    return {
      left: 8, top: 56,
      width: Math.max(600, (window.innerWidth || 1024) - 16),
      height: Math.max(400, (window.innerHeight || 768) - 140)
    };
  }

  /** 焦点态：一块占主区，其余三块竖排在右侧。侧栏只做缩略定位，不承载操作 */
  function focusRects(fid) {
    var b = baseRect();
    var sideW = Math.max(SIDE_MIN, Math.min(SIDE_MAX, Math.round(b.width * SIDE_RATIO)));
    var mainW = b.width - GAP * 3 - sideW;
    var sideH = Math.max(72, Math.round((b.height - GAP * 4) / 3));
    var rects = {};
    rects[fid] = {
      left: b.left + GAP, top: b.top + GAP,
      width: mainW, height: b.height - GAP * 2
    };
    IDS.forEach(function (id) {
      if (id === fid) return;
      var others = IDS.filter(function (x) { return x !== fid; });
      var idx = others.indexOf(id);
      rects[id] = {
        left: b.left + GAP * 2 + mainW,
        top: b.top + GAP + idx * (sideH + GAP),
        width: sideW, height: sideH
      };
    });
    return rects;
  }

  /**
   * 最大化：主块与缩略栏左右并列（2026-12-06 22:27 用户拍板）。
   *
   * 历史：同日 15:52 曾把缩略图改成「浮在主块上方」（z-index 8001）以保住主块全屏；
   * 但浮窗会挡住主块右侧内容，视觉上也分不清缩略图与画中画。本次改为并列：
   * 主块让出右侧一列，缩略图占独立列，两者互不重叠。
   *
   * 窄屏（vw < 768）自动降级为上下排：主块在上，缩略带占下方 20% 高度、三块横排。
   * 继续左右并列的话，侧栏下限 200 会把主块压成竖条，16:9 画面比缩略图还小。
   */
  function maximizedRects(mid) {
    var vw = window.innerWidth || 1024;
    var vh = window.innerHeight || 768;
    var others = IDS.filter(function (x) { return x !== mid; });
    var rects = {};

    if (vw < MAX_STACK_BREAK) {
      var bandH = Math.max(120, Math.round(vh * THUMB_BAND_RATIO));
      var mainH = Math.max(160, vh - EDGE * 2 - GAP - bandH);
      var tw = Math.max(80, Math.floor((vw - EDGE * 2 - GAP * 2) / 3));
      rects[mid] = { left: EDGE, top: EDGE, width: vw - EDGE * 2, height: mainH };
      others.forEach(function (id, idx) {
        rects[id] = {
          left: EDGE + idx * (tw + GAP),
          top: EDGE + mainH + GAP,
          width: tw,
          height: bandH
        };
      });
      return rects;
    }

    var sideW = Math.max(MAX_SIDE_MIN, Math.min(MAX_SIDE_MAX, Math.round(vw * MAX_SIDE_RATIO)));
    var mainW = Math.max(320, vw - EDGE * 2 - GAP - sideW);
    // 三块竖排等分高度。vh 小时 sideH 会低于 panels.js 的 MIN_H 180，
    // 所以最大化态写入必须带 noMinSize，否则被撑大后溢出视口、压住标题栏。
    var sideH = Math.max(1, Math.floor((vh - EDGE * 2 - GAP * 2) / 3));
    rects[mid] = { left: EDGE, top: EDGE, width: mainW, height: vh - EDGE * 2 };
    others.forEach(function (id, idx) {
      rects[id] = {
        left: vw - EDGE - sideW,
        top: EDGE + idx * (sideH + GAP),
        width: sideW,
        height: sideH
      };
    });
    return rects;
  }

  function apply(rects, opts) {
    var panels = window.ClassroomPanels;
    if (!panels || typeof panels.applyQuadRects !== 'function') return;
    panels.applyQuadRects(rects, opts || {});
    panels.notifyResize();
  }

  function clearClasses() {
    document.body.classList.remove('cl-quad-focus', 'cl-quad-max');
    IDS.forEach(function (id) {
      var n = node(id);
      if (n) n.classList.remove('cl-quad-maximized', 'cl-quad-focused', 'cl-quad-thumb');
    });
  }

  function reset() {
    if (!inQuad()) return;
    state = 'normal'; focusId = null; maxId = null;
    clearClasses();
    var panels = window.ClassroomPanels;
    if (panels && typeof panels.initQuadTitleLayout === 'function') panels.initQuadTitleLayout();
  }

  function focus(fid) {
    if (!inQuad() || IDS.indexOf(fid) < 0) return;
    state = 'focus'; focusId = fid; maxId = null;
    clearClasses();
    document.body.classList.add('cl-quad-focus');
    IDS.forEach(function (id) {
      var n = node(id);
      if (!n) return;
      if (id === fid) n.classList.add('cl-quad-focused');
      else n.classList.add('cl-quad-thumb');
    });
    apply(focusRects(fid), {});
  }

  function maximize(mid) {
    if (!inQuad() || IDS.indexOf(mid) < 0) return;
    // 已最大化时再点 = 回 2x2（标题栏图标由 CSS 按 body.cl-quad-max 切换成还原样式）
    if (state === 'maximized' && maxId === mid) { reset(); return; }
    state = 'maximized'; focusId = null; maxId = mid;
    clearClasses();
    document.body.classList.add('cl-quad-max');
    IDS.forEach(function (id) {
      var n = node(id);
      if (!n) return;
      if (id === mid) n.classList.add('cl-quad-maximized');
      // 其余三块保留为缩略栏：沿用焦点态的 cl-quad-thumb 外观与点击切焦点行为，
      // 不能只写矩形不加 class，否则标题栏仍是全尺寸，缩略栏里会挤成一团。
      else n.classList.add('cl-quad-thumb');
    });
    // noMinSize：并列后侧栏宽 200~300、窄屏缩略窗更窄，可能低于 panels.js
    // 的 260×180 下限；不放开会被夹大，突破右列并压到主块上。
    apply(maximizedRects(mid), { maximizedId: mid, noMinSize: true });
  }

  function bind() {
    if (bound || !inQuad()) return;
    bound = true;

    IDS.forEach(function (id) {
      var n = node(id);
      if (!n) return;

      // 标题文字：pointerdown 记位移基准，click 时若位移在阈值内才切焦点。
      // 用 closest 找标题，是因为白板标题栏里还混着 6 个工具按钮，不能整条可点。
      var title = n.querySelector('[data-quad-focus]');
      if (title) {
        title.addEventListener('pointerdown', function (e) {
          downAt[id] = { x: e.clientX, y: e.clientY };
        }, true);
        title.addEventListener('click', function (e) {
          if (e.target && e.target.closest && e.target.closest('button, input, select, textarea, a')) return;
          var d = downAt[id];
          downAt[id] = null;
          if (d && Math.abs(e.clientX - d.x) + Math.abs(e.clientY - d.y) > DRAG_SLOP) return;
          e.stopPropagation();
          focus(id);
        }, true);
      }

      var maxBtn = n.querySelector('[data-quad-max]');
      if (maxBtn) {
        maxBtn.addEventListener('click', function (e) {
          e.preventDefault();
          e.stopPropagation();
          maximize(id);
        }, true);
      }
    });

    document.addEventListener('keydown', function (e) {
      if (state === 'normal') return;
      if (e.key === 'Escape' || e.key === 'Esc') {
        // 输入框里按 Esc 先让输入组件自己处理，不抢（text editor / 搜索框）
        if (e.target && e.target.closest && e.target.closest('input, textarea, select')) return;
        reset();
      }
    });

    // 观察四块尺寸：三态切换改的是内联矩形，window.resize 不会来，
    // 白板/PDF 必须靠这里的合成 resize 事件才能按新尺寸重绘。
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(function () {
        var panels = window.ClassroomPanels;
        if (panels && typeof panels.notifyResize === 'function') panels.notifyResize();
      });
      IDS.forEach(function (id) {
        var n = node(id);
        if (n) observer.observe(n);
      });
    }

    window.addEventListener('resize', function () {
      var panels = window.ClassroomPanels;
      if (!panels || typeof panels.applyQuadRects !== 'function') return;
      // 这里只写几何，不能再调用 apply()：apply() 会 notifyResize() 派发合成 resize，
      // 又回到本监听形成「resize → apply → resize」的自激循环（曾差点引入）。
      // 真实 resize 时白板/PDF 自己会监听 window.resize 重绘，不需要再派发一次。
      if (state === 'maximized' && maxId) {
        panels.applyQuadRects(maximizedRects(maxId), { maximizedId: maxId, noMinSize: true });
      } else if (state === 'focus' && focusId) {
        panels.applyQuadRects(focusRects(focusId), {});
      }
    });
  }

  window.ClassroomQuadFocus = {
    init: function () { bind(); return this; },
    reset: reset,
    focus: focus,
    maximize: maximize,
    /** 供调试/诊断 */
    state: function () { return { state: state, focusId: focusId, maxId: maxId }; }
  };
})();
