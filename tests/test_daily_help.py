"""Task-level help observations require real ownership and completed exercises."""
from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy import text


def _student(client, monkeypatch):
    from models import BankIssue, DailyTaskBank, User, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from daily_tasks.services import today_in_user_tz
    from services import funnel

    monkeypatch.setattr(funnel, "_tables_ready", False)
    monkeypatch.setattr(funnel, "ENABLED", True)
    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    student = User(email="help@test.local", role="student", nickname="help")
    other = User(email="other@test.local", role="student", nickname="other")
    db.session.add_all([student, other])
    db.session.flush()
    daily = DailyTaskSet(user_id=student.id, target_date=today_in_user_tz(), status="ready")
    db.session.add(daily)
    db.session.flush()
    item = DailyTaskItem(daily_set_id=daily.id, position=1, task_text="2 + 2",
                         hints=json.dumps(["Сложи пары"]), correct_answer="4",
                         solution="Дважды два", status="approved")
    task = DailyTaskBank(subtopic="G9_T07", section="algebra", level=1,
                         statement="3 + 3", answer="6", solution="Дважды три",
                         position=1, source_model="test")
    db.session.add_all([task, item])
    db.session.flush()
    issue = BankIssue(task_id=task.id, user_id=student.id, issued_date=today_in_user_tz(),
                      subtopic=task.subtopic, level=task.level)
    db.session.add(issue)
    db.session.commit()
    assert item.id == task.id
    with client.session_transaction() as session:
        session["_user_id"] = str(student.id)
        session["_csrf_token"] = "student-token"
    return student, other, item, issue


def _post(client, event, **data):
    return client.post("/daily_tasks/activity", data={
        "csrf_token": "student-token", "event": event, **data})


def test_owns_task_and_opens_help_twice(app, client, monkeypatch):
    from models import db
    from services.daily_help import help_history

    student, other, item, issue = _student(client, monkeypatch)
    start = datetime.utcnow() - timedelta(seconds=1)
    choice = dict(task_id=item.id, source="set")
    hint, solution = "daily_hint_open_v1", "daily_solution_open_v1"
    assert _post(client, hint, csrf_token="invalid", **choice).status_code == 403
    assert _post(client, "unknown", **choice).status_code == 400
    assert _post(client, solution, **choice).status_code == 409
    assert _post(client, hint, source="bank", task_id=issue.task_id).status_code == 409
    assert _post(client, hint, source="set", task_id=item.id + 1).status_code == 409
    for _ in range(2):
        assert _post(client, hint, answer="must-not-store", **choice).json["ok"]
    item.answered_at = issue.answered_at = datetime.utcnow()
    item.user_answer = issue.user_answer = "7"
    db.session.commit()
    assert _post(client, hint, **choice).status_code == 409
    assert _post(client, solution, source="bank", task_id=issue.task_id).json["ok"]
    assert _post(client, solution, **choice).json["ok"]
    end = datetime.utcnow() + timedelta(seconds=1)
    history = help_history(student.id, start, end)
    assert set(history) == {("set", item.id), ("bank", issue.task_id)}
    assert history[("set", item.id)] < item.answered_at < history[("bank", issue.task_id)]
    assert help_history(other.id, start, end) == {}
    rows = db.session.execute(text("SELECT event, props, created_at FROM funnel_events "
                                   "WHERE event LIKE 'daily_%' ORDER BY id")).all()
    assert [r.event for r in rows] == [hint, hint, solution, solution]
    assert all("must-not-store" not in str(r.props) for r in rows)
    assert history[("set", item.id)] == datetime.fromisoformat(str(rows[0].created_at))
    # The fixture keeps the same Flask app context for the entire test.
    from flask import g
    g.pop("_login_user", None)
    with client.session_transaction() as session:
        session["_user_id"] = str(other.id)
    assert _post(client, solution, **choice).status_code == 409


def test_verify_signed_example_and_complete_before_recording(app, client, monkeypatch):
    from models import db
    from services import daily_archive as archive
    from services.daily_olympiad import _reviewed_examples

    student, other, item, issue = _student(client, monkeypatch)
    context = dict(status="applied", slug="kurchatov", grade=9, reviewed_tasks=62, profile_version=4)
    monkeypatch.setattr(archive, "daily_context", lambda uid: context)
    data = {"daily_context": context, "daily_set_id": item.daily_set_id, "items": [{"id": item.id}]}
    example = _reviewed_examples("kurchatov", 9)["G9_T07"]
    ticket = archive.sign_exercise(student.id, data, example)
    shown = "daily_example_shown_v1"
    assert _post(client, shown, ticket=ticket).status_code == 409
    item.answered_at = datetime.utcnow()
    item.user_answer = "7"
    db.session.commit()
    assert _post(client, shown, ticket="invalid").status_code == 409
    assert _post(client, shown, ticket=archive.sign_exercise(other.id, data, example)).status_code == 409
    for stage in ("shown", "open", "open", "review"):
        assert _post(client, "daily_example_" + stage + "_v1", ticket=ticket, slug="wrong").json["ok"]
    rows = db.session.execute(text("SELECT props FROM funnel_events WHERE event LIKE 'daily_example_%'")).all()
    assert len(rows) == 4
    for row in rows:
        meta = json.loads(row.props) if isinstance(row.props, str) else row.props
        assert meta == dict(source="set", task_ids=[item.id], code=example["code"],
                            slug="kurchatov", grade=9, number=example["number"],
                            issued_date=issue.issued_date.isoformat())
    context["status"] = "stale_set"
    assert _post(client, shown, ticket=ticket).status_code == 409


def test_login_code_does_not_store_referrer_or_payload(app, client, monkeypatch):
    from models import db
    from services import funnel

    _student(client, monkeypatch)
    with app.test_request_context("/login", headers={"Referer": "https://example.test/secret"}):
        assert funnel.track("login_code_sent_v1", {"code": "invalid"}, ref="sensitive", source="organic")
    row = db.session.execute(text("SELECT props, ref, referrer, created_at FROM funnel_events "
                                  "WHERE event='login_code_sent_v1'")).one()
    assert str(row.props) == "{}" and row.ref is None and row.referrer is None
    assert "." in str(row.created_at)


@pytest.mark.parametrize("source", ["bank", "set"])
def test_partial_photo_is_only_a_draft(app, client, monkeypatch, source):
    from models import db

    student, other, item, issue = _student(client, monkeypatch)
    assert item.id == issue.task_id
    monkeypatch.setattr("services.solution_check_pipeline.check_solution", lambda **kw: {
        "ocr_failed": True, "feedback": "Сверь запись", "ocr": {"text": "  A < B  "},
        "correct_answer": "secret", "is_correct": False, "solution": "private",
    })
    response = client.post(f"/daily_tasks/{item.id}/submit_ai?source={source}", json={
        "user_answer": "4", "user_solution": "Мой текст", "solution_images_b64": ["AQ=="],
    })
    assert response.status_code == 422
    assert response.cache_control.no_store
    assert response.get_json() == {"ocr_failed": True, "message": "Сверь запись",
                                   "status": "error", "ocr_text": "A < B"}
    db.session.expire_all()
    assert item.answered_at is None and issue.answered_at is None
