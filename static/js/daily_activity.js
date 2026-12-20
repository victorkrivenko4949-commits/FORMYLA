// Dashboard controls. Observe only visible buttons, never task text or answers.
(function () {
  'use strict';
  const seen = new Set();
  let archiveShown = false;
  let archiveQueue = Promise.resolve();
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

  // Detailed observations use a separate authenticated endpoint. Never send
  // answers, rendered text or draft values. Reopening a panel is a new event.
  function record(event, fields, ordered = false) {
    const root = document.querySelector('[data-activity-csrf]');
    if (!root || !root.dataset.activityCsrf || document.visibilityState !== 'visible') return;
    const body = new URLSearchParams({event, csrf_token: root.dataset.activityCsrf, ...fields});
    const send = async () => {
      try {
        await fetch('/daily_tasks/activity', {
          method: 'POST', credentials: 'same-origin', keepalive: true, body
        });
      } catch (_) {}
    };
    // A quick tap can otherwise reach the server before the impression.
    // Order only events for this example. Never delay the exercise or its review.
    if (ordered) archiveQueue = archiveQueue.then(send);
    else send();
  }

  function archiveEvent(stage) {
    const button = document.getElementById('dt-archive-compare');
    if (button && button.dataset.ticket) {
      record('daily_example_' + stage + '_v1', {ticket: button.dataset.ticket}, true);
    }
  }

  function observeDetails() {
    document.addEventListener('toggle', event => {
      const panel = event.target;
      if (panel.tagName !== 'DETAILS' || !panel.open || !panel.getClientRects().length) return;
      if (panel.dataset.helpEvent) {
        record(panel.dataset.helpEvent, {
          source: panel.dataset.taskSource, task_id: panel.dataset.taskId
        });
      } else if (panel.parentElement?.id === 'dt-archive-example') {
        archiveEvent('open');
      }
    }, true);
    document.addEventListener('daily:archive-reviewed', event => {
      if (event.target.getClientRects().length) archiveEvent('review');
    });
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
    if (action === 'archive' && !archiveShown) {
      archiveEvent('shown');
      archiveShown = true;
    }
    if (emit(action, 'shown')) seen.add(action);
  }

  function observe() {
    observeDetails();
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
