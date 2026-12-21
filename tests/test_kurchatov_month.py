"""First and repeat lessons on the real grade-eight olympiad bank."""
from collections import Counter
import cmath
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_archive import _review
from services.daily_bank_keys import _number_pattern, reviewed_family
from services.daily_math_normalize import normalize_math_full
from services.practice_strategy import stage_for
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[1]
THEMES = ("G8_T17", "G8_T16", "G8_T07", "G8_T12", "G8_T03", "G8_T10", "G8_T02")


@pytest.mark.parametrize("year", [2022, 2024, 2025])
def test_shared_grade_8_and_9_qualifiers_require_the_whole_paper(year):
    from services.real_probnik import _include_shared_papers

    def paper(grade):
        result, = [v for v in daily.practice_variants("kurchatov", grade)
                   if v["year"] == year and stage_for(v["label"]) == "qualifying"]
        assert result["code"].endswith(f"-g{grade}")
        tasks = result["variant"]["tasks"]
        assert len(tasks) == 6 and {t["num"] for t in tasks} == set("123456")
        assert all(t["grade"] == str(grade) and _review(t) for t in tasks)
        return tasks

    eight, nine = paper(8), paper(9)
    assert [t["uid"] for t in eight] == [t["uid"] for t in nine]
    recorded, target = (8, 9) if year == 2024 else (9, 8)
    rows = eight if recorded == 8 else nine
    for bad in (rows[:-1], [*rows[:-1], rows[0]], [*rows[:-1], dict(rows[-1], source="wrong.pdf")]):
        group = {recorded: bad}
        _include_shared_papers("kurchatov", {(year, "Отборочный этап", ""): group})
        assert target not in group


@pytest.mark.parametrize("stage", ["qualifying", "final"])
@pytest.mark.parametrize("theme", THEMES)
def test_real_bank_first_and_repeat_lessons(monkeypatch, stage, theme):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    context = dict(status="applied", slug="kurchatov", grade=8,
                   practice_examples=1, preferred_round=stage)
    for level in range(1, 5):
        used = set()
        for day, size in [(1, 5), (19, 10)]:
            group = bank.get_tasks(8, theme, level, count=size, day_seed=day,
                                   use_plan_grade=True, user_id=321, olympiad_slug="kurchatov",
                                   preferred_round=stage, exclude_texts=used)
            assert len(group) == size and {t["level"] for t in group} == {level}
            assert all(t["grade"] == 8 and t["topic"] == theme_title(theme) for t in group)
            texts = {t["task_text"] for t in group}
            assert len(texts) == size and used.isdisjoint(texts)
            used.update(texts)
            if level == 4 and theme == "G8_T16":
                assert len({_number_pattern(t) for t in used}) == len(used)
            assert not any(reviewed_family(t) == "parallelogram_base_height" for t in texts)
            items = [dict(id=i, topic=t["topic"], text=normalize_math_full(t["task_text"]))
                     for i, t in enumerate(group, 1)]
            original = daily.archive_example(context, items, set_grade=8)
            assert original and original.get("skill") and original["practice_id"] in range(1, size+1)
            if day == 1 or (level == 2 and theme != "G8_T02") or (level == 4 and theme == "G8_T16"):
                assert stage_for(original["label"]) == stage
            assert not {"solution", "answer", "source"}.intersection(original)


def test_qualifying_graphs_after_inequalities_has_a_different_original(monkeypatch):
    """Two topics can both use the same pigeonhole problem within one week."""
    from datetime import date, timedelta

    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    ctx = dict(status="applied", slug="kurchatov", grade=8,
               practice_examples=1, preferred_round="qualifying")
    for uid in (1, 2, 8, 21, 86, 321):
        used, archive = set(), {}
        for day, theme, count in [(5, "G8_T07", 5), (10, "G8_T12", 5),
                                  (17, "G8_T02", 5), (26, "G8_T07", 10), (29, "G8_T12", 10)]:
            tasks = bank.get_tasks(8, theme, 2, count=count, user_id=uid, day_seed=day,
                                   use_plan_grade=True, olympiad_slug="kurchatov",
                                   preferred_round="qualifying", exclude_texts=used)
            used.update(t["task_text"] for t in tasks)
            items = [dict(id=i, topic=t["topic"], text=normalize_math_full(t["task_text"]))
                     for i, t in enumerate(tasks, 1)]
            recent = {key for key, issued in archive.items() if day - issued <= 7}
            card = daily._pick_archive(ctx, items, date(2026, 12, 20) + timedelta(days=day), recent)
            assert card and card.get("skill") and stage_for(card["label"]) == "qualifying"
            original = daily._exercise_id(card)
            assert original not in recent
            archive[original] = day


def test_route_follows_the_board_rules_and_attains_the_bound():
    problem, = [t for v in daily.practice_variants("kurchatov", 8)
                for t in v["variant"]["tasks"] if t["uid"].startswith("6a2a94fe")]
    proof = _review(problem)
    assert proof["origin"] == "Редакционный разбор"
    assert proof["source"].endswith("#page=3")
    path, = proof["figures"]
    root = ET.parse(ROOT / path.lstrip("/"))
    line, = root.findall(".//{http://www.w3.org/2000/svg}polyline")
    coords = [tuple(map(int, point.split(","))) for point in line.get("points").split()]
    assert all(36 <= n <= 436 and (n+4) % 40 == 0 for xy in coords for n in xy)
    assert coords[0] == (76, 36) and coords[-1] == (436, 396)
    assert len(set(coords)) == len(coords) == 103 == int(proof["answer"].rstrip("."))
    moves = [(c-a, d-b) for (a, b), (c, d) in zip(coords, coords[1:])]
    assert all(abs(x) + abs(y) == 40 for x, y in moves)
    assert all(a != b for a, b in zip(moves, moves[1:]))
    assert Counter(((x+4)//40 % 2, (y+4)//40 % 2) for x, y in coords)[0, 0] == 25


def test_repaired_counts_and_degree_bound():
    from math import comb
    rows = {r["uid"][:8]: r for r in json.loads((ROOT / "data/olymp_catalog/kurchatov.json").read_bytes())}
    def answer(prefix):
        return int(rows[prefix]["answer"].rstrip("."))
    assert answer("fdda3fa6") == 9 * (comb(8, 3) + comb(8, 4))
    assert answer("2ba745f2") == max(r+2*r*b+3*b*(15-r-b)
                                    for r in range(16) for b in range(16-r))
    assert answer("35a81aa1") == math.ceil(91*11/200)
    fifths = {7*b**5 for b in range(1, 64)}
    assert answer("0367a77f") == min(a for a in range(1, 1324) if 3*a**3 in fifths)
    # A path with 33 vertices, two new leaves per vertex and one extra leaf at one end.
    edges = [(i, i+1) for i in range(32)]
    edges += [(i, 33+2*i+j) for i in range(33) for j in range(2)] + [(0, 99)]
    degrees = Counter(v for edge in edges for v in edge)
    assert len(degrees) == 100 and max(degrees.values()) == 4
    assert list(degrees.values()).count(1) == 67


def test_independent_constructions_for_added_geometry():
    rows = {}
    with (ROOT / "FORMYLA_BANK.jsonl").open(encoding="utf-8") as stream:
        for i, line in enumerate(stream, 1):
            if 18892 <= i <= 18913:
                rows[i] = json.loads(line)

    def verify(n, result):
        row = rows[n]
        assert row["level"] == (3 if n <= 18903 else 4) and row["grade"] == 8
        assert row["topic"] == theme_title("G8_T17" if 18897 <= n <= 18903 else "G8_T16")
        assert row["verified"] and not row["failed"]
        assert math.isclose(result, int(row["correct_answer"]), abs_tol=1e-8)
        assert len(row["solution"]) > 200

    def unit(deg):
        return cmath.rect(1, math.radians(deg))

    def angle(x, y):
        return abs(math.degrees(cmath.phase(x/y)))

    def cross(x, y):
        return (x.conjugate()*y).imag

    def meet(a, b, c, d):
        return a + (b-a)*cross(c-a, d-c)/cross(b-a, d-c)

    def bisect(x, y):
        return x/abs(x) + y/abs(y)

    # Reflected orthocentre on the unit circle, then common external tangent.
    b, d, c, a = map(unit, [0, 76, 146, 250])
    h = a+b+c
    assert abs(meet(h, d, b, c) - (h+d)/2) < 1e-8
    verify(18892, angle(a-b, c-b))
    radius = math.tan(math.radians(32))**2
    v = 2*math.sqrt(radius)
    o = v + 1j*radius
    p = 1j + (o-1j)/(1+radius)
    assert math.isclose(angle(p, v), 32)
    verify(18893, angle(p-v, o-v))

    a, b, c = 4, 0, 5*unit(48)
    k, l = a/2, c/2
    p = meet(k, k+bisect(a-k, l-k), l, l+bisect(c-l, k-l))
    verify(18894, angle(k-p, l-p))
    a, b, c, d = map(unit, [0, 52, 104, 156])
    x = meet(a, c, b, d)
    verify(18895, angle(a-x, b-x))
    b, c = 1, 1j*math.tan(math.radians(29))
    h = meet(0, 1j*(b-c), b, c)
    assert math.isclose(angle(h, unit(45)), 16)
    verify(18896, angle(h, (b+c)/2))

    # Triangle on (0,0), (14,0), (5,12). Then a 5-12-13 triangle.
    verify(18897, abs(cross(7, (5+12j)/2)))
    verify(18898, abs(5+12j))
    areas = [16*(1-h/15)*h for h in (i/20 for i in range(301))]
    verify(18899, max(areas))
    b, c = 15, 20j
    d = meet(0, 1+1j, b, c)
    e = meet(b, d/2, 0, c)
    verify(18900, abs(cross(b, e))/2)
    verify(18901, abs(meet(0, 20+15j, 20j, 15)))
    width = math.sqrt((9+4)**2-(9-4)**2)
    verify(18902, abs(cross(width, width+4j)+cross(width+4j, 9j))/2)
    b, c = 16, 8j
    p = (30*b+16*c)/64
    d = meet(c, p, 0, b)
    verify(18903, abs(cross(d-b, c-b))/2)

    def foot(p, a, b):
        return a + (b-a)*((p-a)/(b-a)).real

    def centre(a, b, c):
        m, n = (a+b)/2, (b+c)/2
        return meet(m, m+1j*(a-b), n, n+1j*(b-c))

    def triangle(alpha, beta):
        return 0, 1, meet(0, unit(alpha), 1, 1+unit(180-beta))

    def acute(u, v):
        return min(angle(u, v), 180-angle(u, v))

    # Construct the reflected points without invoking cyclicity.
    a, b, c = triangle(54, 64)
    o = centre(a, b, c)
    h = a+b+c-2*o
    d, e = 2*foot(h, b, c)-h, 2*foot(h, a, c)-h
    assert math.isclose(angle(d-o, e-o), 112)
    verify(18904, angle(a-c, b-c))
    a, b, c = triangle(51, 56)
    k, l = (a+b)/2, (b+c)/2
    x = meet(k, k+bisect(a-k, l-k), l, l+bisect(c-l, k-l))
    o = centre(k, x, l)
    assert math.isclose(angle(k-o, l-o), 124)
    verify(18905, angle(a-b, c-b))

    a, b, c = triangle(60, 52)
    o = centre(a, b, c)
    p = o + (b-o)*unit(74)
    assert math.isclose(angle(b-a, p-a), 37)
    d, e = foot(p, a, b), foot(p, b, c)
    verify(18906, acute(d-e, c-a))
    a, b, c = triangle(60, 82)
    o = centre(a, b, c)
    p = meet(b, b+1j*(b-o), c, c+1j*(c-o))
    i = meet(a, a+bisect(b-a, p-a), p, p+bisect(a-p, b-p))
    assert math.isclose(angle(a-i, p-i), 161)
    verify(18907, angle(a-b, c-b))

    a, b, c = triangle(66, 50)
    i = meet(a, a+bisect(b-a, c-a), b, b+bisect(a-b, c-b))
    d, e, f = foot(i, b, c), foot(i, c, a), foot(i, a, b)
    o, j = centre(a, e, f), centre(b, f, d)
    assert math.isclose(acute(o-f, j-f), 58)
    verify(18908, angle(e-d, f-d))
    a, b, c = 0, 1, unit(72)*math.sin(math.radians(28))/math.sin(math.radians(44))
    m = (b+c)/2
    assert math.isclose(angle(b, m), 28) and math.isclose(angle(m, c), 44)
    verify(18909, acute(1j*c+1j*b, bisect(b, c)))

    a, b, c = triangle(66, 60)
    d, e, f = foot(a, b, c), foot(b, c, a), foot(c, a, b)
    assert math.isclose(angle(e-d, f-d), 48) and math.isclose(angle(d-e, f-e), 60)
    verify(18910, angle(d-a, centre(a, b, c)-a))
    a, b, c = triangle(48, 58)
    i = meet(a, a+bisect(b-a, c-a), b, b+bisect(a-b, c-b))
    m, k = 2*foot(centre(a, b, c), a, i)-a, (b+i)/2
    assert math.isclose(angle(b-m, k-m), 37)
    verify(18911, angle(b-i, c-i))
    r = math.tan(math.radians(56))**2
    x, y = -2*math.sqrt(r), 0
    o1, o2 = x+1j*r, 1j
    p = o2+(o1-o2)/(r+1)
    assert math.isclose(angle(x-y, p-y), 56)
    verify(18912, acute(o1-o2, x-y))
    a, b, c = triangle(51, 71)
    x, y = c+(b-c)*unit(60), c+(a-c)*unit(-60)
    m, n, k = (b+x)/2, (a+y)/2, (a+b)/2
    verify(18913, acute(m-k, n-k))
