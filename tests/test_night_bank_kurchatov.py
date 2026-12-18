"""Independent checks for the grade-nine inequalities pilot. No live database."""
from functools import lru_cache
from hashlib import sha256
from itertools import combinations, permutations
import json
from math import isqrt
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from services.daily_bank_keys import (
    reviewed_family, statement_key, title_of_theme, unique_fresh_tasks,
)
from services.daily_bank_skills import _entry

ROOT = Path(__file__).resolve().parents[1]
TITLE = title_of_theme("G9_T07")


@pytest.fixture(scope="module")
def bank():
    rows = {}
    with (ROOT / "FORMYLA_BANK.jsonl").open(encoding="utf-8") as file:
        for line in file:
            item = json.loads(line)
            if item.get("grade") == 9 and item.get("topic") == TITLE:
                key = sha256(statement_key(item["task_text"]).encode()).hexdigest()[:10]
                assert key not in rows
                rows[key] = item
    return rows


def answer(bank, key, checkpoint):
    row = bank[key]
    assert row["level"] == 4 and row["verified"] and not row["failed"]
    assert checkpoint in row["solution"]
    return int(re.search(r"\d+", row["correct_answer"])[0])


def test_pair_and_product_bounds(bank):
    def best_pairing(items):
        if not items:
            return 0
        return min(max(items[0] * other, best_pairing(items[1:i] + items[i + 1:]))
                   for i, other in enumerate(items[1:], 1))

    assert answer(bank, "4904dbe5b0", "шесть чисел") == best_pairing(tuple(range(1, 11)))
    triples = combinations(range(1, 15), 3)
    assert answer(bank, "3f30b64b51", "4bc") == max(
        a * b * c for a, b, c in triples if a + b + c == 15
    )
    forbidden = [{a, b, a * b} for a, b in combinations(range(2, 21), 2) if a * b <= 20]
    n = answer(bank, "c8c6682a8f", "(3,6,18)")
    assert n == 17 and all(row & {2, 3, 4} for row in forbidden)
    assert not any(all(row.intersection(removed) for row in forbidden)
                   for removed in combinations(range(1, 21), 2))


def test_radical_sum_with_integer_intervals(bank):
    n = answer(bank, "77260475a5", "43/4")
    scale = 10**6
    terms = [isqrt(scale**2 // k) for k in range(1, n + 1)]
    # Each term is between terms[k-1]/scale and (terms[k-1]+1)/scale.
    assert sum(terms[:-1]) + n - 1 < 20 * scale < sum(terms)


def test_recurrence_with_integer_intervals(bank):
    n = answer(bank, "f0431682f9", "2m-1")
    low = high = scale = 10**7
    for _ in range(1, n):
        prior = high
        low, high = (low + scale**2 // high,
                     high + (scale**2 + low - 1) // low)
    assert prior < 20 * scale < low


def test_neighbour_products(bank):
    def score(p):
        return sum(a * b for a, b in zip(p, p[1:]))
    assert answer(bank, "fc61a3a163", "408-2S") == max(
        map(score, permutations(range(1, 9)))
    )

    # Fix 10 at the start. A partial ordering may not exceed the trial bound.
    def cycle(last, remaining, bound):
        if not remaining:
            return last * 10 <= bound
        return any(last * n <= bound and cycle(n, remaining - {n}, bound)
                   for n in remaining)

    bound = answer(bank, "f92bb13dc2", "восемь соседств")
    assert cycle(10, set(range(1, 10)), bound)
    assert not cycle(10, set(range(1, 10)), bound - 1)


def test_no_square_sum(bank):
    row = bank["24b24fab77"]
    witness = set(map(int, re.findall(r"\d+", row["correct_answer"])[1:]))
    values = frozenset(range(1, 31))
    squares = {i**2 for i in range(2, 8)}
    conflicts = {x: {y for y in values if x != y and x + y in squares} for x in values}

    @lru_cache(maxsize=None)
    def maximum(pool):
        if not pool:
            return 0
        v = max(pool, key=lambda x: len(conflicts[x] & pool))
        rest = pool - {v}
        return max(maximum(rest), 1 + maximum(rest - conflicts[v]))

    assert witness <= values and all(a + b not in squares for a, b in combinations(witness, 2))
    assert answer(bank, "24b24fab77", "(6,19,30)") == len(witness) == maximum(values)


def test_distinct_pair_sums(bank):
    def largest(prefix, first, sums):
        best = len(prefix)
        for value in range(first, 21):
            new = {value + a for a in prefix}
            if new.isdisjoint(sums):
                best = max(best, largest(prefix + (value,), value + 1, sums | new))
        return best

    assert answer(bank, "f826d4bf50", "28-6=22") == largest((), 1, set())


def test_cyclic_cubic_certificate(bank):
    assert answer(bank, "b00dfb646a", "a^2b") == 4
    # Substitute x=a+z, y=b+z in the exact proof. Then 4s³-27a²b
    # factors as (a-2b)²(4a+b). Check the complete polynomial identity.
    # A polynomial of degree at most three in each variable is determined
    # by its values on the 4 x 4 x 4 grid.
    from itertools import product
    for a, b, z in product(range(4), repeat=3):
        x, y, s = a + z, b + z, a + b
        gap = 4 * (x + y + z) ** 3 - 27 * (x*x*y + y*y*z + z*z*x)
        assert gap == ((a-2*b)**2 * (4*a+b)
                       + 9*z*s**2 + 27*z*z*s + 27*z**3)


def test_reciprocal_questions_are_alternatives(bank):
    first, second = [bank[k]["task_text"] for k in ("4bd08915e6", "18b5b53c04")]
    assert reviewed_family(first) == reviewed_family(second) == "two_adjacent_products"
    other = bank["f92bb13dc2"]["task_text"]
    rows = [SimpleNamespace(id=i, statement=txt, subtopic="G9_T07")
            for i, txt in enumerate([first, second, other])]
    assert [r.id for r in unique_fresh_tasks(rows, set())] == [0, 2, 1]
    assert [r.id for r in unique_fresh_tasks(rows, {0})] == [2, 1]


@pytest.mark.parametrize("level", [1, 2, 3])
def test_reviewed_methods_across_two_days(bank, monkeypatch, level):
    from daily_tasks import formyla_bank as picker

    monkeypatch.setattr(picker, "_from_main_bank", lambda *a, **k: [])
    monkeypatch.setattr(picker, "_fallback_disabled", lambda: False)
    monkeypatch.setattr(picker, "_loaded", True)
    monkeypatch.setattr(picker, "_index", {
        (9, TITLE, level): [t for t in bank.values() if t["level"] == level]
    })
    for student in (2, 3, 7, 9, 15, 23):
        seen, methods = set(), set()
        for day in (1, 2):
            rows = picker.get_tasks(9, TITLE, level, count=5, user_id=student,
                                    day_seed=day, use_plan_grade=True,
                                    olympiad_slug="kurchatov", exclude_texts=seen)
            assert len(rows) == 5
            assert "geometry_bound" in _entry(rows[0])["skills"]
            assert "construction" in _entry(rows[1])["skills"]
            for row in rows:
                assert row["task_text"] not in seen
                seen.add(row["task_text"])
                info = _entry(row)
                if info:
                    assert info["family"] not in methods
                    methods.add(info["family"])
