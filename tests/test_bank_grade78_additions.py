"""Проверка 15 авторских задач без приложения и базы данных."""
import cmath
from collections import Counter
from fractions import Fraction
from functools import lru_cache
import json
import math
from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "FORMYLA_BANK.jsonl"
EXTRA = ROOT / "FORMYLA_BANK.grade78.jsonl"
THEMES = (
    (7, "Углы и геометрические конфигурации"),
    (7, "Разрезания, покрытия и клетчатая геометрия"),
    (8, "Углы и вписанные конфигурации"),
)
# Фрагменты условий позволяют перемешивать строки и пополнять банк.
KEYS = (
    r"$AB=BD$, $AD=DC$",
    r"\angle CKM=87^\circ",
    r"Биссектриса угла $BHC$",
    r"$BE=CF$",
    r"получили луч $AE$",
    "вырезали клетки первой и четвёртой строк",
    "Общая длина внутренних границ",
    "обе диагонали",
    "ровно одно отверстие",
    r"$C=(6,3)$",
    r"$APB$ равен $82^\circ$",
    r"$AT=AB$",
    r"\angle BHC=124^\circ",
    "вторично пересекает описанную окружность",
    r"$A_5A_9$",
)


@pytest.fixture(scope="module")
def answer():
    found = {}
    counts = Counter()
    path = BANK if BANK.exists() else EXTRA
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            text = row["task_text"]
            counts[" ".join(text.casefold().split())] += 1
            if row["level"] != 3:
                continue
            for i, key in enumerate(KEYS):
                if (row["grade"], row["topic"]) == THEMES[i // 5] and key in text:
                    assert i not in found
                    found[i] = row
    assert set(found) == set(range(15))
    for row in found.values():
        assert counts[" ".join(row["task_text"].casefold().split())] == 1
        assert row["verified"] and not row["failed"]
        assert not row.get("figure_svg_path") and not row.get("needs_figure")
        if path == EXTRA:
            assert "position" not in row
        assert re.fullmatch(r"[1-9][0-9]*", row["correct_answer"])
        assert len(row["solution"]) > 130
        assert row["correct_answer"] in row["solution"]
        for field in ("task_text", "solution"):
            text = row[field]
            assert text.count("$") % 2 == 0 and text.count("{") == text.count("}")
            assert not re.search(r"[\x00-\x09\x0b-\x1f\ufffd]", text)
    return {i + 1: int(row["correct_answer"]) for i, row in found.items()}


def ray(degrees):
    return cmath.rect(1, math.radians(degrees))


def angle(a, b, c):
    return abs(math.degrees(cmath.phase((a - b) / (c - b))))


def intersection(a, b, c, d):
    delta = (b - a) / (d - c)
    return a + (b - a) * ((c - a) / (d - c)).imag / delta.imag


def foot(p, a, b):
    return a + ((p - a) / (b - a)).real * (b - a)


def bisector(a, o, b):
    return o + (a - o) / abs(a - o) + (b - o) / abs(b - o)


def solve(f, lo, hi):
    """Находим параметр построения по данным задачи без подстановки ответа."""
    low = f(lo)
    assert low * f(hi) < 0
    for _ in range(60):
        x = (lo + hi) / 2
        if low * f(x) > 0:
            lo = x
        else:
            hi = x
    assert f(x) == pytest.approx(0, abs=1e-8)
    return x


def triangle(beta, gamma):
    return intersection(0, ray(beta), 1, 1 + ray(180 - gamma)), 0, 1


def altitudes(a, b, c):
    e, f = foot(b, a, c), foot(c, a, b)
    return e, f, intersection(b, e, c, f)


def test_two_isosceles_triangles(answer):
    b, d = 0, 1
    a = ray(solve(lambda u: angle(b, ray(u), d + abs(ray(u) - d)) - 96, 5, 150))
    c = d + abs(a - d)
    assert abs(a - b) == pytest.approx(abs(b - d))
    assert abs(a - d) == pytest.approx(abs(c - d))
    assert angle(a, b, c) == pytest.approx(answer[1])


def test_hypotenuse_and_bisector(answer):
    a, c = 1, 0

    def given(y):
        m = (a + y * 1j) / 2
        k = intersection(a, m, c, bisector(a, c, m))
        return angle(c, k, m) - 87

    b = 1j * solve(given, 0.1, 10)
    assert angle(b, c, (a + b) / 2) == pytest.approx(answer[2])


@pytest.mark.parametrize("beta", [29, 37, 44, 55])
def test_bisector_between_altitudes(answer, beta):
    a, b, c = triangle(beta, beta + 34)
    _, _, h = altitudes(a, b, c)
    k = intersection(b, c, h, bisector(b, h, c))
    assert 0 < k.real < 1
    assert angle(b, k, h) == pytest.approx(answer[3])


def test_points_on_square(answer):
    a, b, c = 0, 1, 1 + 1j
    t = solve(lambda u: angle((1 + u * 1j) / 2, b, c - u) - 22, 0.01, 0.99)
    e, f = b + t * 1j, c - t
    k = e / 2
    assert abs(a - k) == pytest.approx(abs(b - k))
    assert abs(b - e) == pytest.approx(abs(c - f))
    assert angle(e, a, c) == pytest.approx(answer[4])


def test_reflections(answer):
    a, b = 0, 1
    alpha = solve(lambda x: angle(ray(x).conjugate(), a, ray(x) ** 2) - 138, 60, 90)
    point = lambda y: intersection(a, ray(alpha), b, b + ray(180 - y))
    beta = solve(lambda y: angle(a, b, point(y)) - angle(a, point(y), b) - 18, 30, 70)
    assert beta < alpha
    assert angle(a, point(beta), b) == pytest.approx(answer[5])


def test_bars_on_damaged_board(answer):
    # Все варианты для первой свободной клетки, включая пропуск.
    @lru_cache(None)
    def pack(mask):
        if not mask:
            return 0
        bit = mask & -mask
        r, c = divmod(bit.bit_length() - 1, 7)
        best = pack(mask ^ bit)
        for step, fits in ((1, c <= 4), (7, r <= 2)):
            strip = bit | (bit << step) | (bit << (2 * step))
            if fits and mask & strip == strip:
                best = max(best, 1 + pack(mask ^ strip))
        return best

    assert pack(((1 << 35) - 1) ^ (1 << 6) ^ (1 << 27)) == answer[6]


def test_cut_length_by_tiling_search(answer):
    # Перебор разбиений. Для каждого квадрата вычитаем из общего числа
    # внутренних единичных рёбер те, которые остались внутри квадрата.
    @lru_cache(None)
    def tile(heights, edges):
        h = min(heights)
        if h == 8:
            return 0 if edges == 38 else -100
        i = heights.index(h)
        best = -100
        for size in (1, 2, 3):
            if (h + size > 8 or heights[i:i + size] != (h,) * size
                    or edges - 2 * size * (size - 1) < 38):
                continue
            updated = heights[:i] + (h + size,) * size + heights[i + size:]
            best = max(best, (size == 3) + tile(updated, edges - 2 * size * (size - 1)))
        return best

    assert tile((0,) * 6, 5 * 8 + 7 * 6) == answer[7]


def test_diagonal_intersections_by_open_intervals(answer):
    cells = set()
    for col in range(15):
        for row in range(9):
            for r in (row, 8 - row):
                left = max(col, Fraction(15 * r, 9))
                right = min(col + 1, Fraction(15 * (r + 1), 9))
                if left < right:
                    cells.add((row, col))
    assert len(cells) == answer[8]


def test_boundary_edges_and_hole(answer):
    grid = {(r, c) for r in range(6) for c in range(7)}
    cells = grid - {(0, c) for c in range(3, 7)} - {(2, 2)}
    assert len(cells) == 37

    def neighbors(r, c):
        return {(r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)}

    seen = {(0, 0)}
    while len(seen) < len(cells):
        more = set().union(*(neighbors(*p) for p in seen)) & cells - seen
        assert more
        seen.update(more)
    assert {p for p in grid - cells if neighbors(*p) <= cells} == {(2, 2)}
    edges = sum(len(neighbors(*p) - cells) for p in cells)
    # У 38 клеток после закрытия отверстия горизонтальных склеек
    # не больше 38-r, вертикальных не больше 38-c.
    max_glue = max((38 - r) + (38 - c) for r in range(1, 39)
                   for c in range(1, 39) if r * c >= 38)
    assert edges == 4 * 38 - 2 * max_glue + 4 == answer[9]


def test_rectangles_by_corners(answer):
    marked = {(2, 4), (4, 6), (6, 3)}
    count = 0
    for top in range(1, 8):
        for bottom in range(top, 8):
            for left in range(1, 10):
                for right in range(left, 10):
                    count += sum(top <= r <= bottom and left <= c <= right
                                 for r, c in marked) == 2
    assert count == answer[10]


def test_cyclic_quadrilateral(answer):
    a = 1
    arc = solve(lambda u: angle(ray(u), a, ray(2 * u)) - 31, 5, 120)
    b, c = ray(arc), ray(2 * arc)
    assert abs(a - b) == pytest.approx(abs(b - c))
    arg = solve(lambda v: angle(a, intersection(a, c, b, ray(v)), b) - 82,
                2 * arc + 1, 359)
    assert angle(c, a, ray(arg)) == pytest.approx(answer[11])


def test_tangent_and_secant(answer):
    p, b = 0, 1
    # Независимое построение по равенству PT² = PA · PB.
    u = ray(39)
    length = solve(lambda l: abs(l * u - l * l) - (1 - l * l), 0.01, 0.99)
    t, a = length * u, length ** 2
    mid = (a + b) / 2
    center = intersection(mid, mid + 1j, t, t + 1j * u)
    assert abs(center - a) == pytest.approx(abs(center - t))
    assert angle(p, t, b) == pytest.approx(answer[12])


@pytest.mark.parametrize("beta", [35, 49, 62, 81])
def test_circle_through_altitude_feet(answer, beta):
    gamma = solve(lambda x: angle(0, altitudes(*triangle(beta, x))[2], 1) - 124,
                  90.1 - beta, 89.9)
    a, b, c = triangle(beta, gamma)
    e, f, _ = altitudes(a, b, c)
    assert angle(e, (b + c) / 2, f) == pytest.approx(answer[13])


@pytest.mark.parametrize("gamma", [20, 33, 45, 59, 71])
def test_tangent_at_second_intersection(answer, gamma):
    a, b, c = triangle(gamma + 26, gamma)
    m, n = (a + b) / 2, (b + c) / 2
    o = intersection(m, m + (a - b) * 1j, n, n + 1j)
    u = bisector(b, a, c) - a
    u /= abs(u)
    d = a + 2 * ((o - a) / u).real * u
    assert abs(o - d) == pytest.approx(abs(o - b))
    between = angle(a, d, d + (d - o) * 1j)
    assert min(between, 180 - between) == pytest.approx(answer[14])


def test_polygon_chord_directions(answer):
    matches = []
    for n in range(21, 721):
        v = [ray(k * 360 / n) for k in range(9)]
        between = angle(v[2] - v[0], 0, v[8] - v[4])
        if math.isclose(min(between, 180 - between), 72):
            matches.append(n)
    assert matches == [answer[15]]
