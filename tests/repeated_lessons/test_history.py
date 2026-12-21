"""Replaying a rolling week and reading the earlier SQL import."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
import hashlib
import json
from pathlib import Path

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_bank_keys import assignment_keys, statement_key, reviewed_family
from services.daily_bank_source import table_statement, table_solution, table_answer
from services.daily_math_normalize import normalize_math_full
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[2]


def test_two_weeks_and_an_old_sql_history(app):
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import User, db
    user = User(email="weekly-archive@example.invalid", nickname="weekly-archive", role="student")
    db.session.add(user)
    db.session.flush()
    today = date(2026, 12, 21)
    context = dict(olympiad_slug="kurchatov", grade=9, profile_version=7,
                   preferred_round="qualifying")
    ctx = dict(context, slug="kurchatov")
    # Two distinct qualifiers have exactly the same topic. The first
    # paper will leave the seven-day window before the second one does.
    theme, group = next((t, v) for t, v in daily._examples_by_topic("kurchatov", 9).items()
                        if sum(daily._preferred_example(c, "qualifying") for c in v) >= 2)
    tasks = [dict(grade=9, topic=theme_title(theme), task_text="Проверка очередности карт")]
    dates = [today - timedelta(days=8), today - timedelta(days=6)]
    chosen = []
    for day in dates:
        history = daily.practice_history(context, 9, user.id, day)
        stamp = dict(context)
        daily.record_archive_choice(stamp, tasks, day, history)
        ident = tuple(stamp.pop("archive_choice"))
        assert stamp == context and ident not in chosen
        assert ident in {daily._exercise_id(t) for t in group}
        chosen.append(ident)
        stamp["archive_choice"] = list(ident)
        row = DailyTaskSet(user_id=user.id, target_date=day, status="ready", class_level=9,
                           triggered_by="formyla_bank", generated_at=datetime.utcnow(),
                           olympiad_context=json.dumps(stamp))
        db.session.add(row)
        db.session.flush()
        db.session.add(DailyTaskItem(daily_set_id=row.id, position=1,
                                     topic=tasks[0]["topic"], task_text=tasks[0]["task_text"]))
        db.session.commit()

    # With no saved reference the second day could replay the first one.
    assert daily.recent_archive_ids(ctx, user.id, today) == {chosen[1]}
    assert daily.recent_archive_ids(dict(ctx, preferred_round="final"), user.id, today) == {chosen[1]}
    assert daily.recent_archive_ids(dict(ctx, grade=8), user.id, today) == set()
    assert daily.recent_archive_ids(dict(ctx, profile_version=8), user.id, today) == set()
    assert daily.recent_archive_ids(ctx, user.id, today + timedelta(days=2)) == set()
    row.olympiad_context = json.dumps(dict(context, archive_choice=[{"bad": 1}, "2"]))
    db.session.commit()
    assert daily.recent_archive_ids(ctx, user.id, today) == {
        daily._exercise_id(daily._pick_archive(ctx, tasks, dates[1], set()))
    }


def test_second_week_is_optional_and_never_undoes_the_first_week(monkeypatch):
    day = date(2026, 12, 21)
    last_week = {("paper", "1")}
    previous_week = {("paper", "2")}
    choices = [dict(code="paper", number=n) for n in ("1", "2", "3")]

    def history(context, user_id, on_date):
        assert user_id == 7 and on_date == day - timedelta(days=7)
        return previous_week

    def pick(ctx, items, on_date, exclude):
        return next((c for c in choices if daily._exercise_id(c) not in exclude), None)

    monkeypatch.setattr(daily, "recent_archive_ids", history)
    monkeypatch.setattr(daily, "_pick_archive", pick)
    assert daily._archive_for_day({}, [], 7, day, last_week) == choices[2]
    assert daily._archive_for_day(dict(preferred_round="final"), [], 7, day, last_week) == choices[1]
    choices.pop()
    assert daily._archive_for_day({}, [], 7, day, last_week) == choices[1]
    choices.pop()
    assert daily._archive_for_day({}, [], 7, day, last_week) is None


@pytest.mark.parametrize("slug", ["kurchatov", "rosatom"])
def test_angles_dont_repeat_the_same_diagram(slug, monkeypatch):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *a, **kw: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    for stage in ("qualifying", "final"):
        seen, methods = set(), []
        for day, size in ((1, 5), (19, 10)):
            rows = bank.get_tasks(10, theme_title("G10_T16"), 4, count=size, user_id=21,
                                  use_plan_grade=True, day_seed=day, exclude_texts=seen,
                                  olympiad_slug=slug, preferred_round=stage)
            assert len(rows) == size and all(r["level"] == 4 for r in rows)
            for row in rows:
                value = normalize_math_full(row["task_text"])
                assert value not in seen
                seen.add(value)
                methods.append(reviewed_family(row["task_text"]))
        assert methods.count("cyclic_apb") <= 1


def test_corrections_and_rewordings_are_exact():
    fixes = json.loads((ROOT / "data/daily_statement_corrections.json").read_bytes())
    proofs = json.loads((ROOT / "data/daily_proof_corrections.json").read_bytes())
    for old, new in fixes["corrected"].items():
        task = SimpleNamespace(statement=old, level=4, answer="custom", solution="teacher")
        assert table_statement(task) == new
        assert table_solution(task) == "teacher" and table_answer(task) == "custom"
        assert not assignment_keys(old).isdisjoint(assignment_keys(new))
        task.statement = old + " Дополнение."
        assert table_statement(task) == task.statement
        if "секущие" in old:
            rule = proofs[hashlib.sha256(statement_key(old).encode()).hexdigest()]
            assert "касательная" in new and "PC=6" not in new
            lines = (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
            row = next(r for r in map(json.loads, lines) if r["task_text"] == new)
            assert row["correct_answer"] == "6" and "36" in row["solution"]
            assert rule["solution"] == row["solution"]
            task.statement, task.answer = old, "6"
            assert table_answer(task) == "6"
    for duplicate, primary in fixes["same_assignment"].items():
        assert not assignment_keys(duplicate).isdisjoint(assignment_keys(primary))
    assert assignment_keys("Высота тетраэдра с ребром 6").isdisjoint(
        assignment_keys("Высота тетраэдра с ребром 7"))
