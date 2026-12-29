(() => {
  'use strict';
  const root = document.getElementById('insights');
  const list = root.querySelector('#insList');
  const notice = root.querySelector('#insNotice');
  const empty = root.querySelector('#insEmpty');
  const status = root.querySelector('#fStatus');
  const type = root.querySelector('#fType');
  const drafts = new Map();
  let version = 0;

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }
  function button(label, click) {
    const b = node('button', 'ins-btn', label);
    b.type = 'button';
    b.addEventListener('click', click);
    return b;
  }
  function math(el) {
    try { window.reRenderMath?.(el); } catch (_) { /* Keep plain text. */ }
  }
  function block(title, text) {
    const box = node('div', 'ins-block');
    box.append(node('b', '', title), node('p', '', text));
    return box;
  }
  function feedback(el, text, color = '') {
    el.className = 'ins-feedback ' + color;
    el.textContent = text;
  }
  async function api(path, body) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 20000);
    try {
      const options = {cache:'no-store', signal:controller.signal, headers:{Accept:'application/json'}};
      if (body) {
        options.method = 'POST';
        options.headers['Content-Type'] = 'application/json';
        options.headers['X-CSRF-Token'] = root.dataset.token;
        options.body = JSON.stringify(body);
      }
      const response = await fetch('/api/insights' + path, options);
      if (response.redirected || response.status === 401) throw Error('Войди в аккаунт и обнови страницу.');
      const data = await response.json().catch(() => null);
      if (!response.ok || !data) throw Error(data?.message || 'Не удалось загрузить данные. Попробуй ещё раз.');
      return data;
    } catch (e) {
      if (e.name === 'AbortError') throw Error('Сервер долго не отвечает. Попробуй ещё раз.');
      if (e instanceof TypeError) throw Error('Проверь соединение с интернетом и повтори запрос.');
      throw e;
    } finally { clearTimeout(timer); }
  }
  function disclosure(actions, target, id, label, hide, build) {
    const panel = node('div', 'ins-help');
    panel.id = id;
    panel.hidden = true;
    const b = button(label, () => {
      panel.hidden = !panel.hidden;
      b.setAttribute('aria-expanded', String(!panel.hidden));
      b.textContent = panel.hidden ? label : hide;
      if (!panel.hidden && !panel.childElementCount) {
        build(panel);
        math(panel);
      }
    });
    b.setAttribute('aria-expanded', 'false');
    b.setAttribute('aria-controls', id);
    actions.append(b);
    target.append(panel);
  }
  function practice(d, p, index, update) {
    const box = node('section', 'ins-practice');
    const step = node('div', 'ins-step');
    function caption() {
      step.textContent = 'Задача ' + (index + 1) + ' · уровень ' + p.difficulty +
        (p.solved ? ' · Решена верно ✓' : p.attempted ? ' · Можно повторить' : '');
      step.classList.toggle('ins-good', p.solved);
    }
    caption();
    box.append(step, node('p', 'task-text', p.statement));
    const fb = node('div', 'ins-feedback');
    fb.setAttribute('role', 'status');
    const actions = node('div', 'ins-actions');
    const help = node('div');
    if (p.why_this_task?.trim()) {
      const purpose = node('details');
      purpose.append(node('summary', 'ins-sub', 'Что тренируем'), node('p', '', p.why_this_task));
      box.insertBefore(purpose, step.nextSibling);
    }
    disclosure(actions, help, 'hint-' + p.id, 'Подсказка', 'Скрыть подсказку', panel => {
      const tip = p.hint?.trim() || d.canonical_fact?.trim() || d.better_way?.trim();
      panel.append(block(p.hint?.trim() ? 'Первый шаг' : 'Вспомни приём из карточки',
        tip || 'Выпиши известные величины и то, что нужно найти. Какое условие связывает их между собой?'));
      if (!p.hint?.trim() && tip) panel.append(node('p', '', 'Где в этой задаче можно применить этот приём?'));
    });
    let reviewReady = false;
    function review() {
      if (reviewReady || (!p.attempted && p.can_check)) return;
      reviewReady = true;
      if (String(p.answer ?? '').trim() || p.solution_sketch?.trim()) {
        disclosure(actions, help, 'review-' + p.id, 'Показать разбор', 'Скрыть разбор', panel => {
          if (p.solution_sketch) panel.append(block('Ход решения', p.solution_sketch));
          if (String(p.answer ?? '').trim()) {
            let answer = String(p.answer);
            if (/\\[a-zA-Z]+/.test(answer) && !/\$|\\[([]/.test(answer)) answer = '$' + answer + '$';
            panel.append(block('Ответ', answer));
          }
        });
      }
      if (p.solution_sketch?.trim() && window.dtAddExplanation) {
        const simple = node('div', 'dt-review-actions');
        box.append(simple);
        window.dtAddExplanation(simple, 'insight', p.id, root.dataset.token, d.id);
      }
    }
    if (p.can_check) {
      const form = node('form', 'ins-form');
      const input = node('input', 'ins-answer-input');
      input.type = 'text';
      input.placeholder = 'Введи ответ';
      input.setAttribute('aria-label', 'Ответ на задачу ' + (index + 1));
      input.maxLength = 1000;
      input.value = drafts.get(p.id) || '';
      input.oninput = () => {
        drafts.set(p.id, input.value);
        feedback(fb, '');
      };
      const submit = node('button', 'ins-btn primary', 'Проверить');
      submit.type = 'submit';
      form.append(input, submit);
      box.append(form);
      form.onsubmit = async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const answer = input.value.trim();
        if (!answer) {
          feedback(fb, 'Сначала введи ответ.', 'ins-error');
          input.focus();
          return;
        }
        submit.disabled = input.readOnly = true;
        feedback(fb, 'Проверяю…');
        try {
          const r = await api('/' + d.id + '/practice/' + p.id + '/answer', {answer});
          if (typeof r.correct !== 'boolean') throw Error('Не удалось проверить ответ. Попробуй ещё раз.');
          p.attempted = true;
          p.solved = p.solved || r.correct;
          p.answer = r.correct_answer;
          p.solution_sketch = r.solution_sketch;
          if (r.correct) drafts.delete(p.id);
          caption();
          update(r);
          review();
          feedback(fb, r.correct ? 'Верно!' + (r.xp_gained ? ' +' + r.xp_gained + ' XP' : '') +
            (r.status === 'mastered' ? ' Неточность отработана.' : '') :
            'Пока неверно. Попробуй ещё раз или открой разбор.', r.correct ? 'ins-good' : 'ins-error');
        } catch (e) { feedback(fb, e.message, 'ins-error'); }
        finally { submit.disabled = input.readOnly = false; }
      };
    } else feedback(fb, p.solution_sketch?.trim() ? 'Самопроверка. Сравни своё решение с разбором.' :
      'Автопроверки и разбора пока нет. Можно открыть подсказку или выбрать другую задачу.');
    box.append(fb, actions, help);
    review();
    return box;
  }

  function card(item) {
    const el = node('details', 'ins-card');
    const summary = node('summary');
    const meta = node('span', 'ins-meta');
    const progress = node('span', 'ins-progress');
    const state = node('span');
    const option = (filter, value) => Array.from(filter.options).find(o => o.value === value)?.textContent;
    function update(data) {
      progress.textContent = 'Решено ' + data.progress_done + ' из ' + data.progress_total;
      state.textContent = ({active:'К отработке', in_progress:'В работе', mastered:'Отработано',
        dismissed:'Отклонено'})[data.status] || '';
    }
    update(item);
    meta.append(progress, state, node('span', '', option(type, item.type) || 'Неточность'));
    if (item.occurrences > 1) meta.append(node('span', '', 'Повторений: ' + item.occurrences));
    summary.append(node('span', 'ins-card-head', item.title), meta);
    const body = node('div', 'ins-detail');
    el.append(summary, body);
    let loaded = false;
    async function open() {
      loaded = true;
      body.textContent = 'Загружаю задачи…';
      try {
        const d = await api('/' + item.id);
        if (!Array.isArray(d.practice)) throw Error('Карточка не загрузилась.');
        update(d);
        body.replaceChildren();
        for (const [label, value] of [['Где возникла трудность', d.what_went_wrong],
          ['Как действовать', d.better_way], ['Что запомнить', d.canonical_fact],
          ['Оценка потерянного времени', d.time_lost_estimate_min && d.time_lost_estimate_min + ' мин']]) {
          if (value) body.append(block(label, value));
        }
        body.append(node('h2', '', 'Задачи на отработку'));
        const tasks = node('div');
        const known = new Set();
        function appendTasks(data) {
          for (const p of data.practice) {
            if (known.has(p.id)) continue;
            tasks.append(practice(data, p, known.size, update));
            known.add(p.id);
          }
        }
        appendTasks(d);
        const controls = node('div', 'ins-actions');
        const message = node('div', 'ins-feedback');
        message.setAttribute('role', 'status');
        const pending = result => ['queued', 'processing'].includes(result);
        let waiting = pending(d.regeneration);
        const more = button('Ещё задачи', async () => {
          if (more.disabled) return;
          more.disabled = true;
          feedback(message, waiting ? 'Проверяю готовность…' : 'Отправляю запрос…');
          try {
            if (!waiting) {
              const result = await api('/' + d.id + '/practice/regenerate', {});
              waiting = pending(result.status);
              if (waiting) feedback(message, 'Задачи в очереди. Можно продолжать тренировку и проверить готовность позже.');
            } else {
              const fresh = await api('/' + d.id);
              waiting = pending(fresh.regeneration);
              if (waiting) feedback(message, 'Подбор ещё идёт. Проверь позже.');
              else {
                const count = known.size;
                appendTasks(fresh);
                update(fresh);
                math(tasks);
                feedback(message, known.size > count ? 'Добавлено задач: ' + (known.size - count) + '.' :
                  'Новых задач пока нет. Попробуй запросить их позже.');
              }
            }
          } catch (e) { feedback(message, e.message, 'ins-error'); }
          finally {
            more.textContent = waiting ? 'Проверить готовность' : 'Ещё задачи';
            more.disabled = false;
          }
        });
        if (['skipped','failed'].includes(d.regeneration)) {
          feedback(message, 'Подбор не дал новых задач. Можно повторить запрос.');
        } else if (waiting) {
          more.textContent = 'Проверить готовность';
          feedback(message, 'Новые задачи в очереди.');
        } else if (!known.size) feedback(message, 'В карточке пока нет задач. Запроси подбор ниже.');
        controls.append(more);
        if (d.status !== 'dismissed') {
          for (const [label, reason] of [['Это была описка','slip'], ['Это не моя ошибка','not_mine']]) {
            controls.append(button(label, async () => {
              if (!confirm('Пометить карточку как отклонённую? Она останется в фильтре «Отклонённые».')) return;
              controls.querySelectorAll('button').forEach(b => b.disabled = true);
              try {
                await api('/' + d.id + '/dismiss', {reason});
                controls.replaceChildren(more);
                state.textContent = 'Отклонено';
                feedback(message, 'Карточка отклонена.');
                if (status.value && status.value !== 'dismissed') load();
              } catch (e) { feedback(message, e.message, 'ins-error'); }
              finally { controls.querySelectorAll('button').forEach(b => b.disabled = false); }
            }));
          }
        }
        body.append(tasks, message, controls);
        math(body);
      } catch (e) {
        body.replaceChildren(node('p', 'ins-error', e.message), button('Повторить загрузку', open));
      }
    }
    el.ontoggle = () => { if (el.open && !loaded) open(); };
    return el;
  }

  async function load() {
    const current = ++version;
    const query = new URLSearchParams();
    if (status.value) query.set('status', status.value);
    if (type.value) query.set('type', type.value);
    list.replaceChildren();
    empty.hidden = true;
    notice.textContent = 'Загружаю карточки…';
    try {
      const rows = await api('?' + query);
      if (current !== version) return;
      if (!Array.isArray(rows)) throw Error('Не удалось получить список карточек.');
      notice.textContent = '';
      if (!rows.length && query.toString()) {
        notice.append('По этим фильтрам карточек нет. ', button('Сбросить фильтры', () => {
          status.value = type.value = '';
          load();
        }));
      } else empty.hidden = !!rows.length;
      for (const item of rows) list.append(card(item));
      math(list);
    } catch (e) {
      if (current === version) notice.replaceChildren(node('p', 'ins-error', e.message), button('Повторить', load));
    }
  }
  status.onchange = type.onchange = load;
  load();
})();
