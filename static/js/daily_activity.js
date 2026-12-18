// Dashboard controls. Observe only visible buttons, never task text or answers.
(function () {
  'use strict';
  const seen = new Set();
  const opened = new Set();

  function emit(action, type) {
    if (!action || typeof window.track !== 'function') return false;
    try {
      const name = 'daily_' + action + '_v1_' + type;
      if (type === 'open') window.track(name, {after_view: true});
      else window.track(name);
      return true;
    } catch (_) {
      return false;
    }
  }

  function show(el, activated) {
    const action = el.dataset.dailyAction;
    if (!action || document.visibilityState !== 'visible' || seen.has(action)) return;
    const rect = el.getBoundingClientRect();
    const width = Math.min(innerWidth, rect.right) - Math.max(0, rect.left);
    const height = Math.min(innerHeight, rect.bottom) - Math.max(0, rect.top);
    if (width <= 0 || height <= 0 || (!activated && width * height < rect.width * rect.height * 0.5)) return;
    const modal = document.getElementById('dt-modal');
    if (modal && modal.getClientRects().length) return;
    if (emit(action, 'shown')) seen.add(action);
  }

  function observe() {
    const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting && entry.intersectionRatio >= 0.5) show(entry.target);
      });
    }, {threshold: 0.5}) : null;
    const controls = () => document.querySelectorAll('[data-daily-action]');
    function update() { controls().forEach(el => show(el)); }
    function refresh() {
      if (observer) {
        observer.disconnect();
        controls().forEach(el => observer.observe(el));
      } else {
        update();
      }
    }
    document.addEventListener('click', event => {
      const el = event.target.closest('[data-daily-action]');
      if (!el || document.visibilityState !== 'visible') return;
      if (el.tagName === 'SUMMARY' && el.parentElement.open) return;
      const action = el.dataset.dailyAction;
      show(el, true);
      if (seen.has(action) && !opened.has(action) && emit(action, 'open')) opened.add(action);
    }, true);
    document.addEventListener('daily:grid-ready', refresh);
    if (!observer) {
      window.addEventListener('scroll', update, {passive: true});
      window.addEventListener('resize', update);
    }
    refresh();
    document.addEventListener('visibilitychange', update);
    document.addEventListener('daily:modal-closed', update);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', observe);
  else observe();
})();
