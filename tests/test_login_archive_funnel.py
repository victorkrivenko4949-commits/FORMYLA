"""Путь от запроса письма до входа и от показа задания до разбора."""
from datetime import date, datetime, timedelta
import json
import sqlite3

from scripts.daily_funnel import read_only, report, weekly_summary


def test_new_signals_require_a_matching_session_and_problem(tmp_path):
    path = tmp_path / "new-signals.sqlite"
    now = datetime(2026, 12, 21, 12)
    start = now - timedelta(days=2)
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE users(id INTEGER, created_at TIMESTAMP, last_login TIMESTAMP, role TEXT, is_guest BOOLEAN);
        CREATE TABLE bank_issues(user_id INTEGER, created_at TIMESTAMP, answered_at TIMESTAMP, is_correct BOOLEAN);
        CREATE TABLE daily_task_sets(id INTEGER, user_id INTEGER, generated_at TIMESTAMP);
        CREATE TABLE daily_task_items(daily_set_id INTEGER, answered_at TIMESTAMP, is_correct BOOLEAN);
        CREATE TABLE funnel_events(id INTEGER PRIMARY KEY, user_id INTEGER, anon_id TEXT, event TEXT, created_at TIMESTAMP, props TEXT);
    """)
    for uid in range(1, 7):
        created = start if uid != 6 else now - timedelta(hours=2)
        conn.execute("INSERT INTO users VALUES (?,?,?,'student',0)",
                     (uid, str(created), None if uid == 4 else str(created)))

    def record(uid, name, session='a', offset=5, props=None):
        conn.execute("INSERT INTO funnel_events(user_id, anon_id, event, created_at, props) VALUES (?,?,?,?,?)",
                     (uid, session, name + "_v1", str(start + timedelta(seconds=offset)), json.dumps(props)))

    for uid in range(1, 7):
        record(uid, "login_code_request")
        if uid == 4:
            record(uid, "login_code_failed")
            continue
        record(uid, "login_code_accepted")
        record(uid, "login_code_view", "different" if uid == 3 else "a")
        record(uid, "login_code_success")
    record(2, "login_code_request")
    record(2, "login_code_cooldown")
    record(4, "login_code_success", offset=86400)
    exercise = dict(issued_date="2026-12-19", source="set", slug="kurchatov",
                    code="winter", grade=9, number=1)
    for uid in (2, 3):
        record(uid, "daily_example_open", props=exercise)
        record(uid, "daily_example_shown", props=exercise)
        record(uid, "daily_example_open", props=dict(exercise, number=2))
    for _ in range(2):
        record(2, "daily_example_open", props=exercise)
        record(2, "daily_hint_open", props=dict(task_id=44, source="set"))
    record(2, "daily_example_review", props=exercise)
    record(3, "daily_example_review", props=exercise)
    conn.commit()
    conn.close()
    with read_only(path) as db:
        data = report(db, date(2026, 12, 19), now.date(), as_of=now, exclude_ids=(5,))
        lines = list(weekly_summary(db, date(2026, 12, 19), now.date(), as_of=now, exclude_ids=(5,)))
    a = data["activation_24h"]
    login = a["email_code_24h_v1"]
    assert login["requested"]["n"] == login["requested"]["eligible"] == 3
    assert login["provider_accepted"]["n"] == 2
    assert login["had_send_failure"]["n"] == login["had_cooldown"]["n"] == 1
    assert login["viewed_in_sending_session"]["pct"] == 50
    assert login["signed_in_after_view"]["n"] == 1
    assert login["signed_in_among_requesters"]["n"] == 2
    help_events = a["learning_support_24h_v1"]
    assert help_events["hint_opened"]["pct"] == 50
    assert help_events["archive_opened_among_shown"]["pct"] == 50
    assert help_events["archive_reviewed_among_opened"]["pct"] == 100
    assert "mail requested 3/3" in " ".join(lines) and "archive 1/2" in " ".join(lines)
    assert "different" not in repr(data)


def test_unknown_session_cannot_be_counted_as_abandonment():
    from scripts.daily_funnel import _observed_paths

    created = datetime(2026, 12, 19, 9)
    accounts = [(uid, created, created) for uid in (2, 3)]
    events = [(uid, "login_code_" + event + "_v1", created, {}, marker)
              for uid, marker in [(2, None), (3, "session")]
              for event in ("request", "accepted", "view", "success")]
    mail = _observed_paths(events, accounts, created + timedelta(days=1))["email_code_24h_v1"]
    assert mail["provider_accepted"]["n"] == 2
    assert mail["missing_session_marker"] == 1
    assert mail["viewed_in_sending_session"]["eligible"] == 1
    assert mail["viewed_in_sending_session"]["pct"] == 100
    assert mail["signed_in_after_view"]["n"] == 1
