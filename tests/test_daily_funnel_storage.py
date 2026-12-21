"""Same synthetic timeline through the real event writer and two read-only reports."""
from datetime import date, datetime, timezone
import os
from types import SimpleNamespace

import pytest
from flask import Flask
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from scripts.daily_funnel import read_only, report
from services import admin_first_lesson, funnel


def _seed(engine, monkeypatch):
    # Users 2 and 3 arrive just after midnight MSK. One task is issued in advance.
    statements = [
        "CREATE TABLE users (id INTEGER PRIMARY KEY, created_at TIMESTAMP, last_login TIMESTAMP, "
        "role TEXT, is_guest BOOLEAN)",
        "CREATE TABLE bank_issues (user_id INTEGER, created_at TIMESTAMP, answered_at TIMESTAMP, is_correct BOOLEAN)",
        "CREATE TABLE daily_task_sets (id INTEGER, user_id INTEGER, generated_at TIMESTAMP)",
        "CREATE TABLE daily_task_items (daily_set_id INTEGER, answered_at TIMESTAMP, is_correct BOOLEAN)",
        "CREATE TABLE site_time_sections (user_id INTEGER, day DATE, section TEXT, seconds INTEGER)",
        """INSERT INTO site_time_sections VALUES
           (2,'2026-12-01','general',3), (2,'2026-12-08','general',1),
           (3,'2026-12-01','general',1), (3,'2026-12-09','general',1)""",
        """INSERT INTO users VALUES
           (2,'2026-11-30 21:00:00.100000','2026-11-30 21:00:00.120000','student',FALSE),
           (3,'2026-11-30 21:00:00.100000','2026-11-30 21:00:00.120000','student',FALSE)""",
        """INSERT INTO bank_issues VALUES
           (2,'2026-11-30 21:00:00.410000','2026-11-30 21:00:00.500000',FALSE),
           (3,'2026-11-30 21:00:00.200000','2026-11-30 21:00:00.500000',TRUE),
           (2,'2026-12-01 21:00:00','2026-12-01 21:00:00.100000',TRUE),
           (3,'2026-12-07 20:59:54','2026-12-07 21:00:00',TRUE)""",
        "INSERT INTO daily_task_sets VALUES (25,2,'2026-11-30 21:00:00.420000')",
        "INSERT INTO daily_task_items VALUES (25,'2026-11-30 21:00:00.700000',TRUE)",
    ]
    with engine.begin() as conn:
        for sql in statements:
            conn.execute(text(sql))

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return cls(2026, 11, 30, 21, 0, 0, micros)

    app = Flask(__name__)
    with Session(engine) as session, app.test_request_context("/api/ev"):
        monkeypatch.setattr(funnel, "_db", lambda: SimpleNamespace(session=session, engine=engine))
        monkeypatch.setattr(funnel, "_tables_ready", False)
        monkeypatch.setattr(funnel, "ENABLED", True)
        monkeypatch.setattr(funnel, "datetime", Clock)
        if engine.dialect.name == "postgresql":
            session.execute(text("SET TIME ZONE 9"))
        for uid in (2, 3):
            for micros, event in [(300000, "daily_tasks_start_yes"), (499999, "daily_olympiad_saved_v1"),
                                  (500001, "daily_probe_completed_v1"), (500001, "daily_next_v1_open")]:
                assert funnel.track(event, {"after_view": True}, user_id=uid)


def _snapshot(engine, path, monkeypatch):
    try:
        _seed(engine, monkeypatch)
        day = date(2026, 12, 1)
        now = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
        monkeypatch.setattr(admin_first_lesson, 'datetime', SimpleNamespace(now=lambda tz: now))
        with Flask(__name__).app_context():
            weekly = admin_first_lesson.first_lesson(engine)['latest']
            assert weekly['attempt'] == (2, 2)
            assert weekly['recovered'] == (1, 1)
            assert weekly['answer_d1'] == (1, 2)
            assert weekly['answer_d7'] == weekly['activity_d7'] == (1, 2)
        if engine.dialect.name == "postgresql":
            with engine.connect() as conn:
                assert conn.exec_driver_sql("SHOW transaction_read_only").scalar() == "off"
        with read_only(path) as conn:
            if path is None:
                assert conn.exec_driver_sql("SHOW transaction_read_only").scalar() == "on"
            return [report(conn, day, day, as_of=datetime(2026, 12, 8, 21), exclude_ids=ids)
                    for ids in ((), (3,))]
    finally:
        engine.dispose()


def test_daily_funnel_same_timeline(tmp_path, monkeypatch):
    path = tmp_path / "synthetic.sqlite"
    sqlite = _snapshot(create_engine("sqlite:///" + path.as_posix()), path, monkeypatch)
    full, filtered = sqlite
    controls = full["activation_24h"]
    assert controls["daily_controls_v1"]["next"]["answered_after_open"]["n"] == 1
    assert controls["cta_path_24h_v1"]["already_issued_among_issued"]["n"] == 1
    assert controls["cta_path_24h_v1"]["solved_among_path_answerers"]["n"] == 2
    assert controls["first_answer_v1"]["correct_among_known"]["pct"] == 50.0
    assert controls["first_answer_v1"]["solved_after_incorrect"]["pct"] == 100.0
    assert full["optional_steps_24h_v1"]["first_answers_by_steps"]["olympiad_only"]["n"] == 2
    key = "answer_returns_among_d0_answerers_msk"
    assert filtered[key]["d1"]["pct"] == 100.0
    assert filtered[key]["d7"]["pct"] == 0.0
    assert full[key]["d7"]["pct"] == 50.0

    if os.environ.get("FORMYLA_TEST_PGBIN"):
        # Uses only the disposable loopback cluster, never an inherited DATABASE_URL.
        from tests.test_daily_concurrency import pg_directory, temporary_pg
        with pg_directory() as folder, temporary_pg(folder) as uri:
            monkeypatch.setenv("DATABASE_URL", uri.render_as_string(hide_password=False))
            postgres = _snapshot(create_engine(uri), None, monkeypatch)
            assert postgres == sqlite
