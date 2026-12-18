"""Independent checks for Kurchatov, final 2016, grade 10. Standard library only."""
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from math import cos, isclose, radians, sin
from pathlib import Path
import re


BASE = Path(__file__).resolve().parents[1]
TASKS = json.loads((BASE / "data/olymp_catalog/kurchatov.json").read_bytes())
FINAL = [t for t in TASKS if t["year"] == 2016 and t["grade"] == "10"
         and t["round"] == "Заключительный этап"]
EVIDENCE = json.loads((BASE / "docs/CATALOG_KURCHATOV_2016_G10.json").read_bytes())


def test_uid_variant_pages_and_images():
    assert [t["num"] for t in FINAL] == list("12345")
    assert len({t["uid"] for t in TASKS}) == len(TASKS)
    assert len(EVIDENCE) == 5
    for page, (t, evidence) in enumerate(zip(FINAL, EVIDENCE), 1):
        assert t["num"] == str(page) and t["day"] == 0
        assert t["source"].endswith("7122068-ans-math-10-final-15-6.pdf#page=" + str(page))
        assert t["solution"] and t["answer"] and "редакцион" in t["check_note"].lower()
        assert t["status"] == ("editorial" if page == 4 else "official_found")
        assert t["uid"] == evidence["uid"]
        raw = re.sub(r"[^0-9a-zа-яё]", "", t["text"].lower())[:500]
        key = "|".join((t["olymp"], "2016", t["round"], "10", "", t["num"], raw))
        assert sha256(key.encode()).hexdigest() == t["uid"]
        if "statement_image" in t:
            path = t["statement_image"]
            assert path == evidence["image"]
            assert sum(r.get("statement_image") == path for r in TASKS) == 1
            content = (BASE / "static/olymp_figures" / path).read_bytes()
            assert sha256(content).hexdigest() == evidence["png_sha256"]
    assert FINAL[0]["statement_image"].startswith("v6/164e6a67")
    assert FINAL[3]["statement_image"].startswith("v6/185b0a49")
    # The grade 8 scan (No. 3) does not impose the two multi-digit factors.
    assert "39078c6d" not in FINAL[1].get("statement_image", "")


def test_sign_and_multidigit_factors():
    a, b = Fraction(5, 11), Fraction(-10, 11)
    assert a > 0 > b and a.denominator > 1 and b.denominator > 1
    assert a**4 + a**5 == b**4 + b**5
    assert FINAL[0]["answer"] == "Нет."
    assert "больше одной цифры" in FINAL[1]["text"]
    for k in range(2, 45):
        factors = (252, int("000".join("8" * k)))
        assert all(n >= 10 and str(n) == str(n)[::-1] for n in factors)
        assert factors[0] * factors[1] == int("2016" * k)


def test_projection_identity_in_rational_coordinates():
    # Project onto complete lines. Squared distances keep all calculations exact.
    def foot(point, left, right):
        d = tuple(b-a for a, b in zip(left, right))
        dot = sum((x-a)*v for x, a, v in zip(point, left, d))
        t = Fraction(dot, sum(v*v for v in d))
        return tuple(a + t*v for a, v in zip(left, d))

    for a, b, c in (((0, 0), (6, 0), (2, 5)), ((0, 0), (5, 0), (-1, 4))):
        for weights in product((1, 2, 4), repeat=3):
            p = tuple(Fraction(sum(v[i]*w for v, w in zip((a, b, c), weights)),
                               sum(weights)) for i in range(2))

            def d2(q):
                return sum((x-y)**2 for x, y in zip(q, p))

            u, v, w = foot(p, b, c), foot(p, c, a), foot(p, a, b)
            r, s = foot(p, v, w), foot(p, w, u)
            assert d2(a)*d2(u)*d2(r) == d2(b)*d2(v)*d2(s) == d2(u)*d2(v)*d2(w)


def test_line_count_against_printed_key():
    t = FINAL[3]
    assert "867" in t["check_note"] and t["answer"] == "918."
    assert "101-x" in t["text"] and "10,9" in t["text"]
    abscissae = []
    for degrees in range(0, 180, 10):
        dx, dy = cos(radians(degrees)), sin(radians(degrees))
        assert abs(dx+dy) > 0.1
        # (10,9) + s (dx,dy) intersects x+y=101.
        abscissae.append(10 + dx*(101-10-9)/(dx+dy))
    assert len(set(abscissae)) == 18
    assert isclose(sum(abscissae), 918, abs_tol=1e-10)


def test_checkers_reduced_group_sizes_and_adjacency():
    # Any multiset reduced by merging the two smallest colors ends at two
    # or three groups. Exhaust all final size triples independently.
    white = [(i, j) for i in range(8) for j in range(8) if (i+j) % 2 == 0]
    black = [(i, j) for i in range(7, -1, -1) for j in range(8) if (i+j) % 2]
    for a in range(1, 33):
        for b in range(1, a+1):
            c = 64-a-b
            if not 0 <= c <= b:
                continue
            board = {p: 0 for p in white[:a]}
            board.update({p: 1 for p in black[:b]})
            assert 64-len(board) == c
            for i, j in product(range(8), repeat=2):
                for x, y in ((i+1, j), (i, j+1)):
                    if x < 8 and y < 8:
                        assert board.get((i, j), 2) != board.get((x, y), 2)
