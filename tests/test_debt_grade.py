"""The lesson's current grade must also apply when the primary bank is absent."""
from datetime import date, timedelta


def _setup(monkeypatch, uid, year):
    from models import User, db
    from daily_tasks import formyla_bank
    from services import daily_olympiad
    import services.daily_task_rotation as rotation

    db.session.add(User(id=uid, email=f"debt-{uid}@test.invalid", nickname=f"debt{uid}", preferred_grade=11))
    db.session.commit()
    monkeypatch.setattr(formyla_bank, "has_rows", lambda: False)
    monkeypatch.setattr(daily_olympiad, "user_cycle_grade", lambda key: year)
    monkeypatch.setattr(rotation, "_get_level_state", lambda key: {"by_section":{"algebra":2}})


def test_missing_bank_never_mixes_grades_or_assigns_a_mock_exam(app, monkeypatch):
    from models import DailyTaskBank, BankIssue, db
    from services.daily_debt import _issue_fallback_debt_set
    from services.daily_bank_keys import title_of_theme

    _setup(monkeypatch, 8811, 9)
    yesterday = date.today() - timedelta(days=1)
    for i, topic in enumerate(["G11_T07", "probnik:exam", "G9_T01", "G9_T07", "G9_T07"], 1):
        db.session.add(DailyTaskBank(level=2, subtopic=topic, section="algebra", position=i,
                                     statement=f"Условие {i}", answer="3" if i != 5 else "",
                                     solution="Решение", source_model="test"))
    db.session.commit()
    assert _issue_fallback_debt_set(8811, yesterday, {"theme": title_of_theme("G9_T07")})
    assert [(r.subtopic, r.level) for r in BankIssue.query.filter_by(user_id=8811)] == [("G9_T07", 2)]
    assert _issue_fallback_debt_set(8811, yesterday-timedelta(days=1), {"theme": "G11_T07"})
    assert {r.subtopic for r in BankIssue.query.filter_by(user_id=8811)} == {"G9_T01", "G9_T07"}
    assert not _issue_fallback_debt_set(8811, yesterday-timedelta(days=2), {})


def test_plan_grade_nine_takes_precedence_over_curator_and_an_old_intake(app, monkeypatch):
    from models_curator import CuratorState
    from daily_tasks import formyla_bank
    from services import daily_olympiad
    from services.daily_debt import _issue_fallback_debt_set
    from models import db

    _setup(monkeypatch, 8812, 9)
    db.session.add(CuratorState(user_id=8812, grade=11, prep_state={
        "intake":{"completed":True,"class_level":11}}))
    db.session.commit()
    monkeypatch.setattr(formyla_bank, "has_rows", lambda: True)
    captured = []
    def exercises(**kw):
        captured.append(kw)
        return [{"task_text":"Текст", "correct_answer":"3", "level":2, "solution":"Решение"}]
    monkeypatch.setattr(formyla_bank, "get_tasks", exercises)
    monkeypatch.setattr(daily_olympiad, "user_olympiad", lambda uid: {"grade":9, "slug":"kurchatov"})
    assert _issue_fallback_debt_set(8812, date.today()-timedelta(days=1), {"theme":"G9_T07"})
    assert len(captured) == 1
    assert captured[0]["grade"] == 9 and captured[0]["use_plan_grade"]
    assert captured[0]["olympiad_slug"] == "kurchatov"
