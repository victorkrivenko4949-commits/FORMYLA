"""Synthetic histories for the per-question admin report."""
from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy import create_engine, event, text

from services.admin_intake import intake_report

START = datetime(2026, 12, 27, 21)
STOP = datetime(2027, 1, 3, 21)
NOW = datetime(2027, 1, 1, 8, 30)
DAY = timedelta(days=1)


@pytest.fixture
def engine():
    db = create_engine('sqlite://')
    with db.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE users(id INTEGER PRIMARY KEY, role TEXT, is_guest BOOLEAN)')
        conn.exec_driver_sql('''CREATE TABLE funnel_events(id INTEGER PRIMARY KEY, user_id INTEGER,
                                event TEXT, props TEXT, created_at DATETIME)''')
        conn.exec_driver_sql('INSERT INTO users VALUES(1,"student",0),(2,"teacher",0),'
                             '(3,"parent",0),(4,"student",1)')
        conn.exec_driver_sql("INSERT INTO users VALUES(?, 'student', 0)", [(i,) for i in range(5, 21)])
    yield db
    db.dispose()


def add(db, uid, *steps, at=START):
    data = []
    for step in steps:
        name, _, qid = step.partition('/')
        fields = {'step' if name == 'intake_step_v1' else 'qid': qid}
        if name == 'intake_finish_v1':
            fields = {'track': qid}
        data.append(dict(uid=uid, name=name, props=json.dumps(fields), at=at))
    with db.begin() as conn:
        conn.execute(text('INSERT INTO funnel_events(user_id,event,props,created_at) '
                          'VALUES(:uid,:name,:props,:at)'), data)


def rows(report):
    return {r['key']: r for r in report['questions'] + report['tasks']}


def test_unique_answers_and_stops_across_old_and_new_flows(engine):
    # All actions at the same second, old browsers, duplicate POSTs and Back.
    add(engine, 5, 'intake_answer/class', 'intake_answer/goal', 'intake_answer/experience',
        'intake_answer/goal', 'intake_answer/experience', 'intake_answer/weak_sections',
        'intake_answer/commitment')
    add(engine, 6, 'intake_step_v1/class', 'intake_answer/class', 'intake_done',
        'intake_finish_v1/quick', 'intake_preference_v1/goal', 'intake_preference_v1/goal')
    add(engine, 7, 'intake_step_v1/class', 'intake_step_v1/class')
    add(engine, 8, 'intake_answer/class', 'intake_step_v1/goal', 'intake_step_v1/goal')
    add(engine, 9, 'intake_step_v1/goal', 'intake_skip')
    add(engine, 10, 'intake_preference_v1/experience')
    add(engine, 11, 'intake_answer/experience', 'intake_done')
    add(engine, 12, 'intake_step_v1/class', at=NOW - timedelta(hours=2))
    report = intake_report(engine, START, STOP, NOW)
    q = rows(report)
    assert (report['people'], report['responded']) == (7, 4)
    assert (report['finished'], report['stopped'], report['deferred'], report['recent']) == (2, 3, 1, 1)
    assert q['class']['issued'] == 3 and q['class']['answered'] == 3
    assert q['goal']['answered'] == 1 and q['experience']['answered'] == 2
    assert q['commitment']['after'] == 1 and q['commitment']['before'] is None
    assert q['goal']['before'] == q['class']['before'] == 1
    assert sum((r['before'] or 0) + r['after'] for r in q.values()) == report['stopped']
    assert [p['count'] for p in report['preferences']] == [1, 1, 0]


def test_excludes_guests_adults_owner_and_deleted_accounts(engine):
    for uid in (1, 2, 3, 4, 399, None):
        add(engine, uid, 'intake_answer/class')
    add(engine, 5, 'intake_step_v1/class', 'intake_finish_v1/role')
    report = intake_report(engine, START, STOP, NOW)
    assert report['other_roles'] == 3
    assert report['people'] == report['stopped'] == 0


def test_skip_backtracking_and_resuming_are_not_additive(engine):
    add(engine, 5, 'intake_step_v1/anchor_1', 'intake_anchor_skip_v1/anchor_1',
        'intake_step_v1/anchor_2')
    add(engine, 6, 'intake_answer/class', 'intake_step_v1/goal')
    add(engine, 6, 'intake_step_v1/goal', 'intake_answer/goal', 'intake_finish_v1/quick', at=NOW - DAY)
    add(engine, 7, 'intake_done', 'intake_step_v1/class', 'intake_answer/class',
        'intake_step_v1/anchor_1', 'intake_anchor_answer_v1/anchor_1',
        'intake_step_v1/anchor_2', 'intake_anchor_answer_v1/anchor_2', 'intake_finish_v1/full')
    report = intake_report(engine, START, STOP, NOW)
    assert (report['people'], report['finished'], report['stopped']) == (3, 2, 1)
    q = rows(report)
    assert q['anchor_1']['skipped'] == q['anchor_1']['answered'] == 1
    assert q['anchor_2']['before'] == 1 and q['goal']['before'] == 0
    assert len(report['tasks']) == 5


def test_boundaries_24_hours_and_end_of_selected_period(engine):
    tick = timedelta(microseconds=1)
    for uid, at in enumerate((START - tick, START, NOW - DAY, NOW - DAY + tick, NOW + tick, STOP), 5):
        add(engine, uid, 'intake_step_v1/class', at=at)
    current = intake_report(engine, START, STOP, NOW)
    assert (current['people'], current['stopped'], current['recent']) == (3, 2, 1)
    add(engine, 6, 'intake_done', at=STOP)
    add(engine, 7, 'intake_done', at=STOP - tick)
    past = intake_report(engine, START, STOP, STOP + DAY)
    assert (past['people'], past['finished'], past['stopped']) == (4, 1, 3)


def test_missing_tracking_and_malformed_answers(engine):
    with engine.begin() as conn:
        for uid, raw in enumerate(('not-json', '{}', '[]', '{"qid":[]}', '{"qid":"private-value"}'), 5):
            conn.exec_driver_sql("INSERT INTO funnel_events(user_id,event,props,created_at) "
                                 "VALUES(?, 'intake_answer', ?, ?)", (uid, raw, START))
    report = intake_report(engine, START, STOP, NOW)
    assert report['unidentified'] == report['stopped'] == 5
    assert report['responded'] == 0
    assert 'private-value' not in repr(report)
    assert all(r['before'] is None for r in report['questions'])
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE funnel_events")
    assert intake_report(engine, START, STOP, NOW) is None


def test_one_query_for_all_students(engine):
    for uid in range(5, 21):
        add(engine, uid, 'intake_answer/class', 'intake_done')
    sql = []
    event.listen(engine, 'before_cursor_execute', lambda c, cursor, stmt, *a: sql.append(stmt))
    assert intake_report(engine, START, STOP, NOW)['finished'] == 16
    assert len([s for s in sql if 'FROM funnel_events' in s]) == 1
    assert not any(s.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for s in sql)
