(() => {
  if (window.__shot) return;

  const shotId = window.__SHOT_ID__ || 'E02_S01';
  const root = () => document.documentElement || document.body;

  function ensureStyle() {
    if (document.getElementById('__shot_style')) return;
    const style = document.createElement('style');
    style.id = '__shot_style';
    style.textContent = `
      html.__shot-noanim *:not(#__shot_cursor):not(.shot-ripple):not(#__shot_badge):not(.shot-pop):not(#__shot_mask) {
        animation: none !important;
        transition: none !important;
        scroll-behavior: auto !important;
      }
      #__shot_cursor {
        position: fixed;
        left: 0;
        top: 0;
        width: 22px;
        height: 22px;
        margin: -11px 0 0 -11px;
        border-radius: 50%;
        background: rgba(255, 72, 72, .92);
        border: 2px solid #fff;
        box-shadow: 0 0 8px rgba(0, 0, 0, .45);
        z-index: 2147483647;
        pointer-events: none;
        transform: translate(24px, 24px);
        transition: transform .12s linear !important;
      }
      #__shot_badge {
        position: fixed;
        right: 16px;
        bottom: 14px;
        padding: 5px 10px;
        border-radius: 6px;
        background: rgba(0, 0, 0, .62);
        color: #fff;
        font: 600 13px/1.2 "Microsoft YaHei", sans-serif;
        letter-spacing: .5px;
        z-index: 2147483646;
        pointer-events: none;
      }
      .shot-ripple {
        position: fixed;
        width: 10px;
        height: 10px;
        margin: -5px 0 0 -5px;
        border-radius: 50%;
        border: 2px solid rgba(255, 72, 72, .9);
        background: rgba(255, 72, 72, .18);
        z-index: 2147483645;
        pointer-events: none;
        animation: shotRipple .55s ease-out forwards !important;
      }
      @keyframes shotRipple {
        from { transform: scale(.5); opacity: 1; }
        to { transform: scale(5.5); opacity: 0; }
      }
      .shot-pop {
        position: fixed;
        z-index: 2147483644;
        background: #fff;
        border: 1px solid #c9ced6;
        border-radius: 8px;
        box-shadow: 0 10px 28px rgba(0, 0, 0, .18);
        overflow: hidden;
        font: 15px/1.5 "Microsoft YaHei", sans-serif;
        color: #1f2937;
      }
      .shot-pop .shot-item {
        padding: 9px 14px;
        white-space: nowrap;
      }
      .shot-pop .shot-item.active {
        background: #e8f0fe;
        color: #1a56db;
        font-weight: 600;
      }
      #__shot_mask {
        position: fixed;
        z-index: 2147483643;
        background: rgba(107, 114, 128, .14);
        border: 1px solid #b8bec8;
        border-radius: 4px;
        pointer-events: none;
        box-shadow: inset 0 0 0 1px rgba(255, 255, 255, .35);
      }
      #__shot_mask::after {
        content: "锁定";
        position: absolute;
        right: 6px;
        top: 50%;
        transform: translateY(-50%);
        font: 600 12px/1 "Microsoft YaHei", sans-serif;
        color: #6b7280;
        background: rgba(255, 255, 255, .92);
        padding: 2px 4px;
        border-radius: 3px;
      }
    `;
    root().appendChild(style);
    root().classList.add('__shot-noanim');
  }

  function ensureCursor() {
    let el = document.getElementById('__shot_cursor');
    if (el) return el;
    el = document.createElement('div');
    el.id = '__shot_cursor';
    root().appendChild(el);
    return el;
  }

  function ensureBadge() {
    let el = document.getElementById('__shot_badge');
    if (el) return el;
    el = document.createElement('div');
    el.id = '__shot_badge';
    el.textContent = shotId;
    root().appendChild(el);
    return el;
  }

  function ripple(x, y) {
    const el = document.createElement('div');
    el.className = 'shot-ripple';
    el.style.left = `${x}px`;
    el.style.top = `${y}px`;
    root().appendChild(el);
    setTimeout(() => el.remove(), 700);
  }

  function popupRect(sel) {
    const target = document.querySelector(sel);
    if (!target) return null;
    const r = target.getBoundingClientRect();
    return { left: r.left, top: r.top, bottom: r.bottom, width: r.width, height: r.height };
  }

  function showSelect(sel, items, selectedIndex) {
    ensureStyle();
    hideSelect();
    const rect = popupRect(sel);
    if (!rect) return false;
    const list = document.createElement('div');
    list.className = 'shot-pop';
    list.id = '__shot_select_pop';
    list.style.left = `${Math.round(rect.left)}px`;
    list.style.top = `${Math.round(rect.bottom + 4)}px`;
    list.style.minWidth = `${Math.max(220, Math.round(rect.width))}px`;
    items.forEach((text, index) => {
      const item = document.createElement('div');
      item.className = 'shot-item';
      item.textContent = text;
      list.appendChild(item);
    });
    root().appendChild(list);
    let cursor = 0;
    const nodes = Array.from(list.children);
    nodes[cursor].classList.add('active');
    const timer = setInterval(() => {
      nodes[cursor]?.classList.remove('active');
      cursor += 1;
      if (cursor >= nodes.length) {
        clearInterval(timer);
        nodes[Math.max(0, Math.min(selectedIndex, nodes.length - 1))]?.classList.add('active');
        return;
      }
      nodes[cursor].classList.add('active');
    }, 220);
    list.dataset.timer = String(timer);
    return true;
  }

  function highlightSelect(index) {
    const list = document.getElementById('__shot_select_pop');
    if (!list) return;
    Array.from(list.children).forEach((node, i) => {
      node.classList.toggle('active', i === index);
    });
  }

  function hideSelect() {
    const list = document.getElementById('__shot_select_pop');
    if (!list) return;
    if (list.dataset.timer) clearInterval(Number(list.dataset.timer));
    list.remove();
  }

  function markReadonly(sel) {
    ensureStyle();
    hideMask();
    const rect = popupRect(sel);
    if (!rect) return false;
    const mask = document.createElement('div');
    mask.id = '__shot_mask';
    mask.style.left = `${Math.round(rect.left)}px`;
    mask.style.top = `${Math.round(rect.top)}px`;
    mask.style.width = `${Math.round(rect.width)}px`;
    mask.style.height = `${Math.round(rect.height)}px`;
    root().appendChild(mask);
    return true;
  }

  function hideMask() {
    const mask = document.getElementById('__shot_mask');
    if (mask) mask.remove();
  }

  function moveTo(x, y) {
    const cursor = ensureCursor();
    cursor.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
  }

  function init() {
    ensureStyle();
    ensureCursor();
    ensureBadge();
    document.addEventListener('mousemove', (event) => {
      moveTo(event.clientX, event.clientY);
    }, true);
    document.addEventListener('mousedown', (event) => {
      ripple(event.clientX, event.clientY);
      moveTo(event.clientX, event.clientY);
    }, true);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  window.__shot = {
    setShot(id) {
      const badge = ensureBadge();
      badge.textContent = id;
    },
    moveTo,
    ripple,
    showSelect,
    highlightSelect,
    hideSelect,
    markReadonly,
    hideMask,
  };
})();