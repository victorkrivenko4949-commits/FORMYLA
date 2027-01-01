"""The first class choice, voluntary edits and unfinished diagnostics."""
import json
import re
from pathlib import Path

import pytest
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader


@pytest.fixture
def intake_client(app, auth_client, test_user, monkeypatch):
    from routes.intake import intake_bp
    from models import db
    if intake_bp.name not in app.blueprints:
        app.register_blueprint(intake_bp)
    app.jinja_loader = ChoiceLoader([
        DictLoader({'base.html': '{% block extra_css %}{% endblock %}{% block content %}{% endblock %}'}),
        FileSystemLoader(str(Path(__file__).resolve().parents[1] / 'templates')),
    ])
    test_user.role = 'student'
    db.session.commit()
    with auth_client.session_transaction() as sess:
        sess['_csrf_token'] = 'quick-test'
    monkeypatch.setattr('curator.monthly_cycle.build_or_get_cycle', lambda *args: None)
    return auth_client


def _profile(user):
    from services.intake_service import _prep_state_dict
    from models_curator import CuratorState
    cs = CuratorState.query.filter_by(user_id=user.id).one()
    return cs, _prep_state_dict(cs)


def _start(client, grade='9'):
    first = client.post('/intake/start', json={}).get_json()
    assert first['total_questions'] == 1 and first['question']['id'] == 'class'
    return client.post('/intake/answer', json=dict(qid='class', key=grade)).get_json()


@pytest.mark.parametrize('grade', ['5', '9', '11'])
def test_first_class_is_enough_and_retry_is_safe(intake_client, test_user, grade, monkeypatch):
    from models import db
    from services import intake_service as service
    monkeypatch.setattr(service, 'pick_anchors', lambda *_: pytest.fail('unexpected diagnostic'))
    client = intake_client
    xp = test_user.experience_points or 0
    res = _start(client, grade)
    assert res['done'] and res['redirect_url'] == '/daily_tasks/'
    assert res['result']['quick_start'] and res['result']['anchors_count'] == 0
    assert client.post('/intake/answer', json=dict(qid='class', key='8')).json['redirect_url'] == '/daily_tasks/'
    db.session.expire_all()
    cs, ps = _profile(test_user)
    assert cs.grade == test_user.preferred_grade == int(grade)
    assert cs.onboarding_done and test_user.onboarded_at and test_user.experience_points == xp + 20
    assert '_intake_session' not in ps
    saved = ps['intake']
    assert saved['answers'] == {'class': grade}
    assert saved['completed'] and saved['skip_probe'] and saved['quick_start']
    assert saved['goal'] is None and not saved['goal_auto'] and saved['experience'] is None
    assert not saved['weak_sections'] and not saved['anchor_results']
    assert service.next_preference_from_intake(saved) == 'goal'


def test_existing_first_question_and_legacy_partial_test(intake_client, test_user):
    from models import db
    from models_curator import CuratorState
    state = dict(step='q1', answers={})
    cs = CuratorState(user_id=test_user.id, prep_state=json.dumps({'_intake_session': state}))
    db.session.add(cs)
    db.session.commit()
    client = intake_client
    assert client.post('/intake/start', json={}).json['total_questions'] == 1
    state.update(step='anchors', answers={'class': '8', 'goal': 'just_grow'},
                 current_anchor_idx=1,
                 anchor_tasks=[dict(db_id=i, section='logic', statement='Q', answer='9') for i in (1, 2)],
                 anchor_results=[dict(task_id=1, correct=True, section='logic', user_answer='9')])
    cs.prep_state = json.dumps({'_intake_session': state})
    cs.level_mu, cs.level_by_section = 3.7, '{"logic":3}'
    db.session.commit()
    assert client.post('/intake/start', json={}).json['quick_grade'] == '8'
    payload = dict(qid='quick_start', key='8')
    assert client.post('/intake/answer', json=payload).status_code == 403
    payload['csrf_token'] = 'quick-test'
    assert client.post('/intake/answer', json=dict(payload, key='7')).status_code == 400
    reply = client.post('/intake/answer', json=payload).json
    assert reply['redirect_url'] == '/daily_tasks/'
    assert len(reply['result']['anchor_solutions']) == 1
    cs, ps = _profile(test_user)
    assert (cs.level_mu, cs.level_by_section) == (3.7, '{"logic":3}')
    assert ps['intake']['answers'] == state['answers']
    assert ps['intake']['anchor_results'] == state['anchor_results']


@pytest.mark.parametrize('saved_step', [None, 'q2'])
def test_old_completed_skip_can_actually_finish(intake_client, test_user, saved_step):
    from models import db
    from models_curator import CuratorState
    old = {'intake': {'completed': True, 'skipped': True, 'skip_probe': True},
           'guest_start_v1': {'solved': 2, 'first': 1}}
    if saved_step:
        old['_intake_session'] = {'step': saved_step, 'answers': {'class': '8'}}
    db.session.add(CuratorState(user_id=test_user.id, prep_state=json.dumps(old), level_mu=3.2))
    db.session.commit()
    client = intake_client
    page = client.post('/intake/start', json={}).json
    assert not page['done'] and page['step'] == (saved_step or 'q1')
    if saved_step:
        assert page['quick_grade'] == '8'
        answer = dict(qid='quick_start', key='8', csrf_token='quick-test')
    else:
        assert page['total_questions'] == 1
        answer = dict(qid='class', key='8')
    assert client.post('/intake/answer', json=answer).json['redirect_url'] == '/daily_tasks/'
    xp = test_user.experience_points
    assert client.post('/intake/answer', json=answer).json['redirect_url'] == '/daily_tasks/'
    db.session.expire_all()
    cs, ps = _profile(test_user)
    assert ps['intake']['completed'] and not ps['intake'].get('skipped')
    assert ps['intake']['answers'] == {'class': '8'} and '_intake_session' not in ps
    assert ps['guest_start_v1'] == old['guest_start_v1'] and cs.level_mu == 3.2
    assert test_user.experience_points == xp


@pytest.mark.parametrize('draft', [
    {'step': 'q1'},
    {'step': 'q2', 'answers': {}},
    {'step': 'unknown', 'answers': {'class': '8', 'goal': 'region'}},
    {'step': 'anchors', 'anchor_tasks': None, 'answers': {'class': '7'}},
    {'step': 'anchors', 'anchor_tasks': [{}], 'answers': {'class': '6'}},
    {'step': 'anchors', 'anchor_tasks': [dict(db_id='old', statement='Q', answer='2')],
     'answers': {'class': '7'}},
    'broken',
])
def test_incomplete_drafts_request_class_instead_of_getting_stuck(intake_client, test_user, draft):
    from models import db
    from models_curator import CuratorState
    db.session.add(CuratorState(user_id=test_user.id, prep_state={'_intake_session': draft}))
    db.session.commit()
    reply = _start(intake_client, grade='10')
    assert reply['redirect_url'] == '/daily_tasks/'
    saved = _profile(test_user)[1]['intake']
    assert saved['class_level'] == 10 and not saved['anchor_results']
    if isinstance(draft, dict) and draft.get('step') == 'unknown':
        assert saved['goal'] == 'region'


def test_completed_profile_without_diagnostics_does_not_redo_intake(intake_client, test_user):
    from models import db
    from models_curator import CuratorState
    old = {'intake': {'completed': True, 'class_level': 7, 'skip_probe': True,
                      'anchor_results': None, 'anchor_solutions': None}}
    db.session.add(CuratorState(user_id=test_user.id, prep_state=old))
    db.session.commit()
    response = intake_client.post('/intake/start', json={}).json
    assert response['done'] and response['result']['class_level'] == 7
    assert not response['result']['anchors_count'] and response['result']['anchor_solutions'] == []
    assert _profile(test_user)[1] == old


def test_old_first_step_and_landing_only_suggests_an_olympiad(intake_client, test_user, monkeypatch):
    from services import daily_olympiad
    from services.olympiad_landing import LANDING_FOCUS_SESSION_KEY
    from models import db
    from models_curator import CuratorState
    old = dict(step='q1', total_questions=5, answers={})
    db.session.add(CuratorState(user_id=test_user.id, prep_state={'_intake_session': old}))
    db.session.commit()
    with intake_client.session_transaction() as sess:
        sess[LANDING_FOCUS_SESSION_KEY] = 'example'
    assert _start(intake_client)['redirect_url'] == '/daily_tasks/'
    monkeypatch.setattr(daily_olympiad, 'user_cycle_grade', lambda uid: 9)
    monkeypatch.setattr(daily_olympiad, 'user_olympiad', lambda uid: None)
    monkeypatch.setattr(daily_olympiad, 'focus_choices',
                        lambda grade, uid: [dict(slug='example', name='Пример')])
    _, before = _profile(test_user)
    assert before['intake']['goal'] is None
    assert before['intake']['answers'] == {'class': '9'}
    html = intake_client.get('/intake/preferences').get_data(as_text=True)
    assert 'Выбрать «Пример»' in html and 'action="/daily_tasks/focus"' in html
    monkeypatch.setattr(daily_olympiad, 'focus_choices', lambda grade, uid: [])
    assert 'Выбрать «Пример»' not in intake_client.get('/intake/preferences').get_data(as_text=True)
    db.session.expire_all()
    assert _profile(test_user)[1] == before


def test_preferences_are_optional_separate_and_preserve_progress(intake_client, test_user):
    from services import intake_service as service
    from models import db
    c, path = intake_client, '/intake/preferences'
    assert c.get(path).location.endswith('/intake/')
    _start(c)
    cs, ps = _profile(test_user)
    cs.level_mu, cs.level_by_theme = 3.2, '{"theme":"kept"}'
    ps['learning_goal'] = 'win'
    cs.prep_state = json.dumps(ps)
    db.session.commit()
    xp, date = test_user.experience_points, ps['intake']['completed_at']
    assert c.post(path, data={'qid': 'goal', 'key': 'region'}).status_code == 403
    def post(qid, key, **extra):
        return c.post(path, data=dict(qid=qid, key=key, csrf_token='quick-test', **extra))
    for qid, value in [('class', '7'), ('goal', 'other'), ('experience', ['none', 'participated']),
                       ('weak_sections', ['logic', 'dont_know']), ('weak_sections', ['logic', 'logic'])]:
        assert post(qid, value).status_code == 400
    assert service.next_preference(test_user.id) == 'goal'
    assert post('goal', 'dont_know', next='continue').location.endswith('?step=experience')
    assert service.next_preference(test_user.id) == 'experience'
    assert c.get(path + '?step=weak_sections').status_code == 200
    assert post('weak_sections', ['geometry', 'logic']).status_code == 303
    assert service.next_preference(test_user.id) == 'experience'
    assert post('experience', 'none').location.endswith('/daily_tasks/')
    assert service.next_preference(test_user.id) is None
    assert _profile(test_user)[1]['intake']['goal'] is None
    assert post('goal', 'region').status_code == 303
    assert re.search(r'value="region"\s+checked', c.get(path + '?step=goal').get_data(as_text=True))
    db.session.expire_all()
    cs, ps = _profile(test_user)
    saved = ps['intake']
    assert saved['answers'] == dict(goal='region', experience='none', weak_sections='geometry,logic', **{'class': '9'})
    assert saved['weak_sections'] == ['geometry', 'logic'] and saved['weak_priority']
    assert saved['goal'] == 'region' and not saved['goal_auto']
    assert saved['completed_at'] == date and ps['learning_goal'] == 'win'
    assert (cs.level_mu, cs.level_by_theme, test_user.experience_points) == (3.2, '{"theme":"kept"}', xp)


def test_manual_restart_keeps_full_diagnostic_but_no_new_xp(intake_client, test_user, monkeypatch):
    from services import intake_service as service
    from services.intake_questions import compute_prior
    c = intake_client
    _start(c)
    xp = test_user.experience_points
    assert c.post('/intake/restart').json['done']
    task = dict(db_id=2, section='logic', statement='Q', answer='1')
    monkeypatch.setattr(service, 'pick_anchors', lambda g: ([task], {}))
    res = c.post('/intake/start', json={}).json
    assert res['total_questions'] == 4
    for key, answer in [('class', '8'), ('goal', 'dont_know'), ('experience', 'school_prize'),
                        ('weak_sections', 'dont_know')]:
        assert res['question']['id'] == key and not res['quick_grade']
        res = c.post('/intake/answer', json=dict(qid=key, key=answer)).json
    assert res['anchor']['task_id'] == 2 and not res['quick_grade']
    final = c.post('/intake/anchor', json=dict(task_id=2, answer='__skip__')).json['result']
    assert not final['quick_start'] and final['anchors_count'] == 0
    assert final['anchor_solutions'][0]['skipped'] and final['goal'] is None
    assert c.post('/intake/start', json={}).json['result']['anchors_count'] == 0
    assert final['prior_mu'] == compute_prior({'experience': 'school_prize'}, []).prior_mu
    assert test_user.experience_points == xp and not service.next_preference(test_user.id)
    assert _profile(test_user)[1]['intake_history'][-1]['quick_start']


@pytest.mark.parametrize('role', ['teacher', 'parent'])
def test_first_question_roles_keep_their_own_path(intake_client, test_user, role):
    result = _start(intake_client, role)
    assert result['role'] == test_user.role == role
    assert result['redirect_url'] == '/' + role
    assert intake_client.get('/intake/preferences').status_code == 403
    assert 'intake' not in _profile(test_user)[1]
