"""An explicit guest save follows the same account through a real intake."""
import json
import threading

import pytest
from flask_login import login_user

from services import guest_start as warmup

ROUND = '[[1,2],[4],[8,12]]'
TOKEN = 'guest-save-test'


@pytest.mark.parametrize('raw', [
    None, 'bad', '[]', '{}', '[[],[4],[6]]', '[[2],[4],[6],[]]',
    '[[1],[4],[6]]', '[[2,1],[4],[6]]', '[[3,3],[4],[6]]',
    '[[true,2],[4],[6]]', '[[2],[4],[6.0]]', '[[2],[4],[45,6]]', ' ' * 129,
])
def test_incomplete_or_invalid_round(raw):
    assert warmup.grade(raw) is None


def test_score_is_recomputed_without_a_minimum():
    assert warmup.grade(ROUND) == {'solved': 2, 'first': 1}
    assert warmup.grade('[[1,3],[0,2],[8,12]]') == {'solved': 0, 'first': 0}
    assert warmup.grade('[[2],[4],[6]]') == {'solved': 3, 'first': 3}


@pytest.fixture
def visit(app, test_user, monkeypatch):
    from models import db
    from routes.intake import intake_bp
    from services import funnel

    if intake_bp.name not in app.blueprints:
        app.register_blueprint(intake_bp)
    warmup.install(app)
    test_user.role = 'student'
    db.session.commit()
    client = app.test_client()
    events = []
    monkeypatch.setattr(funnel, 'track', lambda name, *a, **kw: events.append(name))
    monkeypatch.setattr('curator.monthly_cycle.build_or_get_cycle', lambda *args: None)

    @app.post('/test-sign-in')
    def enter():
        login_user(test_user)
        return 'ok'

    with client.session_transaction() as sess:
        sess['_csrf_token'] = TOKEN
    return client, events


def _save(client, csrf=TOKEN, raw=ROUND):
    return client.post('/intake/guest-save', data={'csrf_token': csrf, 'answers': raw})


def _select_class(client):
    assert client.post('/intake/start', json={}).get_json()['question']['id'] == 'class'
    result = client.post('/intake/answer', json={'qid': 'class', 'key': '9'}).get_json()
    assert result['redirect_url'] == '/daily_tasks/'


def _state(user):
    from models_curator import CuratorState
    from services.intake_service import _prep_state_dict
    return _prep_state_dict(CuratorState.query.filter_by(user_id=user.id).first())


def test_save_waits_for_class_and_does_not_grant_task_rewards(visit, test_user):
    client, events = visit
    before = test_user.experience_points or 0
    response = _save(client)
    assert response.status_code == 303 and response.location == '/login'
    cookie = client.get_cookie(warmup.COOKIE)
    assert cookie.http_only and cookie.same_site == 'Lax' and cookie.max_age == warmup.TTL
    assert client.post('/test-sign-in').status_code == 200
    assert client.get_cookie(warmup.COOKIE) is None
    assert warmup.KEY not in _state(test_user)
    _select_class(client)
    assert _state(test_user)[warmup.KEY] == {'solved': 2, 'first': 1}
    assert test_user.experience_points == before + 20  # existing intake reward only
    assert events == ['guest_start_save_v1', 'guest_start_saved_v1']
    assert _save(client).location == '/daily_tasks/'
    with client.session_transaction() as sess:
        assert warmup.KEY not in sess and sess['guest_start_notice'] == test_user.id


@pytest.mark.parametrize('csrf,raw', [('', ROUND), ('ошибка', ROUND), (TOKEN, '[[2]]')])
def test_stale_or_invalid_save_offers_retry(visit, csrf, raw):
    client, events = visit
    assert _save(client, csrf, raw).location == '/about?guest_retry=1#warmup'
    assert not events and client.get_cookie(warmup.COOKIE) is None


@pytest.mark.parametrize('kind', ['changed', 'other_session', 'expired'])
def test_only_the_originating_session_can_import_an_unexpired_round(visit, test_user, monkeypatch, kind):
    client, events = visit
    _save(client)
    if kind == 'changed':
        client.set_cookie(warmup.COOKIE, 'x' + client.get_cookie(warmup.COOKIE).value)
    elif kind == 'other_session':
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'a different browser'
    else:
        monkeypatch.setattr(warmup, 'TTL', -1)
    client.post('/test-sign-in')
    _select_class(client)
    assert warmup.KEY not in _state(test_user)
    assert events == ['guest_start_save_v1']


@pytest.mark.parametrize('role', ['teacher', 'parent'])
def test_role_choice_does_not_import_student_work(visit, test_user, role):
    client, events = visit
    _save(client)
    client.post('/test-sign-in')
    client.post('/intake/start', json={})
    client.post('/intake/answer', json={'qid': 'class', 'key': role})
    assert test_user.role == role and warmup.KEY not in _state(test_user)
    with client.session_transaction() as sess:
        assert warmup.KEY not in sess
    assert events == ['guest_start_save_v1']


@pytest.mark.parametrize('existing', [True, False])
def test_existing_text_profile_keeps_its_progress(visit, test_user, existing):
    from models import db
    from models_curator import CuratorState
    client, events = visit
    data = {'intake': {'completed': True}, 'custom': {'plan': [1, 2, 3]}}
    if existing:
        data[warmup.KEY] = {'solved': 3, 'first': 3}
    db.session.add(CuratorState(user_id=test_user.id, prep_state=json.dumps(data)))
    db.session.commit()
    _save(client)
    client.post('/test-sign-in')
    data.setdefault(warmup.KEY, {'solved': 2, 'first': 1})
    assert _state(test_user) == data
    assert ('guest_start_saved_v1' in events) is not existing


def test_mail_worker_reads_a_snapshot_not_an_orm_instance(monkeypatch):
    from types import SimpleNamespace
    from services import email_service
    user = SimpleNamespace(email='pupil@example.invalid', nickname='Ученик')
    queued = []
    monkeypatch.setattr(threading.Thread, 'start', lambda t: queued.append(t))
    sent = []
    monkeypatch.setattr(email_service, 'send_email', lambda *args, **kw: sent.append(args))
    email_service.queue_welcome_email(user)
    user.email = None
    queued.pop().run()
    assert sent[0][0] == 'pupil@example.invalid'
    assert 'Выбрать класс' in sent[0][2] and '6 вопросов' not in sent[0][2]


def test_reauth_before_choosing_grade_keeps_pending_result(visit, test_user):
    client, events = visit
    _save(client)
    client.post('/test-sign-in')
    client.post('/test-sign-in')
    _select_class(client)
    assert _state(test_user)[warmup.KEY]['solved'] == 2
    assert events.count('guest_start_saved_v1') == 1


def test_wrong_account_cannot_take_a_pending_result(visit, test_user):
    client, events = visit
    _save(client)
    client.post('/test-sign-in')
    with client.session_transaction() as sess:
        _, until, result = sess[warmup.KEY]
        sess[warmup.KEY] = (test_user.id + 1, until, result)
    _select_class(client)
    assert warmup.KEY not in _state(test_user)
    assert events == ['guest_start_save_v1']


def test_tracking_failure_does_not_block_a_student(visit, test_user, monkeypatch):
    from services import funnel
    client, _ = visit

    def fail(*args, **kwargs):
        raise RuntimeError('tracker offline')

    monkeypatch.setattr(funnel, 'track', fail)
    assert _save(client).location == '/login'
    client.post('/test-sign-in')
    _select_class(client)
    assert _state(test_user)[warmup.KEY]['solved'] == 2
