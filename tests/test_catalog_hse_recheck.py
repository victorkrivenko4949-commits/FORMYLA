"""Verify the restored HSE papers, mathematics and separation from old assignments."""
from fractions import Fraction as F
from itertools import combinations, product
from math import prod
from types import SimpleNamespace
import json

import pytest

from services import probnik_assign as manual, real_probnik as real
from services.olymp_solution_origin import source_link

SLUG = "vysshaya-proba"


def rows(year, grade):
    return {int(t["num"]): t for t in real._load_catalog(SLUG)
            if t["year"] == year and t["grade"] == str(grade)}


@pytest.mark.parametrize("year,grade,old,root,pages", [
    (2017, 8, "real-vysshaya-proba-2017-finalpg909s-g8",
     "https://olymp.hse.ru/data/2017/03/17/1169963867/8k-solU.pdf", [1, 2, 4, 6, 8, 9]),
    (2014, 10, "real-vysshaya-proba-2014-finalpg9epl-g10",
     "https://rsr-olymp.ru/upload/files/tasks/149/2013/3036834-tasks-math-10-final-13-14.pdf", [2]*6),
])
def test_corrected_paper_preserves_history(year, grade, old, root, pages):
    paper = rows(year, grade)
    assert sorted(paper) == list(range(1, 7))
    assert [source_link(paper[i]) for i in sorted(paper)] == [f"{root}#page={p}" for p in pages]
    history = real._prior_variants()[old]
    codes = dict(real.variant_codes(SLUG, grade))
    current = history["current"]
    assert current in codes and old not in codes
    assert real._is_used(current, {old}, {real._code_key(old)})
    earlier = history["tasks"]
    assert earlier == {str(i): paper[i]["uid"] for i in range(1, 6)}
    latest = next(x for x in manual.candidate_variants(SLUG, grade, "final") if x["year"] == year)
    assert [t["uid"] for t in latest["tasks"]] == [t["uid"] for t in codes[current]["tasks"]]
    assert len(latest["tasks"]) == 6 and not latest["all_official"]
    assert latest["key"].endswith("|" + real._ticket_revision(codes[current]["tasks"]))
    assert all(t["solution_status"] == "editorial" for t in latest["tasks"][2:])
    # Already started work is a snapshot, not an instruction to merge in the new paper.
    assert manual.tasks_of(SimpleNamespace(tasks_json=json.dumps([{"text": "old"}]))) == [{"text": "old"}]


def test_grade_eight_numerics_and_termination():
    paper = rows(2017, 8)
    values = [n for n in range(1, 101) if prod(d for d in range(1, n+1) if n % d == 0) == n**3]
    assert paper[1]["answer"] == ", ".join(map(str, values)) + "."
    assert "11 см" in paper[2]["text"] and "12 см" not in paper[2]["text"]
    cd_squared = 4*6**2 - 11**2
    assert cd_squared == 23 < 6**2 and 3*cd_squared == 69 < 10**2
    assert paper[3]["text"].count("}{2}") == 3
    assert "(1,1,1)" in paper[3]["answer"] and r"\frac{1}{4}" not in paper[3]["answer"]
    assert "при любом выборе пар" in paper[4]["text"]
    for a, b in product(range(10), repeat=2):
        digits = sorted(int(c) for c in str(a*b))
        assert len(digits) < 2 or digits < sorted([a, b])
    assert "PM=PQ" in paper[5]["text"] and "коллинеарн" not in paper[5]["solution"]
    assert "11" in paper[6]["answer"]
    arcs = {(i, (i+j) % 11) for i in range(11) for j in range(1, 6)}
    assert len(arcs) == 55 and not any((j, i) in arcs for i, j in arcs)


def test_grade_ten_independent_calculations():
    paper = rows(2014, 10)
    assert "парабол" in paper[3]["text"] and "21x+97" in paper[3]["answer"]
    assert "проекци" in paper[4]["text"] and "PE = PF" not in paper[4]["text"]
    for b, c, h in product(range(1, 7), repeat=3):
        if h*h <= b*c:
            continue
        p = F(h*h*(c-b), h*h+b*c)
        for d in (-b, 0, c):
            xe = -b + b*(b+p)*(b+d)/(b*b+h*h)
            xf = c - c*(c-p)*(c-d)/(c*c+h*h)
            assert xf - xe == F((b+c)*h*h, h*h+b*c)
    slopes = {2**i + 2**j for i, j in combinations(range(8), 2)}
    assert 2*len(slopes) == 56 and "56" in paper[5]["answer"]
    for p in range(3, 150):
        if p % 3 == 0:
            continue
        seq = sorted(p - 3*j for j in range(1, p) if p < 6*j and 2*j < p)
        assert seq and len(seq) == len(set(seq)) and all(0 < abs(2*a) < p for a in seq)
        assert prod(F(p-a, abs(a)) for a in seq) == 3**((p-1)//2)
