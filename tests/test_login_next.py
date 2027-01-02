# -*- coding: utf-8 -*-
"""После входа человек возвращается туда, куда шёл (/login?next=...)."""
import pytest

from app import app as real_app
from services.login_next import safe_path

EMAIL = 'nexttest@example.com'
METHODS = '/olympiads/methods'


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(real_app.config, 'TESTING', True)
    monkeypatch.setattr('services.email_service.queue_welcome_email', lambda *_: None)
    from models import OAuthAccount, User, db

    def clean():
        user = User.query.filter_by(email=EMAIL).first()
        if user:
            OAuthAccount.query.filter_by(user_id=user.id).delete()
            db.session.delete(user)
            db.session.commit()

    with real_app.app_context():
        db.create_all()
        clean()
        user = User(email=EMAIL, nickname='nexttest', telegram_id='777000777')
        user.generate_auth_code()
        db.session.add(user)
        db.session.commit()
        code = user.auth_code
    yield real_app.test_client(), code
    with real_app.app_context():
        db.session.rollback()
        clean()


def _enter_code(client, code):
    with client.session_transaction() as sess:
        sess['verify_email'] = EMAIL
    return client.post('/verify-code', data={'code': code})


@pytest.mark.parametrize('path', [METHODS, METHODS + '/M01', '/static/methods/index.html'])
def test_methods_prompt_on_login(client, path):
    c, _ = client
    response = c.get(path, follow_redirects=True)
    assert response.status_code == 200
    assert response.request.path == '/login'
    page = response.get_data(as_text=True)
    assert '102 метода олимпиадной математики' in page
    assert 'Раздел недоступен без регистрации.' in page
    assert 'id="login-form"' in page
    assert 'Страница не найдена' not in page


def test_guest_sees_registration_before_subscription(client, monkeypatch):
    from models import User, db

    c, _ = client
    monkeypatch.setenv('PAYWALL_ENABLED', '1')
    monkeypatch.setattr('method_week.paywall.user_has_paid_access', lambda user: False)
    with real_app.app_context():
        user = User.query.filter_by(email=EMAIL).one()
        user.is_guest = True
        db.session.commit()
        uid = str(user.id)
    with c.session_transaction() as state:
        state['_user_id'] = uid
    response = c.get(METHODS, follow_redirects=True)
    assert response.request.path == '/login'
    assert 'Раздел недоступен без регистрации.' in response.get_data(as_text=True)


def test_email_code_returns_to_methods(client, monkeypatch):
    c, _ = client
    sent = []
    monkeypatch.setattr('utils.mail.is_configured', lambda: True)
    monkeypatch.setattr('app.send_auth_email', lambda address, code: sent.append(code))
    login = c.get(METHODS, follow_redirects=True).get_data(as_text=True)
    assert login.count('action="/login?next=' + METHODS + '"') == 2
    assert 'action="/verify-code?next=' + METHODS + '"' in login
    # Параллельный ответ со старой cookie не должен сбросить цель входа.
    with c.session_transaction() as state:
        state.pop('login_next')
    verify = c.post('/login?next=' + METHODS, data={'email': EMAIL}, follow_redirects=True)
    assert 'action="/verify-code?next=' + METHODS + '"' in verify.get_data(as_text=True)
    response = c.post('/verify-code?next=' + METHODS, data={'code': sent[0]})
    assert response.location == METHODS
    with c.session_transaction() as state:
        assert 'login_next' not in state


def test_without_next_keeps_old_redirect(client):
    c, code = client
    c.get(METHODS, follow_redirects=True)
    page = c.get('/login').get_data(as_text=True)
    assert 'Вход в Формулу' in page
    assert 'Раздел недоступен без регистрации.' not in page
    assert _enter_code(c, code).headers['Location'].rstrip('/') == '/intake'


def test_external_next_is_ignored(client):
    c, code = client
    c.get('/login?next=//evil.example')
    assert _enter_code(c, code).headers['Location'].rstrip('/') == '/intake'


def test_yandex_returns_to_methods(client, monkeypatch):
    c, _ = client

    class Reply:
        status_code = 200

        @staticmethod
        def json():
            return {'id': 'next-1', 'default_email': EMAIL, 'display_name': 'Next'}

    monkeypatch.setattr('app.requests.get', lambda *a, **k: Reply())
    c.get('/login?next=' + METHODS)
    response = c.post('/auth/yandex/login', json={'access_token': 'x'})
    assert response.get_json()['redirect_url'] == METHODS


def test_telegram_returns_to_methods(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr('routes.telegram_auth.verify_telegram_payload', lambda p: True)
    c.get('/login?next=' + METHODS)
    from flask import url_for
    with real_app.test_request_context():
        callback = url_for('telegram_auth.telegram_callback')
    response = c.get(callback + '?id=777000777&hash=x')
    assert response.headers['Location'] == METHODS


@pytest.mark.parametrize('value', [
    None, '', 'https://evil.example', '//evil.example', '/\\evil.example',
    '/\t/evil.example', '/' + 'a' * 600,
])
def test_unsafe_paths(value):
    assert safe_path(value) is None
