"""Use the real exercise bank and catalogue for stage and method checks."""
import json
from datetime import date, timedelta
from hashlib import sha256

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_bank_keys import statement_key
from services.practice_strategy import stage_for


def _context(grade=9, slug="kurchatov", stage=None):
    return dict(status="applied", slug=slug, grade=grade, preferred_round=stage,
                profile_version=4, reviewed_tasks=1)


def _practice(monkeypatch, context, theme, level, student=42):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    tasks = bank.get_tasks(context["grade"], theme, level, count=5, user_id=student,
                           day_seed=1, use_plan_grade=True, olympiad_slug=context["slug"])
    assert len(tasks) == 5
    assert {(t["grade"], t["level"]) for t in tasks} == {(context["grade"], level)}
    return [dict(t, id=i+1) for i, t in enumerate(tasks)]


@pytest.mark.parametrize("level", [1, 2, 3])
def test_geometry_bound_leads_to_actual_circle_final(monkeypatch, level):
    for student in (1, 13, 42):
        context = _context()
        tasks = _practice(monkeypatch, context, "G9_T07", level, student)
        example = daily.archive_example(context, tasks, on_date=date(2026, 12, 21))
        assert example["practice_id"] == 1
        assert example["number"] == "5" and example["label"].startswith("2024")
        assert "двух кругов" in example["text"] and "граница" in example["skill"]
        assert not {"solution", "answer", "source"}.intersection(example)


def test_prefer_round_among_matches_and_honour_previous_round(app, monkeypatch):
    from models import BankIssue, DailyTaskBank, User, db

    context = _context(stage="qualifying")
    items = _practice(monkeypatch, context, "G9_T07", 2)
    # The same inequality task trains a geometric bound and an integer bound.
    anchor, = [t for t in items if "тупоугольный треугольник" in t["task_text"]]
    today = date(2026, 12, 22)
    qualifiers = daily.archive_example(context, [anchor], on_date=today)
    assert stage_for(qualifiers["label"]) == "qualifying"
    assert "целочисленной" in qualifiers["skill"] and "фруктов" in qualifiers["text"]
    finals = dict(context, preferred_round="final")
    final = daily.archive_example(finals, [anchor], on_date=today)
    assert "двух кругов" in final["text"]
    user = User(email="rounds@test.local", role="student", nickname="rounds")
    task = DailyTaskBank(subtopic="G9_T07", section="algebra", level=2,
                         statement=anchor["task_text"])
    db.session.add_all([user, task])
    db.session.flush()
    stamp = dict(olympiad_slug=context["slug"], grade=9, profile_version=4,
                 preferred_round="qualifying")
    db.session.add(BankIssue(task_id=task.id, user_id=user.id, subtopic=task.subtopic, level=2,
                             issued_date=today - timedelta(days=1), olympiad_context=json.dumps(stamp)))
    db.session.flush()
    # Changing the goal must not rewrite yesterday's recommendation.
    assert daily.archive_example(finals, [anchor], on_date=today, user_id=user.id) == final
    # There is a second reviewed qualifier for this integer triangle bound.
    second = daily.archive_example(context, [anchor], on_date=today, user_id=user.id)
    assert stage_for(second["label"]) == "qualifying"
    assert second["label"].startswith("2024") and second["number"] == "3"
    assert "неравенство треугольника" in second["skill"]
    assert daily._exercise_id(second) != daily._exercise_id(qualifiers)

    # Another topic can have used the same original in the preceding week.
    # Preserve the final fallback only after both qualifiers are unavailable.
    from pathlib import Path
    source = Path(__file__).resolve().parents[1] / "FORMYLA_BANK.jsonl"
    other, = [row for row in map(json.loads, source.read_bytes().splitlines())
              if row["grade"] == 9 and row["level"] == 2 and
              row["task_text"].startswith("В треугольнике $ABC$ биссектриса угла $B$")]
    geometry = DailyTaskBank(subtopic="G9_T18", section="geometry", level=2,
                             statement=other["task_text"])
    db.session.add(geometry)
    db.session.flush()
    db.session.add(BankIssue(task_id=geometry.id, user_id=user.id, subtopic=geometry.subtopic, level=2,
                             issued_date=today - timedelta(days=2), olympiad_context=json.dumps(stamp)))
    db.session.flush()
    assert daily.archive_example(context, [anchor], on_date=today, user_id=user.id) == final
    assert daily.archive_example(context, [anchor], on_date=today + timedelta(days=7),
                                 user_id=user.id) == qualifiers


@pytest.mark.parametrize("slug,grade,theme,expected", [
    ("kurchatov", 9, "G9_T07", "qualifying"),
    ("kurchatov", 10, "G10_T02", "qualifying"),
    ("rosatom", 10, "G10_T02", "qualifying"),
    ("kurchatov", 11, "G11_T07", "qualifying"),
])
def test_topic_only_rotation_keeps_true_round(slug, grade, theme, expected):
    context = _context(grade, slug, "qualifying")
    example = daily.archive_example(context, [dict(subtopic=theme, id=1)])
    assert stage_for(example["label"]) == expected
    assert "skill" not in example


@pytest.mark.parametrize("slug,grade,theme,level", [
    ("kurchatov", 9, "G9_T16", 3),
    ("kurchatov", 9, "G9_T12", 2),
    ("kurchatov", 10, "G10_T14", 2),
    ("kurchatov", 11, "G11_T06", 2),
    ("rosatom", 10, "G10_T05", 2),
])
def test_exercise_priority_crosses_grades_and_topics(monkeypatch, slug, grade, theme, level):
    context = _context(grade, slug)
    items = _practice(monkeypatch, context, theme, level)
    example = daily.archive_example(context, items)
    assert example["skill"] and example["practice_id"] == 1
    key = sha256(statement_key(items[0]["task_text"]).encode()).hexdigest()
    from services.daily_bank_skills import method_links
    rule = method_links()[slug][key]
    assert (rule["theme_id"], rule["level"]) == (theme, level)
    assert daily._reviewed_by_uid(slug, grade)[rule["options"][0]["uid"]][1]["text"] == example["text"]
