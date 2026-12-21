"""Preserve the level and the first topic, even when the goal adds no challenge."""
from datetime import date
import hashlib
import json
from math import factorial
from pathlib import Path

import pytest

from services import daily_olympiad as daily
from services.daily_bank_keys import statement_key
from services.theme_registry import theme_title


ROOT = Path(__file__).resolve().parents[2]


def test_catalogue_counts_and_figures_follow_source():
    index = json.loads((ROOT / "data/olymp_catalog/_index.json").read_bytes())
    for item in index:
        if item["slug"] == "other":
            continue
        path = ROOT / "data/olymp_catalog" / (item["slug"] + ".json")
        rows = json.loads(path.read_bytes())
        assert len(rows) == item["count"], item["slug"]
        assert sum(bool(t.get("fig_statement") or t.get("fig_solution"))
                   for t in rows) == item["with_figs"], item["slug"]


def test_level_two_answers_and_matching_archive():
    pairs = [("formula-unity", "G7_T03"), ("formula-unity", "G8_T17"),
             ("kurchatov", "G6_T19"), ("kurchatov", "G7_T03"),
             ("lomonosov", "G6_T03"), ("mmo", "G7_T17"), ("mmo", "G11_T01")]
    bank = (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
    additions = [json.loads(row) for row in bank[19191:19198]]
    assert len(additions) == len(pairs)
    links = json.loads((ROOT / "data/daily_archive_links.json").read_bytes())
    for task, (slug, theme) in zip(additions, pairs):
        assert task["topic"] == theme_title(theme) and task["level"] == 2
        k = hashlib.sha256(statement_key(task["task_text"]).encode()).hexdigest()
        assert links[slug][k]["theme_id"] == theme
        card = daily._related_exercise(slug, task["grade"], theme, task["task_text"])
        assert card and card["skill"] and card["number"]
    a, b, c, d, e, f, g = (int(t["correct_answer"]) for t in additions)
    assert [n for n in range(10, 100) if sum(divmod(n, 10)) == 11
            and n - int(str(n)[::-1]) == 45] == [a]
    assert b * 16 == (48 - b) * 8
    # Every orientation of a T has colour imbalance two. Dominoes have zero.
    assert c == 0 and abs(sum((-1)**(x+y) for x, y in [(0, 0), (1, 0), (2, 0), (1, 1)])) == 2
    assert next(n for n in range(16, 1000, 10) if int("6" + str(n)[:-1]) - n == 135) == d
    assert [10*x+y for x in range(1, 10) for y in range(1, 10) for z in range(1, 10)
            if len({x, y, z}) == 3 and 11*(x+y) == 101*z + 10*x] == [e]
    assert 2*(17-f) + 13 == 31
    assert factorial(25) % factorial(5)**g == 0
    assert factorial(25) % factorial(5)**(g+1) != 0


@pytest.mark.parametrize("slug,theme,old,new", [
    ("vsosh", "G5_T02", "3ccdd3", "7db168"),
    ("vsosh", "G8_T05", "33af21", "687440"),
    ("lomonosov", "G8_T04", None, "d72a52"),
])
def test_score_goal_replaces_a_recent_method_without_changing_levels(monkeypatch, slug, theme, old, new):
    from daily_tasks import formyla_bank as bank
    from services.practice_mix import avoid_recent_example

    grade = int(theme[1])
    links = json.loads((ROOT / "data/daily_archive_links.json").read_bytes())[slug]
    records = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        if task["grade"] == grade and task["topic"] == theme_title(theme) and task["level"] == 2:
            k = hashlib.sha256(statement_key(task["task_text"]).encode()).hexdigest()
            if k in links:
                records[k] = task
    replacement = next(row for k, row in records.items() if k.startswith(new))
    current = next(row for k, row in records.items() if k.startswith(old or "") and row != replacement)
    previous = daily._related_exercise(slug, grade, theme, current["task_text"])
    other = daily._related_exercise(slug, grade, theme, replacement["task_text"])
    assert daily._exercise_id(previous) != daily._exercise_id(other)
    monkeypatch.setattr(bank, "fresh_level_candidates", lambda *a, **kw: [replacement])
    basic = dict(task_text="Повторение", topic=theme_title(theme), grade=grade, level=1)
    original = [current, basic]
    opts = dict(grade=grade, topic=theme_title(theme), level=2, user_id=1,
                on_date=date(2026, 12, 23), day_seed=3, exclude_texts=set())
    generic = dict(grade=grade, olympiad_slug=slug)
    score = dict(generic, strategy={"goal": "score"})
    recent = {daily._exercise_id(previous)}
    assert avoid_recent_example(original, generic, **opts, recent=recent) == original
    assert avoid_recent_example(original, score, **opts, recent=set()) == original
    assert avoid_recent_example(original, score, **opts, recent=recent) == [replacement, basic]
    recent.add(daily._exercise_id(other))
    assert avoid_recent_example(original, score, **opts, recent=recent) == original
