// Dashboard controls. Observe only visible buttons, never task text or answers.
(function () {
  'use strict';
  if (!('IntersectionObserver' in window)) return;
  const seen = new Set();
  const opened = new Set();

  function emit(action, type) {
    if (!action || typeof window.track !== 'function') return false;
    try {
      window.track('daily_' + action + '_v1_' + type);
      return true;
    } catch (_) {
      return false;
    }
  }

  function show(el) {
    const action = el.dataset.dailyAction;
    if (!action || document.visibilityState !== 'visible' || seen.has(action)) return;
    const rect = el.getBoundingClientRect();
    const width = Math.min(innerWidth, rect.right) - Math.max(0, rect.left);
    const height = Math.min(innerHeight, rect.bottom) - Math.max(0, rect.top);
    if (width <= 0 || height <= 0 || width * height < rect.width * rect.height * 0.5) return;
    const modal = document.getElementById('dt-modal');
    if (modal && modal.getClientRects().length) return;
    if (emit(action, 'shown')) seen.add(action);
  }

  function observe() {
    const controls = Array.from(document.querySelectorAll('[data-daily-action]'));
    if (!controls.length) return;
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting && entry.intersectionRatio >= 0.5) show(entry.target);
      });
    }, {threshold: 0.5});
    controls.forEach(el => {
      observer.observe(el);
      el.addEventListener('click', () => {
        const action = el.dataset.dailyAction;
        if (el.tagName === 'SUMMARY' && el.parentElement.open) return;
        show(el);
        if (seen.has(action) && !opened.has(action) && emit(action, 'open')) opened.add(action);
      }, true);
    });
    function update() { controls.forEach(show); }
    document.addEventListener('visibilitychange', update);
    document.addEventListener('daily:modal-closed', update);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', observe);
  else observe();
})();
