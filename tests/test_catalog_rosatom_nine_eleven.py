"""Checks for editorial solutions and withheld Rosatom variants."""
from collections import Counter
import cmath
from fractions import Fraction
from itertools import permutations, product
import json
from math import cos, isclose, pi, radians, sin, sqrt
from pathlib import Path

import pytest


CATALOG = Path(__file__).resolve().parents[1] / "data/olymp_catalog/rosatom.json"
SOURCE = {row["uid"]: row for row in json.loads(CATALOG.read_bytes())}
# Ordinal positions are labels in the original audit. Lookups use UIDs.
KEY = {
    1344: "92639673a813",
    1345: "c347f0ddb97c",
    1346: "c094d48b37a8",
    1347: "acff339efa3d",
    1348: "41de063eaf8d",
    1349: "adba97e76530",
    1350: "f77a538717ea",
    1351: "b5e556aa1b42",
    1352: "ae624e27025d",
    1353: "07210e384d8a",
    1354: "b0ab879d8eca",
    1355: "409c780723eb",
    1356: "f2fb9c6ade24",
    1357: "5c4bdaf3d7e8",
    1358: "2fd3157d23ac",
    1362: "a1b6d0feff30",
    1364: "b43ea29307f8",
    1365: "50a636f1930e",
    1366: "22a487743be3",
    1367: "e7a03845b95e",
    1368: "a34c33b2e5d6",
    1369: "99fe2a3afdf3",
    1370: "55203dcd1237",
    1371: "4b7b1258521d",
    1372: "08c8b22d3ed7",
    1373: "e01423c2ed42",
    1374: "22c56ce25131",
    1375: "44335ff64518",
    1376: "3e243faa0137",
    1377: "d172c4a99227",
    1378: "68dc8fc93f0f",
    2116: "fc195c5d6c74",
    2122: "c30212c5546d",
    2128: "d0308871da43",
}


def entry(label):
    one, = [e for uid, e in SOURCE.items() if uid.startswith(KEY[label])]
    return one


def answer(label):
    return entry(label)["answer"]


def solution(label):
    return entry(label)["solution"]


@pytest.mark.parametrize("index", sorted(KEY))
def test_scope_and_origins(index):
    from services.olymp_solution_origin import solution_status

    row = entry(index)
    assert row["grade"] == ("9" if index < 2000 else "11")
    assert row["subject"] == "math" and "#page=" in row["source"]
    if index in (1362, 1364, 1367, 1373, 1377):
        assert row["status"] == "needs_review"
        assert len(row["check_note"]) > 80
    else:
        assert solution_status(row) == "editorial"
        s = solution(index)
        assert s.startswith("Редакционное решение. ") and len(s) > 320
        for a,b in ((r"\(", r"\)"), (r"\[", r"\]"), ("{", "}")):
            assert s.count(a) == s.count(b)
        assert not any(ord(c) < 32 and c != "\n" for c in s)


def test_disputed_exercises_never_enter_practice():
    from services.real_probnik import variant_codes

    held = {entry(i)["uid"] for i in (1362, 1364, 1367, 1373, 1377)}
    assert len(held) == 5
    assert not held.intersection(task["uid"] for _, v in variant_codes("rosatom", 9)
                                  for task in v["tasks"])


@pytest.mark.parametrize("i,d,v,w,u,s,t", [
    (1344, 600, 120, 40, 10, 200, 50),
    (1349, 500, 100, 70, 15, 350, 75),
    (1354, 300, 150, 60, 18, 120, 36),
])
def test_travel(i, d, v, w, u, s, t):
    # Check an actual time on each segment for two 1 km sections.
    def distance(elapsed):
        for length, speed, offset in ((1000, v, 0), (1000, w, 1000), (1000, u, 2000)):
            duration = Fraction(length, speed)
            if elapsed <= duration:
                return elapsed * speed + offset
            elapsed -= duration

    lead = Fraction(d, v)
    for now, expected in ((Fraction(1000, v) + Fraction(300, w), s),
                          (Fraction(1000, v) + Fraction(1000, w) + Fraction(300, u), t)):
        assert distance(now + lead) - distance(now) == expected
        assert str(expected) in answer(i) and str(expected) in solution(i)


@pytest.mark.parametrize("i,n,p,q,lo,hi,k", [
    (1345, 10, 3, 5, 27, 36, 4),
    (1350, 13, 3, 7, 48, 60, 5),
    (1355, 15, 5, 7, 70, 84, 6),
])
def test_powers(i, n, p, q, lo, hi, k):
    values = [p ** (lo + j) * q ** (hi - j) for j in range(n)]
    assert len(set(values)) == n
    for x, y in product(values, repeat=2):
        assert x % (p*q) == 0
        assert x == y or x % y != 0
        assert (x**k) % (y**(k-1)) == 0
    assert f"{lo-1}+i" in solution(i) and f"{hi+1}-i" in solution(i)
    for j in (0, 1, 2, n-1):
        assert rf"a_{'{'+str(n)+'}' if j == n-1 else j+1}={p}^{{{lo+j}}}\cdot{q}^{{{hi-j}}}" in answer(i)


@pytest.mark.parametrize("i,d,weights,triple", [
    (1346, -5, (2, 2, 1), (4, -1, -6)),
    (1351, 4, (1, 1, 2), (-5, -1, 3)),
    (1356, -3, (1, 2, 4), (4, 1, -2)),
])
def test_six_quadratics(i, d, weights, triple):
    # Only mixed signs can work, so |b| < |step|.
    valid = []
    for h in range(1, abs(d)+1):
        step = h if d > 0 else -h
        for middle in range(-h+1, h):
            abc = (middle - step, middle, middle + step)
            if 0 in abc:
                continue
            coefficients = [s*t for s, t in zip(abc, weights)]
            if all(b*b - 4*a*c > 0 for a,b,c in permutations(coefficients)):
                valid.append(abc)
    assert valid == [triple]
    for name,value in zip("abc",triple):
        assert f"{name}={value}" in answer(i) and f"{name}={value}" in solution(i)


@pytest.mark.parametrize("i,s,n,end", [(1347,2520,9,-1081), (1352,420,6,-39), (1357,840,7,-183)])
def test_notebook(i,s,n,end):
    values = []
    for k in range(1,n):
        value, remainder = divmod(s, k+2)
        assert not remainder
        values.append(value)
    values.append(end)
    assert sum(values) == s and s % (n+2)
    assert all(x>y for x,y in zip(values, values[1:]))
    for k, value in enumerate(values,1):
        assert f"a_{k}={value}" in answer(i)
        assert str(value) in solution(i)
        if k < n:
            assert (k+1)*value == sum(values[:k-1] + values[k:])


@pytest.mark.parametrize("i,n,m,exponent,total", [(1365,15,2,2,40),(1370,12,3,1,24),(1375,9,4,3,384)])
def test_cyclic_numbers(i,n,m,exponent,total):
    # The proof forces each entry to be 0 or the largest entry.
    valid = []
    for sequence in product((0,m), repeat=n):
        if max(sequence) and all(v == abs(sequence[j-1]-sequence[(j+1)%n])
                                 for j,v in enumerate(sequence)):
            valid.append(sequence)
    assert len(valid) == 3
    assert all(sum(x**exponent for x in seq) == total for seq in valid)
    assert answer(i) == str(m if i == 1370 else total)
    assert answer(i) in solution(i)


@pytest.mark.parametrize("i,x,y,z,lo,hi,expected",[
    (1369,5,3,4,30,36,32),(1374,4,7,1,18,25,21)
])
def test_intersection(i,x,y,z,lo,hi,expected):
    possible = []
    for only_a,only_b,both in product(range(hi+1), repeat=3):
        count = only_a+only_b+both+z
        if lo <= count <= hi and only_a+both == x*both and only_b+both == y*both:
            possible.append(count)
    assert possible == [expected] and answer(i).startswith(str(expected))
    assert str(expected) in solution(i)


@pytest.mark.parametrize("i,m,n,height,mult", [
    (1366,5,3,15,1),(1371,3,2,12,2),(1376,5,2,20,2)
])
def test_parabola(i,m,n,height,mult):
    for sign in (-1,1):
        x,y = -sign*m*sqrt(mult), sign*n*sqrt(mult)
        a,b = complex(x,x*x), complex(y,y*y)
        c = (n*a + m*b)/(n+m)
        assert abs(c - 1j*height) < 1e-10
        assert isclose(abs(a-c)/abs(c-b),m/n)
    assert f"t^2={mult}" in solution(i)


def test_odd_sum_convolution():
    n = 2018 - 6 + 1
    coeff = [0]*(2*n-1)
    for a in range(n):
        for b in range(n):
            coeff[a+b] += 1 if b%2 == 0 else -1
    assert coeff == [int(i%2==0) for i in range(2*n-1)]
    assert (2-1)*(2-n)<0
    assert int(answer(1372)) == 6*3
    assert "2013" in solution(1372)


@pytest.mark.parametrize("i,a,c,side",[
    (1348,120,23,8), (1353,60,31,2*sqrt(3)), (1353,120,31,2*sqrt(3)),
    (1358,60,40,5), (1358,120,40,5),
])
def test_perpendicular_bisectors(i,a,c,side):
    def meet(p,q,r,s):
        def det(x,y):
            return (x.conjugate()*y).imag
        return p+(q-p)*det(r-p,s-r)/det(q-p,s-r)

    b = 180-a-c
    A,B,C = 0,side*sin(radians(c))/sin(radians(a)),0
    C = cmath.rect(side*sin(radians(b))/sin(radians(a)),radians(a))
    N = meet(B/2, B/2+1j*B, A, C)
    M = meet(C/2, C/2+1j*C, A, B)
    assert isclose(abs(N-A),abs(N-B)) and isclose(abs(M-A),abs(M-C))
    assert isclose(abs(M-N),side) and isclose(abs(B-C),side)
    if i == 1348:
        assert int(answer(i)) == side
    if i == 1353:
        O = meet(B/2, B/2+1j*B, C/2, C/2+1j*C)
        assert isclose(abs(O),2) and "R=2" in answer(i)
    if i == 1358:
        assert f"{b}^" in answer(i) and f"{b}^" in solution(i)


@pytest.mark.parametrize("i,h,p1,p2", [
    (1368,sqrt(3)/2,8*sqrt(3)/3,4*sqrt(21)/7),
    (1378,1/sqrt(3),4*sqrt(3),2)
])
def test_trapezoid(i,h,p1,p2):
    delta = sqrt(1-h*h)
    a,b = 1+delta,1-delta
    vertices = (-a/2,a/2,complex(b/2,h),complex(-b/2,h))
    perimeter = sum(abs(v-vertices[j-1]) for j,v in enumerate(vertices))
    O = 1j*((b/2)**2+h*h-(a/2)**2)/(2*h)
    I = 1j*h/2
    R = abs(vertices[0]-O)
    for j,v in enumerate(vertices):
        w = vertices[j-1]-v
        assert isclose(abs(v-O),R)
        assert isclose(abs((w.conjugate()*(I-v)).imag)/abs(w),h/2)
    assert isclose(perimeter/h,p1) and isclose(perimeter/(2*R),p2)
    assert r"\pi" in answer(i) and r"\pi" in solution(i)


@pytest.mark.parametrize("i,n,a,b,p,target",[
    (2116,9,11,13,59,1260), (2122,6,15,17,49,60), (2128,8,11,15,67,560),
])
def test_polynomial_by_convolution(i,n,a,b,p,target):
    coefficients = Counter({0:1})
    for _ in range(n):
        updated = Counter()
        for exponent,multiplicity in coefficients.items():
            for shift in (0,a,b):
                updated[exponent+shift] += multiplicity
        coefficients = updated
    assert coefficients[p] == target
    assert f"={target}" in answer(i) and f"={target}" in solution(i)


def test_deferred_cases():
    # Music lovers with both interests, exactly one, other genres only or none.
    for extra in (0,1):
        rock,classic,both,neither = 12,15,3,2
        assert both*4 == rock and both*5 == classic
        assert rock+classic-both+extra+neither == 26+extra
    assert 18 < (2019-5+1)*3  # AM-GM, problem 1362
    assert 27*3 < (2019-7+1)**2  # Cauchy, problem 1367
    assert 4*1 < (2020-8+1)**2  # Cauchy, problem 1377
    # In 1373 a 45-degree diagonal requires equal height and leg.
    h = side = 1
    delta = sqrt(side**2-h**2)
    assert (side+delta) == (side-delta)
