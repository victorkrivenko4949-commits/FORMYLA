"""Independent arithmetic checks of the reconstructed Rosatom grade 11 explanations."""
from fractions import Fraction
import json
from math import atan, isclose, isqrt, pi, sqrt
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PREFIXES = (
    "5ab75d0f 1ae35ff7 938d30dd 30e7f7fc 6437b82c d2af92cc 43440ae2 "
    "779d6978 29048853 6f867d87 fd7b3bc4 359ed756 386dc1b6 35dad7fe "
    "b4c4e3c2 4e1db24e 780777ef 116363f6 00845d46 4cdea97e 28609789 "
    "911aad79 91ff0cf3 bdbf0c94 37cfa756 eed2ce58 7c10d0f2"
).split()
TASKS = {t["uid"][:8]: t for t in json.loads((ROOT / "data/olymp_catalog/rosatom.json").read_bytes())
         if t["uid"][:8] in PREFIXES}


def test_complete_editorial_work():
    from services.olymp_solution_origin import solution_status

    assert len(TASKS) == len(PREFIXES) == 27
    for uid, t in TASKS.items():
        assert t["grade"] == "11" and t["status"] != "needs_review"
        assert solution_status(t) == "editorial" and len(t["solution"]) >= 202
        assert t.get("answer") and "только ответ" not in t["solution"].lower()
        assert t["source"] and (uid == "5ab75d0f" or t["source"].startswith("https://olymp.mephi.ru/"))
        for key in ("text", "solution", "answer"):
            field = t[key]
            assert field.count("{") == field.count("}")
            assert field.count(r"\(") == field.count(r"\)")
            assert field.count(r"\[") == field.count(r"\]")


def test_hypotenuse_and_two_averages():
    x, y = [(sqrt(70) + s * sqrt(26)) / sqrt(3) for s in (-1, 1)]
    assert isclose(x * x + y * y, 64) and isclose(x * y / 8, 11/6)
    assert "11/6" in TASKS["5ab75d0f"]["solution"]
    for gap, mean_gap, count in [(15, 10, 6), (16, 8, 3)]:
        assert [n for n in range(1, 80) if gap * n == mean_gap * (n + 3)] == [count]
    assert "шесть" in TASKS["1ae35ff7"]["answer"]
    assert "48" in TASKS["779d6978"]["answer"] and count * gap == 48


@pytest.mark.parametrize("uid,base,shift", [
    ("938d30dd", 3, 2), ("29048853", 4, -1), ("35dad7fe", 5, 1),
])
def test_floor_inside_log_enforces_domain(uid, base, shift):
    row = TASKS[uid]
    assert rf"\left\lfloor{base}^x\right\rfloor" in row["text"]
    assert row["text"].split(r"\]")[0].count(r"\lfloor") == 3 and r"x\ge0" in row["solution"]
    assert int(Fraction(1, base)) == 0
    # Half-integer inputs exercise the inner floor without float rounding.
    for i in range(1, 121):
        square = base**i
        k = (len(str(square)) - 1) // 2
        inner = isqrt(square)
        assert 10**(2*k) <= square < 10**(2*k+2)
        assert len(str(inner))-1 == k
        scaled = Fraction(square)*Fraction(10)**(2*shift)
        assert Fraction(10)**(2*(k+shift)) <= scaled < Fraction(10)**(2*(k+shift+1))
    if base in (4, 5):
        assert r"x\ne" in row["solution"]


@pytest.mark.parametrize("base,indices", [
    (3, [2, 10, 14, 22]), (4, [5, 11, 17, 23]), (5, [2, 8, 14, 20]),
])
def test_fractional_roots_of_final(base, indices):
    from math import cos, sin

    roots = []
    for i in range(24):
        angle = pi*i/6
        if base == 4 and i % 6 == 3 or base == 5 and i % 6 == 0:
            continue
        if base == 3:
            lhs = 4*cos(angle)
        elif base == 4:
            lhs = sqrt(3)*sin(angle)/cos(angle)
        else:
            lhs = sqrt(3)*cos(angle)/sin(angle)
        n = base**i
        # The second logarithm receives the integer sixth root.
        lo, hi = 1, isqrt(n)+1
        while hi-lo > 1:
            mid = (lo+hi)//2
            if mid**6 <= n:
                lo = mid
            else:
                hi = mid
        shift = {3: 2, 4: -1, 5: 1}[base]
        rhs = (len(str(n))-1)//6 + shift - (len(str(lo))-1)
        if isclose(lhs, rhs):
            roots.append(i)
    assert roots == indices


@pytest.mark.parametrize("uid,a,b,limit,minimum", [
    ("30e7f7fc", 1, 2, 2023, 2738), ("6f867d87", 2, 5, 1947, 2530),
    ("b4c4e3c2", 3, 7, 1944, 2261),
])
def test_minimum_by_direct_divisor_search(uid, a, b, limit, minimum):
    def valid(n):
        factors = {v for d in range(1, isqrt(n) + 1) if n % d == 0 for v in (d, n // d)}
        return any((p - a) * (q + b) == n - a*b
                   for p in factors if p > b and all(p % k for k in range(2, isqrt(p)+1))
                   for q in factors if q != p)

    assert next(n for n in range(limit, minimum+1) if valid(n)) == minimum
    assert TASKS[uid]["answer"] == str(minimum)


@pytest.mark.parametrize("uid,b,c,p,q,area", [
    ("6437b82c", 3, 1, -3, -9, 32), ("fd7b3bc4", -6, -2, 6, -15, 108),
    ("4e1db24e", -8, -3, 10, 15, 32),
])
def test_parabola_by_integration(uid, b, c, p, q, area):
    roots = [x for x in range(-20, 21) if -3*x*x+(b-p)*x-q == 0]
    def F(x):
        return -x**3 + Fraction(b-p, 2)*x*x - q*x

    assert F(c)-F(roots[0]) == F(roots[1])-F(c) == area/2
    assert f"p={p}" in TASKS[uid]["answer"] and f"q={q}" in TASKS[uid]["answer"]


@pytest.mark.parametrize("uid,D", [("d2af92cc", 9), ("359ed756", 16), ("780777ef", 25)])
def test_integer_distances(uid, D):
    for b in range(-5, 6):
        if (b*b-D) % 4:
            continue
        def f(x):
            return x*x + b*x + (b*b-D)//4
        for u in range(-8, 9):
            for v in range(u+1, 10):
                length2 = (u-v)**2 + (f(u)-f(v))**2
                if isqrt(length2)**2 == length2:
                    assert isqrt(length2) % 2 == D % 2 and f(u) == f(v)
    assert f"4c={D}" in TASKS[uid]["solution"]


@pytest.mark.parametrize("uid,a,b,length,expected", [
    ("43440ae2", 3, 5, 2, Fraction(4, 3)), ("386dc1b6", 1, 4, 5, Fraction(8, 3)),
    ("116363f6", 2, 3, 9, 6),
])
def test_prism_by_clipping(uid, a, b, length, expected):
    unit = Fraction(1, 120)
    inside = []
    for step in range(-120, 121):
        s = step*unit
        # Base triangle (0,0), (1,0), (0,1).
        x, y, z = Fraction(1, 3), Fraction(1, 3)+s, Fraction(b, a+b)-s
        if x >= 0 and y >= 0 and x+y <= 1 and 0 <= z <= 1:
            inside.append(s)
    assert (max(inside) - min(inside)) * length == expected
    assert str(expected) in TASKS[uid]["solution"]


@pytest.mark.parametrize("uid,small,big,total,expected", [
    ("00845d46", 400, 800, 15000, 3600), ("911aad79", 200, 300, 18000, 3000),
    ("37cfa756", 300, 400, 9000, 900),
])
def test_track_by_simultaneous_positions(uid, small, big, total, expected):
    def pos(t, side):
        segment, u = divmod(t, side)
        return [(u, 0), (side, u), (side-u, side), (0, side-u)][int(segment) % 4]

    assert sum(pos(t+.5, small) == pos(t+.5, big) for t in range(total)) == expected
    assert str(expected) in TASKS[uid]["solution"]


def test_three_trigonometric_extrema():
    values = []
    for a in [Fraction(-k, 100) for k in range(1, 100)] + [Fraction(1)]:
        b = -1-a if a != 1 else a
        assert a/(1+b-a) == b/(1+a-b) == 1/(a+b-1)
        values.append((a*a-(1+b)/2, 2-a*a-b*b, 1-b*b-(1-a)/2))
    x, y, z = zip(*values)
    for uid, actual, target in [
        ("4cdea97e", min(x), Fraction(-1, 16)), ("91ff0cf3", max(y), Fraction(3, 2)),
        ("eed2ce58", max(z), Fraction(1, 16)),
    ]:
        assert actual == target and str(target) in TASKS[uid]["solution"]


@pytest.mark.parametrize("uid,sides,k", [
    ("28609789", (2,3,5), 3), ("bdbf0c94", (3,4,7), 6), ("7c10d0f2", (3,5,7), 7),
])
def test_angle_sum(uid, sides, k):
    assert isclose(sum(atan(side/sqrt(k)) for side in sides), pi)
    assert f"h^2={k}" in TASKS[uid]["solution"]
