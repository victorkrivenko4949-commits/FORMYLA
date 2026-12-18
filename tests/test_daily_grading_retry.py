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


def test_first_verdict_stays_after_solution_is_returned(attempt, monkeypatch):
    send, read = attempt
    calls = []

    def checker(**kw):
        calls.append(True)
        return {'is_correct': len(calls) > 1, 'score': 0, 'feedback': 'Проверь второй шаг.'}

    monkeypatch.setattr('services.solution_check_pipeline.check_solution', checker)
    first = send()
    assert first.status_code == 200 and first.get_json()['solution']
    saved = read()
    assert saved[:2] == ('4', False)
    second = send()
    assert second.status_code == 409
    assert second.get_json()['already_answered'] and not second.get_json()['is_correct']
    assert read() == saved and len(calls) == 1


def test_late_checker_cannot_overwrite_answer_from_another_tab(attempt, monkeypatch):
    from datetime import datetime
    from daily_tasks.models import DailyTaskItem
    from models import BankIssue, db
    from daily_tasks import routes

    send, read = attempt
    row = DailyTaskItem.query.first() or BankIssue.query.one()
    table, pk = type(row), row.id

    def stale(**kwargs):
        # Imitate a different request that committed while the grader was busy.
        table.query.filter_by(id=pk).update(
            {table.user_answer: '3', table.is_correct: False, table.answered_at: datetime.utcnow()},
            synchronize_session=False,
        )
        db.session.commit()
        return dict(is_correct=True, score=1, feedback='Запоздалый результат')

    monkeypatch.setattr(routes, '_daily_check', stale)
    response = send()
    assert response.status_code == 409
    saved = read()
    assert saved[:2] == ('3', False)
    assert saved[3:] == (False, 0)


def test_other_task_credit_is_preserved_in_same_session(attempt, monkeypatch):
    from models import User, db
    from daily_tasks import routes

    send, read = attempt
    def checker(**kw):
        # A concurrent success on another task must not be overwritten by a stale total.
        user = User.query.filter_by(nickname='daily-retry').one()
        User.query.filter_by(id=user.id).update(
            {User.experience_points: (user.experience_points or 0) + 5,
             User.total_problems_solved: (user.total_problems_solved or 0) + 1},
            synchronize_session=False,
        )
        return {'is_correct': True, 'score': 1, 'feedback': 'OK'}

    monkeypatch.setattr(routes, '_daily_check', checker)
    assert send().status_code == 200
    assert read()[3:] == (True, 10)
    assert User.query.filter_by(nickname='daily-retry').one().total_problems_solved == 2


def test_legacy_invalid_photo_does_not_spend_the_attempt(app, auth_client, daily_set_with_items, monkeypatch):
    from daily_tasks.models import DailyTaskItem
    from daily_tasks import services
    from models import db
    import io

    monkeypatch.setattr(services, '_HAVE_OPENROUTER', False)
    item = DailyTaskItem.query.filter_by(daily_set_id=daily_set_with_items.id).first()
    url = f'/daily_tasks/{item.id}/submit'
    response = auth_client.post(url, data={
        'answer': item.correct_answer or '1', 'solution_method': 'photo',
        'solution_photo': (io.BytesIO(b'not a photo'), 'damaged.jpg'),
    })
    assert response.status_code in (400, 413, 415, 422)
    db.session.refresh(item)
    assert item.user_answer is None and item.answered_at is None and not item.xp_awarded
    assert auth_client.post(url, json={'answer': item.correct_answer or '1'}).status_code == 200
