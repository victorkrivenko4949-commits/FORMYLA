"""Cross-check approved families and the daily picker against the real file."""
from collections import Counter
from hashlib import sha256
import json
from math import gcd
from pathlib import Path
import re

import pytest

from services.daily_bank_keys import _number_pattern, statement_key, title_of_theme

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = json.loads((ROOT / "data/daily_exercise_families.json").read_bytes())
# A cyclic quadrilateral with exactly three given inscribed angles, all
# subtending different consecutive arcs. Vertex names and text are deliberate.
PREFIX=("Четырёхугольник ABCD вписан в окружность (вершины по порядку A,B,C,D). "
        "Диагонали AC и BD пересекаются в точке P. Известно, что ")
SUFFIX=r". Найдите \angle APB."
ANGLE=re.compile(r"\\angle ([A-Z]{3}) = ([1-9][0-9]{0,2})°")
ARCS={"ACB":"AB","ADB":"AB","BAC":"BC","BDC":"BC",
      "CAD":"CD","CBD":"CD","ABD":"DA","ACD":"DA"}
THEMES={8:"G8_T16",9:"G9_T16",10:"G10_T16",11:"G11_T17"}


def verified_row(record,titles):
    grade=record["grade"]
    theme=THEMES.get(grade)
    if not theme or record["topic"]!=titles[theme] or record["level"]!=4:
        return None
    key=statement_key(record["task_text"])
    if not (key.startswith(PREFIX) and key.endswith(SUFFIX)):
        return None
    given=key[len(PREFIX):-len(SUFFIX)].split(", ")
    assert len(given)==3 and record["verified"] and not record["failed"]
    values={}
    for token in given:
        match=ANGLE.fullmatch(token)
        assert match,token
        name,num=match.groups()
        arc=ARCS[name]
        assert arc not in values
        values[arc]=int(num)
    missing,=set(ARCS.values())-set(values)
    values[missing]=180-sum(values.values())
    assert min(values.values())>0
    answer=values["AB"]+values["CD"]
    assert answer==180-values["BC"]-values["DA"]
    assert record["correct_answer"]==f"{answer}°"
    return (grade,theme,4,sha256(key.encode("utf-8")).hexdigest())


@pytest.fixture(scope="module")
def bank():
    return [json.loads(v) for v in (ROOT / 'FORMYLA_BANK.jsonl').read_bytes().splitlines() if v]


def test_reviewed_angles_and_repeated_tilings(bank):
    titles = json.loads((ROOT / 'data/theme_titles.json').read_bytes())
    all_rows = [verified_row(r, titles) for r in bank]
    angles = [row for row in all_rows if row]
    assert Counter(row[0] for row in angles) == {8: 35, 9: 35, 10: 35, 11: 35}
    assert sorted(row[-1] for row in angles) == FAMILIES["cyclic_apb"]
    checked = Counter()
    for r in bank:
        text = r["task_text"]
        key = sha256(statement_key(text).encode()).hexdigest()
        if key in FAMILIES["largest_square"]:
            a, b = map(int, re.findall(r"\d+", text))
            assert int(r["correct_answer"]) == (a*b)//gcd(a, b)**2
            checked[r["grade"]] += 1
        elif key not in FAMILIES["cyclic_apb"]:
            continue
        assert _number_pattern(text) == _number_pattern("$" + text + "$")
        assert _number_pattern(text + " ?") != _number_pattern(text)
    assert checked == {5: 22, 6: 15}


@pytest.mark.parametrize("theme,level", [
    ("G5_T17", 3), ("G6_T19", 3), ("G11_T20", 3),
    ("G8_T16", 4), ("G9_T16", 4), ("G10_T16", 4), ("G11_T17", 4),
])
def test_one_method_does_not_consume_the_day(bank, monkeypatch, theme, level):
    from daily_tasks import formyla_bank as picker
    grade = int(theme.split("_")[0][1:])
    title = title_of_theme(theme)
    rows = [r for r in bank if r["grade"] == grade and r["topic"] == title and r["level"] == level]
    assert len(rows) >= 5
    monkeypatch.setattr(picker, "_index", {(grade, title, level): rows})
    monkeypatch.setattr(picker, "_loaded", True)
    monkeypatch.setattr(picker, "_fallback_disabled", lambda: False)

    def choose(day):
        return picker.get_tasks(grade, title, level, count=5, user_id=42,
                                day_seed=day, use_plan_grade=True, olympiad_slug="kurchatov")

    def methods(tasks):
        assert len(tasks) == 5 and all(t["level"] == level for t in tasks)
        return {_number_pattern(t["task_text"]) for t in tasks}

    monkeypatch.setattr(picker, "_from_main_bank", lambda *args, **kw: [])
    for day in range(10):
        assert len(methods(choose(day))) == 5
    if theme == "G11_T20":
        return
    # The SQL bank can lag behind the local editorial additions.
    old = [dict(t, bank_task_id=i+1) for i, t in enumerate(rows[:5])]
    assert len(methods(old)) == 1
    monkeypatch.setattr(picker, "_from_main_bank", lambda *args, **kw: list(old))
    chosen = choose(1)
    assert len(methods(chosen)) == 5
    assert [t.get("bank_task_id") for t in chosen if t.get("bank_task_id")] == [1]
    monkeypatch.setattr(picker, "_fallback_disabled", lambda: True)
    assert choose(1) == old
    monkeypatch.setattr(picker, "_fallback_disabled", lambda: False)
    monkeypatch.setattr(picker, "_index", {(grade, title, level): rows[:5]})
    assert choose(1) == old
