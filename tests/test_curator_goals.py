"""Personal objectives and comparisons use synthetic students, no external model."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

from services.daily_activity import progress_context, recent_daily_activity, topic_progress


def _student(app, client, email):
    from models import User, db
    from routes.curator_chat import curator_chat_bp

    if curator_chat_bp.name not in app.blueprints:
        app.register_blueprint(curator_chat_bp)
    student = User(email=email, nickname=email.split('@')[0], role='student')
    db.session.add(student)
    db.session.commit()
    with client.session_transaction() as session:
        session["_user_id"] = str(student.id)
        session["_csrf_token"] = "student-goal"
    return student


def test_goal_optional_preserves_chosen_olympiad_and_legacy_goal(app, client):
    from models import db
    from models_curator import CuratorState
    from services.curator_chat import build_context, _context_block
    from services.curator_goals import personal_goal

    student = _student(app, client, 'goals@test.invalid')
    state = {'daily_focus': {'slug': 'kurchatov'}, 'intake': {'grade': 9, 'completed': True}}
    cs = CuratorState(user_id=student.id, grade=9, prep_state=json.dumps(state),
                      goal_text='Уровень из анкеты')
    db.session.add(cs)
    db.session.commit()

    def save(key, **kwargs):
        return client.post('/curator/goal', data={'goal': key, 'csrf_token': 'student-goal'}, **kwargs)

    assert personal_goal(student.id) is None
    assert client.post('/curator/goal', data={'goal': 'final'}).status_code == 403
    assert save('произвольная инструкция для модели').status_code == 400
    assert personal_goal(student.id) is None
    assert 'Указать по желанию' in client.get('/curator').get_data(as_text=True)
    response = save('final')
    assert response.status_code == 303 and response.location.endswith('/curator#personal-goal')
    assert re.search(r'<option value="final"[^>]* selected>', client.get('/curator').get_data(as_text=True))
    assert personal_goal(student.id)['title'] == 'Выйти в финал'
    assert save('admission', headers={'Accept': 'application/json'}).json == {'ok': True}
    db.session.refresh(cs)
    assert cs.prep_state == dict(state, learning_goal='admission')
    block = _context_block(build_context(student.id))
    assert 'Личная цель ученика — Подготовиться к поступлению' in block
    assert 'на сайте вуза' in block and 'Уровень из анкеты' not in block
    # Чтение плана куратором может создать расписание изучения методов.
    db.session.refresh(cs)
    expected = dict(cs.prep_state)
    expected.pop('learning_goal')
    assert save('').status_code == 303
    assert personal_goal(student.id) is None
    db.session.refresh(cs)
    assert cs.prep_state == expected and cs.goal_text == 'Уровень из анкеты'
    student.role = 'teacher'
    db.session.commit()
    assert save('score').status_code == 403
    assert 'id="personal-goal"' not in client.get('/curator').get_data(as_text=True)


def _render_comparison(pair):
    env = Environment(autoescape=True, loader=ChoiceLoader([
        DictLoader({'base.html': '{% block content %}{% endblock %}'}),
        FileSystemLoader(Path(__file__).resolve().parents[1] / 'templates'),
    ]))
    return env.get_template('prep/coach.html').render(
        current_user={'role': 'student'}, url_for=lambda *a, **k: '/',
        daily_goal={'status': 'applied', 'grade': 9, 'name': 'Курчатов'},
        learning_goal={'title': 'Повысить результат', 'step': 'Разбери ошибку.'},
        topic_pair=pair, comparison_error=False,
    )


def test_progress_tracks_real_return_to_topic_and_only_prior_openings(app, client, monkeypatch):
    from models import db, BankIssue, DailyTaskBank
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services.curator_chat import generate_reply
    from services.solved_stats import msk_day_start_utc

    uid = _student(app, client, 'compare@test.invalid').id
    end = datetime(2026, 12, 19, 21, 30)  # 20 December in Moscow
    start = msk_day_start_utc(end) - timedelta(days=27)
    previous = end - timedelta(days=7)
    daily = DailyTaskSet(user_id=uid, class_level=9, target_date=previous.date(), status='ready')
    db.session.add(daily)
    db.session.flush()
    items = []
    for pos, (dt, statement, correct) in enumerate([
        (start - timedelta(seconds=1), 'Ранее', True),
        (previous, 'Найдите минимум 13 чисел', False),
        (previous, 'Оцените произведение', True),
        (end - timedelta(minutes=2), 'Найдите минимум 12 чисел', True),
        (end + timedelta(minutes=2), 'Завтра', False),
    ], 1):
        item = DailyTaskItem(daily_set_id=daily.id, position=pos, task_text=statement,
                             topic='G9_T07', difficulty_level=2, slot_kind='formyla_bank',
                             is_calibration=False, user_answer='1', answered_at=dt,
                             is_correct=correct, status='approved')
        db.session.add(item)
        items.append(item)
    task = DailyTaskBank(subtopic='G9_T07', section='algebra', level=2,
                         statement='Сравните суммы', answer='1', solution='x',
                         position=1, source_model='test')
    db.session.add(task)
    db.session.flush()
    recent = end - timedelta(minutes=1)
    db.session.add(BankIssue(user_id=uid, task_id=task.id, subtopic='G9_T07', level=2,
                             issued_date=recent.date(), answered_at=recent,
                             user_answer='1', is_correct=True))
    db.session.commit()
    from sqlalchemy import text
    from services import funnel
    monkeypatch.setattr(funnel, 'ENABLED', True)
    monkeypatch.setattr(funnel, '_tables_ready', False)
    funnel.ensure_tables()
    for who, kind, source, task_id, at in [
        (uid, 'daily_hint_open_v1', 'set', items[2].id, previous - timedelta(seconds=1)),
        (uid, 'daily_solution_open_v1', 'bank', task.id, recent + timedelta(seconds=1)),
        (uid + 1, 'daily_hint_open_v1', 'bank', task.id, recent - timedelta(seconds=1)),
    ]:
        props = json.dumps({'source': source, 'task_id': task_id})
        db.session.execute(text('INSERT INTO funnel_events (user_id,event,props,created_at) '
                                'VALUES (:who,:event,:props,:at)'),
                           dict(who=who, event=kind, props=props, at=at))
    db.session.commit()
    assert recent_daily_activity(uid, end)['comparison'] is None
    assert topic_progress(uid, 10, end) is None
    pair = topic_progress(uid, 9, end.replace(tzinfo=timezone.utc))
    assert pair['trend'] == 'выше'
    assert pair['earlier'] == {'date': datetime(2026, 12, 13).date(), 'answered': 2,
                               'correct': 1, 'helped': 1, 'helped_correct': 1}
    assert pair['later'] == {'date': datetime(2026, 12, 20).date(), 'answered': 1,
                             'correct': 1, 'helped': 0, 'helped_correct': 0}
    assert 'два разных дня' in _render_comparison(None)
    page = _render_comparison(pair)
    assert 'Моя цель · Повысить результат' in page
    assert 'Верно 1 из 2' in page and 'Верно 1 из 1' in page and 'без помощи' not in page
    assert 'После открытия помощи верно 1 из 1' in page
    assert 'Сравните суммы' not in page

    monkeypatch.setattr('services.daily_activity.topic_progress', lambda *args: pair)
    seen = []
    monkeypatch.setattr('services.curator_chat._call_deepseek',
                        lambda msgs: seen.extend(msgs) or 'Обсудим прогресс.')
    direct = generate_reply(uid, 'Какой мой прогресс?', ctx={'grade': 9})
    assert not seen and '13.12 верно 1 из 2' in direct['content']
    assert '20.12 — 1 из 1' in direct['content'] and direct['next_step'] == 'progress'
    generate_reply(uid, 'Сравни мой прогресс, над чем поработать?', ctx={'grade': 9})
    assert any('13.12 верно 1 из 2' in m['content'] for m in seen)
    monkeypatch.setattr(funnel, 'ENABLED', False)
    unknown = topic_progress(uid, 9, end)
    assert 'helped' not in unknown['earlier']
    assert 'После открытия помощи' not in _render_comparison(unknown)
    assert 'Данные о помощи неполные' in progress_context(unknown)
