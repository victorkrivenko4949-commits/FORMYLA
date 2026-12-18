"""An unavailable grader must not record a wrong answer or lose a retry."""
import pytest


@pytest.fixture(params=['bank', 'set'])
def attempt(request, app, client, monkeypatch):
    from models import BankIssue, DailyTaskBank, User, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from daily_tasks.services import today_in_user_tz

    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    monkeypatch.setattr('services.insight_queue.enqueue_screen', lambda **kw: None)
    monkeypatch.setattr('services.daily_task_rotation.record_daily_answer', lambda *args: None)
    monkeypatch.setattr('services.probnik_daily.maybe_finish_probnik_day', lambda uid: None)
    user = User(email='daily-retry@test.local', nickname='daily-retry', role='student')
    db.session.add(user)
    db.session.flush()
    uid = user.id
    day = today_in_user_tz()
    if request.param == 'bank':
        task = DailyTaskBank(subtopic='G9_T06', section='algebra', level=3,
                             statement='Сколько будет два плюс два?', answer='4',
                             solution='Сложим два и два.', position=1, source_model='test')
        db.session.add(task)
        db.session.flush()
        item_id = task.id
        row = BankIssue(task_id=item_id, user_id=uid, issued_date=day,
                        subtopic=task.subtopic, level=task.level)
    else:
        daily = DailyTaskSet(user_id=uid, target_date=day, status='ready')
        db.session.add(daily)
        db.session.flush()
        row = DailyTaskItem(daily_set_id=daily.id, position=1, task_text='Сколько будет два плюс два?',
                            correct_answer='4', solution='Сложим два и два.', status='approved')
    db.session.add(row)
    db.session.commit()
    if request.param == 'set':
        item_id = row.id
    cls, pk, initial_xp = type(row), row.id, user.experience_points or 0
    with client.session_transaction() as sess:
        sess['_user_id'] = str(uid)
        sess['_fresh'] = True

    def send():
        return client.post(f'/daily_tasks/{item_id}/submit_ai?source={request.param}',
                           json={'user_answer': '4', 'user_solution': 'Дважды два равно четырём.'})

    def read():
        db.session.expire_all()
        saved = db.session.get(cls, pk)
        delta = (db.session.get(User, uid).experience_points or 0) - initial_xp
        return saved.user_answer, saved.is_correct, saved.answered_at, bool(saved.xp_awarded), delta
    return send, read


@pytest.mark.parametrize('bad', [
    RuntimeError('checker failed'), TimeoutError('no response'), None, {},
    {'is_correct': 'false'}, {'is_correct': True, 'score': 'NaN'},
    {'status': 'failed', 'is_correct': False, 'ai_failure': True, 'score': 0.0},
    {'status': 'processing', 'is_correct': False},
    {'status': 'success', 'is_correct': False, 'ai_failure': True},
])
def test_failure_leaves_attempt_open(attempt, monkeypatch, bad):
    send, read = attempt

    def check(**kw):
        if isinstance(bad, Exception):
            raise bad
        return bad

    monkeypatch.setattr('services.solution_check_pipeline.check_solution', check)
    before = read()
    response = send()
    assert response.status_code == 503
    data = response.get_json()
    assert data['retryable'] and data['status'] == 'error'
    assert 'correct_answer' not in data and 'is_correct' not in data
    assert read() == before


def test_retake_after_ocr_and_checker_error(attempt, monkeypatch):
    send, read = attempt
    checks = iter([
        {'ocr_failed': True, 'feedback': 'Нечёткое фото'},
        None,
        {'is_correct': True, 'score': 1, 'feedback': 'Верно'},
    ])
    monkeypatch.setattr('services.solution_check_pipeline.check_solution', lambda **kw: next(checks))
    before = read()
    assert send().status_code == 422
    assert send().status_code == 503
    assert read() == before
    assert send().status_code == 200
    saved = read()
    assert saved[:2] == ('4', True)
    assert saved[2] is not None and saved[3:] == (True, 5)
    assert send().status_code == 409
    assert read() == saved


def test_explicit_incorrect_verdict_is_not_regraded_by_short_answer(attempt, monkeypatch):
    send, read = attempt
    monkeypatch.setattr('services.solution_check_pipeline.check_solution',
                        lambda **kw: {'is_correct': False, 'score': 0, 'feedback': ''})
    result = send()
    assert result.status_code == 200
    assert result.get_json()['is_correct'] is False
    saved = read()
    assert saved[:2] == ('4', False)
    assert saved[3:] == (False, 0)

def test_failed_commit_is_retryable(attempt, monkeypatch):
    from models import db
    send, read = attempt
    before = read()
    pending = []

    def checker(**kw):
        pending.append(True)
        return {'status': 'success', 'is_correct': True, 'score': 1}

    monkeypatch.setattr('services.solution_check_pipeline.check_solution', checker)
    commit = db.session.commit

    def fail_commit():
        if pending and pending.pop():
            raise RuntimeError('simulated write error')
        return commit()

    with monkeypatch.context() as patch:
        patch.setattr(db.session, 'commit', fail_commit)
        result = send()
    assert result.status_code == 503
    assert result.get_json()['retryable']
    assert read() == before
    assert send().status_code == 200
    assert read()[3:] == (True, 5)
