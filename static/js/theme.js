/* ==========================================================================
   theme.js — темы оформления FORMYLA.

   • Светлая тема — основная.
   • Тёмная включается вручную: в профиле (карточка «Оформление») или в
     настройках. Никаких всплывающих предложений — только осознанный выбор.
   • Выбор запоминается в localStorage, поэтому сайт и приложение (PWA)
     открываются сразу в нужной теме, без «мигания».

   Ключи localStorage:
     formyla_theme — 'light' | 'dark' (что показывать)
   ========================================================================== */
(function () {
  'use strict';

  var THEME_KEY = 'formyla_theme';

  var root = document.documentElement;
  var metaThemeColor = document.querySelector('meta[name="theme-color"]');

  var COLORS = { light: '#f4f7fc', dark: '#0f172a' };

  function read(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function write(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) {}
  }

  function normalize(theme) {
    return theme === 'dark' ? 'dark' : 'light';
  }

  function current() {
    return normalize(root.getAttribute('data-theme'));
  }

  function apply(theme, opts) {
    theme = normalize(theme);
    opts = opts || {};
    root.setAttribute('data-theme', theme);
    if (metaThemeColor) metaThemeColor.setAttribute('content', COLORS[theme]);
    syncControls(theme);
    if (document.body) { observedRoot = document.body; }
    setTheme(theme);
    if (opts.persist !== false) write(THEME_KEY, theme);
    if (opts.announce !== false) {
      try {
        document.dispatchEvent(new CustomEvent('formyla:themechange', {
          detail: { theme: theme }
        }));
      } catch (e) {}
    }
  }

  /* Пользователь сам выбрал тему. */
  function setByUser(theme) {
    apply(theme);
    track('theme_set_manual', theme);
  }

  function syncControls(theme) {
    var buttons = document.querySelectorAll('[data-theme-set]');
    for (var i = 0; i < buttons.length; i++) {
      var btn = buttons[i];
      var isOn = btn.getAttribute('data-theme-set') === theme;
      btn.setAttribute('aria-pressed', isOn ? 'true' : 'false');
    }
    var status = document.querySelector('[data-theme-status]');
    if (status) {
      status.textContent = theme === 'dark'
        ? 'Сейчас включена тёмная тема.'
        : 'Сейчас включена светлая тема.';
    }
  }

  function track(event, value) {
    try {
      if (typeof window.plausible === 'function') {
        window.plausible(event, value ? { props: { theme: value } } : undefined);
      }
    } catch (e) {}
  }

  /* ── Правка инлайн-цветов ─────────────────────────────────────────────
     Часть страниц красит блоки прямо в разметке и в JS: `background:#0d1826`,
     `color:#eaf0fa`. В светлой теме такие места остаются тёмными. Здесь мы
     мягко переписываем только цветовые свойства у элементов со style="…",
     запоминая исходные значения, чтобы тёмная тема осталась прежней.
     ------------------------------------------------------------------ */

  var styleMemory = new WeakMap();   // element → { prop: { value, priority } }
  var observedRoot = null;
  var observer = null;
  var pendingScan = 0;
  var SKIP_SEL = '.katex, [data-theme-keep-colors]';

  function parseColor(value) {
    if (!value) return null;
    var m = value.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)\s*(?:[\/,]\s*([\d.]+)\s*)?\)$/i);
    if (m) {
      return { r: +m[1], g: +m[2], b: +m[3], a: m[4] === undefined ? 1 : +m[4] };
    }
    m = value.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
    if (m) {
      var h = m[1];
      if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
      return {
        r: parseInt(h.slice(0, 2), 16),
        g: parseInt(h.slice(2, 4), 16),
        b: parseInt(h.slice(4, 6), 16),
        a: 1
      };
    }
    return null;
  }

  function brightness(c) { return 0.299 * c.r + 0.587 * c.g + 0.114 * c.b; }
  function saturation(c) {
    var max = Math.max(c.r, c.g, c.b);
    var min = Math.min(c.r, c.g, c.b);
    return max === 0 ? 0 : (max - min) / max;
  }
  function rgba(c, alpha) {
    return 'rgba(' + Math.round(c.r) + ', ' + Math.round(c.g) + ', ' + Math.round(c.b) + ', ' + alpha.toFixed(2) + ')';
  }

  /* Тёмная плашка → светлая поверхность. */
  function toSurface(c) {
    var b = brightness(c), s = saturation(c);
    if (s > 0.5 && b > 45 && b < 110) return null;   // насыщенный тёмный акцент оставляем
    if (b >= 110) return null;                        // уже светлый фон
    var base = b < 45 ? { r: 255, g: 255, b: 255 } : { r: 246, g: 249, b: 254 };
    return c.a < 1 ? rgba(base, Math.max(c.a, 0.55)) : rgba(base, 1);
  }

  /* Светлый текст → тёмный; яркие акценты не трогаем. */
  function toInk(c) {
    var b = brightness(c), s = saturation(c);
    if (s > 0.32 && b > 90) return null;
    if (b < 120) return null;
    if (c.a < 1) return 'rgba(15, 23, 42, ' + Math.min(0.92, 0.45 + c.a * 0.45).toFixed(2) + ')';
    return b >= 225 ? 'var(--text-main, #0f172a)' : 'var(--text-soft, #334155)';
  }

  function toBorder(c) {
    if (saturation(c) > 0.5) return null;
    return brightness(c) >= 120 ? '#e4eaf4' : '#d7e0ee';
  }

  var STYLE_PROPS = [
    ['backgroundColor', 'background-color', toSurface],
    ['color', 'color', toInk],
    ['borderTopColor', 'border-top-color', toBorder],
    ['borderRightColor', 'border-right-color', toBorder],
    ['borderBottomColor', 'border-bottom-color', toBorder],
    ['borderLeftColor', 'border-left-color', toBorder]
  ];

  function fixElement(el) {
    if (!el || el.nodeType !== 1 || !el.style) return;
    if (el.closest && el.closest(SKIP_SEL)) return;
    var saved = styleMemory.get(el);
    if (!saved) { saved = {}; styleMemory.set(el, saved); }

    for (var i = 0; i < STYLE_PROPS.length; i++) {
      var camel = STYLE_PROPS[i][0], cssProp = STYLE_PROPS[i][1], mapper = STYLE_PROPS[i][2];
      var raw = el.style.getPropertyValue(cssProp);
      if (!raw) continue;
      var color = parseColor(raw);
      if (!color) continue;
      var next = mapper(color);
      if (!next || next === raw) continue;
      if (!saved[cssProp]) {
        saved[cssProp] = { value: raw, priority: el.style.getPropertyPriority(cssProp) };
      }
      el.style.setProperty(cssProp, next);
    }
  }

  function restoreElement(el) {
    var saved = styleMemory.get(el);
    if (!saved) return;
    for (var prop in saved) {
      if (!Object.prototype.hasOwnProperty.call(saved, prop)) continue;
      var rec = saved[prop];
      if (rec.value) el.style.setProperty(prop, rec.value, rec.priority || '');
      else el.style.removeProperty(prop);
    }
    styleMemory.delete(el);
  }

  function scan(rootEl) {
    if (!rootEl || rootEl.nodeType !== 1) return;
    fixElement(rootEl);
    var nodes = rootEl.querySelectorAll('[style]');
    for (var i = 0; i < nodes.length; i++) fixElement(nodes[i]);
  }

  function scanAsync() {
    if (pendingScan) return;
    pendingScan = window.requestAnimationFrame(function () {
      pendingScan = 0;
      if (current() === 'light') scan(document.body);
    });
  }

  function setTheme(theme) {
    var light = theme === 'light';
    if (light) {
      if (document.body) scan(document.body);
      if (!observer && observedRoot) {
        observer = new MutationObserver(function (records) {
          if (current() !== 'light') return;
          for (var i = 0; i < records.length; i++) {
            var rec = records[i];
            if (rec.type === 'attributes') { fixElement(rec.target); continue; }
            for (var j = 0; j < rec.addedNodes.length; j++) {
              if (rec.addedNodes[j].nodeType === 1) fixElement(rec.addedNodes[j]);
            }
          }
          scanAsync();
        });
        observer.observe(observedRoot, { childList: true, subtree: true, attributes: true, attributeFilter: ['style'] });
      }
    } else if (observer) {
      observer.disconnect();
      observer = null;
      var styled = document.querySelectorAll('[style]');
      for (var k = 0; k < styled.length; k++) restoreElement(styled[k]);
    }
  }

  /* ── Публичный API ─────────────────────────────────────────────────── */
  window.FormylaTheme = {
    get: current,
    set: apply,
    setByUser: setByUser
  };

  /* Кнопки-переключатели на страницах (профиль, настройки). */
  document.addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest && ev.target.closest('[data-theme-set]');
    if (!btn) return;
    ev.preventDefault();
    setByUser(btn.getAttribute('data-theme-set'));
  });

  /* Синхронизация между вкладками. */
  window.addEventListener('storage', function (ev) {
    if (ev.key === THEME_KEY && ev.newValue) apply(ev.newValue, { persist: false });
  });

  /* ── Старт ─────────────────────────────────────────────────────────── */
  function init() {
    apply(current(), { persist: false, announce: false });
    syncControls(current());
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
