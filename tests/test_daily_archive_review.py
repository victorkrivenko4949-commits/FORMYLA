"""Only the current owner's completed training can open its matching archive proof."""
from datetime import timedelta
from pathlib import Path

import pytest

from services import daily_archive as archive
from services.daily_olympiad import _reviewed_examples, practice_variants


@pytest.mark.parametrize("slug,grade", [("kurchatov", 9), ("kurchatov", 10), ("rosatom", 10)])
def test_archive_reviews_are_traceable(slug, grade):
    examples = _reviewed_examples(slug, grade)
    assert len(examples) >= 10
    options = {o["code"]: o["variant"]["tasks"] for o in practice_variants(slug, grade)}
    for theme, example in examples.items():
        row, = [r for r in options[example["code"]] if r["num"] == example["number"]]
        assert row["text"] == example["text"] and "solution" not in example
        proof = archive._review(row)
        assert proof and len(proof["solution"]) > 80 and proof["answer"]
        assert proof["source"] and proof["source"].startswith("https://"), row["uid"]
        if row.get("source_url"):
            assert "#page=" in proof["source"]
        for path in proof["figures"]:
            assert (Path(__file__).resolve().parents[1] / path.lstrip("/")).is_file()


def test_no_unrecognized_solution_or_unsafe_source():
    assert not archive._review({"status": "needs_review", "solution": "test"})
    task = {"status": "official", "answer": "4"}
    for stub in ("Ответ: 4", "Ответ: 4.", "4.", "Ответ: 40. Другой ответ"):
        assert not archive._review(dict(task, solution=stub))
    assert archive._review(dict(task, solution="Ответ: 4. Докажем утверждение."))["solution"] == "Докажем утверждение."
    assert not archive._source("javascript:alert(1)")
    assert not archive._source("https://tasks.olimpiada.ru@elsewhere.test/")
    assert not archive._source("file:///C:/data")
    assert not archive._source("")


@pytest.mark.parametrize("source", ["set", "bank"])
def test_verify_ticket_owner_day_status_and_completion(app, client, monkeypatch, source):
    from models import BankIssue, DailyTaskBank, User, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from daily_tasks.services import today_in_user_tz
    from datetime import datetime

    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    student = User(email="review@test.local", role="student", nickname="archive")
    db.session.add(student)
    db.session.flush()
    uid = student.id
    date = today_in_user_tz()
    daily = DailyTaskSet(user_id=uid, target_date=date, status="ready")
    db.session.add(daily)
    db.session.flush()
    item = DailyTaskItem(daily_set_id=daily.id, position=1, task_text="2 + 2",
                         correct_answer="4", solution="Дважды два", status="approved")
    task = DailyTaskBank(subtopic="G9_T07", section="algebra", level=1, statement="3 + 3",
                         answer="6", solution="Дважды три", position=1, source_model="test")
    db.session.add_all([task, item])
    db.session.flush()
    issue = BankIssue(task_id=task.id, user_id=uid, issued_date=date,
                      subtopic=task.subtopic, level=task.level)
    db.session.add(issue)
    db.session.commit()
    assert item.id == task.id
    opposite, chosen = (item, issue) if source == "bank" else (issue, item)
    opposite.user_answer = "1"
    opposite.answered_at = datetime.utcnow()
    db.session.commit()
    context = dict(status="applied", slug="kurchatov", grade=9, reviewed_tasks=62, profile_version=4)
    monkeypatch.setattr(archive, "daily_context", lambda user: context)
    data = {"daily_context": context, "daily_set_id": daily.id if source == "set" else None,
            "items": [{"id": item.id}]}
    example = _reviewed_examples("kurchatov", 9)["G9_T07"]
    ticket = archive.sign_exercise(uid, data, example)

    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_csrf_token"] = "archive-token"

    def get_review(value=ticket, csrf="archive-token"):
        return client.post("/daily_tasks/focus/review", data={"ticket": value, "csrf_token": csrf})

    assert get_review(csrf="").status_code == 403
    assert get_review().status_code == 409
    chosen.user_answer = "1"
    chosen.answered_at = datetime.utcnow()
    db.session.commit()
    before = student.experience_points
    for _ in range(2):
        result = get_review()
        assert result.status_code == 200 and result.cache_control.no_store
        assert result.json["solution"]
        # Точная схема двух кругов заменила два искажённых рисунка.
        assert result.json["figures"] == [
            "/static/olymp_figures/figures_all/"
            "cd44a108088a45e9b34b3c8609a2c292e014e26fd9426902e04326093408168a_editorial.svg"
        ]
        assert "user_answer" not in result.json
    db.session.expire_all()
    assert student.experience_points == before and chosen.user_answer == "1"
    assert get_review("broken").status_code == 409
    assert not archive.exercise_review(uid+1, ticket)
    assert get_review(archive.sign_exercise(uid, data, dict(example, text="changed"))).status_code == 409
    for k, v in (("grade", 10), ("slug", "rosatom"), ("status", "stale_set"),
                 ("profile_version", 5), ("reviewed_tasks", 0)):
        old = context[k]
        context[k] = v
        assert get_review().status_code == 409
        context[k] = old
    monkeypatch.setattr("daily_tasks.services.today_in_user_tz", lambda: date + timedelta(days=1))
    assert get_review().status_code == 409
