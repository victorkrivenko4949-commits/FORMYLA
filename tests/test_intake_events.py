"""Events from real survey routes and commits, including retries and retakes."""
import json

import pytest


@pytest.fixture
def survey(app, auth_client, test_user, monkeypatch):
    from models import db
    from routes.intake import intake_bp
    from services import funnel

    if intake_bp.name not in app.blueprints:
        app.register_blueprint(intake_bp)
    monkeypatch.setattr(funnel, '_tables_ready', False)
    monkeypatch.setattr(funnel, 'ENABLED', True)
    funnel.install(app)
    monkeypatch.setattr('curator.monthly_cycle.build_or_get_cycle', lambda *a: None)
    monkeypatch.setattr('routes.intake._daily_focus_picker', lambda: None)
    test_user.role = 'student'
    db.session.commit()
    with auth_client.session_transaction() as sess:
        sess['_csrf_token'] = 'valid'
        sess['acq'] = {'ref': 'private'}

    def post(endpoint, **data):
        body = {'data': data} if endpoint == 'preferences' else {'json': data}
        return auth_client.post('/intake/' + endpoint, **body,
                                headers={'Referer': 'https://example.invalid/?code=private'})

    return post


def _events(*names):
    from models import db
    rows = db.session.execute(db.text(
        "SELECT event, props, ref, referrer FROM funnel_events WHERE event LIKE 'intake_%' ORDER BY id"
    )).all()
    assert all(not row.ref and not row.referrer for row in rows)
    return [(r.event, json.loads(r.props)) for r in rows if not names or r.event in names]


def test_quick_receipts_and_voluntary_changes(survey):
    post = survey
    first = post('start').json
    assert post('answer', qid='class', key='4').status_code == 400
    assert post('answer', qid='untrusted', key='private').json == first
    assert _events() == [('intake_step_v1', {'step': 'class', 'track': 'quick'})] * 2
    for _ in range(2):
        assert post('answer', qid='class', key='9').json['redirect_url'] == '/daily_tasks/'
    assert post('start').json['done']
    assert _events('intake_answer', 'intake_finish_v1', 'intake_done') == [
        ('intake_answer', {'qid': 'class', 'track': 'quick'}),
        ('intake_finish_v1', {'track': 'quick'}),
        ('intake_done', {'quick_start': True, 'daily_tasks': 10}),
    ]
    assert post('preferences', qid='goal', key='region').status_code == 403
    assert post('preferences', qid='class', key='8', csrf_token='valid').status_code == 400
    for goal in ('region', 'region', 'just_grow'):
        assert post('preferences', qid='goal', key=goal, csrf_token='valid').status_code == 303
    assert _events('intake_preference_v1') == [('intake_preference_v1', {'qid': 'goal'})] * 2
    assert len(_events()) == 7


@pytest.mark.parametrize('role', ('teacher', 'parent'))
def test_role_finishes_without_recording_a_class(survey, role):
    survey('start')
    for _ in range(2):
        survey('answer', qid='class', key=role)
    assert _events() == [
        ('intake_step_v1', {'step': 'class', 'track': 'quick'}),
        ('intake_finish_v1', {'track': 'role'}),
    ]


def test_old_question_can_finish_without_an_extra_answer(survey, test_user):
    from models import db
    from models_curator import CuratorState
    state = {'step': 'q2', 'answers': {'class': '8'}}
    db.session.add(CuratorState(user_id=test_user.id, prep_state=json.dumps({'_intake_session': state})))
    db.session.commit()
    assert survey('start').json['quick_grade'] == '8'
    assert survey('answer', qid='quick_start', key='8', csrf_token='valid').json['done']
    assert _events('intake_step_v1', 'intake_answer', 'intake_finish_v1') == [
        ('intake_step_v1', {'step': 'goal', 'track': 'full'}),
        ('intake_finish_v1', {'track': 'quick'}),
    ]


@pytest.mark.parametrize('confirmed,skips', [('region', (1, 3, 5)), ('just_grow', (2, 4))])
def test_full_issuance_back_anchor_skip_and_repeat_completion(survey, monkeypatch, confirmed, skips):
    post = survey
    tasks = [dict(db_id=i, section='logic', statement='Q', answer='28') for i in range(101, 106)]
    monkeypatch.setattr('services.intake_service.pick_anchors', lambda grade: (tasks, {}))
    post('start')
    post('answer', qid='class', key='9')
    post('restart')
    post('start')
    answers = [('class', '8'), ('goal', 'region'), ('experience', 'participated'),
               ('weak_sections', 'logic')]
    for qid, key in answers:
        response = post('answer', qid=qid, key=key).json
        if qid == 'goal':
            assert post('answer', qid=qid, key='just_grow').json == response
            assert post('back', step='q3').json['question']['id'] == 'goal'
            assert post('answer', qid=qid, key=confirmed).json == response
    assert response['anchor']['anchor_idx'] == 1
    assert post('anchor', task_id=101, answer='2 8').status_code == 422
    for i in range(1, 6):
        result = post('anchor', task_id=100 + i, answer='__skip__' if i in skips else '28').json
        if i == 1:
            assert post('anchor', task_id=101, answer='28').json == result
    assert result['done'] and post('anchor', task_id=105, answer='28').json['done']
    assert _events()[-2:] == [
        ('intake_anchor_skip_v1' if 5 in skips else 'intake_anchor_answer_v1',
         {'qid': 'anchor_5', 'track': 'full'}),
        ('intake_finish_v1', {'track': 'full'}),
    ]
    assert _events('intake_finish_v1') == [
        ('intake_finish_v1', {'track': 'quick'}), ('intake_finish_v1', {'track': 'full'}),
    ]
    assert len(_events('intake_done')) == 1
    assert _events('intake_answer')[1:] == [
        ('intake_answer', {'qid': qid, 'track': 'full'})
        for qid in ('class', 'goal', 'goal', 'experience', 'weak_sections')
    ]
    assert _events('intake_step_v1')[1:] == [
        ('intake_step_v1', {'step': step, 'track': 'full'})
        for step in ('class', 'goal', 'experience', 'experience', 'goal', 'experience', 'weak_sections',
                     'anchor_1', 'anchor_2', 'anchor_2', 'anchor_3', 'anchor_4', 'anchor_5')
    ]
    assert _events('intake_anchor_skip_v1', 'intake_anchor_answer_v1') == [
        ('intake_anchor_skip_v1' if i in skips else 'intake_anchor_answer_v1',
         {'qid': f'anchor_{i}', 'track': 'full'}) for i in range(1, 6)
    ]


@pytest.mark.parametrize('step,endpoint,request_data', [
    ('q5', 'answer', dict(qid='weak_sections', key='geometry')),
    ('q6', 'answer', dict(qid='commitment', key='no')),
    ('q6', 'start', {}),
])
def test_no_bank_or_legacy_commitment(survey, monkeypatch, test_user, step, endpoint, request_data):
    from models import db
    from models_curator import CuratorState
    monkeypatch.setattr('services.intake_service.pick_anchors', lambda grade: ([], {}))
    state = {'step': step, 'answers': {'class': '8'}}
    if step == 'q6':
        state['answers']['weak_sections'] = 'geometry'
    db.session.add(CuratorState(user_id=test_user.id, prep_state={'_intake_session': state}))
    db.session.commit()
    assert survey(endpoint, **request_data).json['done']
    assert survey('start').json['done']
    events = _events()
    if step == 'q5':
        assert events.pop(0) == ('intake_answer', {'qid': 'weak_sections', 'track': 'full'})
    elif endpoint == 'answer':
        assert events.pop(0) == ('intake_answer', {'qid': 'commitment', 'track': 'full'})
    assert events == [
        ('intake_finish_v1', {'track': 'full'}),
        ('intake_done', {'daily_tasks': 10, 'anchors_correct': 0}),
    ]


def test_measurement_error_after_commit_cannot_undo_a_step(survey, monkeypatch):
    from services import intake_service
    survey('restart')
    survey('start')

    def broken(previous, state):
        raise TypeError('unexpected old data')

    monkeypatch.setattr(intake_service, '_record_advance', broken)
    saved = survey('answer', qid='class', key='8')
    assert saved.status_code == 200 and saved.json['question']['id'] == 'goal'
    assert survey('start').json == saved.json
    assert not _events('intake_answer')
