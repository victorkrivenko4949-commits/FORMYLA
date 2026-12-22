from datetime import datetime, timedelta

import pytest
from flask import Flask, jsonify, redirect, render_template_string
from flask_login import LoginManager, UserMixin, login_user
from flask_sqlalchemy import SQLAlchemy

from services import funnel


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SECRET_KEY='test',
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'metrika.sqlite'}",
    )
    db = SQLAlchemy(app)
    login_manager = LoginManager(app)

    class User(UserMixin, db.Model):
        __tablename__ = 'users'
        id = db.Column(db.Integer, primary_key=True)
        role = db.Column(db.String, nullable=False, default='student')
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        is_guest = db.Column(db.Boolean, nullable=False, default=False)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @app.post('/authorize/<int:user_id>/<flow>')
    def authorize(user_id, flow):
        user = db.session.get(User, user_id)
        if flow in ('registration', 'oauth_registration'):
            funnel.mark_signup(user)
        login_user(user)
        if flow == 'oauth_registration':
            return jsonify(redirect_url='/next')
        return redirect('/next', 303)

    @app.get('/next')
    def next_page():
        return render_template_string('{{ take_metrika_goals() | tojson }}')

    @app.post('/daily_tasks/<case>/submit')
    @app.post('/daily_tasks/<case>/submit_ai')
    def answer(case):
        if case == 'repeat':
            return jsonify(is_correct=True, already_answered=True)
        if case == 'rejected':
            return jsonify(is_correct=True), 409
        if case == 'wrong':
            return jsonify(is_correct=False)
        if case == 'retry':
            return jsonify(is_correct=True, retryable=True)
        return jsonify(is_correct=True, solution='private')

    with app.app_context():
        db.create_all()
        db.session.add_all([
            User(id=1, created_at=datetime.utcnow() - timedelta(days=1)),
            User(id=2),
            User(id=3, role='teacher'),
            User(id=4),
            User(id=5),
            User(id=6, is_guest=True),
        ])
        db.session.commit()
    monkeypatch.setattr(funnel, '_db', lambda: db)
    monkeypatch.setattr(funnel, '_tables_ready', False)
    monkeypatch.setattr(funnel, 'ENABLED', True)
    funnel.install(app)
    return app


@pytest.mark.parametrize('flow', ['registration', 'oauth_registration'])
def test_signup_after_redirect_once_for_registered_student(app, flow):
    client = app.test_client()
    response = client.post(f'/authorize/1/{flow}')
    assert response.status_code == (303 if flow == 'registration' else 200)
    assert b'signup' not in response.data

    # A parallel page load can present the same signed cookie before it is updated.
    replay = app.test_client()
    replay.set_cookie('session', client.get_cookie('session').value)
    assert client.head('/next').status_code == 200
    page = client.get('/next')
    assert page.data == b'["signup"]'
    assert page.cache_control.no_store
    assert client.get('/next').data == b'[]'
    assert replay.get('/next').data == b'[]'


def test_existing_fresh_login_and_other_accounts_get_no_signup(app):
    client = app.test_client()
    client.post('/authorize/2/login')
    assert client.get('/next').data == b'[]'
    client.post('/authorize/3/registration')
    assert client.get('/next').data == b'[]'
    client.post('/authorize/4/registration')
    assert app.test_client().get('/next').data == b'[]'
    client.post('/authorize/5/login')
    assert client.get('/next').data == b'[]'
    client.post('/authorize/4/login')
    assert client.get('/next').data == b'[]'


def test_signup_retries_after_a_temporary_database_failure(app, monkeypatch):
    client = app.test_client()
    client.post('/authorize/4/registration')

    def unavailable():
        raise RuntimeError('database unavailable')

    with app.app_context():
        engine = funnel._db().engine
    with monkeypatch.context() as outage:
        outage.setattr(engine, 'begin', unavailable)
        assert client.get('/next').data == b'[]'
    assert client.get('/next').data == b'["signup"]'
    assert client.get('/next').data == b'[]'


@pytest.mark.parametrize('endpoint', ['submit', 'submit_ai'])
def test_only_first_correct_accepted_json_has_conversion(app, endpoint):
    client = app.test_client()
    assert 'metrika_goals' not in client.post(f'/daily_tasks/right/{endpoint}').json
    client.post('/authorize/6/login')
    assert 'metrika_goals' not in client.post(f'/daily_tasks/right/{endpoint}').json
    client.post('/authorize/3/login')
    assert 'metrika_goals' not in client.post(f'/daily_tasks/right/{endpoint}').json
    client.post('/authorize/2/login')
    for case in ('repeat', 'rejected', 'wrong', 'retry'):
        assert 'metrika_goals' not in client.post(f'/daily_tasks/{case}/{endpoint}').json
    first = client.post(f'/daily_tasks/right/{endpoint}')
    assert first.json == {
        'is_correct': True,
        'solution': 'private',
        'metrika_goals': ['first_task_solved'],
    }
    assert first.cache_control.no_store
    assert 'metrika_goals' not in client.post('/daily_tasks/right/submit').json
    assert 'metrika_goals' not in client.post('/daily_tasks/right/submit_ai').json


@pytest.mark.parametrize(('utm', 'referrer', 'expected'), [
    ({'yclid': '1701234567890123456'}, None, 'yandex_direct'),
    ({'utm_source': 'Yandex', 'utm_medium': 'CPC'}, None, 'yandex_direct'),
    ({}, 'https://yandex.ru/search/', 'organic'),
    ({'yclid': 'not-a-click-id'}, 'https://yandex.ru/search/', 'organic'),
    ({'yclid': '0'}, None, 'direct_visit'),
    ({'utm_source': 'other', 'utm_medium': 'cpc'}, None, 'social'),
    ({'utm_source': 'yandex', 'utm_medium': 'email'}, None, 'social'),
])
def test_yandex_direct_source_only_for_paid_markers(app, utm, referrer, expected):
    with app.test_request_context('/'):
        assert funnel.classify_source(None, utm, referrer) == expected


def test_long_campaign_fits_funnel_events_and_signup_attribution(app):
    client = app.test_client()
    campaign = 'long-campaign-' * 8
    client.get('/next', query_string={
        'utm_source': 'yandex', 'utm_medium': 'cpc', 'utm_campaign': campaign,
    })
    with client.session_transaction() as state:
        assert state['acq']['ref'] == campaign[:80]
        # A cookie issued before the limit may still carry the untrimmed value.
        state['acq'] = {**state['acq'], 'ref': campaign}
    client.post('/authorize/4/registration')
    with app.app_context():
        db = funnel._db()
        assert db.session.execute(db.text(
            "SELECT source, ref FROM funnel_events WHERE event = 'signup'"
        )).one() == ('yandex_direct', campaign[:80])
        assert db.session.execute(db.text(
            'SELECT acq_source, acq_ref FROM users WHERE id = 4'
        )).one() == ('yandex_direct', campaign[:80])


@pytest.mark.parametrize('case', ['delayed', 'different_browser', 'missing_analytics_table'])
def test_email_registration_after_old_signup_window(tmp_path, monkeypatch, case):
    import app as main
    from models import User, db
    from utils import mail

    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SECRET_KEY='test',
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'email-signup.sqlite'}",
    )
    db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    app.add_url_rule('/login', view_func=main.login, methods=['POST'])
    app.add_url_rule('/verify-code', view_func=main.verify_code, methods=['POST'])

    @app.get('/next')
    def next_page():
        return render_template_string('{{ take_metrika_goals() | tojson }}')

    with app.app_context():
        User.__table__.create(db.engine)
        db.session.add(User(email='reserved@example.test'))
        db.session.commit()
    monkeypatch.setattr(funnel, '_tables_ready', False)
    monkeypatch.setattr(funnel, 'ENABLED', True)
    monkeypatch.setattr(main, '_AUTH_RATE', main._dd(lambda: main._dd(main._dq)))
    monkeypatch.setattr(main, '_get_support_login_secret', lambda: None)
    monkeypatch.setattr(mail, 'is_configured', lambda: True)
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    codes = []
    monkeypatch.setattr(main, 'send_auth_email', lambda email, code: codes.append(code))
    funnel.install(app)

    if case == 'missing_analytics_table':
        with app.app_context(), db.engine.begin() as conn:
            conn.execute(db.text('DROP TABLE funnel_email_registrations'))

    address = 'student@example.test'
    client = app.test_client()
    assert client.post('/login', data={'email': address}).status_code == 302
    with app.app_context():
        user = User.query.filter_by(email=address).one()
        user.created_at -= timedelta(minutes=5)
        if case != 'missing_analytics_table':
            db.session.execute(db.text(
                'UPDATE funnel_email_registrations SET user_created_at = :created WHERE user_id = :u'
            ), {'created': user.created_at, 'u': user.id})
        db.session.commit()
    if case == 'different_browser':
        client = app.test_client()
        assert client.post('/login', data={'email': address}).status_code == 302
    verified = client.post('/verify-code?next=/next', data={'code': codes[-1]})
    assert verified.status_code == 302
    assert client.get('/next').data == (b'[]' if case == 'missing_analytics_table' else b'["signup"]')

    second_login = app.test_client()
    assert second_login.post('/login', data={'email': address}).status_code == 302
    verified = second_login.post('/verify-code?next=/next', data={'code': codes[-1]})
    assert verified.status_code == 302
    assert second_login.get('/next').data == b'[]'
