(() => {
  const box = document.querySelector('[data-number-practice]');
  if (!box) return;
  const keys = Array.from(box.querySelectorAll('[data-digit]'));
  const found = box.querySelector('.warmup__found');
  const message = box.querySelector('.warmup__message');
  const next = box.querySelector('.warmup__next');
  const reset = box.querySelector('.warmup__reset');
  const clue = box.querySelector('.warmup__hint p');
  const initialClue = clue.textContent;
  const numbers = new Set();
  let path = '1';

  function adjacent(a, b) {
    const row = n => Math.floor((n - 1) / 3);
    return Math.abs(a - b) === 3 || (row(a) === row(b) && Math.abs(a - b) === 1);
  }

  function show(text) {
    const current = Number(path.slice(-1));
    for (const key of keys) {
      const digit = Number(key.dataset.digit);
      key.setAttribute('aria-current', String(current === digit));
      key.setAttribute('aria-disabled', String(!adjacent(current, digit)));
    }
    box.querySelector('.warmup__path').textContent = path.padEnd(3, '·');
    message.textContent = text;
    if (reset) reset.hidden = path === '1' && !numbers.size;
    found.hidden = !numbers.size;
    if (path.length === 2) {
      clue.textContent = 'Ты на клавише ' + current + '. Посмотри вверх, вниз, влево и вправо. Не забудь, что можно вернуться на 1.';
    } else if (numbers.size) {
      const twos = [...numbers].filter(n => n.startsWith('12')).length;
      const fours = numbers.size - twos;
      clue.textContent = 'С началом 12 найдено ' + twos + ' из 3, с началом 14 — ' + fours + ' из 3. ' +
        (numbers.size === 6 ? 'Все варианты найдены!' : 'Проверь соседей клавиши ' + (twos <= fours ? 2 : 4) + '.');
    } else clue.textContent = initialClue;
    if (numbers.size) {
      found.hidden = false;
      found.textContent = 'Найдено (' + numbers.size + ') — ' + [...numbers].sort().join(', ');
    }
  }

  for (const key of keys) {
    key.addEventListener('click', () => {
      if (numbers.size === 6) return;
      if (key.getAttribute('aria-disabled') === 'true') {
        message.textContent = 'Выбери соседнюю клавишу по стороне от ' + path.slice(-1) + '.';
        return;
      }
      path += key.dataset.digit;
      if (path.length === 2) {
        show('Начало — ' + path + '. Выбери последнюю цифру.');
        return;
      }
      const result = path;
      path = '1';
      if (numbers.has(result)) {
        show(result + ' уже есть. Начни снова с 1.');
        return;
      }
      numbers.add(result);
      if (numbers.size === 1) {
        if (next) next.hidden = false;
        const note = window.formylaPracticeNote?.('example');
        if (note) {
          show(result + ' подходит! ' + note);
          return;
        }
      }
      if (numbers.size === 6) {
        show('Получилось! Все 6 чисел найдены.');
        box.querySelector('.warmup__solution').open = true;
        for (const button of keys) button.setAttribute('aria-disabled', 'true');
        box.querySelector('.warmup__path').textContent = '6 / 6';
        return;
      }
      show(result + ' подходит! Снова с 1. Найдёшь ещё?');
    });
  }
  box.querySelectorAll('.warmup__solution, .warmup__explain').forEach(panel => {
    panel.addEventListener('toggle', () => {
      if (next && panel.open) next.hidden = false;
    });
  });
  if (reset) reset.addEventListener('click', () => {
    numbers.clear();
    path = '1';
    found.textContent = '';
    box.querySelectorAll('details').forEach(panel => { panel.open = false; });
    if (next) next.hidden = true;
    show('Начни с 1. Выбери 2 или 4.');
    keys[1].focus();
  });
  show('Начни с 1. Выбери 2 или 4.');
  box.querySelector('.warmup__fallback').hidden = true;
  box.querySelector('.warmup__game').hidden = false;
})();
