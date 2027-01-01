"""Проверки входа с временной БД и имитацией почтового сервиса."""
import pytest
from sqlalchemy import text

import app as main
from models import db, User
from services import funnel
from utils import mail


@pytest.fixture
def login(monkeypatch):
    monkeypatch.setitem(main.app.config, "TESTING", True)
    monkeypatch.setitem(main.app.config, "MAIL_PASSWORD", "")
    monkeypatch.setattr(mail, "is_configured", lambda: False)
    monkeypatch.setattr(main, "_AUTH_RATE", main._dd(lambda: main._dd(main._dq)))
    monkeypatch.setattr(funnel, "_tables_ready", False)
    monkeypatch.setattr(funnel, "ENABLED", True)
    with main.app.app_context():
        db.create_all()
        funnel.ensure_tables()
    return main.app.test_client()


@pytest.fixture
def steps(login):
    # Другие тесты удаляют временных пользователей. SQLite может выдать их
    # id повторно, поэтому учитываем все события только с начала этого теста.
    with main.app.app_context():
        start = db.session.execute(text("SELECT COALESCE(MAX(id), 0) FROM funnel_events")).scalar_one()

    def read(address):
        with main.app.app_context():
            uid = User.query.filter_by(email=address).one().id
            return [r[0] for r in db.session.execute(text(
                "SELECT event FROM funnel_events WHERE user_id=:uid AND id>:start AND event LIKE 'login_code_%' ORDER BY id"
            ), {"uid": uid, "start": start})]
    return read


@pytest.mark.parametrize("configured", [False, True])
def test_mail_outage(login, monkeypatch, configured, steps):
    address = f"outage{int(configured)}@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: configured)

    def offline(*_):
        raise RuntimeError("PRIVATE_PROVIDER_DETAIL")

    monkeypatch.setattr(main, "send_auth_email", offline)
    response = login.post("/login", data={"email": address}, follow_redirects=True)
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and "Не удалось отправить письмо" in page
    assert "Код отправлен" not in page and "PRIVATE_PROVIDER_DETAIL" not in page
    assert "Повторить отправку" in page
    outcome = "failed" if configured else "unavailable"
    assert steps(address) == ["login_code_request_v1", f"login_code_{outcome}_v1", "login_code_view_v1"]
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    monkeypatch.setattr(main, "send_auth_email", lambda *_: True)
    page = login.post("/login", data={"email": address}, follow_redirects=True).get_data(as_text=True)
    assert "Не удалось" not in page and "Проверьте почту" in page


def test_repeated_send_and_entry(login, monkeypatch, steps):
    address = "entry@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    sent = []
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    for _ in range(2):
        result = login.post("/login", data={"email": address}, follow_redirects=True)
        assert result.status_code == 200
        assert 'autocomplete="one-time-code"' in result.get_data(as_text=True)
    assert len(sent) == 1
    assert login.post("/verify-code", data={"code": sent[0]}).status_code == 302
    assert steps(address) == [
        "login_code_request_v1", "login_code_accepted_v1", "login_code_view_v1",
        "login_code_request_v1", "login_code_cooldown_v1", "login_code_view_v1",
        "login_code_success_v1",
    ]
    with login.session_transaction() as state:
        assert 'login_delivery' not in state


def test_no_mail_body_in_diagnostics(monkeypatch, capsys, caplog):
    from types import SimpleNamespace
    monkeypatch.setattr(mail, "_get_api_key", lambda: "test")
    monkeypatch.setattr(mail, "_get_default_sender", lambda: "sender@example.test")
    monkeypatch.setattr(mail.requests, "post", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"id": "test_message"}))
    assert mail.send_email("student@example.test", "Код входа", "432100")["id"]
    captured = capsys.readouterr()
    assert "432100" not in captured.out + captured.err + caplog.text


def test_new_code_after_login_cannot_inherit_a_previous_cooldown(login, monkeypatch, steps):
    address = "retry-after-login@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    sent = []
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    assert login.post("/login", data={"email": address}, follow_redirects=True).status_code == 200
    assert login.post("/verify-code", data={"code": sent[0]}).status_code == 302
    # Second device, same minute. Delivery of a freshly created code fails.
    second = main.app.test_client()
    monkeypatch.setattr(main, "send_auth_email", lambda *args: False)
    first = second.post("/login", data={"email": address}, follow_redirects=True)
    assert "Не удалось отправить письмо" in first.get_data(as_text=True)
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    retry = second.post("/login", data={"email": address}, follow_redirects=True)
    assert len(sent) == 2 and "Проверьте почту" in retry.get_data(as_text=True)
    assert steps(address)[-2:] == ["login_code_accepted_v1", "login_code_view_v1"]


def test_direct_post_has_one_anonymous_marker_through_entry(login, monkeypatch):
    address = "cached-form@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    sent = []
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    login.post("/login", data={"email": address}, follow_redirects=True)
    assert login.post("/verify-code", data={"code": sent[0]}).status_code == 302
    with main.app.app_context():
        uid = User.query.filter_by(email=address).one().id
        rows = list(db.session.execute(text(
            "SELECT anon_id FROM funnel_events WHERE user_id=:uid AND event LIKE 'login_code_%'"
        ), {"uid": uid}))
        assert len(rows) == 4 and rows[0][0] and len({row[0] for row in rows}) == 1


def test_guest_entry_point_is_before_the_feature_list(login):
    response = login.get("/", follow_redirects=True)
    assert response.status_code == 200 and response.request.path == "/about"
    body = response.get_data(as_text=True)
    hero = body.split('class="hero__in"', 1)[1].split('id="how"', 1)[0]
    assert hero.index('href="/login"') < hero.index('class="hero__proof"')
    assert 'id="warmup"' in hero and 'Разминка без входа' in hero
    assert hero.count('data-guest-choice') == 3
    assert 'action="/intake/guest-save"' in hero and 'по коду из письма' in hero
    assert "10 новых задач" not in hero and "серия не прерывается" not in hero
    assert login.get("/login").status_code == 200


def test_first_round_survives_email_and_class_selection(login, monkeypatch):
    from services.guest_start import KEY
    from services.intake_service import _prep_state_dict
    from models_curator import CuratorState

    sent = []
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr(main, 'send_auth_email', lambda recipient, code: sent.append(code))
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    monkeypatch.setattr('curator.monthly_cycle.build_or_get_cycle', lambda *args: None)
    assert login.get('/welcome').location.endswith('/about#warmup')
    assert login.get('/about').status_code == 200
    with login.session_transaction() as state:
        token = state['_csrf_token']
    response = login.post('/intake/guest-save', data={
        'csrf_token': token, 'answers': '[[1,2],[4],[8,12]]',
    }, follow_redirects=True)
    assert 'Верно 2 из 3' in response.get_data(as_text=True)
    address = 'guest-lesson@example.test'
    login.post('/login', data={'email': address}, follow_redirects=True)
    assert login.post('/verify-code', data={'code': sent[0]}).location.endswith('/intake/')
    assert login.post('/intake/start', json={}).json['total_questions'] == 1
    result = login.post('/intake/answer', json={'qid': 'class', 'key': '8'})
    assert result.json['redirect_url'] == '/daily_tasks/'
    with main.app.app_context():
        user = User.query.filter_by(email=address).one()
        data = _prep_state_dict(CuratorState.query.filter_by(user_id=user.id).one())
        assert data[KEY] == {'solved': 2, 'first': 1}
        assert data['intake']['quick_start'] and user.preferred_grade == 8


@pytest.mark.parametrize('path', ['/daily_tasks/', '/daily_tasks', '/welcome', '/'])
@pytest.mark.parametrize('tags', ['yclid=123456789', 'utm_source=yandex&utm_medium=cpc'])
def test_campaign_entry_starts_with_a_guest_task(login, path, tags):
    from urllib.parse import urlsplit, parse_qs
    response = login.get(path + '?' + tags)
    target = urlsplit(response.location)
    assert response.status_code == 302 and target.path == '/about' and not target.netloc
    assert parse_qs(target.query) == parse_qs(tags)
    assert target.fragment == ('' if path == '/' else 'warmup')
    html = login.get(target.path + '?' + target.query).get_data(as_text=True)
    assert 'Разминка без входа' in html
    with login.session_transaction() as state:
        assert state['acq']['source'] == 'yandex_direct'


def test_campaign_does_not_replace_an_explicit_lesson_or_a_return_destination(login):
    from services.guest_start import landing_url
    for extra in ('task=99', 'date=2027-01-01', 'olympiad=demo', 'next=%2Fprofile'):
        with main.app.test_request_context('/daily_tasks/?yclid=123&' + extra):
            assert landing_url(daily=True) is None
    assert login.get('/welcome?next=ignored&ref=u_123').location == '/about?ref=u_123#warmup'


@pytest.mark.parametrize('role,completed,onboarded,target', [
    ('student', False, True, '/intake/'),
    ('student', True, False, '/about'),
    ('teacher', False, False, '/teacher'),
    ('parent', False, False, '/parent'),
])
def test_email_signin_checks_actual_intake(login, monkeypatch, role, completed, onboarded, target):
    from datetime import datetime
    from models_curator import CuratorState

    address = f'resume-{role}-{int(completed)}@example.test'
    sent = []
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr(main, 'send_auth_email', lambda recipient, code: sent.append(code))
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    with main.app.app_context():
        user = User(email=address, role=role, onboarded_at=datetime.utcnow() if onboarded else None)
        db.session.add(user)
        db.session.flush()
        state = CuratorState(user_id=user.id, prep_state={'intake': {
            'completed': completed, 'skipped': not completed, 'class_level': 8}})
        db.session.add(state)
        db.session.commit()
    login.post('/login', data={'email': address})
    response = login.post('/verify-code', data={'code': sent[0]})
    assert response.status_code == 302 and response.location == target


_INLINE = {'X-Formyla-Login': 'inline-v1'}


def test_inline_form_waits_for_cookie_and_does_not_echo_identity(login, monkeypatch, steps):
    address = 'inline-redirect@example.test'
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr(main, 'send_auth_email', lambda *_: True)
    response = login.post('/login', data={'email': address}, headers=_INLINE)
    assert response.status_code == 302 and response.location == '/verify-code'
    assert response.cache_control.no_store and response.cache_control.private
    page = login.get(response.location, headers=_INLINE)
    assert page.status_code == 200 and page.json['state'] == 'accepted'
    assert set(page.json) == {'state', 'server_time', 'resend_at', 'until'}
    assert page.json['until'] > page.json['server_time']
    assert 0 < page.json['resend_at'] - page.json['server_time'] <= 61
    assert page.cache_control.no_store and page.cache_control.private
    assert login.get('/verify-code').mimetype == 'text/html'
    landing = login.get('/login')
    assert 'Вернуться к вводу кода' in landing.get_data(as_text=True)
    assert address not in landing.get_data(as_text=True)
    assert landing.cache_control.no_store and landing.cache_control.private
    assert steps(address) == ['login_code_browser_v1', 'login_code_request_v1', 'login_code_accepted_v1',
                              'login_code_view_v1', 'login_code_view_v1']
    with main.app.app_context():
        uid = User.query.filter_by(email=address).one().id
        rows = list(db.session.execute(text("""
            SELECT anon_id, props, ref, referrer FROM funnel_events
            WHERE user_id=:uid AND event LIKE 'login_code_%'
        """), {"uid": uid}))
        assert rows[0][0] and len({r[0] for r in rows}) == 1
        assert all(r[1] in ('{}', {}) and not r[2] and not r[3] for r in rows)


@pytest.mark.parametrize('remaining', [28, 300])
def test_resume_after_lost_cookie_keeps_valid_code_and_deadline(login, monkeypatch, remaining):
    from datetime import datetime, timedelta
    address = f'lost-response-{remaining}@example.test'
    sent = []
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr(main, 'send_auth_email', lambda recipient, code: sent.append(code))
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    login.post('/login', data={'email': address}, headers=_INLINE)
    with main.app.app_context():
        user = User.query.filter_by(email=address).one()
        user.code_sent_at = datetime.utcnow() - timedelta(minutes=3)
        expires = user.code_expires = datetime.utcnow() + timedelta(seconds=remaining)
        user.failed_code_attempts = 1
        db.session.commit()
    other = main.app.test_client()
    missing = other.get('/verify-code', headers=_INLINE)
    assert missing.status_code == 409 and missing.json == {'error': 'session'}
    result = other.post('/login', data={'email': address, 'intent': 'continue'},
                        follow_redirects=True, headers=_INLINE)
    assert result.json['state'] == 'cooldown' and len(sent) == 1
    with main.app.app_context():
        user = User.query.filter_by(email=address).one()
        assert user.code_expires == expires and user.failed_code_attempts == 1
    assert other.post('/verify-code', data={'code': sent[0], 'for_email': address}).location == '/intake/'


@pytest.mark.parametrize('reason', ['not_sent', 'expired', 'blocked'])
def test_resume_cannot_reuse_an_unavailable_code(login, monkeypatch, reason):
    from datetime import datetime, timedelta
    address = f'new-send-{reason}@example.test'
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    sent = []
    monkeypatch.setattr(main, 'send_auth_email', lambda recipient, code: sent.append(code))
    login.post('/login', data={'email': address})
    with main.app.app_context():
        user = User.query.filter_by(email=address).one()
        if reason == 'expired':
            user.code_expires = datetime.utcnow() - timedelta(seconds=5)
        elif reason == 'blocked':
            user.failed_code_attempts = 5
        else:
            user.code_sent_at = None
        db.session.commit()
    result = login.post('/login', data={'email': address, 'intent': 'continue'},
                        headers=_INLINE, follow_redirects=True)
    assert result.json['state'] == 'accepted' and len(sent) == 2


def test_different_address_in_another_tab_never_consumes_a_guess(login, monkeypatch):
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr(main, 'send_auth_email', lambda *_: True)
    one, two = 'first-tab@example.test', 'second-tab@example.test'
    for address in (one, two):
        login.post('/login', data={'email': address}, headers=_INLINE)
    result = login.post('/verify-code', data={'for_email': one, 'code': '123456'})
    assert result.location == '/login'
    with main.app.app_context():
        user = User.query.filter_by(email=two).one()
        assert not user.last_login and not user.failed_code_attempts


def test_inline_login_validation_and_rate_limit_are_not_delivery_errors(login, monkeypatch):
    invalid = login.post('/login', data={'email': 'no-domain@missing'}, headers=_INLINE)
    assert invalid.status_code == 400 and invalid.json == {'error': 'address'}
    monkeypatch.setattr(main, '_auth_rate_ok', lambda *_: False)
    limited = login.post('/login', data={'email': 'limited@example.test'}, headers=_INLINE)
    assert limited.status_code == 429 and limited.json == {'error': 'limit'}
    with main.app.app_context():
        assert User.query.filter_by(email='limited@example.test').first() is None


def test_exhausted_attempts_do_not_offer_to_resume(login, monkeypatch):
    address = 'expired-form@example.test'
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr(main, 'send_auth_email', lambda *_: True)
    login.post('/login', data={'email': address}, headers=_INLINE)
    with main.app.app_context():
        user = User.query.filter_by(email=address).one()
        user.failed_code_attempts = 4
        db.session.commit()
    last = login.post('/verify-code', data={'code': 'not-a-code'}, follow_redirects=True)
    assert 'Запросите новый код' in last.get_data(as_text=True)
    assert 'Вернуться к вводу кода' not in last.get_data(as_text=True)
    with login.session_transaction() as state:
        assert 'login_delivery' not in state
    with main.app.app_context():
        user = User.query.filter_by(email=address).one()
        assert user.failed_code_attempts == 5 and not user.last_login


def test_message_has_copyable_code_in_both_formats(monkeypatch):
    sent = []
    monkeypatch.setattr(mail, 'is_configured', lambda: True)

    def capture(to, subject, html, *, text):
        sent.append((to, subject, html, text))
        return {'id': 'local-test'}

    monkeypatch.setattr(mail, 'send_email', capture)
    assert main.send_auth_email('message@example.test', '012034') is True
    recipient, subject, html, plain = sent[0]
    assert '012034' not in subject and recipient not in subject
    assert html.count('012034') == plain.count('012034') == 1
    assert '012034' in plain.splitlines()
    for body in (html, plain):
        assert 'Вернитесь во вкладку' in body and 'Никому не сообщайте' in body
