"""Independent, offline regression checks for the reviewed Rosatom records."""
from collections import Counter
from fractions import Fraction
from itertools import product
import json
from math import gcd, lcm
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
ROWS = json.loads((ROOT / "data/olymp_catalog/rosatom.json").read_text(encoding="utf-8"))
BY_ID = {row["uid"][:12]: row for row in ROWS}


def task(year, grade, variant, number):
    found = [row for row in ROWS
             if row["year"] == year and row["grade"] == str(grade)
             and row["round"] == "Заключительный этап"
             and row["num"] == f"{number} (вар. {variant})"]
    assert len(found) == 1, (year, grade, variant, number)
    return found[0]


def test_unique_task_numbers_and_uids():
    assert len(BY_ID) == len(ROWS)
    keys = [(r["year"], r["grade"], r["round"], r["day"], r.get("variant"), r["num"])
            for r in ROWS]
    assert len(set(keys)) == len(keys)
    for row in ROWS:
        assert re.fullmatch(r"[a-f0-9]{64}", row["uid"])
        if row["status"] == "AI_verified":
            assert row["answer"].strip() and row.get("check_note")
            assert row["solution"].startswith("Редакционное решение.")
            for key in ("answer", "solution"):
                value = row[key]
                assert value.count(r"\(") == value.count(r"\)")
                assert value.count(r"\[") == value.count(r"\]")
                assert value.count("{") == value.count("}")


def test_disputed_geometry_stays_out_of_practice():
    assert BY_ID["5aa47cbdee29"]["status"] == "needs_review"
    assert "8R^2" in BY_ID["5aa47cbdee29"]["solution"]
    assert BY_ID["afd85b7b85e6"]["status"] == "needs_review"
    assert "MBSN" in BY_ID["afd85b7b85e6"]["check_note"]


def test_verified_png_bindings():
    images = {
        "61ef6ede611a": "09edeebb5fc947e270b63f0a.png",
        "8b9430d01acd": "0d3b0e864ca6250025ab4b84.png",
        "19ee8efa1409": "142761c087013c86e769aaea.png",
        "dcfdcdc5e5c4": "16660e28ebaccde2da7b558b.png",
        "0aab4277e1fe": "2194941932eef31f1c5f3af4.png",
        "2c81034819ad": "25d9efc43c78bfc5848420ab.png",
        "65ce97903168": "28ab843bdbf631a39b0956cb.png",
        "0461a7ea6695": "2bab3e4d15bde624dea7eb7c.png",
        "a7e0fa747d8f": "2ea6929c82c36e380779ea4a.png",
        "705caea8e3af": "30ccc217738076f0aa5bab2f.png",
        "6c5dfdd43671": "31d643b079daeefe2ea3c874.png",
        "485d9d99cb8d": "37746f32608cd7e0e3ce0220.png",
        "a7f09ff1ce92": "384b4b919f56c1368dd609f9.png",
        "81a0a0029908": "3aabb123408465d598ec91ab.png",
        "98952ecf5b48": "3d4d35aa0e91bb202b1b87a6.png",
        "335084b00737": "09187de167781400c0492a3d.png",
        "37eb0e0a1dd9": "1794536563eeaa79983b20c1.png",
        "312f040d43be": "29fff72df125d8d91efc9195.png",
    }
    for uid, name in images.items():
        row = BY_ID[uid]
        assert row["statement_image"] == "v6/" + name
        assert row["solution"] and row["answer"]
        with (ROOT / "static/olymp_figures/v6" / name).open("rb") as png:
            assert png.read(8) == b"\x89PNG\r\n\x1a\n"


def test_final_2020_grade_11_sets():
    for label in ("к3в", "к4в"):
        for i in range(1, 5):
            for number in range(1, 7):
                row = task(2020, 11, f"{label}{i}", number)
                assert row["status"] == "AI_verified"
                assert re.search(r"18474177-tasks-math-11-final-20-21|"
                                 r"olymp\.mephi\.ru/.*/rosatom_2020-21_math_11_\d\.pdf#page=\d+$", row["source"])


def test_phone_suffixes_against_10000_pairs():
    sums = [a + b for a, b in product(range(10), repeat=2)]
    counts = Counter(abs(a - b) for a, b in product(sums, repeat=2))
    for variant, delta in enumerate((6, 5, 4, 3), start=1):
        answer = task(2020, 11, f"к3в{variant}", 4)["answer"]
        assert answer == rf"\(\frac{{{counts[delta]}}}{{10000}}\)"


def test_discrete_maxima_using_original_formula():
    params = [(5, 18, 9, 2), (7, 38, 6, 1), (9, 167, 12, 1), (11, 53, 5, 2)]
    for variant, (a, b, c, d) in enumerate(params, start=1):
        values = {n: Fraction((a*n - b)*gcd(n+c, n+d), lcm(n+c, n+d))
                  for n in range(1, 501)}
        best = max(values, key=values.get)
        assert values[best] == c - d
        assert sum(v == values[best] for v in values.values()) == 1
        assert 2*best + c + d == a*(c-d)
        assert best**2 == c*d + b*(c-d)
        answer = task(2020, 11, f"к3в{variant}", 3)["answer"]
        assert answer == rf"Максимум \({values[best]}\) при \(n={best}\)."


def test_equilateral_triangles_count_by_distance():
    # Coordinates (x, y*sqrt(3)). Count unordered pairs of neighbours of A
    # at the same squared distance as their mutual squared distance.
    for variant, (p, q, area, minimum) in enumerate(
            [(1, 1, 39, 1), (2, 3, 108, 36), (3, 2, 48, 12), (4, 1, 412, 16)], 1):
        points = {}
        for x in range(-48*p, 49*p, p):
            for y in range(-48*q, 49*q, q):
                squared = x*x + 3*y*y
                if 0 < squared <= 4*area:
                    points.setdefault(squared, []).append((x, y))

        def count(squared):
            pairs = product(points.get(squared, []), repeat=2)
            return sum((x-u)**2 + 3*(y-v)**2 == squared
                       for (x, y), (u, v) in pairs) // 2

        assert min(d for d in points if count(d)) == 4*minimum
        total = count(4*area)
        answer = task(2020, 11, f"к4в{variant}", 5)["answer"]
        factor = "" if minimum == 1 else str(minimum)
        assert answer == rf"\({factor}\sqrt3\), число треугольников — {total}."



def test_moscow_2019_swimming_times_and_boxes():
    for index, (first, second, seconds) in zip(
            (1, 3, 4), [(120, 180, 3600), (60, 80, 2700), (42, 90, 3600)]):
        # Reflect the runner's distance at every wall.
        candidates = set()
        for direction in (1, -1):
            step = 2 / (Fraction(1, first) + direction*Fraction(1, second))
            candidates.update(i*step for i in range(1 + seconds // step))

        def position(t, pace):
            phase = (t / pace) % 2
            return min(phase, 2-phase)

        assert all(position(t, first) == position(t, second) for t in candidates)
        assert task(2019, 11, f"Москва-{index}", 1)["answer"] == f"{len(candidates)} раз."

    for index, a, b, c, target in [(1, 3, 4, 5, 2880), (3, 3, 5, 7, 1260), (4, 4, 5, 6, 960)]:
        row = task(2019, 11, f"Москва-{index}", 3)
        x, y, z = (int(s) for s in re.findall(r"число (\d+)", row["answer"]))
        assert 2*(a*y + b*z) == 2*(a*x + c*z) == 2*(b*x + c*y) == target
        assert str(2*(a*b + b*c + c*a)) in row["text"]


def test_harmonic_sum_composite_exception():
    assert BY_ID["90d2e125a7ba"].get("status") == "needs_review"
    for p in (347, 547, 971, 2021):
        value = sum((Fraction(1, i) for i in range(1, p)), Fraction(0))
        assert (value.numerator % p == 0) == (p != 2021)


def test_minimum_with_two_distinct_integer_roots():
    row = BY_ID["9398c1d4aa2d"]
    values = []
    for a, b, c in product(range(-7, 8), repeat=3):
        if not a:
            continue
        roots = {x for x in (-7, -1, 1, 7) if a*x**3 + b*x*x + c*x + 7 == 0}
        if len(roots) == 2:
            values.append(a*a + b*b + c*c)
    assert row["answer"] == f"{min(values)}."


def test_signed_integer_and_fraction_answers():
    for v, p in enumerate((2, 3, 4), start=2):
        row = task(2020, 7, str(v), 2)
        assert row["text"].count(":") == 4
        num, den = re.findall(r"\d+", row["answer"])
        x = Fraction(int(num), int(den))
        t = (p+1)*x - p*(p+2)
        for _ in range(3):
            t = 1 + p/t
        assert p + p/t == x
    assert "081" in task(2020, 9, "3", 3)["answer"]
    assert Fraction(4, 37) == (1 + Fraction(81, 999))/10
    assert Fraction(4, 27) == (1 + Fraction(481, 999))/10
    assert task(2020, 10, "1", 1)["answer"].startswith("64 ")
    assert [(a, b) for a in range(1, 82) for b in range(1, 11)
            if a*a - b*b == 161] == [(15, 8)]



def test_archived_2010_work_keeps_provenance():
    rows = [r for r in ROWS if r["year"] == 2010]
    assert len(rows) >= 222
    for row in rows:
        assert row["answer"].strip() and row["solution"].strip()
        if "До сверки задания" in row.get("check_note", ""):
            assert row["status"] == "needs_review"
            assert row["solution"].startswith("Редакционное решение.")


def test_restored_full_variants():
    for index in (1, 3, 4):
        for number in range(1, 7):
            assert task(2019, 11, f"Москва-{index}", number)["status"] == "AI_verified"
    restored = [r for r in ROWS if r["year"] == 2023 and r["grade"] == "10"
                and r["round"] == "Отборочный этап" and "(вар. 1) [выезд]" in r["num"]]
    assert [r["num"].split()[0] for r in restored] == ["1", "2", "3", "4", "5"]
    assert all(r["status"] == "AI_verified" for r in restored)
    assert restored[1]["answer"] == "11 решений."
    assert task(2019, 11, "Москва-4", 2)["answer"] == r"\(a=-\pi/2+2\pi k,\ k\in\mathbb Z\)."


def test_recomputed_2022_trigonometric_answers():
    from math import cos, isclose, pi, sqrt

    for variant, c, arguments in [
        (1, 2, (sqrt(2 + sqrt(3))/4, sqrt(2 - sqrt(3))/4)),
        (2, 3, (-sqrt(2 + sqrt(3))/6, 1/(3*sqrt(2)))),
        (4, 5, (cos(pi/8)/5, cos(5*pi/8)/5, cos(11*pi/16)/5)),
    ]:
        row = task(2022, 10, str(variant), 4)
        assert row["status"] == "AI_verified"
        for x in arguments:
            y = sqrt(1 - (c*x)**2)
            right = {1: 4*sqrt(2)*x*y, 2: sqrt(2)*(18*x*x - 1),
                     4: 5*sqrt(2)*x*(100*x*x - 3)}[variant]
            assert isclose(abs(c*x - y), right, abs_tol=1e-12)
    assert r"11\pi/16" in row["answer"]
    assert task(2022, 7, "4", 4)["answer"] == str(sum(i*i for i in range(1, 2022)) % 10) + "."
    for variant in ("2", "4"):
        assert "девятки" in task(2022, 10, variant, 3)["answer"]
