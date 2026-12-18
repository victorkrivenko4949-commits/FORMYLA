"""Calendar and history count assignments by issue date, never by grading date."""
from datetime import date, datetime, timedelta


def test_history_includes_bank_and_set_and_never_exposes_ungraded_answers(app, client):
    from models import User, db, DailyTaskBank, BankIssue
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services.daily_bank_keys import title_of_theme

    student = User(email="cal@test.invalid", role="student", nickname="cal")
    other = User(email="other-cal@test.invalid", role="student", nickname="other-cal")
    db.session.add_all([student, other])
    db.session.flush()
    uid = student.id
    d = date(2026, 12, 4)
    d2 = d + timedelta(days=1)
    ds = DailyTaskSet(user_id=uid, target_date=d2, class_level=9, status="expired")
    db.session.add(ds)
    db.session.flush()
    db.session.add(DailyTaskItem(daily_set_id=ds.id, position=1, task_text="Набор",
                                 user_answer="4", is_correct=True, answered_at=datetime(2026,12,8),
                                 status="approved"))
    for i, (user_id, issued, result, topic) in enumerate([
        (uid, d, True, "G9_T07"), (uid, d, None, "G9_T07"),
        (other.id, d, True, "G9_T07"), (uid, d2, False, "G9_T07"),
        (uid, d2, True, "probnik:sample"),
    ], 1):
        task = DailyTaskBank(subtopic=topic, section="algebra", level=2,
                             statement=f"Банк {i}", answer="Секрет", solution="Скрытый ход", position=i,
                             source_model="test")
        db.session.add(task)
        db.session.flush()
        db.session.add(BankIssue(user_id=user_id, issued_date=issued, task_id=task.id,
                                 subtopic=topic, level=2, is_correct=result,
                                 answered_at=None if result is None else datetime(2026, 12, 7),
                                 user_answer=None if result is None else "Черновик"))
    db.session.commit()
    with client.session_transaction() as session:
        session["_user_id"] = str(uid)
        session["_fresh"] = True
    cal = client.get("/daily_tasks/calendar?year=2026&month=12").get_json()
    days = {row["date"]: row for row in cal["days"]}
    for issue_date in [d, d2]:
        day = days[issue_date.isoformat()]
        assert (day["solved"], day["total"]) == ((1, 2) if issue_date == d else (2, 3))
        result = client.get("/daily_tasks/day_history/" + issue_date.isoformat())
        assert result.status_code == 200 and result.json["has_set"]
        payload = result.json
        assert (payload["solved"], payload["total"]) == (day["solved"], day["total"])
        assert [row["position"] for row in payload["items"]] == list(range(1, payload["total"]+1))
        assert all(not {"correct_answer", "user_answer", "solution", "answer"}.intersection(row)
                   for row in payload["items"])
        assert "Секрет" not in str(payload) and "Черновик" not in str(payload)
        if issue_date == d:
            assert [row["preview"] for row in payload["items"]] == ["Банк 1", "Банк 2"]
            assert payload["items"][0]["topic"] == title_of_theme("G9_T07")
            assert not payload["items"][1]["is_answered"]
        else:
            assert payload["status"] == "expired"
            assert [row["preview"] for row in payload["items"]] == ["Набор", "Банк 4", "Банк 5"]
            assert payload["items"][-1]["topic"] == "Пробник"
    assert days["2026-12-07"]["total"] == 0
    assert not client.get("/daily_tasks/day_history/2026-12-07").json["has_set"]
    assert client.get("/daily_tasks/calendar?year=0").status_code == 400
    assert client.get("/daily_tasks/calendar?year=12345678").status_code == 400
