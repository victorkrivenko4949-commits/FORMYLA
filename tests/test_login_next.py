# -*- coding: utf-8 -*-
"""После входа человек возвращается туда, куда шёл (/login?next=...)."""
import pytest

from app import app as real_app
from services.login_next import safe_path

EMAIL = 'nexttest@example.com'
METHODS = '/olympiads/methods'


@pytest.fixture
def client():
    real_app.config['TESTING'] = True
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


def test_email_code_returns_to_methods(client):
    c, code = client
    assert c.get('/login?next=' + METHODS).status_code == 200
    assert _enter_code(c, code).headers['Location'] == METHODS


def test_without_next_keeps_old_redirect(client):
    c, code = client
    c.get('/login')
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
