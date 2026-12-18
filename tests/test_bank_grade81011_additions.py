"""Проверки 18 авторских задач через координаты, перебор и явные конструкции."""

from collections import Counter
import cmath
from functools import lru_cache
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path

import pytest

from services.daily_bank_keys import statement_key


ROOT = Path(__file__).resolve().parents[1]
# Ключи условий следуют нумерации docs/BANK_GRADE81011_ADDITIONS.md.
KEYS = (
    "ca5a2c8514798a0a944101c4426873be72d0c151fdea560bbb923cb420f31869",
    "41013a85097d83bb4a4f55af347f6f5a9a6b9e464619f2864e6cf81030a257e7",
    "90499d8f8447e55806d99c928e0792cf249165b08ba687d87d591d8bf7d74e8e",
    "d18524df6899f550b94d166f9be3a239923f8bf47cf9e29405d8ab43f343f6e2",
    "13e89dce883e9f3fec7bb8bb0e10f57dd8c25d5c859688b119e7bdf5ae9eafb8",
    "78b71967ee3edf7cf6d56e46605996aafde92080fa92517f10eaf0e67a0792e1",
    "65d2c88fe687cfc19fe36c6249423d0d01104b28005e8a007f6259284b2582dd",
    "53505ec9958797bc5dbbf492f55efeb6b4a34fdca84a804bfa94b3764097632d",
    "5e84e310f2adad1c8125842eabe3d2dead4eb382aa012c341d28cbf40173b640",
    "dd0043da09c724f6f17fbad476e20ee49098ada6257a0933a42f2af804dd93fc",
    "1ef89f2ae9d977561f8a6189823896ff4a2baa1de80bd8654cb2ef5fe26e6b58",
    "b6852bda14dcf5a7bbaea38ec14cc7c3a50ddd6652130c50925b2024702e2083",
    "e74e03790685978983ad2c21a0fab17fabdfbdaedaa7c81379ac7b3d24f6c1af",
    "884e8c4e77aa1de7dac2c5362f808f1059bac7bd670e8a7810966b40b3b649c1",
    "6c8ce801861155b3719ba368e0326477bf540c5659bfcbae8b57f2ad197aa167",
    "b5dacf3c9d9087c8cf398be66a37255b1d541e1fb627aad806abae436a95b667",
    "9908d0e9e940fee29e3784f988b6a9d189cd55353438bf152303a09f2b26e3d1",
    "7abcd19f950992baf952da89f45ca83069abbf0b3699605828c5758a6a25ea8a",
)


@pytest.fixture(scope="module")
def answers():
    titles = json.loads((ROOT / "data/theme_titles.json").read_bytes())
    wanted = set(KEYS)
    assert len(wanted) == len(KEYS) == 18
    found = {}
    counts = Counter()
    with (ROOT / "FORMYLA_BANK.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            t = json.loads(line)
            counts[t["grade"], t["topic"], t["level"]] += 1
            key = hashlib.sha256(statement_key(t["task_text"]).encode("utf-8")).hexdigest()
            if key in wanted:
                assert key not in found, "Повтор условия"
                found[key] = t
    assert set(found) == wanted
    theme_ids = ["G8_T17"] * 3 + ["G8_T19"] * 5 + ["G10_T16"] * 5 + ["G11_T17"] * 5
    result = {}
    for number, (key, tid) in enumerate(zip(KEYS, theme_ids), 1):
        t = found[key]
        grade = int(tid.split("_")[0][1:])
        assert (t["grade"], t["topic"], t["level"]) == (grade, titles[tid], 3)
        assert counts[grade, titles[tid], 3] >= 5
        assert t["verified"] is True and t["failed"] is False
        assert "position" not in t
        assert t["solution"].strip() and t["correct_answer"].isdigit()
        for content in (t["task_text"], t["solution"]):
            for left, right in ((r"\(", r"\)"), (r"\[", r"\]"), ("{", "}")):
                assert content.count(left) == content.count(right)
        result[number] = int(t["correct_answer"])
    return result


# Комплексное число представляет точку плоскости.
def _cross(a, b):
    return (a.conjugate() * b).imag


def _area(*vertices):
    pairs = zip(vertices, vertices[1:] + vertices[:1])
    return abs(sum(_cross(a, b) for a, b in pairs)) / 2


def _angle(a, vertex, b):
    return abs(math.degrees(cmath.phase((a - vertex) / (b - vertex))))


def _unit(degrees):
    return cmath.rect(1, math.radians(degrees))


def _meet(a, b, c, d):
    return a + (b - a) * _cross(c - a, d - c) / _cross(b - a, d - c)


def _project(p, a, b):
    return a + (b - a) * ((p - a) / (b - a)).real


def test_01_four_areas(answers):
    # Сдвиг вдоль оси x пропорционально высоте даёт также косые диагонали.
    for shear in (0, 0.75, -1.5):
        a, b, c, d = -4, 6j + 6 * shear, 6, -10j - 10 * shear
        k = _meet(a, c, b, d)
        assert (_area(a, b, k), _area(b, c, k), _area(a, d, k)) == (12, 18, 20)
        assert _area(a, b, c, d) == answers[1]


def test_02_distance_to_midline(answers):
    a, b, c, p = 12j, 0, 12, 5 + 4j
    assert (_area(p, a, b), _area(p, b, c), _area(p, c, a)) == (30, 24, 18)
    assert _area(p, (a + b) / 2, (a + c) / 2) == answers[2]


def test_03_rectangle_witness(answers):
    a, b, c, d, p = 0, 63, 63 + 56j, 56j, 15 + 20j
    assert [abs(p - v) for v in (a, b, c)] == [25, 52, 60]
    assert abs(p - d) == answers[3]


def test_04_diagonals_only_crossing_interiors(answers):
    # Разные строгие знаки в вершинах отличают пересечение от касания.
    def crossed(line):
        result = set()
        for x in range(21):
            for y in range(9):
                signs = [line(x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)]
                if min(signs) < 0 < max(signs):
                    result.add((x, y))
        return result

    first = crossed(lambda x, y: 21 * y - 9 * x)
    second = crossed(lambda x, y: 21 * y + 9 * x - 189)
    assert len(first ^ second) == answers[4]


def test_05_bar_tiling(answers):
    # Если свободно меньше четырёх клеток, то по площади свободных клеток нет.
    # Перебираем ориентации планки в первой ещё не покрытой клетке.
    full = (1 << 100) - 1

    @lru_cache(maxsize=None)
    def tile(mask):
        if mask == full:
            return True
        empty = full ^ mask
        i = (empty & -empty).bit_length() - 1
        for stride, start in ((1, i % 10), (10, i // 10)):
            if start <= 6:
                piece = sum(1 << (i + stride * j) for j in range(4))
                if not piece & mask and tile(mask | piece):
                    return True
        return False

    assert not tile(0)
    bars = [[(x, y + k) for k in range(4)] for x in range(10) for y in (0, 4)]
    bars += [[(x + k, y) for k in range(4)] for x in (0, 4) for y in (8, 9)]
    covered = {cell for bar in bars for cell in bar}
    assert len(covered) == 4 * len(bars)
    assert 100 - len(covered) == 4 == answers[5]


def test_06_domino_tilings(answers):
    def count(free, vertical):
        if not free:
            return int(len(vertical) == 3)
        x, y = min(free)
        total = 0
        if (x + 1, y) in free:
            total += count(free - {(x, y), (x + 1, y)}, vertical)
        if (x, y + 1) in free and x - 1 not in vertical and x + 1 not in vertical:
            total += count(free - {(x, y), (x, y + 1)}, vertical | {x})
        return total

    board = {(x, y) for x in range(11) for y in range(2)}
    assert count(board, set()) == answers[6]


def test_07_lattice_squares(answers):
    points = {complex(x, y) for x in range(11) for y in range(11)}
    squares = set()
    for a in points:
        for b in points:
            side = b - a
            if side.real ** 2 + side.imag ** 2 != 65:
                continue
            shape = frozenset((a, b, b + 1j * side, a + 1j * side))
            if shape <= points:
                squares.add(shape)
    assert len(squares) == answers[7]


def test_08_internal_edges(answers):
    cells = {}
    for x in range(15):
        for y in range(12):
            cells[x, y] = (3, x // 3, y // 4) if x < 9 else (6, y // 2)
    assert set(Counter(cells.values()).values()) == {12}
    length = sum(tag != cells[x + dx, y + dy] for (x, y), tag in cells.items()
                 for dx, dy in ((1, 0), (0, 1)) if (x + dx, y + dy) in cells)
    assert length == 84
    assert sum(t[0] == 6 for t in set(cells.values())) == answers[8]
    # Независимый подсчёт внутренних звеньев, закрытых одной плиткой.
    lost = 14 * 12 + 11 * 15 - length
    assert [k for k in range(16) if k * 16 + (15 - k) * 17 == lost] == [answers[8]]


def test_09_arc_midpoints(answers):
    possible = []
    for beta in range(1, 180):
        gamma = (180 - beta) / 3
        a, c = 1, _unit(360 - 2 * beta)
        m, n = _unit(gamma + 180 - beta), _unit(gamma)
        x = _meet(a, m, c, n)
        if math.isclose(_angle(a, x, c), 116):
            possible.append(beta)
    assert possible == [answers[9]]


def test_10_tangent_and_secant(answers):
    t, a, b = 1, _unit(84), _unit(212)
    p = _meet(a, b, t, t + 1j)
    assert 0 < ((a - p) / (b - p)).real < 1
    assert _angle(a, p, t) == pytest.approx(32)
    assert _angle(a, t, b) == pytest.approx(64)
    assert _angle(p, t, b) == pytest.approx(answers[10])


def test_11_regular_polygon_diagonals(answers):
    possible = []
    for n in range(15, 361):
        a, b, c, d = (_unit(360 * i / n) for i in (0, 3, 7, 14))
        if abs(((c - a).conjugate() * (d - b)).real) < 1e-10:
            possible.append(n)
    assert possible == [answers[11]]


def test_12_diagonals_bisect_angles(answers):
    a, b, c, d = map(_unit, (0, 96, 184, 272))
    assert _angle(a, d, b) == pytest.approx(48)
    assert _angle(b, a, c) == pytest.approx(_angle(c, a, d))
    assert _angle(a, b, d) == pytest.approx(_angle(d, b, c))
    assert _angle(b, a, d) == pytest.approx(answers[12])


def test_13_common_chord(answers):
    a, b = 0, 2j
    left = 1j - 1 / math.tan(math.radians(52))
    right = 1j + 1 / math.tan(math.radians(69))
    assert _angle(a, left, b) == pytest.approx(104)
    assert _angle(a, right, b) == pytest.approx(138)
    assert abs(left - a) == abs(left - b)
    assert abs(right - a) == abs(right - b)
    angle = _angle(1j * left, a, 1j * right)
    assert min(angle, 180 - angle) == pytest.approx(answers[13])


def test_14_triangle_of_feet(answers):
    a, b, c = map(_unit, (0, 110, 222))
    d, e, f = _project(a, b, c), _project(b, a, c), _project(c, a, b)
    assert _angle(e, d, f) == pytest.approx(68)
    assert _angle(d, e, f) == pytest.approx(42)
    assert _angle(a, c, b) == pytest.approx(answers[14])


def test_15_external_tangency(answers):
    a, b = 0, 2
    r = math.tan(math.radians(31))
    o1, o2 = 1j / r, 2 + 1j * r
    assert abs(o2 - o1) == pytest.approx(1 / r + r)
    k = o1 + (o2 - o1) / (1 + r * r)
    assert abs(k - o2) == pytest.approx(r)
    assert _angle(k, a, b) == pytest.approx(31)
    toward_arc = (k - o2) + (b - o2)
    c = o2 + r * toward_arc / abs(toward_arc)
    assert _angle(k, c, b) == pytest.approx(answers[15])


def test_16_equilateral_chords(answers):
    a, b, c = 3.5 + 3.5j * math.sqrt(3), 0, 7
    o = (a + b + c) / 3
    for px in (33 / 14, 7 - 33 / 14):
        p = px - 15j * math.sqrt(3) / 14
        assert p.imag < 0 and math.isclose(abs(p - o), abs(a - o))
        assert abs(a - p) == pytest.approx(8)
        assert min(abs(p - b), abs(p - c)) == pytest.approx(answers[16])


def test_17_two_secants(answers):
    p, a, b, c = 0, 2, 24, 4 * _unit(60)
    ab, ac = (a + b) / 2, (a + c) / 2
    o = _meet(ab, ab + 1j * (b - a), ac, ac + 1j * (c - a))
    d = 2 * _project(o, p, c) - c
    assert abs(d) > abs(c) and abs((d / c).imag) < 1e-10
    assert _angle(a, p, c) == pytest.approx(60)
    for vertex in (a, b, c, d):
        assert abs(o - vertex) ** 2 == pytest.approx(answers[17])


def test_18_count_triangles_directly(answers):
    vertices = [_unit(360 * i / 27) for i in range(27)]
    total = sum(min(_angle(a, b, c), _angle(b, c, a), _angle(c, a, b)) >= 53
                for a, b, c in combinations(vertices, 3))
    assert total == answers[18]
