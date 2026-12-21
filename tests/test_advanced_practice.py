"""Protect the archive match, the size of the day and the corrected answers."""
from fractions import Fraction
from itertools import combinations
import json
from math import prod
from pathlib import Path

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_math_normalize import normalize_math_full
from services.practice_mix import adapt_practice
from services.theme_registry import theme_title


@pytest.fixture(scope="module")
def tasks():
    path = Path(__file__).resolve().parents[1] / "FORMYLA_BANK.jsonl"
    indices = {1732, 13191, 13666, 14685, 15108, 15113, 15489, 18024, 18189, 18512, 18793}
    return {i: json.loads(line) for i, line in enumerate(path.read_bytes().splitlines(), 1)
            if i in indices}


@pytest.mark.parametrize("stage,review,keep", [
    ("final", False, False), ("qualifying", True, False), ("final", False, True),
    ("qualifying", True, True),
])
def test_fill_only_missing_stage_without_reissuing_or_growing_day(monkeypatch, stage, review, keep):
    import services.practice_mix as mix

    level = 2
    target = 1 if review else 3
    topic = theme_title("G10_T07")

    def task(name, difficulty=level):
        return dict(task_text=name, level=difficulty, grade=10, topic=topic)

    def match(row, slug, grade, theme, requested):
        assert (slug, grade, theme, requested) == ("kurchatov", 10, "G10_T07", stage)
        return row["task_text"] in {"Связь в конце", "Новый метод", "Уже было"}

    rows = [task("Начало"), task("Связь в конце" if keep else "Вторая"), task("Промежуточная"),
            task("Обычная" if keep else "Связь в конце")]
    prior = {"Уже было"}
    original = list(rows)

    def pick(g, t, requested, **opts):
        assert (g, t, requested) == (10, topic, target)
        assert opts["exclude_texts"] == prior | {r["task_text"] for r in rows}
        assert opts["preferred_round"] == (None if keep else stage)
        choices = [task("Разминка", target), task("Уже было", target), task("Новый метод", target)]
        if keep and review:
            # The stage is covered. Save the next matching exercise for a
            # return to the topic, even if it is first in the easier pool.
            choices.reverse()
        return choices[:opts["count"]]

    monkeypatch.setattr(mix, "_stage_match", match)
    monkeypatch.setattr(bank, "get_tasks", pick)
    strategy = dict(stage=stage, review_count=int(review), challenge_count=int(not review))
    result = adapt_practice(rows, strategy, grade=10, topic=topic, level=level,
                            user_id=21, olympiad_slug="kurchatov", exclude_texts=prior, day_seed=7)
    assert rows == original and prior == {"Уже было"}
    assert len(result) == len(rows) and result[:-1] == rows[:-1]
    assert result[-1] == task("Разминка" if keep else "Новый метод", target)


def test_same_exercise_can_lead_to_either_stage_after_saving(tasks):
    row = tasks[18793]
    for stage, prefix in (("qualifying", "6fc53ee6"), ("final", "c677ea24")):
        context = dict(status="applied", slug="rosatom", grade=10, practice_examples=1,
                       preferred_round=stage)
        item = dict(topic=row["topic"], id=1, text=normalize_math_full(row["task_text"]))
        card = daily.archive_example(context, [item])
        expected, = [c for uid, (_, c) in daily._reviewed_by_uid("rosatom", 10).items()
                     if uid.startswith(prefix)]
        assert card["skill"] and card["text"] == expected["text"]
        assert not {"solution", "answer", "source"} & card.keys()


@pytest.mark.parametrize("slug,source,other", [
    ("rosatom", 13666, 1732), ("rosatom", 15108, 18512), ("kurchatov", 15108, 18512),
])
def test_identical_exercise_in_another_grade_cannot_claim_the_link(tasks, slug, source, other):
    from services.daily_bank_keys import statement_key
    from services.daily_bank_source import theme_id_for

    def related(row):
        grade = row["grade"]
        return daily._related_exercise(slug, grade, theme_id_for(grade, row["topic"]),
                                       row["task_text"], preferred_round="qualifying")

    assert statement_key(tasks[source]["task_text"]) == statement_key(tasks[other]["task_text"])
    assert related(tasks[source])["skill"]
    assert related(tasks[other]) is None


def test_numeric_corrections_by_direct_computation(tasks):
    value = prod(Fraction(k**3 - 1, k**3 + 1) for k in range(2, 21))
    assert tasks[13191]["correct_answer"] == rf"\(\frac{{{value.numerator}}}{{{value.denominator}}}\)"
    answer = tasks[14685]["correct_answer"]
    assert {8**2 + (21+offset)**2 for offset in (-6, 6)} == {17**2, 793}
    assert "17" in answer and r"\sqrt{793}" in answer and "6" in answer
    minimum = next(n for n in range(1, 121) if sum(d for d in range(1, n+1) if n%d == 0) == 3*n)
    assert int(tasks[15113]["correct_answer"]) == minimum
    counts = [0]*193
    for a in range(2, 97):
        for b in range(1, a):
            n = a*a-b*b
            if n < len(counts):
                counts[n] += 1
    assert tasks[15489]["correct_answer"] == rf"\({counts.index(5)}\)"
    best = [1]
    for total in range(1, 26):
        best.append(max(i*best[total-i] for i in range(1, total+1)))
    assert int(tasks[18189]["correct_answer"]) == best[25]


def test_distinct_pair_sums_lower_and_upper_bounds(tasks):
    row = tasks[18024]
    witness = (1, 2, 3, 5, 8, 14, 23, 33, 41, 49)
    assert int(row["correct_answer"]) == len(witness)
    assert len(set(map(sum, combinations(witness, 2)))) == 45
    # Translate the least element to zero. A bit at index j denotes that j is
    # available. For each old y, remove j if y+j is an existing pair sum.
    visits = [0]*12

    def visit(prefix, sums, candidates):
        n = len(prefix)
        visits[n] += 1
        assert n < 11
        while candidates.bit_count() >= 11-n:
            bit = candidates & -candidates
            candidates ^= bit
            extended = (*prefix, bit.bit_length()-1)
            new_sums = sums
            for y in prefix:
                new_sums |= bit << y
            left = candidates
            for y in extended:
                left &= ~(new_sums >> y)
            if left.bit_count()+n+1 >= 11:
                visit(extended, new_sums, left)

    visit((0,), 0, (1 << 50)-2)
    assert visits[1:10] == [1, 40, 812, 10367, 79476, 240919, 81918, 1355, 0]
    assert "240919" in row["solution"]
