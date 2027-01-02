// One small aside across the guest exercise and lessons. Only a timestamp
// stays on the device. With storage disabled, keep the ordinary instructions.
(() => {
  const key = 'formyla.practiceNote.v1';
  const week = 7 * 24 * 60 * 60 * 1000;

  function takeNote(moment) {
    const now = Date.now();
    const moscow = new Date(now + 3 * 60 * 60 * 1000);
    let line = '';
    if (moscow.getUTCMonth() === 0 && moscow.getUTCDate() === 1) {
      line = '1 января. Оливье ещё есть, а ты уже ботаешь.';
    } else if (moment === 'example') {
      line = 'Вот тебе и «просто посмотреть».';
    } else if (moment === 'first') {
      line = 'Ты уже здесь. Давай одну, а дальше как пойдёт?';
    } else if (moment === 'yesterday') {
      line = 'Вчера здесь, сегодня здесь. Так и втянуться можно.';
    }
    if (!line) return '';
    try {
      const last = Number(localStorage.getItem(key));
      if (last > 0 && last <= now && now - last < week) return '';
      localStorage.setItem(key, String(now));
    } catch (_) {
      return '';
    }
    return line;
  }

  const slot = document.querySelector('[data-practice-start]');
  if (slot) {
    const line = takeNote(slot.dataset.practiceStart);
    if (line) {
      slot.textContent = line;
      slot.hidden = false;
    }
  } else if (document.getElementById('warmup')) {
    window.formylaPracticeNote = takeNote;
  }
})();
