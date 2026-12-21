(() => {
  const box = document.getElementById('warmup');
  if (!box) return;
  const keys = Array.from(box.querySelectorAll('[data-digit]'));
  const found = box.querySelector('.warmup__found');
  const message = box.querySelector('.warmup__message');
  const next = box.querySelector('.warmup__next');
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
  box.querySelector('.warmup__solution').addEventListener('toggle', event => {
    if (next && event.target.open) next.hidden = false;
  });
  show('Начни с 1. Выбери 2 или 4.');
  box.querySelector('.warmup__fallback').hidden = true;
  box.querySelector('.warmup__game').hidden = false;
})();
