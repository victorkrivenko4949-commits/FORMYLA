/* ADMIN_NOTICES_V2 — простая карточка-уведомление в правом верхнем углу, один раз на пользователя.
   Сервер: GET /api/admin-notices/pending, POST /api/admin-notices/seen {id}. */
(function () {
  if (window.__ftAdminNoticesInit) return;
  window.__ftAdminNoticesInit = true;

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function markSeen(id) {
    if (!id) return Promise.resolve(); // предпросмотр в админке
    try {
      return fetch('/api/admin-notices/seen', {
        method: 'POST', credentials: 'same-origin', keepalive: true,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: id })
      });
    } catch (e) { return Promise.resolve(); }
  }

  function injectCss() {
    if (document.getElementById('ft-notice-css')) return;
    var st = document.createElement('style');
    st.id = 'ft-notice-css';
    st.textContent =
      '#ft-notice{position:fixed;top:84px;right:18px;z-index:30500;width:340px;max-width:calc(100vw - 24px);' +
      'background:var(--card,#141a2e);color:var(--text,#e2e8f0);border:1px solid rgba(255,255,255,.12);border-radius:14px;' +
      'box-shadow:0 14px 40px rgba(0,0,0,.45);padding:14px 14px 12px;font-size:14px;line-height:1.45;' +
      'transform:translateY(-8px);opacity:0;transition:transform .25s ease,opacity .25s ease}' +
      '#ft-notice.is-in{transform:none;opacity:1}' +
      '#ft-notice .ft-n-head{display:flex;align-items:center;gap:10px;margin-bottom:6px}' +
      '#ft-notice .ft-n-ico{width:34px;height:34px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:17px;flex:none}' +
      '#ft-notice .ft-n-ico.support{background:rgba(168,85,247,.18)}' +
      '#ft-notice .ft-n-ico.curator{background:rgba(76,125,255,.18)}' +
      '#ft-notice .ft-n-from{font-weight:700;font-size:13px}' +
      '#ft-notice .ft-n-sub{font-size:11px;color:rgba(255,255,255,.45)}' +
      '#ft-notice .ft-n-x{margin-left:auto;background:none;border:0;color:rgba(255,255,255,.45);font-size:18px;line-height:1;cursor:pointer;padding:2px 4px}' +
      '#ft-notice .ft-n-body{white-space:pre-wrap;color:var(--text,#e2e8f0);margin:2px 0 10px}' +
      '#ft-notice .ft-n-link{display:block;width:100%;padding:11px 0;margin:2px 0 6px;border:0;border-radius:10px;font-weight:800;cursor:pointer;text-decoration:none;text-align:center;font-size:14px;background:linear-gradient(135deg,#38bdf8,#8b5cf6);color:#fff}' +
      '#ft-notice .ft-n-link:hover{filter:brightness(1.1)}' +
      '#ft-notice.ft-n-premium{border-color:rgba(139,92,246,.7);box-shadow:0 14px 46px rgba(139,92,246,.35)}' +
      '#ft-notice .ft-n-ok{display:block;width:100%;padding:9px 0;border:0;border-radius:9px;font-weight:700;cursor:pointer;' +
      'background:rgba(255,255,255,.08);color:#e2e8f0}' +
      '#ft-notice .ft-n-ok:hover{background:rgba(255,255,255,.14)}' +
      '@media (max-width:640px){#ft-notice{top:auto;bottom:76px;left:12px;right:12px;width:auto}}';
    document.head.appendChild(st);
  }

  // Крупный анонс: нажать можно на кнопку или на любое место карточки.
  function injectPromoCss() {
    if (document.getElementById('ft-promo-css')) return;
    var st = document.createElement('style');
    st.id = 'ft-promo-css';
    st.textContent =
      '#ft-promo{position:fixed;inset:0;z-index:30500;display:flex;align-items:center;justify-content:center;padding:16px;' +
      'background:rgba(4,8,20,.72);opacity:0;transition:opacity .25s ease}' +
      '#ft-promo.is-in{opacity:1}' +
      '#ft-promo .ft-p-card{position:relative;box-sizing:border-box;width:100%;max-width:440px;max-height:calc(100vh - 32px);overflow:auto;' +
      'padding:40px 28px 28px;text-align:center;border-radius:24px;border:1px solid rgba(143,227,255,.35);' +
      'background:radial-gradient(circle at 50% 0,#23356b 0,#101a36 55%,#0b1226 100%);color:#f1f5f9;' +
      'box-shadow:0 24px 80px rgba(0,0,0,.6);transform:translateY(24px) scale(.95);transition:transform .35s cubic-bezier(.2,1.3,.4,1)}' +
      '#ft-promo.is-in .ft-p-card{transform:none}' +
      '#ft-promo .ft-p-card.has-link{cursor:pointer}' +
      '#ft-promo .ft-p-title{margin:0 0 12px;padding:0;font-size:28px;line-height:1.2;font-weight:800;color:#fff;text-wrap:balance}' +
      '#ft-promo .ft-p-body{margin:0 0 24px;font-size:16px;line-height:1.5;color:#cbd5e1;white-space:pre-wrap}' +
      '#ft-promo .ft-p-btn{position:relative;overflow:hidden;display:flex;align-items:center;justify-content:center;gap:12px;box-sizing:border-box;' +
      'width:100%;min-height:64px;padding:16px 20px;border:0;border-radius:18px;font:inherit;font-size:20px;font-weight:800;text-decoration:none;cursor:pointer;' +
      'color:#1a1205;background:linear-gradient(135deg,#ffe08a,#ffb52e);box-shadow:0 6px 0 #b87408,0 14px 34px rgba(255,181,46,.45);' +
      'transition:transform .12s ease,box-shadow .12s ease;animation:ft-p-pulse 1.8s ease-in-out infinite}' +
      '#ft-promo .ft-p-btn::after{content:"";position:absolute;top:0;bottom:0;left:-60%;width:40%;transform:skewX(-20deg);' +
      'background:linear-gradient(90deg,transparent,rgba(255,255,255,.65),transparent);animation:ft-p-shine 2.8s ease-in-out infinite}' +
      '#ft-promo .ft-p-btn svg{flex:none;transition:transform .15s ease}' +
      '#ft-promo .ft-p-card:hover .ft-p-btn svg{transform:translateX(6px)}' +
      '#ft-promo .ft-p-btn:active{transform:translateY(5px);box-shadow:0 1px 0 #b87408;animation:none}' +
      '#ft-promo button:focus-visible,#ft-promo a:focus-visible{outline:3px solid #8fe3ff;outline-offset:3px}' +
      '#ft-promo .ft-p-x{position:absolute;top:8px;right:8px;width:44px;height:44px;padding:0;border:0;border-radius:50%;background:none;' +
      'color:#cbd5e1;font-size:26px;line-height:1;cursor:pointer}' +
      '@keyframes ft-p-pulse{50%{transform:scale(1.03);box-shadow:0 6px 0 #b87408,0 16px 48px rgba(255,181,46,.75)}}' +
      '@keyframes ft-p-shine{0%,55%{left:-60%}100%{left:130%}}' +
      '@media (max-width:480px){#ft-promo .ft-p-card{padding:40px 20px 24px}#ft-promo .ft-p-title{font-size:25px}}' +
      '@media (prefers-reduced-motion:reduce){#ft-promo,#ft-promo *,#ft-promo .ft-p-btn::after{animation:none!important;transition:none!important}}';
    document.head.appendChild(st);
  }

  function showPromo(n) {
    if (document.getElementById('ft-promo')) return;
    injectPromoCss();
    var lines = String(n.body || '').trim().split(/\r?\n/);
    var title = lines.shift();
    var body = lines.join('\n').trim();
    var arrow = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
    var box = document.createElement('div');
    box.id = 'ft-promo';
    box.innerHTML =
      '<div class="ft-p-card' + (n.link_url ? ' has-link' : '') + '" role="dialog" aria-modal="true" aria-labelledby="ft-p-title">' +
        '<div class="ft-p-title" id="ft-p-title">' + esc(title) + '</div>' +
        (body ? '<div class="ft-p-body">' + esc(body) + '</div>' : '') +
        (n.link_url
          ? '<a class="ft-p-btn" href="' + esc(n.link_url) + '"><span>' + esc(n.link_text || 'Открыть') + '</span>' + arrow + '</a>'
          : '<button type="button" class="ft-p-btn">Понятно</button>') +
        '<button type="button" class="ft-p-x" aria-label="Закрыть">×</button>' +
      '</div>';
    var before = document.activeElement;
    document.body.appendChild(box);
    var card = box.querySelector('.ft-p-card');
    var btn = box.querySelector('.ft-p-btn');
    var x = box.querySelector('.ft-p-x');
    requestAnimationFrame(function () { box.classList.add('is-in'); });
    btn.focus({ preventScroll: true });

    function onKey(e) {
      if (e.key === 'Escape') close();
      else if (e.key === 'Tab') {
        e.preventDefault();
        (document.activeElement === btn ? x : btn).focus();
      }
    }
    function close() {
      document.removeEventListener('keydown', onKey);
      markSeen(n.id).catch(function () {});
      box.classList.remove('is-in');
      setTimeout(function () { box.remove(); }, 250);
      if (before && before.focus) before.focus({ preventScroll: true });
    }
    document.addEventListener('keydown', onKey);
    x.addEventListener('click', function (e) { e.stopPropagation(); close(); });
    box.addEventListener('click', function (e) { if (e.target === box) close(); });
    if (n.link_url) {
      btn.addEventListener('click', function (e) { e.stopPropagation(); markSeen(n.id).catch(function () {}); });
      card.addEventListener('click', function () { btn.click(); });
    } else {
      btn.addEventListener('click', close);
    }
  }

  function show(n) {
    if (n.sender === 'promo') { showPromo(n); return; }
    if (document.getElementById('ft-notice')) return;
    injectCss();
    var isCurator = n.sender === 'curator';
    // NOTICE_PREMIUM_V1: анонс со словом «Premium» получает премиальный акцент
    var isPremium = /premium/i.test(String(n.body || ''));
    var box = document.createElement('div');
    box.id = 'ft-notice';
    if (isPremium) box.className = 'ft-n-premium';
    box.setAttribute('role', 'status');
    var linkHtml = '';
    if (n.link_url) {
      linkHtml = '<a class="ft-n-link" href="' + esc(n.link_url) + '">' +
                esc(n.link_text || 'Открыть') + '</a>';
    }
    box.innerHTML =
      '<div class="ft-n-head">' +
        '<div class="ft-n-ico ' + (isCurator ? 'curator' : 'support') + '">' + (isCurator ? '\uD83C\uDF93' : '\uD83D\uDCAC') + '</div>' +
        '<div><div class="ft-n-from">' + esc(n.sender_label || (isCurator ? 'Куратор' : 'Поддержка')) + '</div>' +
        '<div class="ft-n-sub">FORMYLA.net</div></div>' +
        '<button type="button" class="ft-n-x" aria-label="Закрыть">×</button>' +
      '</div>' +
      '<div class="ft-n-body">' + esc(n.body) + '</div>' +
      linkHtml +
      '<button type="button" class="ft-n-ok">Ок</button>';
    document.body.appendChild(box);
    requestAnimationFrame(function () { box.classList.add('is-in'); });
    // Клик по кнопке-ссылке тоже отмечает уведомление увиденным
    var linkEl = box.querySelector('.ft-n-link');
    if (linkEl) linkEl.addEventListener('click', function () { markSeen(n.id); });
    function close() {
      box.classList.remove('is-in');
      markSeen(n.id).catch(function () {}).then(function () {
        setTimeout(function () { if (box.parentNode) box.parentNode.removeChild(box); }, 250);
      });
    }
    box.querySelector('.ft-n-ok').addEventListener('click', close);
    box.querySelector('.ft-n-x').addEventListener('click', close);
  }

  function run() {
    fetch('/api/admin-notices/pending', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.pending && d.notice) show(d.notice); })
      .catch(function () {});
  }

  window.ftPreviewNotice = show;
  if (window.__ftNoticePreviewOnly) return;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { setTimeout(run, 1000); });
  } else {
    setTimeout(run, 1000);
  }
})();
