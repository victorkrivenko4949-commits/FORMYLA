"""Check both parts of the bank with the same five- and ten-task lessons."""
from collections import Counter
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad
from services.daily_bank_keys import _number_pattern, assignment_keys, reviewed_family, statement_key
from services.daily_math_normalize import normalize_math_full
from services.practice_strategy import stage_for
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[2]
# Rows in the bank before the new geometry exercises. Reproduce the situation
# in which a school's imported SQL table predates the updated file.
OLD_BANK_SIZE = 18913
TOPICS = {
    ("G9_T18", 4): "point_reflections",
    ("G10_T16", 4): "cyclic_apb",
    ("G10_T17", 3): "parallelogram_base_height",
    ("G11_T20", 3): "cube_surface",
    ("G9_T18", 3): None,
    ("G10_T18", 4): "point_reflections",
    ("G11_T19", 4): "point_reflections",
}


@pytest.fixture(scope="module")
def source():
    return [json.loads(line) for line in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()]


def test_families_exact_statements_and_answers(source):
    groups = json.loads((ROOT / "data/daily_exercise_families.json").read_bytes())
    all_keys = [key for group in groups.values() for key in group]
    assert len(set(all_keys)) == len(all_keys)
    statements = Counter()
    seen = Counter()
    for row in source:
        text = row["task_text"]
        family = reviewed_family(text)
        if family not in {"point_reflections", "cube_surface", "parallelogram_base_height"}:
            continue
        seen[family, row["grade"]] += 1
        key = hashlib.sha256(statement_key(text).encode()).hexdigest()
        statements[key] += 1
        assert reviewed_family(normalize_math_full(text)) == family
        assert reviewed_family(text + " Уточнение.") is None
        if family == "point_reflections":
            assert row["level"] == 4 and "последовательно отразили" in text
            # The actual coordinate calculations are checked in
            # test_kurchatov_senior_qualifiers.
        elif family == "cube_surface":
            side, = map(int, re.findall(r"\d+", text))
            assert int(row["correct_answer"]) == 6*side**2
        else:
            base, height = map(int, re.findall(r"\d+", text))
            assert int(row["correct_answer"]) == base*height
    assert {g: seen["point_reflections", g] for g in (9, 10, 11)} == {9: 35, 10: 33, 11: 35}
    assert seen["cube_surface", 11] == 8
    for family in ("cube_surface", "point_reflections", "parallelogram_base_height"):
        for key in groups[family]:
            assert statements[key] == 1


def check_pair_of_lessons(theme, level, slug, user, stage):
    grade = int(theme.split("_")[0][1:])
    seen, saved, methods = set(), set(), []
    for day, size in ((1, 5), (19, 10)):
        opts = dict(grade=grade, topic=theme_title(theme), level=level, count=size,
                    day_seed=day, user_id=user, olympiad_slug=slug, preferred_round=stage,
                    exclude_texts=saved, use_plan_grade=True)
        chosen = bank.get_tasks(**opts)
        assert bank.get_tasks(**opts) == chosen
        assert len(chosen) == size
        for row in chosen:
            assert (row["grade"], row["topic"], row["level"]) == (grade, theme_title(theme), level)
            keys = assignment_keys(row["task_text"])
            assert keys.isdisjoint(seen)
            # History may contain the TeX shown on the previous assignment.
            saved.add(normalize_math_full(row["task_text"]))
            seen.update(keys)
            methods.append(_number_pattern(row["task_text"]))
        if (theme, level) in (("G9_T18", 4), ("G10_T16", 4), ("G10_T17", 3), ("G11_T20", 3)):
            ctx = dict(status="applied", slug=slug, grade=grade, practice_examples=1,
                       preferred_round=stage)
            items = [dict(id=i, topic=row["topic"], text=normalize_math_full(row["task_text"]))
                     for i, row in enumerate(chosen, 1)]
            card = daily_olympiad.archive_example(ctx, items, set_grade=grade)
            assert card and card.get("skill") and stage_for(card["label"]) == stage
            assert not {"source", "solution", "answer"}.intersection(card)
    family = TOPICS[theme, level]
    if family:
        assert methods.count("reviewed:" + family) <= 1, (theme, stage, user, methods)


def exercise_plans(users):
    for (theme, level) in TOPICS:
        for slug in (("kurchatov", "rosatom") if theme in ("G10_T16", "G10_T17") else ("kurchatov",)):
            for user in users:
                for stage in ("qualifying", "final"):
                    check_pair_of_lessons(theme, level, slug, user, stage)


def test_file_lessons(monkeypatch):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    exercise_plans((1, 21, 86))


def test_rosatom_keeps_a_qualifier_for_the_next_topic(monkeypatch):
    """Two lessons can share a paper. Respect the earlier grade-specific match."""
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    ctx = dict(status="applied", slug="rosatom", grade=10, practice_examples=1,
               preferred_round="qualifying")
    saved, history = set(), {}
    start = date(2026, 12, 20)
    monkeypatch.setattr(daily_olympiad, "_recent_training",
                        lambda user, context, now: {d: data for d, data in history.items()
                                                    if 0 < (now - d).days <= 7})
    for day, theme, count in ((1, "G10_T07", 5), (3, "G10_T06", 5),
                              (5, "G10_T17", 5), (26, "G10_T17", 10)):
        now = start + timedelta(days=day)
        tasks = bank.get_tasks(10, theme_title(theme), 3, count=count, user_id=1,
                               day_seed=day, olympiad_slug="rosatom", use_plan_grade=True,
                               preferred_round="qualifying", exclude_texts=saved)
        items = [dict(id=i, topic=t["topic"], text=normalize_math_full(t["task_text"]))
                 for i, t in enumerate(tasks, 1)]
        assert len(items) == count
        card = daily_olympiad.archive_example(ctx, items, user_id=1, on_date=now, set_grade=10)
        assert card and card.get("skill") and stage_for(card["label"]) == "qualifying", day
        saved.update(t["text"] for t in items)
        history[now] = ("qualifying", items)


@pytest.mark.parametrize("old_table", (True, False))
def test_persisted_table_lessons_and_explicit_disable(app, monkeypatch, source, old_table):
    from models import BankIssue, DailyTaskBank, User, db

    monkeypatch.setenv("DAILY_BANK_PRIORITY", "1")
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    users = [User(email=f"geometry{i}@example.invalid", nickname=f"geometry{i}", role="student")
             for i in range(3)]
    db.session.add_all(users)
    wanted = {(int(theme.split("_")[0][1:]), theme_title(theme), level): theme
              for theme, level in TOPICS}
    for i, r in enumerate(source[:OLD_BANK_SIZE] if old_table else source, 1):
        theme = wanted.get((r["grade"], r["topic"], r["level"]))
        if theme:
            db.session.add(DailyTaskBank(subtopic=theme, section="geometry", level=r["level"],
                                         statement=r["task_text"], answer=r["correct_answer"],
                                         solution=r["solution"], position=i, source_model="test"))
    db.session.commit()
    exercise_plans([u.id for u in users])
    assert not BankIssue.query.count()

    # With the file disabled we can only offer variants from the old table.
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: True)
    tasks = bank.get_tasks(9, theme_title("G9_T18"), 4, count=10,
                           use_plan_grade=True, user_id=users[0].id)
    assert len(tasks) == 10
    assert all(t["source"] == "daily_task_bank" and t["bank_task_id"] for t in tasks)
    if old_table:
        assert all(reviewed_family(t["task_text"]) == "point_reflections" for t in tasks)
    assert not BankIssue.query.count()
