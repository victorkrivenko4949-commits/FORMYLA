"""A checked whole paper and individual examples have different permissions."""
from datetime import date
from itertools import product
import json
from pathlib import Path

import pytest

from services import daily_olympiad as daily, real_probnik as papers


ROOT = Path(__file__).resolve().parents[2]
LOMO = "lomonosov"
CODE = "real-lomonosov-2025-finalpg9wiv-g9"


def test_lomonosov_final_only_for_the_exact_class():
    for grade in (None, *range(1, 5), 12):
        assert not papers.ordered_variants(LOMO, grade)
        assert not daily.practice_options(LOMO, grade)
    option, qualifier = daily.practice_options(LOMO, 9)
    assert option["code"] == CODE and option["count"] == 8
    assert qualifier["year"] == 2010 and qualifier["count"] == 10
    (code, paper), (other, second) = papers.variant_codes(LOMO, 9)
    assert other == qualifier["code"] and second["round"] == "Отборочный этап"
    assert code == CODE
    # The group key may be empty when no parallel variants share numbers.
    # Verify the source of each task, independent of the grouping strategy.
    assert {papers._source_doc(t) for t in paper["tasks"]} == {"348-sol-math-9-final-24-25.pdf"}
    assert paper["round"] == "Заключительный этап"
    assert [int(r["num"]) for r in paper["tasks"]] == list(range(1, 9))
    reviewed = daily._reviewed_by_uid(LOMO, 9)
    assert {uid for uid, (_, card) in reviewed.items() if card["code"] == code} == {
        t["uid"] for t in paper["tasks"]}
    assert papers.has_unused(LOMO, 9, {CODE})
    assert not papers.has_unused(LOMO, 9, {CODE, other})


def test_lomonosov_integrity_and_persistence(app):
    from models_olympiad import Probnik, OlympiadTask

    paper = dict(papers.variant_codes(LOMO, 9))[CODE]
    rows = paper["tasks"]

    def valid(tasks, doc=paper["doc"]):
        return papers.usable_variant(LOMO, 2025, paper["round"], 9, tasks, doc)

    assert valid(rows[::-1])
    assert not valid(rows, "other.pdf")
    assert not valid(rows[:-1])
    assert not valid(rows + rows[:1])
    for field in ("num", "grade", "text", "source", "solution", "answer", "uid"):
        changed = [dict(rows[0], **{field: "10"}), *rows[1:]]
        assert not valid(changed), field
    assert papers.ensure_real_probnik(CODE, dict(paper, tasks=rows[:-1]), LOMO) is None
    assert papers.ensure_real_probnik(CODE + "x", paper, LOMO) is None
    assert Probnik.query.filter_by(code=CODE).first() is None
    assert papers.ensure_real_probnik(CODE, paper, LOMO)["code"] == CODE
    # A new catalogue version must never rewrite an existing assignment.
    assert papers.ensure_real_probnik(CODE, dict(paper, tasks=rows[:-1]), LOMO)["code"] == CODE
    test = Probnik.query.filter_by(code=CODE).one()
    assert test.grade == 9 and test.type == "stage"
    saved = OlympiadTask.query.filter_by(probnik_id=test.id).order_by(OlympiadTask.sort_order).all()
    assert [row.condition_md for row in saved] == [r["text"].strip() for r in rows]


@pytest.mark.parametrize("slug, prefix", [
    ("spbgu", {"51a5b77", "42472a3", "dac70b9"}), ("vysshaya-proba", {"7b03e23", "579ee3c"}),
])
def test_one_review_does_not_open_an_entire_paper(slug, prefix):
    reviewed = daily._reviewed_by_uid(slug, 10)
    assert {uid[:7] for uid in reviewed} == prefix
    assert all(card.get("individual") for _, card in reviewed.values())
    codes = {entry["code"] for entry in daily.practice_options(slug, 10)}
    assert codes.isdisjoint(card["code"] for _, card in reviewed.values())
    assert codes == ({"real-vysshaya-proba-2015-finalpg98kk-g10"} if slug == "vysshaya-proba" else set())


def test_cube_construction_survives_every_removal():
    catalog = json.loads((ROOT / "data/olymp_catalog/formula-unity.json").read_bytes())
    problem, = [r for r in catalog if r["uid"].startswith("90b150220")]
    assert "14" in problem["answer"] and r"n\ge k-1" in problem["solution"]
    cubes = set(product(range(3), repeat=3))

    def adjacent(a, b):
        return sum(abs(x - y) for x, y in zip(a, b)) == 1

    order = [p for p in cubes if p[2] == 2 and p[:2] != (1, 1)]
    order += [(0, 1, 1), (2, 1, 1)]
    order += [(x, y, 0) for x, y in product(range(3), repeat=2) if (x == 1) != (y == 1)]
    for p in order:
        cubes.remove(p)
        reached = {(1, 1, 1)}
        while new := {q for q in cubes - reached if any(adjacent(q, a) for a in reached)}:
            reached.update(new)
        assert cubes == reached
    assert len(cubes) == 13
    assert 6 * len(cubes) - sum(adjacent(p, q) for p in cubes for q in cubes) == 54


@pytest.fixture(scope="module")
def bank_rows():
    return dict(enumerate(map(json.loads, (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()), 1))


def test_training_answers(bank_rows):
    left = {k % 15 for k in range(1, 8)}
    right = {(3 + k) % 15 for k in range(1, 8)}
    # The common factor sin(60°) / 2 cancels in the area ratio.
    ab_squared = 2**2 + 4**2 - 2*4
    radius, = [r for r in range(1, 145) if (4+r)**2 == 12**2 + (4-r)**2]
    b = 3**7 * 5**5
    possible = [m for m in range(1, 12)
                if (a := 3**m * 5**(12-m))**4 % b**3 == 0 and b % a]
    assert possible == [6, 8]
    answers = [len(left & right), 6*6 / ab_squared, radius, 6**2 + 4**2 - 6*4, len(possible)]
    for index, value in enumerate(answers, 19025):
        row = bank_rows[index]
        assert row["verified"] and row["level"] == 2 and not row["failed"]
        assert int(row["correct_answer"]) == value


def test_revised_algebra_and_graph(bank_rows):
    # A graph without triangles on nine vertices has at most floor(81/4) edges.
    assert int(bank_rows[14312]["correct_answer"]) == 36 - 9**2 // 4 == 6 + 10
    signs = [(7-x**2)**2 + x - 11 for x in (-4, -3, 0, 3, 4)]
    assert signs == [66, -10, 38, -4, 74]
    assert bank_rows[15342]["correct_answer"] == r"\(4\)"
    # A possible integer root divides the constant term 4.
    roots = [r for r in (-4, -2, -1, 1, 2, 4) if r**3 - (r*r - 2*r)*r*r + 4 == 0]
    assert roots == [-1] and bank_rows[15907]["correct_answer"] == "3"


def test_winning_move_by_independent_game_recursion(bank_rows):
    values = [0]
    for size in range(1, 2049):
        moves = {values[size-d] for d in range(1, size//2 + 1) if size % d == 0}
        values.append(next(i for i in range(len(moves)+1) if i not in moves))
        assert values[-1] == (size & -size).bit_length() - 1
    assert values[2024] ^ values[100] ^ values[2048] == 10
    assert values[2024] ^ values[100] ^ values[2046] == 0
    assert bank_rows[16310]["correct_answer"] == "Первый игрок"


def test_blocked_original_can_be_replaced_within_existing_challenge(bank_rows, monkeypatch):
    from daily_tasks import formyla_bank as bank
    from services.practice_mix import avoid_recent_example

    profile = dict(olympiad_slug="rosatom", grade=10, preferred_round="final")
    base = bank_rows[15323]
    original = daily._related_exercise("rosatom", 10, "G10_T06", base["task_text"], (), "final")
    recent = {daily._exercise_id(original)}
    lesson = [base, bank_rows[15312], bank_rows[15334]]
    fresh = bank_rows[15360]
    options = dict(grade=10, topic=base["topic"], level=3, user_id=86,
                   on_date=date(2027, 1, 13), exclude_texts=set(), day_seed=24, recent=recent)
    calls = []

    def candidates(grade, topic, level, **kwargs):
        assert (grade, topic) == (10, base["topic"])
        calls.append(level)
        return [fresh] if level == 4 else []

    monkeypatch.setattr(bank, "fresh_level_candidates", candidates)
    # A missing example must never make a training session harder.
    assert avoid_recent_example(lesson[:2], profile, **options) == lesson[:2]
    assert calls == [3]
    calls.clear()
    result = avoid_recent_example(lesson, profile, **options)
    assert calls == [3, 4]
    assert result == [*lesson[:2], fresh]
    assert [r["level"] for r in result] == [3, 3, 4]
    assert avoid_recent_example(result, profile, **options) == result
    assert avoid_recent_example(lesson, profile, **dict(
        options, exclude_texts={fresh["task_text"]})) == lesson
