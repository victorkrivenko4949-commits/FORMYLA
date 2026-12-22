import json
from datetime import timedelta

import pytest

from daily_tasks.models import DailyTaskItem, DailyTaskSet
from daily_tasks.services import today_in_user_tz
from models import BankIssue, DailyTaskBank, User, db
from models_curator import CuratorState
from models_probnik_assign import ProbnikAssignment
from services.curator_tasks import _request, task_context


@pytest.mark.parametrize(('message', 'selection'), [
    ('Почему у меня ошибка в третьей?', ([3], False)),
    ('Помоги с №2', ([2], False)),
    ('Задача №2', ([2], False)),
    ('Подскажи первый шаг в задаче дня №2', ([2], False)),
    ('Задача№3', ([3], False)),
    ('Разбери задачу 2 и 4', ([2, 4], False)),
    ('Покажи все сегодняшние задачи', ([], True)),
    ('Помоги с задачей', ([], False)),
    ('Как решать задачи на делимость?', None),
    ('Как решить задачу на делимость?', None),
    ('Как устроены задачи дня?', None),
    ('Сколько задач сегодня?', None),
    ('Разбери задачу 2 из пробника', None),
    ('Как решить задачу 2 из учебника?', None),
    ('Помоги с задачей №2 за вчера', None),
])
def test_task_request_needs_specific_scope(message, selection):
    assert _request(message) == selection


def _set(user_id, target_date):
    daily_set = DailyTaskSet(user_id=user_id, target_date=target_date, status='ready')
    db.session.add(daily_set)
    db.session.flush()
    return daily_set


def _issue(user_id, day, text, *, subtopic='algebra', **answer):
    task = DailyTaskBank(subtopic=subtopic, section='algebra', level=1,
                         statement=text, answer='BANK KEY', solution='BANK SOLUTION')
    db.session.add(task)
    db.session.flush()
    db.session.add(BankIssue(user_id=user_id, task_id=task.id, subtopic=subtopic,
                             level=1, issued_date=day, **answer))


def _payload(user_id, message):
    context = task_context(user_id, message)
    return json.loads(context.split('\n', 1)[1])


def test_daily_set_uses_display_order_without_disclosing_other_data(test_user, monkeypatch):
    today = today_in_user_tz()
    other_user = User(email='other-task-test@example.invalid', nickname='other-task-test')
    db.session.add(other_user)
    db.session.flush()
    today_set = _set(test_user.id, today)
    other_set = _set(other_user.id, today)
    old_set = _set(test_user.id, today - timedelta(days=1))
    db.session.add_all([
        DailyTaskItem(daily_set_id=today_set.id, position=1, task_text='Later on screen',
                      is_flagged=True),
        DailyTaskItem(daily_set_id=today_set.id, position=4, task_text=''),
        DailyTaskItem(daily_set_id=today_set.id, position=7, task_text='First on screen',
                      correct_answer='SECRET KEY', solution='SECRET SOLUTION'),
        DailyTaskItem(daily_set_id=today_set.id, position=8,
                      task_text='Second on screen https://test.invalid/paper u@example.invalid /static/a.png',
                      figure_svg_path='/static/internal.svg', user_answer='3/4',
                      is_correct=False, ai_feedback='SECRET FEEDBACK'),
        DailyTaskItem(daily_set_id=other_set.id, position=1, task_text='PRIVATE STUDENT'),
        DailyTaskItem(daily_set_id=old_set.id, position=1, task_text='OLD TASK'),
    ])
    _issue(test_user.id, today, 'OLD BANK SOURCE')
    db.session.add(CuratorState(user_id=test_user.id, prep_state={
        'monthly_cycle': {'themes': ['g9-test'], 'done_themes': ['g9-test'],
                          'last_probe_date': today.isoformat()},
    }))
    user_id = test_user.id
    db.session.commit()

    def forbid_write(*args, **kwargs):
        pytest.fail('Task context tried to save changes')

    monkeypatch.setattr(db.session, 'commit', forbid_write)
    monkeypatch.setattr(db.session, 'flush', forbid_write)
    payload = _payload(user_id, 'Помоги с №2')
    assert payload['выбранные задачи'] == [{
        'номер': 2, 'условие': 'Second on screen',
        'есть чертёж, его нужно прислать отдельно': True,
        'ответ ученика': '3/4', 'вердикт': 'неверно',
    }]
    context = task_context(user_id, 'Покажи все сегодняшние задачи')
    for hidden in ('SECRET', 'https:', '/static/', '@example', 'OLD ', 'PRIVATE'):
        assert hidden not in context
    assert _payload(user_id, 'Почему у меня ошибка в третьей?')['выбранные задачи'][0]['условие'] == 'Later on screen'


def test_daily_set_limits_context_to_the_visible_probe_day_slice(test_user):
    today = today_in_user_tz()
    daily_set = _set(test_user.id, today)
    for position in range(1, 8):
        db.session.add(DailyTaskItem(daily_set_id=daily_set.id, position=position,
                                     task_text=f'Practice item {position}'))
    db.session.add(CuratorState(user_id=test_user.id, prep_state={
        'monthly_cycle': {'themes': ['g9-test'], 'done_themes': ['g9-test'],
                          'last_probe_date': today.isoformat()},
    }))
    db.session.commit()
    assert _payload(test_user.id, 'Задача №6')['нет в доступном наборе'] == [6]
    assert 'Practice item 5' in task_context(test_user.id, 'Покажи все сегодняшние задачи')


def test_bank_numbers_follow_issue_order_and_exclude_other_owners(test_user):
    today = today_in_user_tz()
    other = User(email='other-bank-test@example.invalid', nickname='other-bank-test')
    db.session.add(other)
    db.session.flush()
    _issue(test_user.id, today, 'First bank problem', user_answer='9', is_correct=True)
    _issue(other.id, today, 'Private bank problem', user_answer='8', is_correct=False)
    _issue(test_user.id, today - timedelta(days=1), 'Old bank problem')
    _issue(test_user.id, today, 'Second bank problem')
    db.session.commit()

    second = _payload(test_user.id, 'Задача №2')
    assert second['выбранные задачи'] == [{'номер': 2, 'условие': 'Second bank problem'}]
    context = task_context(test_user.id, 'Покажи все сегодняшние задачи')
    assert all(value not in context for value in ('Private', 'Old', 'BANK'))
    assert _payload(test_user.id, 'Задача №1')['выбранные задачи'][0]['вердикт'] == 'верно'
    assert _payload(test_user.id, 'Задача №5')['нет в доступном наборе'] == [5]


def test_probnik_data_is_excluded_from_the_chat(test_user):
    today = today_in_user_tz()
    _issue(test_user.id, today, 'Secret probnik problem', subtopic='probnik:mock')
    db.session.commit()
    assert 'Secret' not in task_context(test_user.id, 'Задача №1')

    daily_set = _set(test_user.id, today)
    db.session.add(DailyTaskItem(daily_set_id=daily_set.id, position=1,
                                 task_text='Practice hidden by the assigned probnik'))
    db.session.add(ProbnikAssignment(
        user_id=test_user.id, assigned_date=today, olympiad_slug='test',
        variant_key='mock', title='Assigned probnik', tasks_json='["PRIVATE PROBNIK"]',
    ))
    db.session.commit()
    context = task_context(test_user.id, 'Задача №1')
    assert 'PRIVATE' not in context
    assert 'Practice hidden' not in context
    assert 'набора нет' in context
