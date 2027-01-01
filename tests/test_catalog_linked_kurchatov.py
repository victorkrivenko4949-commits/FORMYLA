"""Курчатов, 9–11. Проверяем сами координаты SVG и содержание разбора без сервера и сети."""
from fractions import Fraction
from itertools import combinations_with_replacement
import json
from math import dist, isclose, lcm
from pathlib import Path
import re
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
ITEMS = json.loads((ROOT / "data/olymp_catalog/kurchatov.json").read_bytes())


def card(prefix):
    row, = (r for r in ITEMS if r["uid"].startswith(prefix))
    return row


def close(x, y):
    assert isclose(x, y, rel_tol=1e-8, abs_tol=1e-6), (x, y)


def delta(a, b):
    return b[0] - a[0], b[1] - a[1]


def midpoint(a, b):
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def turn(a, b, c):
    x, y = delta(a, b)
    u, v = delta(a, c)
    return x * v - y * u


def between(a, b, c):
    assert a != b and b != c
    close(dist(a, b) + dist(b, c), dist(a, c))


def svg(prefix):
    row = card(prefix)
    name = "figures_all/" + row["uid"] + "_editorial.svg"
    assert row["fig_solution"] == [name] and name not in row["fig_statement"]
    root = ET.parse(ROOT / "static/olymp_figures" / name).getroot()
    nodes = {}
    for elt in root.iter():
        assert elt.tag.split("}")[-1] in {
            "svg", "rect", "title", "desc", "g", "circle", "text", "line", "path", "polygon"
        }
        assert not any(key.startswith("on") or "href" in key or "url(" in value
                       for key, value in elt.attrib.items())
        if "id" in elt.attrib:
            key = elt.attrib["id"]
            assert key not in nodes
            nodes[key] = elt.attrib
    assert "description" in nodes and "title" in nodes
    return nodes


def pair(elem, x, y):
    return float(elem[x]), float(elem[y])


def points(nodes, *names):
    return tuple(pair(nodes[name], "cx", "cy") for name in names)


def endpoints(nodes, name):
    return tuple(pair(nodes[name], "x" + index, "y" + index) for index in ("1", "2"))


def triangle(nodes, a, b, c):
    corners = [tuple(map(float, s.split(","))) for s in nodes["triangle"]["points"].split()]
    assert corners == [a, b, c] and turn(a, b, c) != 0


def on_circle(nodes, key, *pts):
    o, = points(nodes, key)
    radius = float(nodes[key]["r"])
    for p in pts:
        close(dist(p, o), radius)


def test_two_disks_are_tangent_to_one_cut():
    nodes = svg("cd44a108")
    box = nodes["box"]
    left, top = pair(box, "x", "y")
    width, height = pair(box, "width", "height")
    scale = width / 9
    close(height, scale * 8)
    u, v, t = points(nodes, "U", "V", "T")
    assert (u, v) == points(nodes, "small", "large")
    a, b = endpoints(nodes, "cut")
    assert a == (left, top) and b == (left + 6 * scale, top + height)
    assert turn(a, b, u) * turn(a, b, v) < 0
    for name, center, xy, radius in (("small", u, (2, 2), 2), ("large", v, (6, 5), 3)):
        x, y = center
        assert center == (left + scale * xy[0], top + height - scale * xy[1])
        r = float(nodes[name]["r"])
        close(r, scale * radius)
        assert r <= min(x-left, left+width-x, y-top, top+height-y)
        on_circle(nodes, name, t)
        close(abs(turn(a, b, center)) / dist(a, b), r)
    between(a, t, b)
    between(u, t, v)
    close(dot(delta(u, v), delta(a, b)), 0)
    close(dist(u, v), 5 * scale)
    # 0 <= s <= 8. Верхняя оценка есть меньший корень s² - 34s + 145.
    assert 5 + 29 == 2 * (8 + 9) and 5 * 29 == 8**2 + 9**2
    assert card("cd44a108")["answer"] == "5."


def test_arc_bisector_and_perpendicular():
    n = svg("3040efa4")
    a, b, c, x, m, t = points(n, "A", "B", "C", "X", "M", "T")
    triangle(n, a, b, c)
    between(a, x, m)
    assert m == midpoint(x, c)
    close(dist(a, m), dist(a, b) + dist(m, c))
    close(dist(a, x), dist(a, b))
    on_circle(n, "circum", a, b, c, t)
    on_circle(n, "aux", b, c, x)
    assert (t,) == points(n, "aux")
    assert turn(b, c, t) * turn(b, c, a) < 0  # дуга без A
    close(dist(t, b), dist(t, c))
    close(dot(delta(a, c), delta(m, t)), 0)
    assert endpoints(n, "bisector") == (a, t)
    assert endpoints(n, "perp") == (m, t)
    for name, p in (("tx", x), ("tb", b), ("tc", c)):
        assert endpoints(n, name) == (t, p)
    assert "середину дуги" in card("3040efa4")["answer"]
    assert "диаметр" in card("3040efa4")["solution"]


def test_isosceles_median_contains_angle_bisector_foot():
    n = svg("8246d6db")
    a, b, c, m, k, h, p = points(n, "A", "B", "C", "M", "K", "H", "N")
    triangle(n, a, b, c)
    between(a, m, b)
    between(b, p, c)
    between(c, h, m)
    between(b, h, k)
    assert k == midpoint(a, c)
    close(dist(a, b), dist(b, c))
    close(dist(a, c), dist(c, m))
    close(dist(b, p), dist(m, p))
    close(dist(c, h) / dist(h, m), dist(c, p) / dist(p, m))
    assert endpoints(n, "nh") == (p, h)
    assert endpoints(n, "cm") == (c, m)
    assert endpoints(n, "mn") == (m, p)
    assert endpoints(n, "median") == (b, k)
    assert "отличные от вершин" in card("8246d6db")["solution"]


def test_symmetric_point_with_two_circumcircles():
    n = svg("fcf7f07c")
    a, b, c, m, p, e, d, mirror = points(n, "A", "B", "C", "M", "P", "E", "D", "C1")
    triangle(n, a, b, c)
    for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
        assert dot(delta(u, v), delta(u, w)) > 0  # острые углы
        assert turn(u, v, p) * turn(u, v, w) > 0  # P внутри
    close(abs(turn(a, b, p)) / dist(a, b), abs(turn(a, c, p)) / dist(a, c))
    assert m == midpoint(b, c)
    between(m, p, e)
    between(p, e, d)
    close(dist(m, p), dist(e, d))
    on_circle(n, "abp", a, b, p, d)
    on_circle(n, "acp", a, c, p, e)
    assert midpoint(c, mirror) == midpoint(d, e)
    close(dist(b, d), dist(d, mirror))
    assert endpoints(n, "axis") == (m, d)
    assert endpoints(n, "sym") == (c, mirror)
    assert endpoints(n, "parallel") == (b, mirror)
    assert endpoints(n, "bisector") == (a, p)
    assert endpoints(n, "mid") == (d, midpoint(b, mirror))
    assert endpoints(n, "proj") == (b, midpoint(m, p))
    close(dot(delta(m, p), delta(b, midpoint(m, p))), 0)
    close(dist(b, c), 2 * dist(b, p))


def test_lcm_sum_excludes_exactly_powers_of_two():
    def total(a, b, c):
        return lcm(a, b) + lcm(b, c) + lcm(c, a)

    for abc in combinations_with_replacement(range(1, 65), 3):
        value = total(*abc)
        median = sorted(x & -x for x in abc)[1]
        assert value & -value == median
        assert value >= 3 * median
    for n in range(1, 4097):
        d = n & -n
        k = (n // d - 1) // 2
        if n == d:
            assert k == 0
        else:
            assert k >= 1 and total(d, d, k*d) == n
    row = card("52114854")
    assert "кроме" in row["answer"] and "2^t" in row["answer"]
    assert "Все нечётные числа представимы" not in row["solution"]
    assert r"k\ge1" in row["solution"]


def test_overtaking_threshold_and_math_delimiters():
    row = card("7f5cc38b")
    assert all("x_{\\text{" + c + "}}" in row["solution"] for c in "лгм")
    assert not re.search(r"x_[а-я]", row["solution"])
    speeds = [v for v in range(61, 201)
              if Fraction(160, v - 60) <= Fraction(880, v + 120)]
    assert min(speeds) == int(row["answer"].rstrip(".")) == 100
    assert "20-угольник" not in card("5679a905")["solution"]
    for prefix in ("52114854", "3040efa4", "5679a905", "7f5cc38b"):
        row = card(prefix)
        assert row["check_note"].startswith("Редакционное решение.")
        raw = re.sub(r"\\\(.*?\\\)|\\\[.*?\\\]", "", row["solution"], flags=re.S)
        assert not any(ch in raw for ch in (r"\(", r"\)", r"\[", r"\]"))


def test_archive_links_go_to_the_statement_page():
    pages = {
        "69e7f83c": 19, "574b8a13": 22, "62ea6802": 24, "672b742d": 26,
        "52114854": 27, "a1c96aa3": 28, "dacd4dae": 30, "1973ca1a": 30,
        "15b321c6": 31, "f9f526be": 35,
    }
    for prefix, page in pages.items():
        row = card(prefix)
        assert row["year"] == 2025
        assert row["source_url"] == (
            "https://old.olimpiadakurchatov.ru/upload/files/2025/final_tasks/"
            f"Kurchatov_Math_2025.pdf#page={page}")
    for prefix, page in (("e041407a", 1), ("f21c40ab", 2), ("df8d3466", 5)):
        row = card(prefix)
        assert row["source_url"] == row["source"].split("#")[0] + f"#page={page}"
    for prefix in ("16680820", "d4c0b771", "64f06185"):
        row = card(prefix)
        assert row["grade"] == "11" and row["year"] == 2021
        assert row["answer"] == "ч.т.д." and len(row["solution"]) > 300
