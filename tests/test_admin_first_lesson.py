"""Synthetic databases only. Run with pytest --noconftest tests/test_admin_first_lesson.py."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin
from jinja2 import ChoiceLoader, DictLoader
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError

from routes import admin_stats
from services import admin_first_lesson as lesson

URL = '/admin/stats/first_lesson'
# Midnight on 2 January in Moscow. Includes a year boundary for the D7 calculation.
NOW = datetime(2026, 1, 1, 21, tzinfo=timezone.utc)

SCHEMA = """
CREATE TABLE users(id INTEGER PRIMARY KEY, created_at TIMESTAMP, last_login TIMESTAMP,
                   role TEXT, is_guest BOOLEAN, email TEXT);
CREATE TABLE bank_issues(user_id INTEGER, created_at TIMESTAMP, answered_at TIMESTAMP, is_correct BOOLEAN);
CREATE TABLE daily_task_sets(id INTEGER, user_id INTEGER, generated_at TIMESTAMP);
CREATE TABLE daily_task_items(daily_set_id INTEGER, answered_at TIMESTAMP, is_correct BOOLEAN);
CREATE TABLE site_time_sections(user_id INTEGER, day DATE, section TEXT, seconds INTEGER);
CREATE TABLE funnel_events(id INTEGER PRIMARY KEY, user_id INTEGER, event TEXT, created_at TIMESTAMP,
                           props TEXT, anon_id TEXT);
"""

DATA = """
INSERT INTO users VALUES
 (987654321, '2025-12-24 21:00:00', '2025-12-24 21:00:00', 'student', 0, 'private@example.test'),
 (3, '2025-12-31 20:59:59.999999', '2025-12-31 20:59:59.999999', 'student', 0, NULL),
 (4, '2025-12-31 21:00:00', '2025-12-31 21:00:00', 'student', 0, NULL),
 (5, '2025-12-31 00:01:00', NULL, 'student', 0, NULL),
 (6, '2025-12-18 20:59:59.999999', '2025-12-18 20:59:59.999999', 'student', 0, NULL),
 (7, '2025-12-18 21:00:00', '2025-12-18 21:00:00', 'student', 0, NULL),
 (8, '2025-12-26 00:00:00', '2025-12-26 00:00:00', 'teacher', 0, NULL),
 (9, '2025-12-26 00:00:00', '2025-12-26 00:00:00', 'student', 1, NULL);
INSERT INTO bank_issues VALUES
 (987654321,'2025-12-24 21:01:00','2025-12-24 21:12:00',0),
 (987654321,'2025-12-24 21:01:00','2025-12-24 21:30:00',1),
 (987654321,'2025-12-25 21:01:00','2025-12-25 21:02:00',1),
 (987654321,'2025-12-31 21:01:00','2025-12-31 21:02:00',1),
 (3,'2025-12-31 21:00:00','2026-01-01 20:59:59.999999',1),
 (6,'2025-12-18 20:59:59.999999','2025-12-18 20:59:59.999999',1);
INSERT INTO funnel_events VALUES
 (1,987654321,'daily_tasks_start_shown','2025-12-24 21:03:00','{}','hidden-session'),
 (2,987654321,'daily_tasks_start_yes','2025-12-24 21:04:00','{}','hidden-session');
INSERT INTO site_time_sections VALUES
 (987654321,'2025-12-25','general',8),
 (987654321,'2026-01-01','general',10);
"""


class Viewer(UserMixin):
    def __init__(self, uid):
        self.id = uid
        self.is_admin = uid == 'admin'


@pytest.fixture
def app(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    app = Flask(__name__, template_folder=str(root / 'templates'))
    app.config.update(TESTING=True, SECRET_KEY='test')
    app.jinja_loader = ChoiceLoader([DictLoader({
        'base.html': '{% block extra_css %}{% endblock %}{% block content %}{% endblock %}'
    }), app.jinja_loader])
    LoginManager(app).user_loader(Viewer)
    database = tmp_path / 'students.db'
    with sqlite3.connect(database) as db:
        db.executescript(SCHEMA)
    db.close()
    engine = create_engine(f'sqlite:///{database}')
    monkeypatch.setattr(admin_stats, '_db', lambda: SimpleNamespace(engine=engine))
    monkeypatch.setattr(admin_stats, 'ENABLED', True)
    monkeypatch.setattr(lesson, 'datetime', SimpleNamespace(now=lambda tz: NOW))
    admin_stats.install(app)
    app.engine = engine
    yield app
    engine.dispose()


def client_for(app, role):
    client = app.test_client()
    if role:
        with client.session_transaction() as session:
            session['_user_id'] = role
    return client


def seed(app):
    db = sqlite3.connect(app.engine.url.database)
    try:
        db.executescript(DATA)
    finally:
        db.close()


@pytest.mark.parametrize('role,status', [(None, 401), ('student', 403)])
def test_guard_runs_before_any_measurement(app, monkeypatch, role, status):
    monkeypatch.setattr(lesson, 'first_lesson', lambda _: pytest.fail('must not fetch any report'))
    response = client_for(app, role).get(URL)
    assert response.status_code == status
    assert 'Первое занятие' not in response.get_data(as_text=True)


def test_empty_page_and_missing_tracking(app):
    client = client_for(app, 'admin')
    response = client.get(URL)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'В трёх группах пока нет регистраций учеников' in html
    assert 'Нет данных' in html and 'Нет группы' in html and '0 из 0' in html
    assert '<strong>0%</strong>' not in html
    assert 'st-from' not in html and 'Период отчёта' not in html
    assert 'aria-current="page"' in html
    assert 'Первое занятие' in client.get('/admin/stats/env_flags').get_data(as_text=True)


def test_incomplete_schema_keeps_admin_navigation(app):
    with app.engine.begin() as conn:
        conn.exec_driver_sql('ALTER TABLE bank_issues RENAME TO unavailable_issues')
    response = client_for(app, 'admin').get(URL)
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and 'Раздел статистики' in html
    assert 'нет всех необходимых таблиц или полей' in html
    assert '0 из 0' not in html and 'bank_issues' not in html


def test_windows_results_and_privacy(app):
    seed(app)
    response = client_for(app, 'admin').get(URL + '?p=custom&from=2014-01-01&to=2014-02-01&csv=1')
    assert response.status_code == 200
    assert response.cache_control.no_store and response.cache_control.private
    assert response.mimetype == 'text/html'
    html = response.get_data(as_text=True)
    assert '02.01.2026 в 00:00' in html
    for start, end in [('25', '31'), ('19', '25'), ('12', '18')]:
        assert f'{start}.12.2025 – {end}.12.2025' in html
    assert '1 из 2' in html and '2 из 3' in html and '0 из 1' in html
    assert '<strong>0%</strong>' in html and '<strong>50%</strong>' in html
    assert all(x not in html for x in ('private@example', '987654321', 'hidden-session', 'person?id='))
    with app.app_context():
        data = lesson.first_lesson(app.engine)
    recent, latest, previous = (data[key] for key in ('recent', 'latest', 'previous'))
    assert recent['login'] == (2, 3) and recent['attempt'] == recent['solved'] == (1, 2)
    assert recent['first_correct'] == (0, 1) and recent['recovered'] == (1, 1)
    assert recent['shown'] == (1, 2)
    assert recent['clicked'] == recent['issued'] == recent['attempt_after_click'] == recent['path_solved'] == (1, 1)
    assert 'answer_d7' not in recent and 'activity_d1' not in recent
    assert latest['login'] == (2, 2)
    assert latest['answer_d1'] == latest['answer_d7'] == latest['activity_d7'] == (1, 1)
    assert latest['activity_d1'] == (0, 1)
    assert previous['login'] == previous['first_correct'] == (1, 1)
    assert previous['activity_d7'] is None and previous['answer_d7'] == (0, 1)


def test_aggregate_cache_and_read_only_snapshot(app, monkeypatch):
    seed(app)
    calls = []
    original = lesson.daily_funnel.report

    def counted(conn, start, end, **kwargs):
        assert conn.exec_driver_sql('PRAGMA query_only').scalar_one() == 1
        calls.append((conn, start, end, kwargs['as_of']))
        return {**original(conn, start, end, **kwargs), 'extra': 'student-secret'}

    monkeypatch.setattr(lesson.daily_funnel, 'report', counted)
    clock = [1000]
    monkeypatch.setattr(lesson, 'monotonic', lambda: clock[0])
    client = client_for(app, 'admin')
    assert client.get(URL).status_code == client.get(URL + '?p=30').status_code == 200
    assert len(calls) == 3 and len({c[0] for c in calls}) == 1
    assert all(end - start == timedelta(days=6) and as_of == NOW for _, start, end, as_of in calls)
    assert 'student-secret' not in repr(app.extensions['admin_first_lesson'])
    assert client_for(app, 'student').get(URL).status_code == 403
    clock[0] += lesson.CACHE_SECONDS
    assert client.get(URL).status_code == 200 and len(calls) == 6
    monkeypatch.setattr(lesson, 'datetime', SimpleNamespace(now=lambda tz: NOW + timedelta(days=1)))
    assert client.get(URL).status_code == 200 and len(calls) == 9
    with app.engine.begin() as conn:
        assert conn.exec_driver_sql('PRAGMA query_only').scalar_one() == 0
        conn.exec_driver_sql("INSERT INTO users(id) VALUES (10)")


def test_database_failure_does_not_disclose_or_cache_errors(app, monkeypatch, caplog):
    client = client_for(app, 'admin')

    def blocked(conn, *args, **kwargs):
        assert conn.exec_driver_sql('PRAGMA query_only').scalar_one() == 1
        conn.exec_driver_sql("INSERT INTO users(email) VALUES ('secret@example.test')")

    with monkeypatch.context() as patch:
        patch.setattr(lesson.daily_funnel, 'report', blocked)
        response = client.get(URL)
    assert response.status_code == 503
    html = response.get_data(as_text=True)
    assert 'Не удалось загрузить отчёт' in html
    assert 'secret@example.test' not in html + caplog.text
    assert 'INSERT INTO' not in html + caplog.text
    assert '0 из 0' not in html
    assert client.get(URL).status_code == 200


def test_query_count_does_not_grow_per_student(app, monkeypatch):
    seed(app)
    queries = []
    snapshot = lesson._snapshot

    @contextmanager
    def measured(engine):
        with snapshot(engine) as conn:
            event.listen(conn, 'before_cursor_execute', lambda *args: queries.append(1))
            yield conn

    monkeypatch.setattr(lesson, '_snapshot', measured)
    client = client_for(app, 'admin')
    assert client.get(URL).status_code == 200
    baseline = len(queries)
    assert 0 < baseline < 50
    queries.clear()
    with app.engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO users SELECT ?, created_at, last_login, role, is_guest, NULL "
            "FROM users WHERE id=987654321", [(i,) for i in range(1000, 1300)])
    app.extensions.pop('admin_first_lesson')
    assert '302 из 303' in client.get(URL).get_data(as_text=True)
    assert len(queries) == baseline


def test_in_memory_sqlite_restores_writes_even_on_failure():
    engine = create_engine('sqlite://')
    with pytest.raises(OperationalError), lesson._snapshot(engine) as conn:
        conn.exec_driver_sql('CREATE TABLE forbidden(x INTEGER)')
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE allowed(x INTEGER)')
    engine.dispose()


def test_postgres_transaction_settings_precede_reports():
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    engine.dialect.name = conn.dialect.name = 'postgresql'
    with lesson._snapshot(engine) as reader:
        assert reader is conn
        assert [x.args[0] for x in conn.exec_driver_sql.call_args_list] == [
            'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY',
            "SET LOCAL statement_timeout = '5s'",
        ]
    engine.connect.return_value.__exit__.assert_called_once()


def test_intro_comparison_uses_complete_post_launch_week(app):
    today = NOW.astimezone(lesson.MSK).date()
    with app.engine.begin() as c:
        c.exec_driver_sql('CREATE TABLE logic_starts (started DATE)')
        c.exec_driver_sql('INSERT INTO logic_starts VALUES (?)', ((today-timedelta(days=14)).isoformat(),))
    with app.app_context():
        assert 'change' not in lesson.first_lesson(app.engine)
        app.extensions.pop('admin_first_lesson')
        with app.engine.begin() as c:
            c.exec_driver_sql('UPDATE logic_starts SET started = ?', ((today-timedelta(days=15)).isoformat(),))
        before, after = lesson.first_lesson(app.engine)['change']
        assert before['dates'].startswith((today-timedelta(days=22)).strftime('%d.%m.%Y'))
        assert after['dates'].startswith((today-timedelta(days=14)).strftime('%d.%m.%Y'))
