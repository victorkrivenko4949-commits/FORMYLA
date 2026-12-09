/* ==========================================================================
   theme.js — темы оформления FORMYLA.

   • Светлая тема — основная.
   • Тёмная включается вручную: в профиле (карточка «Оформление») или из
     предложения, которое показывается на 1-м, 6-м, 11-м… заходе.
   • Выбор запоминается в localStorage, поэтому сайт и приложение (PWA)
     открываются сразу в нужной теме, без «мигания».

   Ключи localStorage:
     formyla_theme        — 'light' | 'dark' (что показывать)
     formyla_theme_choice — 'manual' (выбрал вручную) | 'declined' (не предлагать)
                            отсутствует — предложение ещё актуально
     formyla_visits       — счётчик заходов для расписания 1, 6, 11, …
   ========================================================================== */
(function () {
  'use strict';

  var THEME_KEY = 'formyla_theme';
  var CHOICE_KEY = 'formyla_theme_choice';
  var VISITS_KEY = 'formyla_visits';
  var SESSION_KEY = 'formyla_visit_counted';
  var OFFER_EVERY = 5;          // предлагаем на 1, 6, 11, 16…
  var OFFER_DELAY_MS = 2600;    // не перебиваем первую загрузку страницы

  var root = document.documentElement;
  var metaThemeColor = document.querySelector('meta[name="theme-color"]');

  var COLORS = { light: '#f4f7fc', dark: '#0f172a' };

  function read(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function write(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) {}
  }
  function drop(key) {
    try { window.localStorage.removeItem(key); } catch (e) {}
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

  /* Пользователь сам выбрал тему: больше не предлагаем. */
  function setByUser(theme) {
    write(CHOICE_KEY, 'manual');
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

  /* ── Счётчик заходов: один заход = одна сессия браузера ─────────────── */
  function countVisit() {
    var already = null;
    try { already = window.sessionStorage.getItem(SESSION_KEY); } catch (e) {}
    if (already) {
      var known = parseInt(read(VISITS_KEY) || '0', 10);
      return isNaN(known) ? 0 : known;
    }
    try { window.sessionStorage.setItem(SESSION_KEY, '1'); } catch (e) {}

    var visits = parseInt(read(VISITS_KEY) || '0', 10);
    if (isNaN(visits) || visits < 0) visits = 0;
    visits += 1;
    write(VISITS_KEY, String(visits));
    return visits;
  }

  function shouldOffer(visits) {
    if (!visits || visits < 1) return false;
    if ((visits - 1) % OFFER_EVERY !== 0) return false;   // 1, 6, 11, 16…
    if (current() === 'dark') return false;               // уже тёмная
    var choice = read(CHOICE_KEY);
    if (choice === 'manual' || choice === 'declined') return false;
    return true;
  }

  /* Не перекрываем чужие модалки, которые уже открыты и видны. */
  function isVisible(el) {
    if (!el) return false;
    if (el.getAttribute('aria-hidden') === 'true') return false;
    if (!el.getClientRects().length) return false;
    var cs = window.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    return parseFloat(cs.opacity || '1') > 0.05;
  }

  function somethingElseIsOpen() {
    var selectors = [
      '#paywallOverlay.active',
      '.progress-modal-overlay.active',
      '.modal-overlay.active',
      '.modal.active',
      '[role="dialog"][aria-modal="true"]'
    ];
    for (var i = 0; i < selectors.length; i++) {
      var found = document.querySelectorAll(selectors[i]);
      for (var j = 0; j < found.length; j++) {
        if (found[j].closest && found[j].closest('#themeOfferOverlay')) continue;
        if (isVisible(found[j])) return true;
      }
    }
    return false;
  }

  function buildOffer() {
    var overlay = document.createElement('div');
    overlay.className = 'theme-offer-overlay';
    overlay.id = 'themeOfferOverlay';
    overlay.innerHTML =
      '<div class="theme-offer" role="dialog" aria-modal="true" aria-labelledby="themeOfferTitle">' +
        '<div class="theme-offer__icon" aria-hidden="true">🌙</div>' +
        '<h2 class="theme-offer__title" id="themeOfferTitle">Включить тёмную тему?</h2>' +
        '<p class="theme-offer__text">Днём удобнее светлая, вечером — тёмная. ' +
          'Можно переключить в любой момент в профиле.</p>' +
        '<div class="theme-offer__preview" aria-hidden="true">' +
          '<div class="theme-offer__swatch theme-offer__swatch--light">Светлая</div>' +
          '<div class="theme-offer__swatch theme-offer__swatch--dark">Тёмная</div>' +
        '</div>' +
        '<div class="theme-offer__actions">' +
          '<button type="button" class="theme-offer__btn theme-offer__btn--primary" data-theme-offer="on">Включить тёмную</button>' +
          '<button type="button" class="theme-offer__btn theme-offer__btn--ghost" data-theme-offer="later">Не сейчас</button>' +
          '<button type="button" class="theme-offer__btn theme-offer__btn--link" data-theme-offer="never">Больше не предлагать</button>' +
        '</div>' +
      '</div>';

    overlay.addEventListener('click', function (ev) {
      var target = ev.target;
      var action = target && target.getAttribute && target.getAttribute('data-theme-offer');
      if (!action) {
        if (ev.target === overlay) closeOffer('later');
        return;
      }
      if (action === 'on') {
        write(CHOICE_KEY, 'manual');
        apply('dark');
        track('theme_offer_accepted');
        closeOffer('on');
      } else if (action === 'never') {
        write(CHOICE_KEY, 'declined');
        track('theme_offer_declined_forever');
        closeOffer('never');
      } else {
        closeOffer('later');
      }
    });

    document.body.appendChild(overlay);
    return overlay;
  }

  var offerTimer = null;

  function closeOffer(reason) {
    var overlay = document.getElementById('themeOfferOverlay');
    if (!overlay) return;
    overlay.classList.remove('is-open');
    window.setTimeout(function () {
      if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
    }, 220);
    document.removeEventListener('keydown', onOfferKeydown, true);
    if (reason === 'later') track('theme_offer_later');
  }

  function onOfferKeydown(ev) {
    if (ev.key === 'Escape') closeOffer('later');
  }

  function maybeOffer(visits) {
    if (!shouldOffer(visits)) return;
    offerTimer = window.setTimeout(function () {
      if (somethingElseIsOpen()) {
        // Кто-то уже показывает окно — не мешаем, попробуем при следующем заходе.
        return;
      }
      var overlay = buildOffer();
      overlay.classList.add('is-open');
      document.addEventListener('keydown', onOfferKeydown, true);
      track('theme_offer_shown');
    }, OFFER_DELAY_MS);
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
  var SKIP_SEL = '#themeOfferOverlay, .katex, [data-theme-keep-colors]';

  function parseColor(value) {
    if (!value) return null;
    var m = value.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)\s*(?:[,/]\s*([\d.]+)\s*)?\)$/i);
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
    setByUser: setByUser,
    resetOffer: function () { drop(CHOICE_KEY); },
    openOffer: function () {
      if (document.getElementById('themeOfferOverlay')) return;
      var overlay = buildOffer();
      overlay.classList.add('is-open');
      document.addEventListener('keydown', onOfferKeydown, true);
    }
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

    var visits = countVisit();
    // В iframe (доска, просмотрщики) предложение не показываем.
    var standalone = window.top === window.self;
    if (standalone) maybeOffer(visits);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
