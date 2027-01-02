"""New accounts and survey activity are different populations. No real user data."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text, event

from services.admin_intake import intake_report

START = datetime(2026, 12, 27, 21)
END = START + timedelta(days=7)
NOW = START + timedelta(days=4)
BEFORE = START - timedelta(microseconds=1)

DDL = [
    "CREATE TABLE users (id INTEGER PRIMARY KEY, created_at TIMESTAMP, last_login TIMESTAMP, "
    "role TEXT, is_guest BOOLEAN, email TEXT)",
    "CREATE TABLE funnel_events (id INTEGER PRIMARY KEY, user_id INTEGER, event TEXT, created_at TIMESTAMP, props TEXT)",
    "CREATE TABLE page_views (user_id INTEGER, path TEXT, created_at TIMESTAMP)",
    "CREATE TABLE funnel_email_registrations (user_id INTEGER, user_created_at TIMESTAMP)",
    "CREATE TABLE daily_task_sets (id INTEGER PRIMARY KEY, user_id INTEGER)",
    "CREATE TABLE daily_task_items (id INTEGER PRIMARY KEY, daily_set_id INTEGER, answered_at TIMESTAMP, is_correct BOOLEAN)",
    "CREATE TABLE bank_issues (user_id INTEGER, answered_at TIMESTAMP, is_correct BOOLEAN, subtopic TEXT)",
    "CREATE TABLE logic_retries (item_id INTEGER, attempted_at TIMESTAMP)",
]


def populate(engine):
    with engine.begin() as conn:
        for stmt in DDL:
            conn.exec_driver_sql(stmt)
        conn.execute(text("INSERT INTO users VALUES (:uid, :ts, :login, :role, :guest, 'private@example.invalid')"), [
            dict(uid=i, ts=BEFORE if i == 22 else NOW if i == 23 else START,
                 role={2: 'teacher', 3: 'parent', 21: None}.get(i, 'student'), guest=i == 4,
                 login=START if i == 6 else END if i == 20 else None) for i in range(1, 24)
        ])
        evidence = {
            5: ['intake_step_v1', 'intake_step_v1', 'signup'],
            7: ['login_code_failed_v1', 'login_code_view_v1'],
            8: ['login_code_accepted_v1', 'login_code_rejected_v1'],
            9: ['login_code_failed_v1', 'login_code_accepted_v1'],
            10: ['login_code_request_v1', 'login_code_request_v1'],
            11: ['login_code_success_v1', 'login_code_rejected_v1'],
            12: ['intake_answer', 'intake_done', 'first_task_solved'],
            13: ['intake_skip'],
            14: ['intake_step_v1', 'intake_answer'],
            15: ['login_code_accepted_v1', 'signup'],
            16: ['intake_step_v1'],
            22: ['intake_answer'],
        }
        rows = [(i, name, START) for i, names in evidence.items() for name in names]
        rows += [(20, 'intake_done', NOW), (20, 'signup', BEFORE), (20, 'intake_step_v1', END)]
        conn.execute(text("INSERT INTO funnel_events VALUES (:id,:uid,:kind,:ts,:props)"),
                     [dict(id=k, uid=i, kind=name, ts=ts, props='{"qid":"class","step":"class"}')
                      for k, (i, name, ts) in enumerate(rows, 1)])
        conn.execute(text("INSERT INTO page_views VALUES (15, '/intake', :ts), (15, '/intake', :ts), "
                          "(17,'/intake/preferences',:ts),(20,'/intake',:later)"), dict(ts=START, later=NOW))
        conn.execute(text("INSERT INTO funnel_email_registrations VALUES (17,:ts),(19,:earlier),(15,:ts)"),
                     dict(ts=START, earlier=BEFORE))
        conn.exec_driver_sql("INSERT INTO daily_task_sets VALUES (1,12),(2,14),(3,16)")
        conn.execute(text("INSERT INTO daily_task_items VALUES (1,1,:ts,TRUE),(2,2,NULL,NULL),(3,3,NULL,NULL)"),
                     dict(ts=START))
        conn.execute(text("INSERT INTO logic_retries VALUES (2,:ts),(3,:ts),(3,:ts)"), dict(ts=START))
        conn.execute(text("INSERT INTO bank_issues VALUES (12,:ts,TRUE,'algebra'),(14,:ts,TRUE,'logic'),"
                          "(18,:ts,TRUE,'probnik:demo'),(19,:later,TRUE,'logic'),(4,:ts,TRUE,'logic')"),
                     dict(ts=START, later=NOW))


@pytest.fixture
def engine():
    engine = create_engine('sqlite://')
    populate(engine)
    yield engine
    engine.dispose()


def test_accounts_not_confused_with_students_answers_or_issued_questions(engine):
    report = intake_report(engine, START, END, NOW)
    data = report['entry']
    assert data['accounts'] == 21 and data['students'] == 16
    assert data['login'] == 4 and data['acted'] == 3 and data['finished'] == 1
    assert data['without_action'] == 18
    assert {g['key']: g['n'] for g in data['groups']} == {
        'question': 1, 'page': 1, 'login': 2, 'rejected': 1, 'failed': 1, 'accepted': 1,
        'requested': 1, 'pending': 1, 'unknown': 3, 'adult': 2, 'excluded': 3, 'tried': 1,
    }
    assert sum(g['n'] for g in data['groups']) == data['without_action']
    assert data['tasks'] == {'tried': 3, 'solved': 2, 'untracked': 1}
    assert report['people'] == 6  # Includes account 22 from before the period.
    assert report['responded'] == 3
    assert 'private@' not in repr(report)


def test_cutoff_and_fallback_without_optional_tables(engine):
    with engine.begin() as conn:
        for name in ('page_views', 'funnel_email_registrations', 'bank_issues', 'logic_retries'):
            conn.exec_driver_sql('DROP TABLE ' + name)
    report = intake_report(engine, START, NOW, END)
    assert report['entry']['tasks'] is None
    assert report['entry']['accounts'] == 21
    assert report['entry']['finished'] == 1
    assert report['entry']['login'] == 4
    assert 'pending' not in {g['key'] for g in report['entry']['groups']}
    assert 'page' not in {g['key'] for g in report['entry']['groups']}
    assert intake_report(engine, START, END, END)['entry']['finished'] == 2


def test_code_page_observation_is_ordered_and_browser_is_an_independent_count(engine):
    before = intake_report(engine, START, END, NOW)['entry']
    with engine.begin() as conn:
        # Old snapshots do not contain session markers or the enhanced form signal.
        conn.execute(text("INSERT INTO funnel_events VALUES (300,9,'login_code_view_v1',:ts,'{}')"),
                     {'ts': START})
    old = intake_report(engine, START, END, NOW)['entry']
    assert old['mail'] == {'requested': 1, 'browser': 0, 'browser_success': 0,
                           'accepted': 0, 'code_form': 0, 'code_success': 0}
    assert old['without_action'] == before['without_action']
    assert next(g['n'] for g in old['groups'] if g['key'] == 'accepted_view') == 1

    events = {
        30: ['browser', 'request', 'accepted', 'view', 'view'],
        31: ['request', 'accepted', 'request', 'failed', 'view'],
        32: ['request', 'accepted', 'request', 'cooldown', 'view'],
        33: ['view', 'request', 'accepted'],
        34: ['request', 'accepted', 'view', 'rejected'],
        35: ['browser', 'request', 'failed', 'browser', 'request', 'accepted', 'view', 'success'],
        36: ['request', 'accepted', 'view'],
        37: ['request', 'accepted', 'view'],
        38: ['browser', 'request', 'accepted', 'view'],
    }
    with engine.begin() as conn:
        conn.exec_driver_sql('ALTER TABLE funnel_events ADD COLUMN anon_id TEXT')
        conn.execute(text("INSERT INTO users VALUES (:uid,:ts,NULL,:role,FALSE,NULL)"), [
            dict(uid=uid, ts=START, role='teacher' if uid == 38 else 'student') for uid in events
        ])
        conn.execute(text("INSERT INTO funnel_events VALUES (:id,:uid,:event,:ts,'{}',:marker)"), [
            dict(id=uid*100+i, uid=uid, event=f'login_code_{event}_v1',
                 ts=NOW if uid == 37 and event == 'view' else START,
                 marker='another-marker' if uid == 36 and event == 'view' else 'private-marker')
            for uid, steps in events.items() for i, event in enumerate(steps)
        ])
    data = intake_report(engine, START, END, NOW)['entry']
    groups = {g['key']: g['n'] for g in data['groups']}
    assert groups['accepted_view'] == 3  # 9, 30, 32
    assert groups['accepted'] == 4  # 31, 33, 36, 37
    assert groups['rejected'] == 2 and groups['login'] == 3 and groups['adult'] == 3
    assert data['mail'] == {'requested': 9, 'browser': 2, 'browser_success': 1,
                            'accepted': 8, 'code_form': 4, 'code_success': 1}
    assert sum(groups.values()) == data['without_action'] == before['without_action'] + len(events)
    assert 'private-marker' not in repr(data) and 'another-marker' not in repr(data)


def test_missing_retry_table_and_empty_range(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql('DROP TABLE logic_retries')
    assert intake_report(engine, START, END, NOW)['entry']['tasks']['tried'] == 2
    empty = intake_report(engine, END, END + timedelta(days=1), END + timedelta(hours=2))
    assert empty['entry']['accounts'] == 0 and empty['entry']['groups'] == []


def test_only_aggregate_queries_for_signups_and_optional_failure(engine, monkeypatch, caplog):
    sql = []
    event.listen(engine, 'before_cursor_execute', lambda conn, cursor, stmt, *args: sql.append(stmt))
    assert intake_report(engine, START, END, NOW)['entry']['students'] == 16
    statements = [s.upper() for s in sql if 'WITH accounts' in s]
    assert len(statements) == 1 and all(x not in statements[0] for x in ('U.EMAIL','NICKNAME','ANON_ID'))
    assert 'SELECT *, COUNT(*) AS N FROM FLAGS' in statements[0]
    assert not any(s.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for s in sql)

    def unavailable(*args):
        raise RuntimeError('PRIVATE_DETAILS')

    monkeypatch.setattr('services.admin_intake.entry_report', unavailable)
    report = intake_report(engine, START, END, NOW)
    assert report['entry'] is None and report['responded'] == 3
    assert 'PRIVATE_DETAILS' not in caplog.text


def test_journey_percentages_use_the_same_accounts(monkeypatch):
    from flask import Flask
    from routes import admin_stats_journey as jr
    # One optional survey response and two solvers, just one in common.
    users = [(uid, None, START) for uid in (2, 3, 4)]
    monkeypatch.setattr(jr, '_q', lambda sql, **kw: users if 'nickname' in sql else [(2,)])
    monkeypatch.setattr(jr, '_has_table', lambda name: name == 'readiness_survey_answers')
    monkeypatch.setattr(jr, '_event_users', lambda names, *args, **kw:
                        {2, 3} if 'first_task_solved' in names or 'intake_done' in names else set())
    with Flask(__name__).test_request_context('/admin/stats/journey'):
        result = jr.journey(START.date(), NOW.date())
    table = result[1]
    assert table['rows'][0][-1]['text'] == 1
    assert table['rows'][4][1:4] == [2, '66.7%', '100.0%']
    assert 'Без следующего шага' in table['header']


def test_new_finish_roles_anchor_only_and_old_sqlite_precision(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql("""INSERT INTO users VALUES
            (24,'2026-12-27 21:00:00.123456',NULL,'student',FALSE,NULL),
            (25,'2026-12-27 21:00:00',NULL,'student',FALSE,NULL),
            (26,'2026-12-27 21:00:00',NULL,'student',FALSE,NULL),
            (27,'2026-12-27 21:00:00',NULL,'student',FALSE,NULL),
            (28,'2026-12-27 21:00:00',NULL,'student',FALSE,NULL)""")
        conn.exec_driver_sql("""INSERT INTO funnel_events VALUES
            (101,24,'signup','2026-12-27 21:00:00','{}'),
            (102,25,'intake_finish_v1','2026-12-27 21:00:02','{"track":"role"}'),
            (103,26,'intake_finish_v1','2026-12-27 21:00:02','{"track":"quick"}'),
            (104,27,'intake_anchor_answer_v1','2026-12-27 21:00:02','{"qid":"anchor_1"}'),
            (105,28,'intake_anchor_skip_v1','2026-12-27 21:00:02','{"qid":"anchor_1"}')""")
        conn.exec_driver_sql("INSERT INTO bank_issues VALUES (27, '2026-12-28 20:00:00', TRUE, NULL)")
    data = intake_report(engine, START, END, NOW)['entry']
    assert data['login'] == 5 and data['acted'] == 6 and data['finished'] == 2
    assert data['students'] == 20 and data['without_action'] == 20
    assert data['tasks'] == {'tried': 4, 'solved': 3, 'untracked': 2}
    assert next(g['n'] for g in data['groups'] if g['key'] == 'adult') == 3


def test_legacy_journey_does_not_display_unknown_question_data(monkeypatch):
    from flask import Flask
    from routes import admin_stats_journey as jr
    users = [(uid, None, START) for uid in (2, 3, 4, 5)]

    def read(sql, **kw):
        if 'nickname' in sql:
            return users
        assert 'ORDER BY created_at, id' in sql
        return [(2, '{"qid":"class"}'), (3, '{"qid":"private-value"}'),
                (4, '{"qid":"goal"}'), (4, 'not-json'), (5, '{"qid":[]}')]

    monkeypatch.setattr(jr, '_q', read)
    monkeypatch.setattr(jr, '_has_table', lambda name: False)
    monkeypatch.setattr(jr, '_event_users', lambda names, *args, **kw:
                        {2, 3, 4, 5} if 'intake_answer' in names else set())
    with Flask(__name__).test_request_context('/admin/stats/journey'):
        result = jr.journey(START.date(), NOW.date())
    assert 'private-value' not in repr(result)
    assert 'Вопрос неизвестен' in result[2]['rows'][0][0] and result[2]['rows'][0][1] == 3
    assert 'класс' in result[2]['rows'][1][0]
