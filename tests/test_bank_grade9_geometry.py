"""Independent geometry checks for ninth-grade JSONL tasks. No app or DB."""

import json
import math
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest


BANK = Path(__file__).resolve().parents[1] / "FORMYLA_BANK.jsonl"
ANGLES = "Углы и вписанные конфигурации"
SEGMENTS = "Отрезки, отношения и площади"


@pytest.fixture(scope="module")
def bank():
    geom = {}
    positions, statements = Counter(), Counter()
    with BANK.open(encoding="utf-8") as stream:
        for n, line in enumerate(stream, 1):
            task = json.loads(line)
            pos = task.get("position")
            if pos is not None:
                positions[int(pos)] += 1
            text = " ".join(task["task_text"].lower().split())
            statements[text] += 1
            if task["grade"] == 9 and task["topic"] in (ANGLES, SEGMENTS):
                # Negative keys distinguish old tasks without a position.
                key = (task["topic"], task["level"], pos if pos is not None else -n)
                if task["level"] == 3:
                    assert key not in geom
                geom[key] = task
    return geom, positions, statements


@pytest.fixture(scope="module")
def geometry(bank):
    return bank[0]


def match(geometry, fragment, level=3):
    (task,) = [
        task for (topic, lv, _), task in geometry.items()
        if topic == SEGMENTS and lv == level and fragment in task["task_text"]
    ]
    return task


def test_grade_nine_level_three(bank):
    geom, positions, statements = bank
    for theme in (ANGLES, SEGMENTS):
        group = [task for (topic, lv, _), task in geom.items() if topic == theme and lv == 3]
        assert len({task["task_text"] for task in group}) >= 5
        for task in group:
            assert task["verified"] and not task["failed"]
            assert task["solution"].strip() and task["correct_answer"].strip()
            for field in ("task_text", "solution"):
                assert task[field].count("$") % 2 == 0
            if theme == SEGMENTS and task.get("position") is not None:
                assert positions[task["position"]] == 1
                assert statements[" ".join(task["task_text"].lower().split())] == 1


@pytest.mark.parametrize("base, height", [(5, 8), (10, 12)])
def test_parallelogram_warmups(geometry, base, height):
    text = (f"Сторона параллелограмма равна {base}, а высота, проведённая к ней, — "
            f"{height}. Найдите площадь параллелограмма.")
    task = match(geometry, text, level=1)
    assert int(task["correct_answer"]) == base * height
    assert not any(t["task_text"] == text and t["level"] == 3 for t in geometry.values())


def sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def det(a, b):
    return a[0] * b[1] - a[1] * b[0]


def area(*points):
    pairs = zip(points, points[1:] + points[:1])
    return abs(sum(det(p, q) for p, q in pairs)) * Fraction(1, 2)


def crossing(a, b, c, d):
    ab, cd = sub(b, a), sub(d, c)
    k = Fraction(det(sub(c, a), cd), det(ab, cd))
    return a[0] + k * ab[0], a[1] + k * ab[1]


def sqdist(a, b):
    x, y = sub(a, b)
    return x * x + y * y


def test_given_trapezoid(geometry):
    # Intersect the actual parallel, then use a coordinate polygon area.
    row = match(geometry, "площадь трапеции ABNM")
    assert row["correct_answer"] == "48 см²"
    a, b, c, m = (0, 9), (12, 0), (0, 0), (0, 3)
    n = crossing(m, (12, -6), b, c)
    assert n == (4, 0)
    assert area(a, b, n, m) == 48


@pytest.mark.parametrize("shift", [-7, 0, 2, 15])
def test_trapezoid_diagonals(geometry, shift):
    row = match(geometry, "Диагонали трапеции")
    a, b = (shift, 8), (shift + 6, 8)
    c, d = (10, 0), (0, 0)
    o = crossing(a, c, b, d)
    assert (area(a, o, b), area(c, o, d)) == (9, 25)
    assert area(a, b, c, d) == int(row["correct_answer"]) == 64


def test_cevian_area(geometry):
    row = match(geometry, "Луч $BE$ пересекает сторону $AC$")
    a, b, c, d = (0, 14), (0, 0), (10, 0), (4, 0)
    e = (2, 7)
    f = crossing(b, e, a, c)
    assert area(c, e, f) == 15
    assert area(a, b, c) == int(row["correct_answer"]) == 70


def test_common_tangent(geometry):
    row = match(geometry, "Общая касательная касается первой окружности")
    # Put the common tangent on y=0. Centres are 12 apart horizontally.
    # Since both lie on the perpendicular bisector of vertical AB, y=13/2.
    p, a, b = (0, 0), (0, 4), (0, 9)
    for x in (-6, 6):
        centre, contact = (x, Fraction(13, 2)), (x, 0)
        assert sqdist(centre, a) == sqdist(centre, b) == sqdist(centre, contact)
    assert sqdist(a, b) == 25
    assert sqdist(p, a) == int(row["correct_answer"]) ** 2 == 16


def test_bisector_parallel(geometry):
    row = match(geometry, "Биссектриса угла $A$ треугольника $ABC$")
    # Independent use of the angle bisector theorem, BD/DC = AB/AC.
    ae, eb = 6, 3
    ab = ae + eb
    bd_over_bc = Fraction(eb, ab)
    ac = ab * (1 - bd_over_bc) / bd_over_bc
    assert ac == int(row["correct_answer"]) == 18


def test_tangency_foot(geometry):
    row = match(geometry, "расстояние между $H$ и $T$")
    a, h, b, c = (0, 0), (9, 0), (25, 0), (9, 12)
    assert sqdist(a, c) + sqdist(c, b) == sqdist(a, b)
    # The circle centred at (10, 5), radius 5, touches all three sides.
    centre = (10, 5)
    for u, v in ((a, b), (b, c), (c, a)):
        assert det(sub(v, u), sub(centre, u)) ** 2 == 25 * sqdist(u, v)
    t = (centre[0], 0)
    assert sqdist(h, t) == int(row["correct_answer"]) ** 2 == 1


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def unit(degrees):
    r = math.radians(degrees)
    return math.cos(r), math.sin(r)


def angle(a, o, b):
    u, v = sub(a, o), sub(b, o)
    return math.degrees(math.atan2(abs(det(u, v)), dot(u, v)))


def angle_answer(geometry, pos, degrees):
    row = geometry[ANGLES, 3, pos]
    assert degrees == pytest.approx(int(row["correct_answer"]), abs=1e-8)


@pytest.mark.parametrize("length", [0.8, 1, 1.4])
def test_two_altitudes(geometry, length):
    c = (0, 0)
    a = unit(49)
    b = (length, 0)
    d = (a[0], 0)
    e = tuple(dot(b, a) * x for x in a)
    m = tuple((x + y) / 2 for x, y in zip(a, b))
    assert 0 < d[0] < b[0] and 0 < dot(b, a) < 1
    angle_answer(geometry, 1, angle(d, m, e))


def test_tangents_and_far_arc(geometry):
    # Place the two contact points symmetrically on the unit circle.
    a, b = unit(64), unit(-64)
    p, c = (1 / a[0], 0), (-1, 0)
    assert angle(a, p, b) == pytest.approx(52)
    # D is the intersection of AC and the tangent b.x = 1.
    v = sub(c, a)
    t = (1 - dot(a, b)) / dot(v, b)
    d = (a[0] + t * v[0], a[1] + t * v[1])
    assert t > 1 and d[1] < b[1] < p[1]
    angle_answer(geometry, 2, angle(a, d, b))


def test_incentre_to_arc(geometry):
    # AM is a diameter in this symmetric example. Its length is 17.
    a, m = (0, 17), (0, 0)
    y = 36 / 17
    x = math.sqrt(36 - y * y)
    b, c = (-x, y), (x, y)
    assert sqdist(b, (0, 8.5)) == pytest.approx(8.5 ** 2)
    assert sqdist(b, m) == pytest.approx(36)
    # Compute the incenter from side lengths independently of IM = BM.
    ab, ac, bc = (math.dist(u, v) for u, v in ((a, b), (a, c), (b, c)))
    iy = (bc * a[1] + ac * b[1] + ab * c[1]) / (ab + ac + bc)
    assert a[1] - iy == pytest.approx(int(geometry[ANGLES, 3, 3]["correct_answer"]))


@pytest.mark.parametrize("pa", [11, 12, 14])
def test_secant_circles(geometry, pa):
    # On orthogonal rays the circle through (a,0), (b,0), (0,c)
    # has its centre at ((a+b)/2, (ab+c²)/(2c)).
    def other_y(a, b, c):
        centre_y = Fraction(a * b + c * c, 2 * c)
        return 2 * centre_y - c

    pb = other_y(6, pa, 8)
    pf = other_y(pa, 15, pb)
    assert 8 < pb < pf
    assert pf - 8 == int(geometry[ANGLES, 3, 4]["correct_answer"])


def test_reflected_orthocentre(geometry):
    # CCW arcs BC, CA, AB are 116, 88, 156 degrees.
    a, b, c, m = unit(204), unit(0), unit(116), unit(58)
    assert angle(b, a, c) == pytest.approx(58)
    assert angle(a, b, c) == pytest.approx(44)
    h = tuple(sum(axis) for axis in zip(a, b, c))
    assert dot(sub(a, h), sub(c, b)) == pytest.approx(0)
    assert dot(sub(b, h), sub(a, c)) == pytest.approx(0)
    bc = sub(c, b)
    t = dot(sub(h, b), bc) / dot(bc, bc)
    projection = (b[0] + t * bc[0], b[1] + t * bc[1])
    k = tuple(2 * x - y for x, y in zip(projection, h))
    angle_answer(geometry, 5, angle(k, b, m))
