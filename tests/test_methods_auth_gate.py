# -*- coding: utf-8 -*-
"""Гейт «102 метода»: аноним попадает на существующую страницу входа, а не на 404."""
import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin

from services import methods_auth_gate


@pytest.fixture
def client():
    app = Flask(__name__)
    app.secret_key = 'test'
    @LoginManager(app).user_loader
    def load_user(user_id):
        user = UserMixin()
        user.id = user_id
        user.is_guest = user_id == 'guest'
        return user

    app.add_url_rule('/login', 'login', lambda: 'login page')
    app.add_url_rule('/olympiads/methods', 'methods', lambda: 'methods page')
    methods_auth_gate.register(app)
    return app.test_client()


@pytest.mark.parametrize('path, expected_next', [
    ('/olympiads/methods', '/olympiads/methods'),
    ('/olympiads/methods/', '/olympiads/methods'),
    ('/olympiads/methods/atlas.html', '/olympiads/methods'),
    ('/olympiads/methods/M01', '/olympiads/methods/M01'),
    ('/olympiads/methods/task/23', '/olympiads/methods/task/23'),
    ('/olympiads/methods/section/9/algebra', '/olympiads/methods/section/9/algebra'),
    ('/static/methods/atlas.html', '/olympiads/methods'),
])
def test_anonymous_goes_to_login(client, path, expected_next):
    response = client.get(path)
    assert response.status_code == 302
    assert response.headers['Location'] == '/login?next=' + expected_next


def test_registered_user_access_unchanged(client):
    with client.session_transaction() as session:
        session['_user_id'] = 'student'
    response = client.get('/olympiads/methods')
    assert response.status_code == 200
    assert response.get_data(as_text=True) == 'methods page'


def test_guest_account_redirected(client):
    with client.session_transaction() as session:
        session['_user_id'] = 'guest'
    assert client.get('/olympiads/methods').location == '/login?next=/olympiads/methods'


def test_unrelated_page_still_missing(client):
    assert client.get('/olympiads/methods-other').status_code == 404


def test_ajax_gets_login_url(client):
    response = client.get('/olympiads/methods',
                          headers={'X-Requested-With': 'XMLHttpRequest'})
    assert response.status_code == 401
    assert response.get_json()['register_url'] == '/login?next=/olympiads/methods'
    assert 'недоступен без регистрации' in response.get_json()['error']
