// Enhance the ordinary POST /login -> GET /verify-code. The GET confirms
// that the session arrived before we allow a code to be submitted.
(() => {
  const login = document.querySelector('#login-form');
  const initial = document.querySelector('.code-shell');
  const template = document.querySelector('#inline-code');
  const storageKey = 'formyla.pendingCode.v1';
  const pendingHint = on => {
    try {
      if (on) sessionStorage.setItem(storageKey, String(Date.now()));
      else sessionStorage.removeItem(storageKey);
    } catch (_) {}
  };

  function mount(card) {
    const field = card.querySelector('#code');
    const enter = card.querySelector('#verify-form');
    const submit = enter.querySelector('button');
    const help = card.querySelector('#code-help');
    const error = card.querySelector('#code-error');
    const send = card.querySelector('#resend-form');
    const again = card.querySelector('#send-again');
    const title = card.querySelector('#code-title');
    const status = card.querySelector('#code-status');
    let sending = false;
    let clock;
    let controller;
    let expired = false;

    field.addEventListener('paste', e => {
      const raw = e.clipboardData?.getData('text') || '';
      if (/^\s*\d(?:[\s–—-]*\d){5}\s*$/.test(raw)) {
        e.preventDefault();
        field.value = raw.replace(/\D/g, '');
      }
    });
    field.addEventListener('input', () => {
      field.value = field.value.replace(/\D/g, '').slice(0, 6);
    });
    enter.addEventListener('submit', e => {
      if (sending || expired || submit.disabled) {
        e.preventDefault();
        return;
      }
      submit.disabled = true;
      submit.textContent = 'Проверяем…';
      // Normal POST only. Never store, log, or send the code to analytics.
    });
    window.addEventListener('pageshow', e => {
      if (!e.persisted) return;
      if (sending) return location.reload();
      submit.disabled = expired;
      submit.textContent = 'Войти';
    });
    if (!send) return;

    function show({state, resend_at, until, server_time}) {
      const failed = state === 'failed' || state === 'unavailable';
      const start = Date.now();
      expired = false;
      title.textContent = failed ? 'Не удалось отправить письмо' : 'Введите код';
      status.textContent = failed ? 'Проверьте адрес и повторите отправку.' :
        state === 'cooldown' ? 'Введите код из недавнего письма.' : 'Проверьте почту';
      send.hidden = false;
      submit.hidden = false;
      submit.disabled = false;
      card.dataset.state = state;
      again.classList.toggle('primary', failed);
      submit.classList.toggle('primary', !failed);
      const tick = () => {
        // Use the server clock even on devices with an incorrect date.
        const now = server_time + Math.floor((Date.now() - start) / 1000);
        const left = until - now;
        const wait = Math.min(60, resend_at - now);
        expired = until > 0 && left <= 0;
        if (expired) {
          clearInterval(clock);
          submit.disabled = true;
          submit.hidden = true;
          again.classList.add('primary');
          help.textContent = 'Срок действия кода истёк. Запросите новый код.';
        } else if (failed) {
          help.textContent = 'Если письмо всё же пришло, код можно ввести здесь.';
        } else {
          const expiry = 'Код действует ещё ' + Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0') + '.';
          const spam = card.querySelector('[data-login-flash].error') ? '' : 'Нет письма? Проверьте «Спам». ';
          help.textContent = spam + (until ? expiry : '');
        }
        again.disabled = !expired && wait > 0 && !failed;
        again.textContent = again.disabled ? 'Отправить ещё раз через ' + wait + ' с' :
          failed ? 'Повторить отправку' : 'Отправить код ещё раз';
      };
      clearInterval(clock);
      clock = setInterval(tick, 1000);
      tick();
    }

    async function requestCode(resume) {
      if (sending) return;
      sending = true;
      clearInterval(clock);
      pendingHint(true);
      submit.disabled = true;
      submit.hidden = false;
      submit.textContent = 'Ждём подтверждения…';
      submit.classList.remove('primary');
      error.hidden = send.hidden = true;
      help.textContent = '';
      title.textContent = 'Введите код';
      status.textContent = resume ? 'Проверяем отправку…' : 'Отправляем письмо…';
      card.querySelectorAll('[data-login-flash]').forEach(note => note.remove());
      controller = new AbortController();
      const slow = setTimeout(() => {
        help.textContent = 'Почтовый сервис ещё отвечает. Если код уже пришёл, его можно вставить.';
      }, 4000);
      const deadline = setTimeout(() => controller.abort(), 30000);
      let message = '';
      try {
        const body = new FormData(send);
        if (resume) body.set('intent', 'continue');
        const response = await fetch(send.action, {
          method: 'POST', body, credentials: 'same-origin', mode: 'same-origin',
          cache: 'no-store', headers: {'X-Formyla-Login': 'inline-v1'}, signal: controller.signal,
        });
        if (response.status === 429) {
          message = 'Слишком много запросов. Подождите немного и попробуйте снова.';
          throw new Error();
        }
        if (response.status === 400) {
          message = 'Проверьте адрес почты. Возможно, в нём опечатка.';
          throw new Error();
        }
        if (response.status === 409) {
          message = 'Сеанс не сохранился. Разрешите cookie для этого сайта и продолжите.';
          throw new Error();
        }
        if (!response.ok) throw new Error();
        if (!response.headers.get('Content-Type')?.includes('application/json')) {
          // Special sign-in methods and old servers use full HTML redirects.
          if (response.redirected && response.url && new URL(response.url).origin === location.origin) {
            location.replace(response.url);
            return;
          }
          throw new Error();
        }
        const data = await response.json();
        if (!['accepted', 'cooldown', 'failed', 'unavailable'].includes(data.state) ||
            ![data.server_time, data.until, data.resend_at].every(Number.isFinite)) throw new Error();
        pendingHint(false);
        show(data);
        if (resume && data.state === 'accepted') {
          status.textContent = 'Проверьте последнее письмо.';
        }
        // Refresh after checking mail should open the verification page, not send again.
        try { history.replaceState(null, '', enter.action); } catch (_) {}
        document.title = 'Вход по коду · Формула';
      } catch (_) {
        status.textContent = 'Вход по почте';
        error.hidden = false;
        error.textContent = message || 'Связь прервалась. Нажмите «Продолжить». Введённый код сохранится в поле.';
        send.hidden = false;
        submit.hidden = true;
        again.classList.add('primary');
        again.disabled = false;
        again.textContent = 'Продолжить';
        again.dataset.resume = '1';
      } finally {
        submit.textContent = 'Войти';
        clearTimeout(slow);
        clearTimeout(deadline);
        sending = false;
      }
    }
    if (!window.fetch || !window.AbortController || !window.FormData) return;
    send.addEventListener('submit', e => {
      e.preventDefault();
      const resume = again.dataset.resume === '1';
      if (!resume) field.value = '';
      delete again.dataset.resume;
      requestCode(resume);
    });
    card.querySelector('#change-email').addEventListener('click', () => {
      controller?.abort();
      pendingHint(false);
    });
    if (card.dataset.state) {
      show({state: card.dataset.state, until: Number(card.dataset.until),
            resend_at: Number(card.dataset.resend), server_time: Number(card.dataset.server)});
      pendingHint(false);
    } else {
      requestCode(card.dataset.resume === '1');
    }
  }

  if (initial) return mount(initial);
  if (!login || !template?.content || !window.fetch || !window.AbortController || !window.FormData) return;
  const email = login.elements.email;
  const resume = document.querySelector('#resume-code');
  try {
    const age = Date.now() - Number(sessionStorage.getItem(storageKey));
    resume.hidden = age < 0 || age > 600000;
  } catch (_) {}
  login.addEventListener('submit', event => {
    const address = email.value.trim();
    // Non-email logins retain the original server-side form flow.
    if (!/^[^@\s:]+@[^@\s:]+$/.test(address)) return;
    event.preventDefault();
    if (login.closest('.login-shell').hidden) return;
    if (!/^[^@\sа-яё]+@[^@\sа-яё]+\.[^@\sа-яё]+$/i.test(address)) {
      const warning = document.querySelector('#login-error');
      warning.hidden = false;
      warning.textContent = 'Проверьте адрес почты. Возможно, в нём опечатка.';
      email.focus();
      return;
    }
    const card = template.content.firstElementChild.cloneNode(true);
    card.dataset.resume = event.submitter === resume ? '1' : '0';
    card.querySelector('.mail-address').textContent = address;
    card.querySelector('[name=email]').value = address;
    card.querySelector('[name=for_email]').value = address;
    login.closest('.login-shell').hidden = true;
    template.before(card);
    mount(card);
    card.querySelector('#code').focus();
  });
})();
