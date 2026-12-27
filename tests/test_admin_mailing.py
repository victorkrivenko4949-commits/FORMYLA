import re

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin
from sqlalchemy import text

from models import db
from routes import admin_mailing as m


class Admin(UserMixin):
    id, is_admin, email = 1, True, 'admin@example.com'


@pytest.fixture()
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SECRET_KEY='t', SQLALCHEMY_DATABASE_URI='sqlite://')
    db.init_app(app)
    login = LoginManager(app)
    login.request_loader(lambda r: Admin())
    if 'admin_mailing' not in app.blueprints:
        app.register_blueprint(m.admin_mailing_bp)
    box = []
    monkeypatch.setattr(m, 'send_email', lambda to, *a, **k: box.append(to))
    monkeypatch.setattr(m, 'PAUSE', 0)
    with app.app_context():
        db.session.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT, is_guest BOOLEAN)'))
        for row in ((1, 'a@x.ru', 0), (2, 'g@x.ru', 1), (3, 'tg_1@telegram.formyla.local', 0), (4, 'b@x.ru', 0)):
            db.session.execute(text('INSERT INTO users VALUES (:a, :b, :c)'), dict(zip('abc', row)))
        db.session.commit()
    client = app.test_client()
    token = re.search(r'csrf:"([^"]+)"', client.get('/admin/mailing').get_data(as_text=True)).group(1)
    return app, client, token, box


def test_send_once_and_filter(env):
    _, client, token, box = env
    assert client.post('/admin/mailing/send', data={'csrf': token}).json['sent'] == 2
    assert client.post('/admin/mailing/send', data={'csrf': token}).json['sent'] == 0
    assert box == ['a@x.ru', 'b@x.ru']


def test_csrf_and_unsubscribe(env):
    app, client, token, box = env
    assert client.post('/admin/mailing/send').status_code == 403
    with app.app_context():
        url = '/mailing/unsubscribe/' + m._serializer().dumps(4)
    client.post(url)
    client.post('/admin/mailing/send', data={'csrf': token})
    assert box == ['a@x.ru']


def test_failure_keeps_recipient(env, monkeypatch):
    _, client, token, _ = env

    def boom(*a, **k):
        raise RuntimeError('limit')
    monkeypatch.setattr(m, 'send_email', boom)
    r = client.post('/admin/mailing/send', data={'csrf': token}).json
    assert r['sent'] == 0 and r['left'] == 2 and r['error']
