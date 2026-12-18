"""Independent checks for the grade 5 and 6 geometry problems. No app or DB."""

import json
import math
import re
from collections import Counter, deque
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, combinations_with_replacement, product
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "FORMYLA_BANK.jsonl"
DRAFT = ROOT / "FORMYLA_BANK_GRADE56_ADDITIONS.jsonl"
GRID = "Клетчатая геометрия и конструкции"
ANGLES = "Углы и простые конфигурации"


@pytest.fixture(scope="module")
def records():
    # The same suite runs on the detached draft and after appending to the bank.
    path = BANK if BANK.is_file() else DRAFT
    groups = {(5, GRID), (6, ANGLES), (6, GRID)}
    with path.open(encoding="utf-8") as source:
        rows = [r for line in source if line.strip() for r in [json.loads(line)]
                if r["level"] == 3 and (r["grade"], r["topic"]) in groups]
    assert all(sum((r["grade"], r["topic"]) == g for r in rows) >= 5 for g in groups)
    if path == DRAFT:
        assert len(rows) == 15
        assert all("position" not in row for row in rows)
    return rows


def task(records, grade, topic, fragment):
    (row,) = [
        r for r in records if r["grade"] == grade and r["topic"] == topic
        and fragment in r["task_text"]
    ]
    assert row["verified"] and not row["failed"]
    assert re.fullmatch(r"[1-9]\d*", row["correct_answer"])
    assert row["solution"].strip() and row["task_text"].strip()
    for field in ("solution", "task_text"):
        assert row[field].count("$") % 2 == 0
    return row


def answer(records, grade, topic, fragment):
    return int(task(records, grade, topic, fragment)["correct_answer"])


def test_required_centre(records):
    # Dynamic programming over rows with the central cell forced.
    masks = [m for m in range(1 << 7) if not m & (m << 1)]
    dp = {0: 0}
    for r in range(5):
        nxt = {}
        for m in masks:
            if r == 2 and not m & (1 << 3):
                continue
            blocked = m | (m << 1) | (m >> 1)
            for prev, count in dp.items():
                if not prev & blocked:
                    nxt[m] = max(nxt.get(m, 0), count + bin(m).count("1"))
        dp = nxt
    assert max(dp.values()) == answer(records, 5, GRID, "уже закрашена центральная клетка")


def test_two_diagonals(records):
    # Nonempty intersection of OPEN parameter intervals excludes vertex-only contact.
    cells = set()
    for x, y in product(range(9), range(6)):
        for k in (x, 8 - x):
            start = max(Fraction(k, 9), Fraction(y, 6))
            end = min(Fraction(k + 1, 9), Fraction(y + 1, 6))
            if start < end:
                cells.add((x, y))
    assert len(cells) == answer(records, 5, GRID, "провели обе диагонали")


def test_perimeter_after_cut(records):
    cells = set(product(range(5), range(7)))
    cells -= set(product(range(1, 4), range(2, 5)))
    cells.remove((0, 3))
    moves = ((1, 0), (-1, 0), (0, 1), (0, -1))
    boundary = sum((x + dx, y + dy) not in cells for x, y in cells for dx, dy in moves)
    assert boundary == answer(records, 5, GRID, "среднюю в верхней строке")


def test_fold_and_punch(records):
    holes = [
        (x, y) for x, y in product(range(1, 13), range(1, 9))
        if min(x, 13 - x) == 3 and min(y, 9 - y) == 3
    ]
    assert len(holes) == 4
    xs, ys = zip(*holes)
    size = (max(xs) - min(xs) + 1) * (max(ys) - min(ys) + 1)
    assert size == answer(records, 5, GRID, "прокололи центр клетки")


def test_mosaic(records):
    # More than 76 rows would exceed the available tiles even on one side.
    possible = {n * (n + 3) for n in range(1, 77)
                if (n + 4) * (n + 7) - n * (n + 3) == 76}
    assert possible == {answer(records, 5, GRID, "обе рамки ушло")}


def unit(degrees):
    r = math.radians(degrees)
    return math.cos(r), math.sin(r)


def angle(a, o, b):
    x, y = a[0] - o[0], a[1] - o[1]
    u, v = b[0] - o[0], b[1] - o[1]
    return math.degrees(math.atan2(abs(x * v - y * u), x * u + y * v))


def test_equal_segments(records):
    # Fix AD=DC=CB=1, put D at the origin and use the second intersection
    # of the circle centred at C with the positive horizontal ray for B.
    a = (-1, 0)
    matches = []
    for deg in range(1, 90):
        c = unit(deg)
        b = (2 * c[0], 0)
        if math.isclose(angle(a, c, b) - angle(a, b, c), 25):
            matches.append(angle(b, a, c))
    assert matches == pytest.approx([answer(records, 6, ANGLES, "AD=DC=CB")])


def test_overlapping_bisectors(records):
    # Sum of two unit direction vectors is parallel to their internal bisector.
    def bisector(u, v):
        return u[0] + v[0], u[1] + v[1]

    a, o = (1, 0), (0, 0)
    possible = set()
    for total in range(41, 180):
        for start in range(1, total - 39):
            left = bisector(a, unit(start + 39))
            right = bisector(unit(start), unit(total))
            if math.isclose(angle(left, o, right), 28):
                possible.add(total)
    assert possible == {answer(records, 6, ANGLES, "углов $AOD$ и $COB$")}


def test_height_and_median(records):
    # Vary C on a semicircle and check both possible orders of H and M.
    a, b, m = (-1, 0), (1, 0), (0, 0)
    matches = []
    for deg in range(1, 180):
        if deg == 90:
            continue
        c = unit(deg)
        h = (c[0], 0)
        if math.isclose(angle(h, c, m), 26):
            matches.append(min(angle(b, a, c), angle(a, b, c)))
    expected = answer(records, 6, ANGLES, "Угол $HCM$")
    assert matches == pytest.approx([expected, expected])


def test_equilateral_in_square(records):
    b = (1, 0)
    e = (0.5, math.sqrt(3) / 2)
    # From D=(0,1) reach x=1 after two copies of vector DE.
    f = (1, 2 * e[1] - 1)
    assert 0 < f[1] < 1
    assert angle(b, e, f) == pytest.approx(answer(records, 6, ANGLES, "Луч $DE$ пересекает"))


def test_reflected_rays(records):
    def reflect(ray, axis):
        u, v = unit(axis)
        t = 2 * (ray[0] * u + ray[1] * v)
        return t * u - ray[0], t * v - ray[1]

    ray = (1, 0)
    final = reflect(reflect(ray, 31), 139)
    assert angle(ray, (0, 0), final) == pytest.approx(
        answer(records, 6, ANGLES, "исходным и конечным лучами")
    )


def test_straight_strips(records):
    board = set(product(range(6), repeat=2)) - {(0, 3), (5, 2)}
    strips = [
        frozenset((r + i * dr, c + i * dc) for i in range(4))
        for r, c in board for dr, dc in ((0, 1), (1, 0))
        if all((r + i * dr, c + i * dc) in board for i in range(4))
    ]

    @lru_cache(None)
    def most(cells):
        if not cells:
            return 0
        first = min(cells)
        best = most(cells - {first})
        for strip in strips:
            if first in strip and strip <= cells:
                best = max(best, 1 + most(cells - strip))
        return best

    assert most(frozenset(board)) == answer(records, 6, GRID, "зачеркнули четвёртую")


def test_sliding_vertices(records):
    areas = set()
    for h in range(1, 7):
        p = [(2, 0), (10, h + 3), (8, 10), (0, h)]
        doubled = sum(x * v - y * u for (x, y), (u, v) in zip(p, p[1:] + p[:1]))
        areas.add(Fraction(abs(doubled), 2))
    assert areas == {answer(records, 6, GRID, "на три клетки выше точки")}


def test_balanced_rectangles(records):
    # Enumerate all column multisets. Their order does not affect the count.
    pairs = list(combinations(range(4), 2))
    minimum = math.inf
    for cols in combinations_with_replacement(pairs, 14):
        counts = Counter(i for pair in cols for i in pair)
        if any(counts[i] != 7 for i in range(4)):
            continue
        rectangles = sum(a == b for a, b in combinations(cols, 2))
        minimum = min(minimum, rectangles)
    assert minimum == answer(records, 6, GRID, "ровно по семь в каждой строке")


def test_board_path(records):
    row = task(records, 6, GRID, "Приведите маршрут")
    moves = [(a * i, b * j) for a, b in ((1, 2), (2, 1)) for i, j in product((-1, 1), repeat=2)]
    dist = {(1, 2): 0}
    queue = deque(dist)
    while queue:
        x, y = queue.popleft()
        for dx, dy in moves:
            p = (x + dx, y + dy)
            if 1 <= p[0] <= 12 and 1 <= p[1] <= 6 and p not in dist:
                dist[p] = dist[x, y] + 1
                queue.append(p)
    assert dist[12, 6] == int(row["correct_answer"])
    path = []
    for x, y in re.findall(r"\((\d+),(\d+)\)", row["solution"]):
        p = int(x), int(y)
        if not path or path[-1] != p:
            path.append(p)
    assert path[0] == (1, 2) and path[-1] == (12, 6)
    assert len(path) - 1 == dist[12, 6] and all(p in dist for p in path)
    assert all((u - x, v - y) in moves for (x, y), (u, v) in zip(path, path[1:]))


def test_slanted_squares(records):
    nodes = list(product(range(6), repeat=2))
    count = 0
    for vertices in combinations(nodes, 4):
        distances = Counter((x - u) ** 2 + (y - v) ** 2
                            for (x, y), (u, v) in combinations(vertices, 2))
        if distances == {5: 4, 10: 2}:
            count += 1
    assert count == answer(records, 6, GRID, "квадратов площади $5$")
