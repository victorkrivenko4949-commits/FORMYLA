// These are practice answers. Only the explicit save form sends them to the server.
(() => {
  const root = document.querySelector('.guest-start');
  if (!root) return;

  const puzzles = [
    {
      question: 'В забеге ты обогнал того, кто бежал вторым. На каком месте ты теперь?',
      options: [1, 2, 3], answer: 2,
      hint: 'Представь, кто бежал перед вторым. Тебе удалось обогнать и его?',
      solution: 'Ты занял место второго бегуна. Лидер всё ещё впереди.'
    },
    {
      question: 'На столе 4 стакана с водой. Два перевернули вверх дном и оставили на столе. Сколько стаканов теперь на столе?',
      options: [2, 4, 0], answer: 4,
      hint: 'Считай и полные, и пустые стаканы.',
      solution: 'Вода из двух стаканов вылилась. На столе остались 2 полных стакана и 2 пустых. Всего 4.'
    },
    {
      question: 'Четверо друзей сыграли в шахматы. Каждый сыграл с каждым по одной партии. Сколько всего было партий?',
      options: [6, 8, 12], answer: 6,
      hint: 'У каждого по 3 соперника. Если сложить партии всех друзей, сколько раз ты посчитаешь каждую партию?',
      solution: 'У четверых по 3 партии. В каждой участвуют двое, поэтому делим на 2. Всего 4 × 3 ÷ 2 = 6 партий.'
    }
  ];
  const storageKey = 'formyla.guestStart.v1';
  const find = selector => root.querySelector(selector);
  const round = find('.guest-round');
  const title = find('#guest-question');
  const choices = find('.guest-choices');
  const buttons = Array.from(choices.querySelectorAll('button'));
  const clue = find('.guest-clue');
  const review = find('.guest-review');
  const note = find('.guest-note');
  const next = find('#guest-next');
  const reset = find('#guest-reset');
  const form = find('.guest-finish');
  const signIn = document.querySelector('[data-guest-hero] .hero__guide[href="/login"]');
  const originalLabel = signIn?.textContent;
  const correct = (row, index) => row.includes(puzzles[index].answer);
  const complete = (row, index) => correct(row, index) || row.length === 2;

  // One row per question reached. The current row may still be empty.
  function restore() {
    try {
      const rows = JSON.parse(sessionStorage.getItem(storageKey));
      if (Array.isArray(rows) && rows.length && rows.length <= puzzles.length &&
          rows.every((row, i) => Array.isArray(row) && row.length <= 2 &&
            row.every(n => puzzles[i].options.includes(n)) &&
            (row.length < 2 || (row[0] !== puzzles[i].answer && row[0] !== row[1])) &&
            (i === rows.length - 1 || complete(row, i)))) return rows;
    } catch (_) { /* In private mode the exercise still works in memory. */ }
    return [[]];
  }
  let rows = restore();
  function store(value) {
    try {
      if (value) sessionStorage.setItem(storageKey, JSON.stringify(value));
      else sessionStorage.removeItem(storageKey);
    } catch (_) { /* Storage is optional. */ }
  }

  function track(name) {
    try { window.track?.(name); } catch (_) { /* Analytics must never block an answer. */ }
  }
  let shown = false;
  function markShown() {
    if (shown || rows.length !== 1 || rows[0].length || round.hidden) return;
    shown = true;
    track('guest_start_shown_v1');
  }

  function render(justAnswered = false) {
    const i = rows.length - 1;
    const task = puzzles[i];
    const attempts = rows[i];
    const done = complete(attempts, i);
    const right = correct(attempts, i);
    const finished = done && rows.length === puzzles.length;

    find('#guest-step').textContent = 'Задача ' + (i + 1) + ' из ' + puzzles.length;
    root.querySelectorAll('.guest-progress i').forEach((bar, index) => {
      bar.className = index < i || (index === i && done) ? 'done' : index === i ? 'current' : '';
    });
    title.textContent = task.question;
    buttons.forEach((button, index) => {
      const n = task.options[index];
      button.value = n;
      button.textContent = n;
      const hit = done && n === task.answer;
      const miss = !hit && attempts.includes(n);
      button.classList.toggle('right', hit);
      button.classList.toggle('miss', miss);
      button.disabled = done || miss;
    });
    const retry = !done && attempts.length === 1;
    clue.hidden = done;
    clue.querySelector('p').textContent = task.hint;
    clue.open = retry;
    find('.guest-retry').hidden = !retry;
    review.hidden = !done;
    if (done) {
      review.querySelector('strong').textContent = right ?
        (attempts.length === 2 ? 'Со второй попытки получилось!' : 'Верно!') :
        'Ответ — ' + task.answer;
      review.querySelector('p').textContent = task.solution;
      note.textContent = right && justAnswered ? window.formylaPracticeNote?.('example') || '' : '';
      note.hidden = !note.textContent;
    }
    next.hidden = !done || finished;
    form.hidden = !finished;
    if (signIn) {
      // A plain login bypasses the explicit transfer of the finished round.
      signIn.href = finished ? '#warmup' : '/login';
      signIn.textContent = finished ? 'К результату и сохранению' : originalLabel;
    }
    reset.hidden = !rows[0].length;
    reset.textContent = finished ? 'Решить заново' : 'Начать заново';
    if (finished) {
      const score = rows.filter(correct).length;
      find('#guest-score').textContent = score ? 'Верно ' + score + ' из 3' : 'Три задачи позади. Начало положено!';
      form.elements.answers.value = JSON.stringify(rows);
    } else form.elements.answers.value = '';
  }

  buttons.forEach(button => button.addEventListener('click', () => {
    if (button.disabled) return;
    find('.guest-save-alert').hidden = true;
    const row = rows[rows.length - 1];
    if (rows.length === 1 && !row.length) {
      markShown();
      track('guest_start_attempt_v1');
    }
    row.push(Number(button.value));
    store(rows);
    render(true);
    if (!form.hidden) track('guest_start_done_v1');
    const target = !form.hidden ? form.querySelector('button') :
      !next.hidden ? next : buttons.find(btn => !btn.disabled);
    target.focus({preventScroll: true});
    // The fixed phone toolbar can cover a control the browser considers visible.
    const nav = document.getElementById('mobileBottomNav')?.getBoundingClientRect();
    const edge = nav?.height ? nav.top : window.innerHeight;
    const overlap = target.getBoundingClientRect().bottom + 16 - edge;
    if (overlap > 0) window.scrollBy(0, overlap);
  }));

  function startQuestion() {
    render();
    title.focus({preventScroll: true});
    round.scrollIntoView({block: 'nearest'});
  }
  next.addEventListener('click', () => {
    if (next.hidden) return;
    rows.push([]);
    store(rows);
    startQuestion();
  });
  reset.addEventListener('click', () => {
    rows = [[]];
    find('.guest-save-alert').hidden = true;
    store(null);
    shown = false;
    startQuestion();
    // A reset with no layout change may not trigger a new intersection event.
    if (observer) {
      observer.unobserve(choices);
      observer.observe(choices);
    } else markShown();
  });
  // Without JS the original exercise, hints and explanation remain on the page.
  const numbers = find('.guest-numbers');
  const saveButton = form.querySelector('button');
  signIn?.addEventListener('click', event => {
    if (form.hidden || round.hidden) return;
    event.preventDefault();
    saveButton.focus({preventScroll: true});
    saveButton.scrollIntoView({block: 'center'});
  });
  function display() {
    round.hidden = location.hash === '#number-game';
    numbers.hidden = !round.hidden;
  }
  render();
  if (new URLSearchParams(location.search).has('guest_retry')) {
    const alert = find('.guest-save-alert');
    alert.textContent = form.hidden ? 'Не удалось сохранить результат. Пройди разминку ещё раз.' :
      'Результат пока не сохранён. Нажми «Сохранить и продолжить» ещё раз.';
    alert.hidden = false;
  }

  find('.guest-back').hidden = false;
  display();
  window.addEventListener('hashchange', () => {
    display();
    if (location.hash !== '#warmup' && location.hash !== '#number-game') return;
    const atScore = !round.hidden && !form.hidden;
    const active = round.hidden ? numbers : atScore ? saveButton : root;
    active.scrollIntoView({block: atScore ? 'center' : 'start'});
    (round.hidden ? find('.guest-back') : atScore ? saveButton : title).focus({preventScroll: true});
  });
  const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
    if (entries.some(entry => entry.intersectionRatio >= 0.5)) markShown();
  }, {threshold: 0.5}) : null;
  if (observer) observer.observe(choices);
  else markShown();
})();
