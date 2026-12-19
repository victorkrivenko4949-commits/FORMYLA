"""Run offline with python -m pytest --noconftest tests/test_daily_optional_steps.py."""
from datetime import date, datetime
from types import SimpleNamespace

from flask import Flask, jsonify, request
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from scripts.daily_funnel import report
from services import funnel


def test_server_only_saved_steps(monkeypatch):
    # Simulate the response contract of each real endpoint, without loading app.py.
    app = Flask(__name__)
    app.after_request(funnel._daily_milestones)
    events = []
    monkeypatch.setattr(funnel, "track", events.append)

    @app.post("/daily_tasks/focus", endpoint="daily_tasks.choose_focus")
    def focus():
        return "", int(request.args.get("code", 303))

    @app.get("/prep/probe", endpoint="prep.morning_probe")
    @app.post("/prep/answer", endpoint="prep.prep_answer")
    @app.post("/prep/probe/submit", endpoint="prep.probe_submit")
    def answer():
        return jsonify(request.get_json(silent=True) or {"done": True}), int(request.args.get("code", 200))

    c = app.test_client()
    for code in (302, 400, 403, 500):
        c.post(f"/daily_tasks/focus?code={code}", data={"slug": "kurchatov"})
    c.post("/daily_tasks/focus", data={"slug": ""})
    c.post("/daily_tasks/focus", data={"slug": "  "})
    c.get("/prep/probe")
    for code in (400, 403, 409, 503):
        c.post(f"/prep/answer?code={code}", json={"done": True})
    c.post("/prep/answer", json={"done": False})
    c.post("/prep/answer", json={"done": True, "error": "failed"})
    assert not events
    c.post("/daily_tasks/focus", data={"slug": "kurchatov"})
    c.post("/prep/answer", json={"done": True})
    c.post("/prep/probe/submit", json={"done": True})
    assert events == ["daily_olympiad_saved_v1", "daily_probe_completed_v1", "daily_probe_completed_v1"]
    assert set(events).isdisjoint(funnel.CLIENT_EVENTS)

    def fail(_event):
        raise RuntimeError("analytics unavailable")

    monkeypatch.setattr(funnel, "track", fail)
    assert c.post("/prep/answer", json={"done": True}).status_code == 200


def test_server_timestamp_preserves_subseconds(monkeypatch):
    app = Flask(__name__)
    engine = create_engine("sqlite:///:memory:")

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return cls(2026, 12, 1, 12, 0, 0, 456789)

    with Session(engine) as session, app.test_request_context("/daily_tasks/focus"):
        monkeypatch.setattr(funnel, "_db", lambda: SimpleNamespace(session=session, engine=engine))
        monkeypatch.setattr(funnel, "_tables_ready", False)
        monkeypatch.setattr(funnel, "ENABLED", True)
        monkeypatch.setattr(funnel, "datetime", Clock)
        session.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        session.commit()
        events = (*funnel.DAILY_SERVER_EVENTS, *funnel.DAILY_CONTROL_EVENTS, "intake_done",
                  "daily_tasks_start_shown", "daily_tasks_start_yes", "daily_tasks_start_later",
                  "first_task_solved")
        for event in events:
            assert funnel.track(event, user_id=2)
        seen = dict(session.execute(text("SELECT event, created_at FROM funnel_events")).all())
        assert seen == dict.fromkeys(events, "2026-12-01 12:00:00.456789")


def test_first_attempt_across_sources_and_optional_paths():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        def read():
            day = date(2026, 12, 1)
            return report(conn, day, day, as_of=datetime(2026, 12, 3))

        conn.connection.driver_connection.executescript("""
            CREATE TABLE users (id, created_at, role, is_guest, last_login);
            CREATE TABLE daily_task_sets (id, user_id, generated_at);
            CREATE TABLE daily_task_items (daily_set_id, answered_at, is_correct);
            CREATE TABLE bank_issues (user_id, created_at, answered_at, is_correct);
            CREATE TABLE funnel_events (id INTEGER PRIMARY KEY, user_id, event, created_at);
            INSERT INTO daily_task_sets VALUES
                (2, 2, '2026-12-01 12:00:25'), (3, 3, '2026-12-01 12:00:05'),
                (5, 5, '2026-12-01 12:00:25'), (7, 7, '2026-12-01 12:00:25');
            INSERT INTO daily_task_items VALUES
                (2, '2026-12-01 12:00:59', 1),
                (3, '2026-12-01 12:00:30.200000', 0),
                (3, '2026-12-01 12:00:59', 1),
                (5, '2026-12-01 12:00:30', 1), (7, '2026-12-01 12:00:30', 0);
            INSERT INTO bank_issues VALUES
                (2, '2026-12-01 12:00:25', '2026-12-01 12:00:30', 0),
                (4, '2026-12-01 12:00:25', '2026-12-01 12:00:30', 0);
            INSERT INTO funnel_events (user_id, event, created_at) VALUES
                (2,'daily_tasks_start_shown','2026-12-01 12:00:05'),
                (2,'daily_tasks_start_yes','2026-12-01 12:00:07');
        """)
        conn.exec_driver_sql("INSERT INTO users VALUES (?, '2026-12-01 12:00:00', 'student', 0, '2026-12-01 12:00:00')",
                            [(i,) for i in range(2, 8)])
        old = read()
        assert old["optional_steps_24h_v1"] is None
        conn.exec_driver_sql("INSERT INTO funnel_events (user_id, event, created_at) VALUES (?, ?, ?)", [
            (2, "daily_olympiad_saved_v1", "2026-12-01 12:00:12"),
            (2, "daily_olympiad_saved_v1", "2026-12-01 12:00:58"),
            (2, "daily_probe_completed_v1", "2026-12-01 12:00:22"),
            (2, "daily_probe_completed_v1", "2026-12-01 12:00:58"),
            (3, "daily_olympiad_saved_v1", "2026-12-01 12:00:30.400000"),
            (4, "daily_olympiad_saved_v1", "2026-12-01 12:00:12"),
            (5, "daily_probe_completed_v1", "2026-12-01 12:00:22"),
            (6, "daily_olympiad_saved_v1", "2026-12-01 12:00:12"),
            (7, "daily_probe_completed_v1", "2026-12-01 11:59:59"),
            (7, "daily_olympiad_saved_v1", "2026-12-02 12:00:00"),
        ])
        result = read()
        segment = result.pop("optional_steps_24h_v1")
        old.pop("optional_steps_24h_v1")
        assert result == old
        assert result["activation_24h"]["answered"]["n"] == 5
        assert segment["olympiad_saved"]["first_answer_after"] == {"n": 2, "eligible": 4, "pct": 50.0}
        assert segment["probe_completed"]["first_answer_after"] == {"n": 2, "eligible": 2, "pct": 100.0}
        paths = segment["first_answers_by_steps"]
        assert {k: v["n"] for k, v in paths.items()} == {
            "both": 1, "olympiad_only": 1, "probe_only": 1, "neither_recorded": 2,
        }
        assert all(v["eligible"] == 5 for v in paths.values())
