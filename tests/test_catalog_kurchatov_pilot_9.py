"""Курчатов, 9 класс. Математические проверки без приложения, сети и БД."""
from collections import Counter
from fractions import Fraction as F
import hashlib
from itertools import permutations
import json
from math import comb, cos, isclose, lcm, prod, radians, sin
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
ALL = json.loads((ROOT / "data/olymp_catalog/kurchatov.json").read_bytes())
ROWS = [t for t in ALL if t["grade"] == "9"]
FINAL = "Заключительный этап"
QUAL = "Отборочный этап"
ITEMS = {(t["year"], t["round"], int(t["num"])): t for t in ROWS}
PROOF = json.loads((ROOT / "docs/CATALOG_KURCHATOV_PILOT_9.json").read_bytes())


def test_complete_and_sourced():
    assert len({t["uid"] for t in ALL}) == len(ALL)
    for year in range(2016, 2026):
        assert {k[2] for k in ITEMS if k[:2] == (year, FINAL)} == set(range(1, 6))
    for year in (2022, 2025):
        variant = [ITEMS[year, QUAL, i] for i in range(1, 7)]
        assert len({t["source"].split("#")[0] for t in variant}) == 1
        assert [int(t["source"].split("#page=")[-1]) for t in variant] == (
            [11, 11, 13, 14, 15, 16] if year == 2022 else [1, 2, 4, 6, 7, 8])
    assert len(PROOF) == 62
    for p in PROOF:
        t = ITEMS[p["year"], p["round"], int(p["num"])]
        assert p["uid"] == t["uid"] and t["status"] != "needs_review"
        assert t["source"].startswith("https://")
        assert all(t[field].strip() for field in ("answer", "solution", "text"))


def test_scans_and_diagrams():
    # Один общий текст опубликован под № 3 в трёх классах финала 2022 года.
    shared = {
        "8": "529379c4b2be4530e189810f5a7b0377f99fc93bb49c7b681cf4eae212385b45",
        "9": "0755fdd69226eeca8079885a9ce934f60b8c301c436bd55795b5f71777c1e3f0",
        "10": "72c4d539644ea709a40e34209eab24f18fa391d3118e529ebff2e29877f45276",
    }
    verified = [p for p in PROOF if p.get("image")]
    assert len(verified) == 10
    for p in verified:
        t = ITEMS[p["year"], p["round"], int(p["num"])]
        path = t["statement_image"]
        assert path == p["image"]
        owners = [r for r in ALL if r.get("statement_image") == path]
        expected = shared if t["uid"] == shared["9"] else {"9": t["uid"]}
        assert Counter((r["grade"], r["uid"]) for r in owners) == Counter(expected.items())
        assert all((r["year"], r["round"], r["num"], r["text"]) ==
                   (t["year"], t["round"], t["num"], t["text"]) for r in owners)
        png = ROOT / "static/olymp_figures" / path
        assert hashlib.sha256(png.read_bytes()).hexdigest() == p["image_sha256"]
    assert ITEMS[2017, FINAL, 1]["statement_image"].startswith("v6/31cc8fcb")
    assert ITEMS[2017, FINAL, 3]["statement_image"].startswith("v6/221c3359")
    assert ITEMS[2017, FINAL, 4]["statement_image"].startswith("v6/1a813803")
    assert ITEMS[2018, FINAL, 1]["statement_image"].startswith("v6/0120dcd0")
    assert ITEMS[2022, FINAL, 3]["statement_image"].startswith("v6/0d2fbe5c")
    assert "8 и 10" in ITEMS[2022, FINAL, 3]["check_note"]
    assert not ITEMS[2025, FINAL, 3]["fig_statement"]
    assert ITEMS[2025, FINAL, 3]["fig_solution"]


def test_printed_line_and_rejected_scan():
    t = ITEMS[2016, FINAL, 4]
    assert t["uid"].startswith("6a0a5137") and t["status"] == "editorial"
    assert "y=10-x" in t["text"] and "y=20-x" not in t["text"]
    assert not t.get("statement_image") and "190" in t["check_note"]
    for intercept, target in ((10, 95), (20, 190)):
        coords = []
        for angle in range(0, 180, 9):
            u, v = cos(radians(angle)), sin(radians(angle))
            if abs(u+v) < 1e-8:
                assert angle == 135
                continue
            coords.append(9 + u*(intercept-18)/(u+v))
        assert len(set(coords)) == 19
        assert isclose(sum(coords), target, abs_tol=1e-8)
    assert t["answer"] == "95."
    assert ITEMS[2020, FINAL, 4]["answer"] == "61."
    assert not ITEMS[2020, FINAL, 4].get("statement_image")


def test_2017_spiral_and_teams():
    x = y = steps = 0
    for turn in range(80):
        a, b = ((1, 0), (0, 1), (-1, 0), (0, -1))[turn % 4]
        distance = min(turn//2 + 1, 1557-steps)
        x += distance*a
        y += distance*b
        steps += distance
    assert (x, y) == (20, 17) and "(20,17)" in ITEMS[2017, FINAL, 1]["answer"]
    assert 14*2**3 == 7*(14+2)
    assert comb(17, 3) > 12*comb(8, 3)


def test_2018_uid_and_exact_identities():
    for num in range(1, 6):
        t = ITEMS[2018, FINAL, num]
        norm = re.sub(r"[^0-9a-zа-яё]", "", t["text"].lower())[:500]
        key = "|".join((t["olymp"], "2018", FINAL, "9", "", str(num), norm))
        assert hashlib.sha256(key.encode()).hexdigest() == t["uid"]
    assert len([k for k in range(4037) if k < 4036-k]) == 2018
    for k in (0, 1, 2016, 2017):
        a, b = 5**k, 5**(4036-k)
        assert ((b+a)//2)**2 - ((b-a)//2)**2 == 5**4036
    top = prod(k**4+4 for k in range(3, 2020, 4))
    bottom = prod(k**4+4 for k in range(1, 2018, 4))
    assert divmod(top, bottom) == (4080401, 0)
    assert ITEMS[2018, FINAL, 3]["answer"] == "4080401."


def test_2018_constructed_path():
    solution = ITEMS[2018, FINAL, 5]["solution"]
    body = solution.split(r"\begin{matrix}")[1].split(r"\end{matrix}")[0]
    values = list(map(int, re.findall(r"\d+", body)))
    assert sorted(values) == list(range(1, 65))
    locations = {n: divmod(i, 8) for i, n in enumerate(values)}
    for k in range(1, 64):
        (r, c), (y, x) = locations[k], locations[k+1]
        assert abs(r-y)+abs(c-x) == 1
    assert sum(values[::9]) == 26 + sum(range(52, 65, 2)) == 432


def test_2019_and_2020_arithmetic():
    assert 19801*20201 == 400000001
    assert sum(k for k in range(1, 40002) if 40001 % k == 0) == 45864
    assert ITEMS[2019, FINAL, 4]["answer"] == "45864."
    a, b, c = 2, 1, 4
    assert [(x*x+x*y+y*y)//7 for x, y in ((a, b), (b, c), (c, a))] == [1, 3, 4]
    assert (a+b+c)**2 == 7*7
    assert min((max(252-6*k, 84+8*k), k) for k in range(1, 28)) == (180, 12)


def test_2021_forbidden_sums_and_digits():
    path = [v for i in range(1, 1011) for v in (2022-i, i)] + [1011]
    assert sorted(path) == list(range(1, 2022))
    assert {a+b for a, b in zip(path, path[1:])} == {2021, 2022}
    assert len(path)-1 == sum(1 for n in range(1, 2022) for s in (2021, 2022)
                              if n < s-n <= 2021)
    # Count k independent vertices in a path of length 2k-1, 2k, 2k+1.
    # Split by whether its last vertex is used. Values at k=0 are all 1.
    a = b = c = 1
    for k in range(1, 1011):
        a, b, c = a, a+b, a+b+c
    assert c == 511566 == comb(1012, 2)
    assert ITEMS[2021, FINAL, 5]["answer"] == f"{c}."
    assert [n for n in range(10000, 25000)
            if all(int(y)-int(x) in (2, 4) for x, y in zip(str(n), str(4*n)))] == [14074]


def test_2022_qualifier_and_final():
    candidates = ("".join(perm) for perm in permutations("12345"))
    assert [s for s in candidates
            if sum(x == y for x, y in zip(s, "12345")) == 3
            and sum(x == y for x, y in zip(s, "45213")) == 2] == ["42315"]
    assert F(17+24, 2) == F(41, 2)
    assert [(a, b) for a in range(1, 18) for b in range(1, 18)
            if 2*a < b and a+18 > 2*b and a+b > 15] == [(5, 11)]
    assert F(-64+48-1, 8) == F(-17, 8)
    assert lcm(*range(1, 13)) == 27720
    n = lcm(*(x for x in range(1, 151) if x not in (127, 128)))
    assert [x for x in range(1, 151) if n % x] == [127, 128]


def test_2023_to_2025_numbers():
    assert [d for d in range(1, 231) if 230 % d == 0][:4] == [1, 2, 5, 10]
    assert 1+4+25+100+100 == 230
    assert 50*41//2 == 1025
    assert [n for n in range(2, 5000) if n**2 % int(n**0.5)**3 == 0
            and not int(n**0.5)**2 == n] == [2, 3, 8, 24]
    assert next(i+1 for i in range(1, 400) if 1000-3*(i-1) < 0) == 336
    times = {F(k, rate) for rate in (F(59), F(719, 12), F(11, 12))
             for k in range(540) if 1 <= F(k, rate) <= 9}
    assert len(times) == 961
    assert [n for n in range(10000, 100000) if n == 46*(n//10 % 1000)] == [12788]
    assert 4*2024+1 == 8097
