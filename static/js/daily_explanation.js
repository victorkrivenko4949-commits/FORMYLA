// Shared by the daily review dialog and the first-week logic card.
(function () {
  'use strict';
  const requests = new Map();

  async function load(url, csrf) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 55000);
    try {
      const response = await fetch(url, {
        method: 'POST', credentials: 'same-origin', signal: controller.signal,
        headers: {'Accept': 'application/json', 'X-CSRF-Token': csrf}
      });
      if (response.redirected) return {message: 'Обнови страницу и войди в аккаунт.', retry: false};
      const data = await response.json().catch(() => null);
      if (response.status === 401) return {message: 'Войди в аккаунт и открой разбор снова.', retry: false};
      if (!data) return {message: 'Сервер не прислал объяснение. Попробуй ещё раз.'};
      if (!response.ok) return {message: data.message, retry: response.status >= 500 || response.status === 429};
      const e = data.explanation;
      if (!e || !Array.isArray(e.steps) || !e.steps.length ||
          ![e.idea, ...e.steps, e.check].every(s => typeof s === 'string' && s.trim())) {
        return {message: 'Пришёл неполный разбор. Попробуй ещё раз.'};
      }
      return data;
    } finally {
      clearTimeout(timer);
    }
  }

  function render(panel, explanation) {
    // No model-generated markup. KaTeX operates on plain text nodes.
    const idea = document.createElement('p');
    const steps = document.createElement('ol');
    const check = document.createElement('p');
    const label = document.createElement('strong');
    label.textContent = 'Главная идея';
    idea.append(label, explanation.idea);
    for (const step of explanation.steps) {
      const li = document.createElement('li');
      li.textContent = step;
      steps.append(li);
    }
    const conclusion = document.createElement('strong');
    conclusion.textContent = 'Итог';
    check.append(conclusion, explanation.check);
    panel.replaceChildren(idea, steps, check);
    try { if (window.reRenderMath) window.reRenderMath(panel); }
    catch (_) { /* The text is still readable without math typesetting. */ }
  }

  window.dtAddExplanation = function (actions, source, id, csrf, insightId) {
    if (!actions || !csrf) return;
    const practice = source === 'insight' && Number.isInteger(insightId) && insightId > 0;
    if (!practice && !['set', 'bank'].includes(source)) return;
    const url = practice ? '/api/insights/' + insightId + '/practice/' + id + '/explain'
                         : '/daily_tasks/' + id + '/explain?source=' + source;
    const panel = document.createElement('div');
    panel.id = 'dt-explanation-' + source + '-' + id;
    panel.className = 'dt-explanation';
    panel.hidden = true;
    panel.setAttribute('role', 'status');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'dt-explain';
    button.setAttribute('aria-controls', panel.id);
    button.setAttribute('aria-expanded', 'false');
    const icon = document.createElement('span');
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = '💡';
    const label = document.createElement('span');
    label.textContent = 'Объяснить проще';
    button.append(icon, label);
    actions.append(button);
    actions.after(panel);

    let ready = false;
    button.addEventListener('click', async () => {
      if (ready) {
        panel.hidden = !panel.hidden;
        button.setAttribute('aria-expanded', String(!panel.hidden));
        label.textContent = panel.hidden ? 'Объяснить проще' : 'Скрыть объяснение';
        return;
      }
      if (button.disabled) return;
      button.disabled = true;
      panel.setAttribute('aria-busy', 'true');
      label.textContent = 'Готовлю объяснение…';
      button.setAttribute('aria-expanded', 'true');
      panel.hidden = false;
      panel.textContent = 'Разбираю решение по шагам…';
      panel.scrollIntoView({block: 'nearest'});
      // Reopening a card joins its pending request or uses the completed one.
      // A late response can only write to its own panel, never the next card.
      if (!requests.has(url)) {
        const request = load(url, csrf).catch(err => ({
          message: err.name === 'AbortError' ? 'Ответ занял слишком много времени. Попробуй ещё раз.' : ''
        })).then(data => {
          if (!data.explanation) requests.delete(url);
          return data;
        });
        requests.set(url, request);
      }
      const data = await requests.get(url);
      if (!panel.isConnected) return;
      panel.removeAttribute('aria-busy');
      button.disabled = false;
      if (data.explanation) {
        ready = true;
        label.textContent = 'Скрыть объяснение';
        render(panel, data.explanation);
      } else {
        label.textContent = data.retry === false ? 'Объяснить проще' : 'Попробовать ещё раз';
        panel.textContent = data.message || 'Не удалось загрузить объяснение. Проверь соединение и попробуй снова.';
      }
    });
  };

  const logic = document.querySelector('[data-logic-review]');
  if (logic) window.dtAddExplanation(logic, 'set', logic.dataset.logicReview, logic.dataset.csrf);
})();
