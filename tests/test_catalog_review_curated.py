"""Regression tests for the manually checked catalog rows. No app or DB imports."""

from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from itertools import combinations, permutations, product
import json
from pathlib import Path
import re


CATALOG = Path(__file__).resolve().parents[1] / "data" / "olymp_catalog"


@lru_cache(maxsize=None)
def rows(slug):
    return json.loads((CATALOG / f"{slug}.json").read_bytes())


def find(slug, prefix):
    (task,) = (row for row in rows(slug) if row["uid"].startswith(prefix))
    return task


def check_verified(task):
    assert task["status"] == "official_found"
    assert not task.get("garbled")
    assert task["source"].startswith("https://")
    assert "редакционн" in task["check_note"].lower()
    for field in ("text", "answer", "solution"):
        value = task[field]
        assert value.strip() and value.strip() not in ("ч.т.д.", "См. рисунок.")
        assert not re.search(r"[\x00-\x08\x0b-\x1f\ue000-\uf8ff\ufffd]", value)
        assert value.count(r"\(") == value.count(r"\)")
        assert value.count(r"\[") == value.count(r"\]")
        assert value.count("{") == value.count("}")


def test_spbgu_2024_final_powers_and_both_grade_answers():
    from math import isqrt
    from services.olymp_solution_origin import source_link

    # For n < 0 the RHS is non-integral. For n >= 2 both squares must be
    # multiples of 49, but the RHS equals 77 modulo 49.
    residues = {x * x % 7 for x in range(7)}
    assert {(a, b) for a, b in product(residues, repeat=2) if (a+b) % 7 == 0} == {(0, 0)}
    assert 2023 % 7 == 0 and 77 % 49 != 0
    solutions = set()
    for n in (0, 1):
        target = 5 * 2023**n + 77
        bound = isqrt(target)
        for k in range(-bound, bound + 1):
            m = isqrt(target - k*k)
            if k*k + m*m == target:
                solutions.update(((k, m, n), (k, -m, n)))
    assert len(solutions) == 16
    for grade, prefix in [('10', '42472a3985'), ('11', 'bf2b8c9b62')]:
        task = find('spbgu', prefix)
        assert task['grade'] == grade and task['year'] == 2024
        assert r'\(k^2+m^2=5\cdot 2023^n+77\)' in task['text']
        assert source_link(task).endswith('443-sol-math-10-11-final-23-24.pdf#page=3')
        answers = re.findall(r'\(±(\d+), ±(\d+), ([01])\)', task['answer'])
        assert {(s*int(k), t*int(m), int(n)) for k, m, n in answers
                for s, t in product((-1, 1), repeat=2)} == solutions


def test_kurchatov_equations_sign_and_first_negative_term():
    task = find("kurchatov", "d4fd301c")
    assert r"\frac94,-1,\frac14,3" in task["answer"]
    assert r"ab+c+d=1,\\bc+d+a=5,\\cd+a+b=2,\\da+b+c=6" in task["text"]
    a, b, c, d = Fraction(9, 4), -1, Fraction(1, 4), 3
    assert (a*b+c+d, b*c+d+a, c*d+a+b, d*a+b+c) == (1, 5, 2, 6)
    term = next(k + 1 for k in range(1, 400) if 1000 - 3 * (k - 1) < 0)
    assert find("kurchatov", "0087580a")["answer"] == f"{term}."
    assert term == 336


def test_repaired_records_have_editorial_solutions_and_sources():
    checked = {
        "euler": "6955552b f21d8021 c260eab3 3252ccda 7e6f359b c31c5194 798d90fd",
        "spbgu": "c438c84f",
        "formula-unity": (
            "d8e92e26 42883db5 6c3e3782 8415f0fb 68b4b463 007baafd 3bcbbe1f "
            "1d162c81 ee0605eb 3e6d7c55 c34b27dd 836fec8a 122cc369 c96a9cf5"
        ),
        "vysshaya-proba": (
            "120715a0 34f7cd29 19eca80b 7affe0d6 eec5c910 f76aba9e "
            "746793a8 56ea60b1 06c17429 f08ae758 f02ca583 "
            "9ccc357c d6407fd1 7242c2f0"
        ),
        "phystech": "3a0190be ea53fe9c 339b0b89 c1778b7b",
        "lomonosov": "423bd74b d1ba7510",
    }
    for slug, prefixes in checked.items():
        for prefix in prefixes.split():
            check_verified(find(slug, prefix))
    hse = find("vysshaya-proba", "ed3ca152")
    assert hse["status"] == "editorial" and "начинаться с нуля" in hse["text"]
    assert "1050" in hse["answer"] and "1050" in hse["solution"]


def test_formula_2021_variants_and_statement_numbers():
    slug = "formula-unity"
    for grade, count in (("7", 7), ("8", 7), ("11", 7), ("10", 6)):
        stage = "Заключительный этап" if grade == "10" else "Отборочный этап"
        variant = [r for r in rows(slug)
                   if r["year"] == 2021 and r["grade"] == grade and r["round"] == stage]
        assert sorted(int(t["num"]) for t in variant) == list(range(1, count + 1))
    assert find(slug, "3e6d7c55")["num"] == "5"
    assert find(slug, "c96a9cf5")["num"] == "6"
    assert not find(slug, "6c3e3782")["fig_statement"]
    assert not find(slug, "ee0605eb")["fig_solution"]
    assert find(slug, "68b4b463")["answer"] == find(slug, "1d162c81")["answer"]
    assert find(slug, "07fd8eb9")["text"] == find(slug, "f5d2de85")["text"]
    assert find(slug, "07fd8eb9")["solution"] == find(slug, "f5d2de85")["solution"]


def test_new_rows_use_the_catalog_uid_convention():
    for slug, prefixes in {
        "phystech": "12fcde14 68afe523 d6480ed7 1bf17abb 032b5c5e 60367618 ade91d17",
        "lomonosov": "d8e4ac2d 9249bf4c addca4d2",
        "vysshaya-proba": "c5361f3e",
        "formula-unity": "4d2eb630 8b198c52 72894bd0 07fd8eb9 f5d2de85 443c1056 4b87749b",
    }.items():
        for prefix in prefixes.split():
            task = find(slug, prefix)
            check_verified(task)
            # Same convention as scripts/olymp_catalog_fix.py::_make_uid.
            norm = re.sub(r"[^0-9a-zа-яё]", "", task["text"].lower())[:500]
            key = "|".join([task["olymp"], str(task["year"]), task["round"],
                            task["grade"], task.get("variant") or "", task["num"], norm])
            assert task["uid"] == sha256(key.encode()).hexdigest()


def test_formula_firefighter_moves_in_the_solution():
    solution = find("formula-unity", "07fd8eb9")["solution"]
    moves = re.findall(r"^\d+\. (.+)$", solution, flags=re.MULTILINE)
    assert len(moves) == 8
    burning, protected = {(0, 0)}, set()
    for move in moves:
        frontier = {(x+dx, y+dy) for x, y in burning
                    for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1))} - burning - protected
        cells = {(int(x), int(y)) for x, y in re.findall(r"\((-?\d+),(-?\d+)\)", move)}
        assert len(cells) == 2 and cells <= frontier
        protected.update(cells)
        spread = frontier - protected
        burning.update(spread)
    assert not spread


def test_formula_dissection_boundaries_and_same_color_triangles():
    solution = find("formula-unity", "6c3e3782")["solution"]
    patterns = re.findall(r"P = (\d+) → ([A-H/]+)", solution)
    assert [int(p) for p, _ in patterns] == [8, 10, 14]
    for p, pattern in patterns:
        grid = pattern.split("/")
        assert len(grid) == 5 and all(len(row) == 5 for row in grid)
        for letter in set(pattern) - {"/"}:
            cells = {(i, j) for i, j in product(range(5), repeat=2) if grid[i][j] == letter}
            perimeter = sum((x+dx, y+dy) not in cells for x, y in cells
                            for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)))
            assert perimeter == int(p)
    # Count triples directly, independently of the rotations used in the proof.
    count = 0
    for color in (0, 1):
        points = [(x, y) for x, y in product(range(8), repeat=2) if (x+y) % 2 == color]
        for triple in combinations(points, 3):
            a, b, c = sorted((x-u)**2 + (y-v)**2 for (x, y), (u, v) in combinations(triple, 2))
            count += a == b and a + b == c
    assert count == int(find("formula-unity", "ee0605eb")["answer"].rstrip(".")) == 800


def test_hse_replaced_mismatched_prompts():
    slug = "vysshaya-proba"
    cards = ["56ea60b1", "d6407fd1", "f02ca583", "9ccc357c", "7242c2f0"]
    assert [find(slug, k)["num"] for k in cards] == ["5", "6", "4", "5", "6"]
    assert find(slug, "f02ca583")["answer"] == "12 точек."
    assert r"y=ax+b" in find(slug, "9ccc357c")["text"]
    assert "Саша в 7" in find(slug, "f08ae758")["text"]
    assert "math-9-final" in find(slug, "ed3ca152")["source"]
    assert "math-9-final" in find(slug, "120715a0")["source"]
    optimum = max(int(s[:i])*int(s[i:]) for p in permutations("2015")
                  for s in ("".join(p),) for i in range(1, 4))
    assert optimum == int(find(slug, "19eca80b")["answer"].rstrip(".")) == 1050
    for k, expected in ((77, 4), (2015, 13)):
        values = {(a + k*k//a - 2*k)//4 for a in range(1, k) if k*k % a == 0}
        assert len(values) == expected
        if k == 77:
            assert values == {4, 99, 175, 1444}
        else:
            assert {496, 1007**2} <= values


def test_euler_reciprocal_denominators():
    task = find("euler", "c260eab3")
    assert r"\frac1a+\frac1{a+k}=\frac1b" in task["text"]
    assert Fraction(1, 500500) + Fraction(1, 501501) == Fraction(1, 250500)

def test_phystech_ticket_5():
    x, y = Fraction(19, 4), Fraction(17, 8)
    task = find("phystech", "c1778b7b")
    assert r"\frac{19}{4},\frac{17}{8}" in task["answer"]
    assert x + 2*y == 9
    assert x + 3 - 2*y == Fraction(7, 2)
    assert x**2 + x + 2*y - 4*y**2 == Fraction(27, 2)
    for p in (Fraction(-1), Fraction(15, 8)):
        assert (2*p)**2 == (4*p + 5)*abs(p-3)
    assert find("phystech", "ea53fe9c")["text"].count("^4") == 4
    assert int(find("phystech", "339b0b89")["answer"].rstrip(".")) == 2*9**4

def test_phystech_ticket_5_keeps_ticket_6_separate():
    tasks = [t for t in rows("phystech") if t["year"] == 2016 and t["grade"] == "10"
             and t["round"] == "Заключительный этап" and t.get("variant") == "5"]
    assert sorted(t["num"] for t in tasks) == list("123456")
    for task in tasks:
        check_verified(task)
    by_number = {task["num"]: task for task in tasks}
    assert r"23+4\sqrt{15}" in by_number["5"]["answer"]
    assert r"\frac{35\sqrt{35}}9" in by_number["6"]["answer"]
    assert find("phystech", "358647ad")["uid"] not in {t["uid"] for t in tasks}


def test_lomonosov_grade_9_variant_and_bug_probability():
    slug = "lomonosov"
    tasks = [t for t in rows(slug) if t["year"] == 2025 and t["grade"] == "9"
             and t["round"] == "Заключительный этап"]
    assert sorted(t["num"] for t in tasks) == list("12345678")
    assert all("math-9-final-24-25" in t["source"] for t in tasks)
    assert "|x^2-x-2|" in find(slug, "161b52f5")["text"]
    assert r"4\sqrt3" in find(slug, "38587416")["answer"]
    # Opposite faces are numbered in adjacent pairs (0, 1), (2, 3), (4, 5).
    good = sum(all(i//2 != j//2 for i, j in enumerate(p)) for p in permutations(range(6)))
    assert Fraction(good, 4**6) == Fraction(5, 256)
    assert r"\frac5{256}" in next(t for t in tasks if t["num"] == "6")["answer"]


def test_hse_grade_9_year_2016_rules_and_numbers():
    tasks = [t for t in rows("vysshaya-proba") if t["year"] == 2016 and t["grade"] == "9"
             and t["round"] == "Заключительный этап"]
    assert sorted(t["num"] for t in tasks) == list("123456")
    for task in tasks:
        check_verified(task)
        assert "math-9-final-15-16" in task["source"]
    assert "в любую клетку" in find("vysshaya-proba", "c4a4cb46")["text"]
    assert "был богаче" in find("vysshaya-proba", "73f569f7")["text"]
    assert find("vysshaya-proba", "834c0218")["answer"] == "26, 27, 28 или 29 частей."


def test_math_festival_path_is_optimal():
    task = find("matprazdnik", "26bbdd31")
    digits = "184639572"

    def best(i, seen, value):
        value = 10*value + int(digits[i])
        seen = seen | {i}
        return max([value] + [
            best(j, seen, value) for j in range(9)
            if j not in seen and abs(i//3 - j//3) + abs(i%3 - j%3) == 1
        ])

    assert max(best(i, set(), 0) for i in range(9)) == int(task["answer"].rstrip(".")) == 573618492


def test_kurchatov_every_neighbor_not_just_fixed_dominoes():
    task = find("kurchatov", "55a958f6")
    assert "32-a" in task["solution"]
    assert "32-b" in task["solution"]
    assert "confidence" not in task["solution"]
    black = [(i, j) for i, j in product(range(8), repeat=2) if (i+j) % 2 == 0]
    white = [(i, j) for i, j in product(range(8), repeat=2) if (i+j) % 2 == 1]
    for a, b in product(range(33), repeat=2):
        c = 64 - a - b
        if not (a >= b >= c >= 0):
            continue
        board = {p: 0 for p in black}
        board.update({p: 1 for p in white})
        for cell in black[:32-a] + list(reversed(white))[:32-b]:
            board[cell] = 2
        assert [list(board.values()).count(i) for i in range(3)] == [a, b, c]
        for (x, y), color in board.items():
            assert board.get((x+1, y)) != color
            assert board.get((x, y+1)) != color


def test_kurchatov_route_and_spiral():
    task = find("kurchatov", "d16c4667")
    assert task["fig_statement"] and not task["fig_solution"]
    assert "P_{1557}" in task["text"]
    x, y = 0, 0
    directions = ((1, 0), (0, 1), (-1, 0), (0, -1))
    steps = 1557
    for i in range(100):
        dx, dy = directions[i % 4]
        length = min(i//2 + 1, steps)
        x, y = x + dx * length, y + dy * length
        steps -= length
        if not steps:
            break
    assert (x, y) == (20, 17)
    assert f"({x},{y})" in task["answer"]
    optimum = min((max(252 - 6*k, 84 + 8*k), k) for k in range(1, 28))
    assert optimum == (180, 12)
    assert "12-го" in find("kurchatov", "a3da9a74")["answer"]

def test_phystech_parallel_tickets_are_disjoint_and_complete():
    group = [t for t in rows("phystech") if t["year"] == 2016 and t["grade"] == "10"
             and t["round"] == "Заключительный этап"]
    assert {t.get("variant") for t in group} == {"5", "6"}
    assert len({t["source"].split("#")[0] for t in group}) == 1
    assert len({t["uid"] for t in group}) == len(group) == 12
    for ticket, pages in (("5", {"1", "2"}), ("6", {"4", "5"})):
        records = [t for t in group if t["variant"] == ticket]
        assert sorted(t["num"] for t in records) == list("123456")
        assert {t["source"].split("#page=")[1] for t in records} == pages
    assert find("phystech", "358647ad")["variant"] == "6"
    for task in group:
        if task["variant"] == "6":
            check_verified(task)
    by_number = {t["num"]: t for t in group if t["variant"] == "6"}
    assert int(by_number["3"]["answer"].rstrip(".")) == 5 * 9**3
    for x, y, u in ((-24, 72, 12), (Fraction(-4, 3), 12, 4)):
        assert y - 3*x == u**2
        assert y + u + 3*x == 12
        assert y**2 + y - 3*x - 9*x**2 == 144


def test_phystech_service_rejects_mixed_tickets(monkeypatch):
    from services import real_probnik

    group = [t for t in rows("phystech") if t["year"] == 2016 and t["grade"] == "10"
             and t["round"] == "Заключительный этап"]
    monkeypatch.setattr(real_probnik, "_load_catalog", lambda slug: group)
    variants = real_probnik.ordered_variants("phystech", 10)
    assert len(variants) == 2
    assert {v["label"] for v in variants} == {"билет 5", "билет 6"}
    for variant in variants:
        assert len({task["variant"] for task in variant["tasks"]}) == 1
        assert sorted(task["num"] for task in variant["tasks"]) == list("123456")
    assert not real_probnik.usable_variant(
        "phystech", 2016, "Заключительный этап", 10,
        [dict(task, status="official_found") for task in group],
    )


def test_phystech_editorial_pairs_do_not_bypass_owner_review():
    task = find("phystech", "642d9e1b")
    assert task["source"].endswith("#page=1") and task["variant"] == "1"
    assert task["qa"] and task["status"] == "needs_review"
    for x, y in ((1, 1), (Fraction(-2, 3), 1), (Fraction(-1, 3), 2), (Fraction(-1, 3), -3)):
        assert 3*x - y - 3*x*y == -1
        assert 9*x*x*y*y + 9*x*x + y*y - 6*x*y == 13


def test_lomonosov_grade_eleven_formulas_and_enumeration():
    from math import cos, isclose, pi, sqrt

    ts = [t for t in rows("lomonosov") if t["year"] == 2025 and t["grade"] == "11"
          and t["round"] == "Заключительный этап"]
    assert sorted(t["num"] for t in ts) == list("12345678")
    for task in ts:
        check_verified(task)
    by_number = {t["num"]: t for t in ts}
    assert r"\left(\sqrt{-(x-2)}\right)^2" in by_number["1"]["text"]
    assert r"\sqrt{3+\sqrt8}-\sqrt{3-\sqrt8}" in by_number["1"]["text"]
    for i in range(-10, 21):
        x = i / 10
        lhs = sqrt(4*x*x - 12*x + 9) + sqrt(x*x - 6*x + 9) + (2-x)
        assert isclose(lhs, 2) == (1.5 <= x <= 2)
    assert r"\sin(2^x)" in by_number["2"]["text"]
    assert r"(x+a_i)(x^2+b_i x+c_i)" in by_number["5"]["text"]
    roots = {Fraction(i, denominator) for denominator in (3, 5)
             for i in range(1, 9) if 0.3 <= i/denominator <= 1.6 and (denominator == 3 or i % 2 == 0)}
    assert len(roots) == 8
    for root in roots:
        a, b, c = (cos(pi*float(root)*k) for k in (1, 2, 4))
        assert isclose(a**3 + b**3 - c**3, (a+b-c)**3, abs_tol=1e-12)
    assert len({tuple(sorted((b-a, c-b, 30+a-c)))
                for a, b, c in combinations(range(30), 3)
                if max(b-a, c-b, 30+a-c) < 15}) == int(by_number["8"]["answer"].rstrip(".")) == 19


def test_kurchatov_2022_grade_eleven_has_the_function_problem():
    ts = [t for t in rows("kurchatov") if t["year"] == 2022 and t["grade"] == "11"
          and t["round"] == "Заключительный этап"]
    assert sorted(t["num"] for t in ts) == list("123456")
    assert len({t["uid"] for t in ts}) == 6
    for task in ts:
        assert task["source"].endswith("389-sol-math-11-final-21-22.pdf#page=" + task["num"])
        assert "редакционное решение" in task["check_note"]
    geometry = find("kurchatov", "fcf7f07c")
    assert "DE=MP" in geometry["text"] and "BC=2BP" in geometry["text"]
    assert "DP = PE" not in geometry["text"]
    sixth = next(t for t in ts if t["num"] == "6")
    check_verified(sixth)
    assert r"|x-y|^2\le |f(x)-f(y)|\le |x-y|" in sixth["text"]
    assert "f(x)=-x+c" in sixth["answer"]
