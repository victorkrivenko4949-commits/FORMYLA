"""Verify the mathematics of the revised grade-ten Rosatom recommendations."""
from fractions import Fraction
import json
import math
from pathlib import Path
import re

from services.daily_archive import _review
from services.daily_olympiad import _reviewed_by_uid


def example(prefix, *, expected_pdf=None):
    (task, card), = [(uid, content) for uid, (_, content) in _reviewed_by_uid("rosatom", 10).items()
                     if uid.startswith(prefix)]
    from services.daily_olympiad import practice_variants
    source, = [row for paper in practice_variants("rosatom", 10) for row in paper["variant"]["tasks"]
               if row["uid"] == task]
    review = _review(source)
    assert source["check_note"] and review["solution"]
    if expected_pdf:
        assert source["source_url"] == review["source"] == expected_pdf
    else:
        assert source["source"] == review["source"]
    assert not card.keys() & {"solution", "answer", "source"}
    return source


def test_counterexample_conserves_length_for_all_four_variants():
    for prefix, total, n in (("490a0167", 12000, 150), ("3484ed00", 14000, 200),
                             ("3f94928d", 30000, 400), ("7d668f98", 18000, 300)):
        row = example(prefix)
        assert f"{total // 100} м" in row["text"] and f"{n} шагов" in row["text"]
        assert "для любых положительных длин" in row["text"]
        bottom, upper, denom = map(int, re.findall(r"\d+", row["answer"]))
        assert bottom*n == total
        b = Fraction(upper, denom)
        assert (n-1)*b == total
        assert total-(n-2)*bottom > bottom
        assert total-(n-2)*b == b
        halves = re.findall(r"b/2=\\frac\{(\d+)\}\{(\d+)\}", row["solution"])
        assert len(halves) == 1
        half = Fraction(*map(int, halves[0]))
        assert (n-2)*b+2*half == total and half+half == b


def test_midpoint_angles_by_independent_vector_difference():
    for prefix, bc, ad, dist in (("0964bb05", 2*math.sqrt(3), 4, 1),
                                 ("c1ba4829", 2, 2*math.sqrt(2), 1),
                                 ("b2d77b8a", 6, 8, 5), ("6d9c79b2", 4, 6, 3)):
        row = example(prefix)
        ans = row["answer"]
        angle = math.acos(1/3) if ans == r"\(\arccos\frac{1}{3}\)" else math.radians(
            int(re.fullmatch(r"\\\((\d+)\^\\circ\\\)", ans)[1]))
        assert 0 < angle <= math.pi/2
        # The vector joining the diagonal midpoints is half AD minus half BC.
        assert math.isclose(abs(ad - bc*complex(math.cos(angle), math.sin(angle))), 2*dist)
        assert ans in row["solution"] and "острый" not in row["solution"]


def test_first_three_consecutive_integers_with_six_divisors():
    src = Path(__file__).resolve().parents[1] / "FORMYLA_BANK.jsonl"
    row = json.loads(src.read_bytes().splitlines()[15043])
    assert "натуральных делителей" in row["task_text"] and row["grade"] == 10
    valid = {n for n in range(1, 245) if sum(n%d == 0 for d in range(1, n+1)) == 6}
    assert [n for n in sorted(valid) if n+2 in valid] == [18, 50, 242]
    assert [n for n in sorted(valid) if {n+1, n+2} <= valid] == [int(row["correct_answer"])]
    assert "(243,245)" not in row["solution"]


def test_quadratic_factor_and_threshold_for_two_large_roots():
    row = example("3a0a8192")
    assert row["answer"] == r"\(n=7\)" and "(x-5)(x-12)" in row["solution"]
    for n in range(-10, 25):
        assert (n+10)**2-8*(n-4)*(n+3) == 7*(32-(n-2)**2)
        if n >= 8:
            assert 32-(n-2)**2 < 0
    for x in (-1, 5, 12):
        assert x**3-16*x**2+43*x+60 == 0


def test_substitution_and_reflection_in_two_reviewed_papers():
    trig = example("262a3d99")
    assert r"\cos(\pi y)=\dfrac{1}{2}+1-1" in trig["solution"]
    for z in (-math.pi/3, math.pi/3):
        assert math.isclose(math.sin(-math.pi/2)+math.cos(-2*math.pi)+math.cos(z), 0.5)
    geometry = example("e3cee525", expected_pdf=(
        "https://tasks.olimpiada.ru/upload/files/tasks/411/2023/411-tasks-math-10-final-23-24.pdf#page=1"
    ))
    assert r"\angle AEC=\angle ADC=" in geometry["solution"]
    assert r"\angle DEC" not in geometry["solution"]
    assert math.isclose(1/math.tan(math.radians(180-75-45)), 1/math.sqrt(3))
