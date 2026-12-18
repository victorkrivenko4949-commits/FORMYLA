"""Регрессии выдачи задач банка через DailyTaskItem. Внешние проверки отключены."""
from datetime import date, timedelta
import json

import pytest

TOPIC = 'G9_T16'


@pytest.fixture
def student(app, monkeypatch):
    from models import User, db
    from daily_tasks import formyla_bank as fb, routes, services
    from services import daily_task_rotation as rotation, daily_debt, limits
    from services import theme_registry, daily_olympiad, level_engine, insight_queue
    from curator import monthly_cycle

    user = User(email='linked-daily@test.local', nickname='linked-daily', role='student')
    db.session.add(user)
    db.session.commit()
    monkeypatch.setenv('DAILY_BANK_PRIORITY', '1')
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    monkeypatch.setattr(fb, '_loaded', True)
    monkeypatch.setattr(fb, '_index', {})
    monkeypatch.setattr(fb, 'FALLBACK_ENABLED', True)
    monkeypatch.setattr(fb, '_student_grade', lambda uid, g: g)
    monkeypatch.setattr(theme_registry, 'theme_title', lambda t: t)
    monkeypatch.setattr(monthly_cycle, 'get_cycle_info',
                        lambda uid: {'active': True, 'current_theme': TOPIC})
    monkeypatch.setattr(daily_olympiad, 'user_cycle_grade', lambda uid: 9)
    monkeypatch.setattr(daily_debt, '_resolve_debt_grade_and_level', lambda uid: (9, 3))
    monkeypatch.setattr(level_engine, 'get_level_by_theme', lambda uid: {})
    monkeypatch.setattr(level_engine, 'get_state', lambda uid: {'mu': 3})
    monkeypatch.setattr(level_engine, 'maybe_weekly_level_up', lambda uid: {})
    monkeypatch.setattr(limits, 'limits_active', lambda user: False)
    monkeypatch.setattr(services, '_HAVE_OPENROUTER', False)
    monkeypatch.setattr(insight_queue, 'enqueue_screen', lambda **kw: None)
    monkeypatch.setattr(routes, 'credit_streak_day', lambda *a, **k: None)
    monkeypatch.setattr(routes, '_daily_check', lambda **kw: {
        'is_correct': kw['user_answer'] == '4', 'score': 1.0, 'feedback': 'Проверено'})
    monkeypatch.setattr(rotation, 'get_daily_task_count', lambda uid: 2)
    monkeypatch.setattr(rotation, '_get_route_ceiling', lambda uid: 3)
    monkeypatch.setattr(rotation, '_get_level_state', lambda uid: {})
    monkeypatch.setattr(rotation, '_get_allowed_difficulty', lambda *args: [3])
    monkeypatch.setattr(rotation, '_get_seen_task_ids', lambda uid: set())
    monkeypatch.setattr(rotation, '_get_onboarding', lambda uid: {'grade': 9})
    monkeypatch.setattr(rotation, '_current_context', lambda uid: None)
    monkeypatch.setattr(rotation, 'record_daily_answer', lambda *args: None)
    return user


def bank_task(text='Сколько будет два плюс два?'):
    from models import DailyTaskBank, db
    task = DailyTaskBank(subtopic=TOPIC, section='algebra', level=3, statement=text,
                         answer='4', solution='Два плюс два равно четырём.',
                         position=1, svg_path='test.svg', source_model='test')
    db.session.add(task)
    db.session.commit()
    return task


def test_set_owner_topup_no_reissue_and_no_double_progress(student):
    from models import BankIssue, db
    from daily_tasks import formyla_bank, services
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services import bank_daily, daily_task_rotation as rotation, daily_debt
    from services.next_action import _live_daily_progress
    from services.daily_bank_link import linked_task_id

    uid = student.id
    first = bank_task()
    assert rotation.pick_daily_set(uid, max_tasks=1)['count'] == 1
    item = DailyTaskItem.query.one()
    assert linked_task_id(item.gemini_spec_json) == first.id
    assert _live_daily_progress(uid) == (1, 0)
    assert bank_daily.pick_tasks(uid, TOPIC, 3, 5) == ([], True)
    assert formyla_bank.get_tasks(9, TOPIC, 3, user_id=uid) == []
    second = bank_task('Сколько будет три плюс один?')
    assert services.top_up_undersized_set_for_paid(student) == 1
    assert services.top_up_undersized_set_for_paid(student) == 0
    assert _live_daily_progress(uid) == (2, 0)
    assert not BankIssue.query.filter_by(user_id=uid).count()
    assert {linked_task_id(x.gemini_spec_json) for x in DailyTaskItem.query.all()} == {
        first.id, second.id}
    daily = DailyTaskSet.query.filter_by(user_id=uid).one()
    daily.target_date = date.today() - timedelta(days=1)
    db.session.commit()
    assert daily_debt.migrate_to_debt(uid, date.today()) == 2
    assert len(daily_debt.get_debt_items(uid)) == 2
    assert services.submit_answer(item.id, '4')['is_correct']
    assert item.xp_awarded and student.experience_points == 5
    assert not services.submit_answer(item.id, '4')['success']
    assert student.experience_points == 5
    debts = daily_debt.get_debt_items(uid)
    assert len(debts) == 1 and debts[0]['task_source'] == 'set' and debts[0]['id'] != item.id


@pytest.mark.parametrize("first, expected", [("3", 0), ("4", 5)])
def test_ai_answer_does_not_create_bank_debt_or_allow_second_credit(student, client, first, expected):
    from models import BankIssue, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services import daily_task_rotation as rotation, daily_debt
    from services.next_action import _live_daily_progress

    uid = student.id
    task = bank_task()
    assert rotation.pick_daily_set(uid, max_tasks=1)['count'] == 1
    item = DailyTaskItem.query.one()
    with client.session_transaction() as session:
        session['_user_id'] = str(uid)
        session['_fresh'] = True

    def send(key, source, answer):
        return client.post(f'/daily_tasks/{key}/submit_ai?source={source}',
                           json={'user_answer': answer, 'user_solution': 'Складываю два и два.'})

    assert send(item.id, 'set', first).status_code == 200
    assert send(item.id, 'set', '4').status_code == 409
    assert send(task.id, 'bank', '4').status_code == 404
    assert not BankIssue.query.filter_by(user_id=uid).count()
    assert _live_daily_progress(uid) == (1, 1)
    assert (student.experience_points or 0, student.total_problems_solved or 0) == (expected, int(expected > 0))
    assert item.user_answer == first
    DailyTaskSet.query.one().target_date = date.today() - timedelta(days=1)
    db.session.commit()
    assert daily_debt.migrate_to_debt(uid, date.today()) == 0
    assert daily_debt.get_debt_items(uid) == []


def test_skipped_day_answer_figure_history_and_jsonl_mirror(student, monkeypatch):
    from models import BankIssue
    from daily_tasks import formyla_bank as fb
    from daily_tasks.models import DailyTaskItem
    from services import daily_debt, bank_daily
    from services.daily_bank_link import linked_task_id

    task = bank_task()
    day = date.today() - timedelta(days=2)
    monkeypatch.setattr(fb, '_index', {(9, TOPIC, 3): [
        {'task_text': task.statement, 'position': 1, 'correct_answer': '4'}]})
    assert daily_debt._issue_fallback_debt_set(student.id, day, {'theme': TOPIC})
    item = DailyTaskItem.query.one()
    assert linked_task_id(item.gemini_spec_json) == task.id
    assert item.correct_answer == '4' and item.figure_svg_path == 'test.svg'
    assert item.daily_set.target_date == day
    assert not BankIssue.query.count()
    assert [r['task_source'] for r in daily_debt.get_debt_items(student.id)] == ['set']
    assert fb.get_tasks(9, TOPIC, 3, user_id=student.id) == []
    assert bank_daily.pick_tasks(student.id, TOPIC, 3, 5) == ([], True)
    assert not daily_debt._issue_fallback_debt_set(
        student.id, day - timedelta(days=1), {'theme': TOPIC})


def test_unrelated_bank_and_item_rows_stay_independent(student):
    from models import BankIssue, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services import daily_debt
    from services.daily_bank_source import pick_from_table

    task = bank_task()
    day = date.today() - timedelta(days=1)
    assert pick_from_table(9, TOPIC, 3, 1, student.id)[0]['bank_task_id'] == task.id
    issue = BankIssue.query.filter_by(user_id=student.id).one()
    issue.issued_date = day
    daily = DailyTaskSet(user_id=student.id, target_date=day, status='ready')
    db.session.add(daily)
    db.session.flush()
    item = DailyTaskItem(daily_set_id=daily.id, position=1, task_text=task.statement,
                         gemini_spec_json=json.dumps({'source': 'formyla_bank', 'position': 1}))
    db.session.add(item)
    db.session.commit()
    daily_debt.migrate_to_debt(student.id, date.today())
    assert {r['task_source'] for r in daily_debt.get_debt_items(student.id)} == {'set', 'bank'}
    issue.user_answer = '4'
    db.session.commit()
    assert [r['task_source'] for r in daily_debt.get_debt_items(student.id)] == ['set']


def test_selection_without_a_saved_item_leaves_no_debt(student):
    from models import BankIssue, db
    from daily_tasks import formyla_bank as fb
    from services import bank_daily
    task = bank_task()
    selected = fb.get_tasks(9, TOPIC, 3, user_id=student.id)
    assert selected[0]['bank_task_id'] == task.id
    db.session.commit()
    assert not BankIssue.query.count()
    assert bank_daily.pick_tasks(student.id, TOPIC, 3, 1)[0] == [task]


@pytest.mark.parametrize('bad', [None, '{', '[]', '{"bank_task_id":1}',
                                 '{"source":"formyla_bank","bank_task_id":true}'])
def test_link_requires_explicit_positive_id(bad):
    from services.daily_bank_link import linked_task_id
    assert linked_task_id(bad) is None


def test_rollback_unlocks_attempt_and_stale_second_writer_cannot_replace_success(student):
    from types import SimpleNamespace
    from models import db
    from daily_tasks.models import DailyTaskItem
    from daily_tasks import services
    from services import daily_task_rotation as rotation
    from services.daily_bank_link import claim_set_answer

    bank_task()
    assert rotation.pick_daily_set(student.id, max_tasks=1)['count'] == 1
    item = DailyTaskItem.query.one()
    stale = SimpleNamespace(id=item.id, daily_set_id=item.daily_set_id, task_text=item.task_text)
    assert claim_set_answer(item, '3')
    db.session.rollback()
    assert item.user_answer is None and not item.xp_awarded
    assert services.submit_answer(item.id, '4')['is_correct']
    assert not claim_set_answer(stale, '3')
    db.session.rollback()
    assert item.user_answer == '4' and item.xp_awarded
    assert student.experience_points == 5


def test_direct_selection_retains_bank_ownership_across_calls(student):
    from models import BankIssue, db
    from services.daily_bank_source import pick_from_table
    from daily_tasks import formyla_bank as fb
    from services.daily_debt import get_debt_items

    task = bank_task()
    bank_task(task.statement)
    selected = pick_from_table(9, TOPIC, 3, 5, student.id)
    assert len(selected) == 1
    issue = BankIssue.query.filter_by(user_id=student.id).one()
    issue.issued_date = date.today() - timedelta(days=1)
    db.session.commit()
    assert not fb.get_tasks(9, TOPIC, 3, user_id=student.id)
    assert [r['task_source'] for r in get_debt_items(student.id)] == ['bank']


def test_public_set_uses_saved_ids_and_only_reveals_answered_rows(student, client):
    """The first response and reopening must describe the same items."""
    from app import api_daily_task
    from models import db
    from daily_tasks.models import DailyTaskItem

    # The fixture registers blueprints only. Mount the actual legacy view here.
    client.application.add_url_rule('/api/daily-task', view_func=api_daily_task)
    uid = student.id
    bank_task('Сколько будет два плюс два?')
    bank_task('Чему равна площадь квадрата со стороной два?')
    with client.session_transaction() as session:
        session['_user_id'] = str(uid)
        session['_fresh'] = True

    def get_set():
        response = client.get('/api/daily-task')
        assert response.status_code == 200
        return response.get_json()

    first = get_set()
    saved = DailyTaskItem.query.order_by(DailyTaskItem.position).all()
    assert len(saved) == 2
    assert [task['task_id'] for task in first['tasks']] == [item.id for item in saved]
    assert all('correct_answer' not in task and 'solution' not in task for task in first['tasks'])
    assert get_set()['tasks'] == first['tasks']

    saved[1].user_answer = '5'
    saved[1].is_correct = False
    db.session.commit()
    pending, attempted = get_set()['tasks']
    assert pending == first['tasks'][0]
    assert attempted['task_id'] == saved[1].id
    assert attempted['correct_answer'] == saved[1].correct_answer
    assert attempted['solution'] == saved[1].solution


def test_public_set_preserves_direct_bank_assignment(student, client):
    from app import api_daily_task
    from daily_tasks.models import DailyTaskSet
    from daily_tasks.services import today_in_user_tz
    from models import BankIssue, db

    client.application.add_url_rule('/api/daily-task', view_func=api_daily_task)
    uid = student.id
    initial = bank_task()
    bank_task('Сколько будет три плюс один?')
    issue = BankIssue(user_id=uid, task_id=initial.id, issued_date=today_in_user_tz(),
                      subtopic=TOPIC, level=3)
    db.session.add(issue)
    db.session.commit()
    with client.session_transaction() as session:
        session['_user_id'] = str(uid)
        session['_fresh'] = True

    for url in ('/api/daily-task', '/api/daily-task?regenerate=1'):
        response = client.get(url)
        assert response.status_code == 200
        tasks = response.get_json()['tasks']
        assert [row['task_text'] for row in tasks] == [initial.statement]
        assert tasks[0]['task_id'] == initial.id and tasks[0]['task_source'] == 'bank'
        assert 'solution' not in tasks[0] and 'correct_answer' not in tasks[0]
    issue.user_answer = '4'
    issue.is_correct = True
    db.session.commit()
    attempted, = client.get('/api/daily-task').get_json()['tasks']
    assert attempted['correct_answer'] == initial.answer
    assert attempted['solution'] == initial.solution

    # An exam must keep its own submission and review rules.
    issue.subtopic = 'probnik:exam'
    db.session.commit()
    assert client.get('/api/daily-task').get_json()['tasks'] == []
    assert DailyTaskSet.query.count() == 0
    assert BankIssue.query.count() == 1


def test_new_curator_plan_cannot_append_a_second_source(student, monkeypatch):
    from types import SimpleNamespace
    from daily_tasks.services import today_in_user_tz
    from models import BankIssue
    from services import bank_daily, daily_task_rotation

    bank_task()
    bank_task('Сколько будет три плюс один?')
    uid = student.id
    tasks = daily_task_rotation.pick_daily_set(uid, max_tasks=1)['tasks']
    assert len(tasks) == 1
    monkeypatch.setattr(bank_daily, "get_active_subtopics",
                        lambda user: ([SimpleNamespace(subtopic=TOPIC)], {}))
    monkeypatch.setattr(bank_daily, "user_level", lambda user, title: 3)
    result = bank_daily.build_daily_set(uid, today_in_user_tz())
    assert result['items'] == []
    assert BankIssue.query.count() == 0
    assert daily_task_rotation.pick_daily_set(uid)['tasks'] == tasks
