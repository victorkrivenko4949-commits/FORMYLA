"""Shared qualifier evidence and independent mathematical checks for the senior grades."""
from collections import Counter
import itertools
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily, real_probnik as real
from services.daily_archive import _review
from services.daily_math_normalize import normalize_math_full
from services.practice_strategy import stage_for

ROOT = Path(__file__).resolve().parents[1]
DOC = "https://old.olimpiadakurchatov.ru/upload/files/2025/math_10-11_2025_0.pdf"


def qualifier(grade, year):
    item, = [v for v in daily.practice_variants("kurchatov", grade)
             if v["year"] == year and stage_for(v["label"]) == "qualifying"]
    assert item["code"].endswith("-g%d" % grade)
    tasks = item["variant"]["tasks"]
    assert sorted(t["num"] for t in tasks) == list("123456")
    assert all(t["grade"] == str(grade) and _review(t) for t in tasks)
    return tasks


@pytest.mark.parametrize("year", [2022, 2024, 2025])
def test_shared_senior_qualifiers_require_grade_and_source(year):
    ten, eleven = qualifier(10, year), qualifier(11, year)
    assert [t["uid"] for t in ten] == [t["uid"] for t in eleven]
    assert all(t["uid"] in daily._reviewed_by_uid("kurchatov", 11) for t in eleven)
    for lower in (8, 9):
        assert {t["uid"] for t in eleven}.isdisjoint(daily._reviewed_by_uid("kurchatov", lower))
    for bad in (ten[:-1], [*ten[:-1], ten[0]], [*ten[:-1], dict(ten[-1], source="unrelated.pdf")]):
        group = {10: bad}
        real._include_shared_papers("kurchatov", {(year, "Отборочный этап", ""): group})
        assert 11 not in group
    existing = {10: ten, 11: [{"uid": "own"}]}
    real._include_shared_papers("kurchatov", {(year, "Отборочный этап", ""): existing})
    assert existing[11] == [{"uid": "own"}]


@pytest.fixture(scope="module")
def paper():
    tasks = sorted(qualifier(10, 2025), key=lambda t: int(t["num"]))
    for t, page in zip(tasks, (1, 2, 4, 5, 6, 7)):
        assert t["source"] == f"{DOC}#page={page}"
        assert _review(t)["origin"] == "Редакционный разбор"
        assert not t.get("fig_statement")
    return tasks


def test_senior_2025_answers_and_bounds(paper):
    answers = [int(t["answer"]) for t in paper]
    distances = [(9000+100*t)*(120-t) for t in range(121)]
    assert distances.count(max(distances)) == 1
    assert distances.index(max(distances)) + 1 == answers[0]
    # The centre of a six-armed cross separates arms smaller than the threshold.
    n = 2025
    assert "не менее" in paper[1]["text"]
    assert answers[1] == 1 + 6*(n-1)
    assert answers[1] + 1 - (1 + 5*(n-1)) == n
    counts = [0]*1681
    for d in range(1, len(counts)):
        for k in range(d, len(counts), d):
            counts[k] += 2
    assert next(k for k, count in enumerate(counts) if count >= 75) == answers[2]
    masses = [1, 2, 3]
    for _ in range(7):
        masses.append(next(m for m in range(masses[-1]+1, 100)
                           if m+masses[0] > masses[-2]+masses[-1]))
    assert masses[-1] == answers[3]
    for a, b, c, d in itertools.combinations(masses, 4):
        assert d+a > b+c


def test_section_attains_minimum_and_figure_is_in_review_only(paper):
    # Place B at zero and use Cartesian coordinates on the base.
    a, b, c = 3, 0, complex(1.5, 1.5*math.sqrt(3))
    o = (a+b+c)/3
    t = (3+math.sqrt(33))/2
    m = (t-math.sqrt(t*t-4*t))/2
    k = (t-m)*c/3
    assert 0 < m < 3 and 0 < abs(k) < 3
    assert math.isclose(abs(m-k)**2, 6)
    assert math.isclose(abs(o-m)+abs(o-k), abs(m-k))
    height = math.sqrt(9-abs(o-a)**2)
    assert math.isclose(math.hypot(abs(o-m), height), abs(c-m))
    assert math.isclose(math.hypot(abs(o-k), height), abs(a-k))
    assert math.isclose(height*abs(m-k)/2, int(paper[4]["answer"]))
    for t in paper[4:]:
        url, = _review(t)["figures"]
        assert (ROOT / url.lstrip("/")).is_file()
        for grade in (10, 11):
            _, card = daily._reviewed_by_uid("kurchatov", grade)[t["uid"]]
            assert not card.get("diagram") and not card.get("image")
            assert not set(card) & {"answer", "solution", "figures"}


def test_robot_actual_diagram_is_simple_and_maximal(paper):
    url, = _review(paper[5])["figures"]
    root = ET.parse(ROOT / url.lstrip("/"))
    polygons = root.findall("{http://www.w3.org/2000/svg}polygon")
    assert len(polygons) == 2 and polygons[0].get("points") == polygons[1].get("points")
    vertices = [complex(*map(float, s.split(","))) for s in polygons[0].get("points").split()]
    points = [(z-(92+44j))/16 for z in vertices]
    assert len(points) == 40
    segments = list(zip(points, points[1:]+points[:1]))
    directions, steps = [], set()
    for a, b in segments:
        unit = (b-a)/abs(b-a)
        assert unit in (1, -1, 1j, -1j) and abs(b-a).is_integer()
        directions.append(unit)
        for i in range(int(abs(b-a))):
            assert a+i*unit not in steps
            steps.add(a+i*unit)
    assert len(steps) == 80
    assert all(u/v in (1j, -1j) for u, v in zip(directions, directions[1:]+directions[:1]))
    area = abs(sum((a.conjugate()*b).imag for a,b in segments))/2
    assert area == int(paper[5]["answer"])
    # Count the cheapest possible distances to the top or bottom among
    # marked vertical steps, for every split of the 80 unit movements.
    bounds = []
    for b in range(1, 40):
        for h in range(1, b+1):
            marked = max(0, 20-2*(b-h))
            if marked > 2*h:
                continue
            costs = sorted(min(y, h-y) for y in [*range(h), *range(1, h+1)])
            bounds.append((40-b)*h - sum(costs[:marked]))
    assert max(bounds) == area


def test_independent_checks_for_old_proof_repairs():
    rows = {i: json.loads(line) for i, line in enumerate(
        (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines(), 1)
        if i in (11895, 11913, 13638, 16196, 16032)}
    assert str(min(math.lcm(a, 2026-a) for a in range(1, 2026))) in rows[11895]["correct_answer"]
    value = math.comb(2026, 1013)
    assert value % 256 == 0 and value % 512 != 0
    assert str(value).endswith("000") and not str(value).endswith("0000")
    assert int(rows[11913]["correct_answer"]) == 3
    # Derive the bound from the actual matching printed in the explanation.
    import re
    targets = [(int(x), int(y)) for x,y in re.findall(r"\((\d),(\d)\)", rows[13638]["solution"])]
    pairs = list(zip(itertools.product([2,4], range(1,10)), targets))
    pairs = [((x,y), z) for (y,x),z in pairs]
    pairs += [((10-x,10-y),(10-u,10-v)) for (x,y),(u,v) in pairs]
    assert len({point for pair in pairs for point in pair}) == 72
    assert all(sorted((abs(x-u),abs(y-v))) == [1,3] for (x,y),(u,v) in pairs)
    assert "45" in rows[13638]["correct_answer"] and 81-len(pairs) == 9*5
    def count(k, taken):
        if k == 21:
            return 1
        total = count(k+1, taken)
        if k-1 not in taken and 21-k not in taken:
            total += count(k+1, taken | {k})
        return total
    assert count(1, set()) == int(rows[16196]["correct_answer"])
    cells = list(itertools.product(range(5), repeat=2))
    destinations = [(x, y+1 if y%2 else y-1) if x == 0 and y else
                    (x+1 if x == 0 or x%2 else x-1, y) for x,y in cells]
    assert all(abs(a-c)+abs(b-d) == 1 for (a,b),(c,d) in zip(cells, destinations))
    assert len(set(cells)-set(destinations)) == int(rows[16032]["correct_answer"]) == 1


def test_reflections_match_vertices_and_euclidean_distance():
    import re
    from services.daily_bank_keys import assignment_keys, statement_key
    from services.daily_bank_source import _proof_corrections

    def reflect(point, line):
        x, y = point
        if line.startswith("x="):
            return 2*int(line[2:])-x, y
        assert line.startswith('y=')
        value = line[2:]
        if 'x' not in value:
            return x, 2*int(value)-y
        sign, offset = value.split('x')
        assert sign in ('', '-')
        k = -1 if sign == '-' else 1
        b = int(offset or 0)
        return k*(y-b), k*x+b

    import hashlib
    rows, changed = Counter(), Counter()
    for row in map(json.loads, (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()):
        text = row["task_text"]
        assert "относительно прямых прямой" not in text
        if not text.startswith("Точку $M(") or "последовательно отразили относительно прямой" not in text:
            continue
        grade = row["grade"]
        rows[grade] += 1
        coords, *axes = re.findall(r"\$([^$]+)\$", text)[:4]
        origin = tuple(map(int, re.findall(r"-?\d+", coords)))
        point = origin
        vertices = [point]
        for line in axes:
            point = reflect(point, line)
            vertices.append(point)
            assert "(%d;%d)" % point in row["solution"]
        x, y, d = re.fullmatch(r"\$\((-?\d+);(-?\d+)\)\$, расстояние \$([^$]+)\$\.", row["correct_answer"]).groups()
        assert point == (int(x), int(y))
        radical = re.fullmatch(r"(\d*)\\sqrt\{(\d+)\}", d)
        squared = int(radical[1] or "1")**2*int(radical[2]) if radical else int(d)**2
        assert squared == sum((a-b)**2 for a, b in zip(point, origin))
        svg = ET.parse(ROOT / row["figure_svg_path"].lstrip("/"))
        labels = ["".join(el.itertext()).replace("−", "-").replace(" ", "")
                  for el in svg.findall("{http://www.w3.org/2000/svg}text")]
        # Older diagrams sometimes also label the origin or perpendicular feet.
        allowed = set(vertices) | {(0, 0)}
        for (u, v), (w, z) in zip(vertices, vertices[1:]):
            allowed.add(((u+w)/2, (v+z)/2))
        for label in labels:
            for u, v in re.findall(r"\((-?\d+)[,;](-?\d+)\)", label):
                assert (int(u), int(v)) in allowed, row["figure_svg_path"]
            measure = re.search(r"(?:M[₃3]?\|?|d)=(\d+)(?:√(\d+))?$", label)
            if measure:
                assert int(measure[1])**2 * int(measure[2] or 1) == squared
        old = text.replace("относительно прямой", "относительно прямых прямой")
        assert assignment_keys(old) == assignment_keys(text)
        record = _proof_corrections()[hashlib.sha256(statement_key(old).encode()).hexdigest()]
        if "previous_answer" in record:
            assert record["previous_answer"] != row["correct_answer"] == record["answer"]
            changed[grade] += 1
    assert rows == {9: 35, 10: 33, 11: 35}
    assert changed == {9: 11, 10: 11, 11: 7}


@pytest.mark.parametrize("slug,grade,topics", [
    ("kurchatov", 8, [17, 16, 7, 12, 3, 10, 2]),
    ("kurchatov", 9, [7, 5, 18, 2, 12, 16, 1]),
    ("kurchatov", 10, [7, 2, 14, 16, 17, 4, 5]),
    ("kurchatov", 11, [7, 20, 6, 12, 1, 11, 15]),
    ("rosatom", 10, [7, 6, 17, 2, 16, 1, 10]),
])
@pytest.mark.parametrize("stage", ["qualifying", "final"])
def test_repeat_lessons_and_stage(monkeypatch, slug, grade, topics, stage):
    from datetime import date, timedelta
    from services.practice_mix import adapt_practice
    from services.theme_registry import theme_title

    monkeypatch.setattr(bank, "_from_main_bank", lambda *a, **k: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    ctx = dict(status="applied", slug=slug, grade=grade,
               practice_examples=1, preferred_round=stage)
    for uid in (1, 12, 21, 86):
        history, archive = set(), {}
        for step, day in enumerate((1, 3, 5, 10, 12, 15, 17, 19, 24, 26, 29, 31)):
            topic = theme_title(f"G{grade}_T{topics[step % 7]:02d}")
            opts = dict(grade=grade, topic=topic, user_id=uid, level=2,
                        olympiad_slug=slug, day_seed=day)
            size = 5 if step < 7 else 10
            tasks = bank.get_tasks(**opts, use_plan_grade=True, count=size,
                                   preferred_round=stage, exclude_texts=history)
            if stage == "final":
                tasks = adapt_practice(tasks, dict(challenge_count=2 if day < 21 else 1,
                                                   preferred_round=stage),
                                       exclude_texts=history, **opts)
            assert len(tasks) == size and all(t["grade"] == grade and t["topic"] == topic for t in tasks)
            texts = {t["task_text"] for t in tasks}
            assert len(texts) == size and texts.isdisjoint(history)
            history.update(texts)
            items = [dict(id=i, topic=topic, text=normalize_math_full(t["task_text"]))
                     for i,t in enumerate(tasks, 1)]
            recent = {key for key, issued in archive.items() if day - issued <= 7}
            card = daily._pick_archive(ctx, items, date(2026, 12, 20)+timedelta(days=day), recent)
            assert card and card.get("skill") and stage_for(card["label"]) == stage, (uid, day, topic)
            assert card["practice_id"] in range(1, size+1)
            assert not {"solution", "answer", "source"}.intersection(card)
            ident = daily._exercise_id(card)
            assert ident not in recent
            archive[ident] = day
        assert len(history) == 85
