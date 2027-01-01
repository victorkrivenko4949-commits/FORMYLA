"""Проверки по неизменным UID и содержимому самих файлов, без приложения и БД."""
import json
from hashlib import sha256
from pathlib import Path
import struct
import re


BASE = Path(__file__).resolve().parents[1]
META = json.loads((BASE / "docs" / "CATALOG_V6_KRFINISH.json").read_bytes())
TASKS = {
    row["uid"]: row
    for slug in {item["slug"] for item in META}
    for row in json.loads((BASE / "data" / "olymp_catalog" / (slug + ".json")).read_bytes())
}


def card(short):
    row, = (r for u, r in TASKS.items() if u.startswith(short))
    return row


def test_catalog_media_integrity():
    assert len({m["uid"] for m in META}) == len(META)
    for item in META:
        row = TASKS[item["uid"]]
        assert (row["year"], row["grade"], row["num"], row["round"]) == (
            item["year"], item["grade"], item["number"], item["stage"]
        )
        assert row["answer"].strip() and row["solution"].strip() and row["status"] != "needs_review"
        assert sha256(row["text"].encode()).hexdigest() == item["text_sha256"]
        assert not re.search(r"(?:^|[\s.])(?:Решение|Ответ)\s*[.:]", row["text"])
        if "file" not in item:
            continue
        assert row["statement_image"] == item["file"]
        assert re.fullmatch(r"v6/[0-9a-f]{24}\.png", item["file"])
        raw = (BASE / "static" / "olymp_figures" / item["file"]).read_bytes()
        assert sha256(raw).hexdigest() == item["png_sha256"]
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert list(struct.unpack(">II", raw[16:24])) == item["size"]
        for uid in item.get("shared_with", []):
            twin = TASKS[uid]
            assert twin["statement_image"] == item["file"]
            assert (twin["olymp"], twin["year"], twin["round"], twin["num"]) == (
                row["olymp"], row["year"], row["round"], row["num"]
            )


def final(year, number):
    row, = (r for r in TASKS.values() if (
        r["grade"] == "11" and r["year"] == year and r["round"] == "Заключительный этап"
        and r["num"] == str(number)
    ))
    return row


def test_all_eleven_finals_have_six_distinct_competition_questions():
    rows = [r for r in TASKS.values() if r["grade"] == "11" and r["round"] == "Заключительный этап"
            and 2015 <= r["year"] <= 2025]
    assert len(rows) == 66
    assert len({r["text"] for r in rows}) == 66
    for y in range(2015, 2026):
        assert sorted(r["num"] for r in rows if r["year"] == y) == list("123456")
        for number in range(1, 7):
            r = final(y, number)
            assert r["day"] == 0 and r["status"] != "needs_review"
            assert r["text"].strip() and r["solution"].strip()
            assert r["text"].count(r"\(") == r["text"].count(r"\)")
            assert r["text"].count(r"\[") == r["text"].count(r"\]")


def test_restored_questions_have_attribution_and_consistent_math():
    assert len(META) == 18
    assert {(m["year"], m["number"]) for m in META if m["before_sha256"] is None} == {
        (2019, "6"), (2023, "6"), *((2024, str(i)) for i in range(1, 7))
    }
    for m in META:
        row = TASKS[m["uid"]]
        assert row["source"] == m["source"]
        assert "#page=" in row["source"] and "Редакционное решение" in row["check_note"]
        assert not re.search(r"Критерии|Заключительный этап|Олимпиада школьников", row["solution"])
        for key in ("text", "answer", "solution"):
            s = row[key]
            assert s.count(r"\(") == s.count(r"\)")
            assert s.count(r"\[") == s.count(r"\]")
            assert s.count("{") == s.count("}")
        assert sha256(row["solution"].encode()).hexdigest() == m["solution_sha256"]


def test_2019_votes_and_divisibility():
    assert final(2019, 1)["answer"] == "55%."
    assert 45 * 60 == 27 * 100 and 60 // 4 + 40 == 55
    assert final(2019, 2)["answer"] == r"\((1,1)\) и \((2,2^{2019})\)."
    for m, n in [(1, 1), (2, 2**2019)]:
        assert (m**2019 + n) % (m*n) == 0
    assert (2**2019 + 22019) % (2 * 22019) != 0


def test_2019_cyclic_windows_and_reciprocals():
    from fractions import Fraction as F
    a = [53 * (i+1) // 100 - 53 * i // 100 for i in range(100)]
    assert sum(a) == 53 and set(a) == {0, 1}
    assert {sum((a+a)[i:i+67]) for i in range(100)} == {35, 36}
    assert final(2019, 3)["answer"] == "35 или 36."
    assert final(2019, 4)["text"].count(r"\frac{1}") == 3
    for y in [F(1, 10), F(5), F(5, 2), F(1)]:
        def value(x):
            return 1/(1+x+x*x) + 1/(1+y+y*y) + 1/(1+x+y)
        assert value(2/y) < value(1/y) == 1 < value(1/(2*y))


def test_2019_equal_products_and_developed_faces():
    from itertools import combinations_with_replacement
    for t in range(1, 30):
        nums = list(range(t*t, (t+1)**2 + 1))
        products = {a*b for a, b in combinations_with_replacement(nums, 2)}
        assert len(products) + 1 == len(nums)*(len(nums)+1)//2
    assert 4040*4041//2 - 1 == int(final(2019, 5)["answer"].rstrip("."))
    row = final(2019, 6)
    assert row["statement_image"] == "v6/3418800db3bf78460b9ab361.png"
    assert re.findall(r"\\angle ([A-D]{3})", row["text"]) == [
        "BAC", "BDC", "ABD", "ACD", "BAD", "BCD", "ABC", "ADC"
    ]
    # A rotation of the same point about two centres gives a scaled difference.
    from cmath import exp
    for rotation in (exp(.2j), exp(2.5j), exp(-1.7j)):
        u, v, x = 4+2j, -1+3j, 1-5j
        a, b = u + rotation*(x-u), v + rotation*(x-v)
        assert abs(abs(a-b) - abs(1-rotation)*abs(u-v)) < 1e-10


def test_2023_factorials_intervals_polynomials_and_secants():
    from itertools import combinations
    from math import prod, factorial
    m = factorial(200)
    assert all(2*m*m % (m*(i+j)) == 0 for i, j in combinations(range(1, 101), 2))
    intervals = list(combinations(range(6), 2))
    for group in combinations(intervals, 3):
        if len(set(sum(group, ()))) < 6:
            continue
        marked = set()
        for a, b in sorted(group, key=lambda x: x[1]):
            if sum(a <= p <= b for p in marked) % 2 == 0:
                marked.add(b)
        assert all(sum(a <= p <= b for p in marked) % 2 for a, b in group)
    roots = set()
    for x in range(-10, 11):
        p = prod((x-i)**2 for i in range(1, 6))
        q = x**10 + 1
        assert p*q >= abs(p)
        if p*q == 0:
            roots.add(x)
    assert len(roots) == int(final(2023, 3)["answer"].rstrip("."))
    from math import sqrt, sin, radians
    assert abs(2*sin(radians(60))/sqrt(6) - sin(radians(45))) < 1e-12
    assert "75" in final(2023, 4)["answer"]


def test_2023_gcd_order_by_independent_exhaustion():
    # gcd(start+i, start+j) depends only on start modulo lcm(1,...,n-1).
    from math import gcd, lcm

    def exists(n):
        def extend(i, remaining, taken):
            if not remaining:
                return True
            return any(d not in taken and extend(j, remaining-{j}, taken|{d})
                       for j in remaining for d in [gcd(i, j)])
        for start in range(1, 1+lcm(*range(1, n))):
            numbers = set(range(start, start+n))
            if any(sum(x % d == 0 for x in numbers) < 2 for d in range(1, n)):
                continue
            if any(extend(i, numbers-{i}, set()) for i in numbers):
                return True
        return False

    assert exists(5)
    assert not any(exists(n) for n in range(6, 10))
    for n in range(7, 1000):
        m = 2*((n-1)//2)
        assert m-2 > (n-1)/2
        d, = (k//2 for k in (m, m-2) if k % 4 == 2)
        p = m-2*d
        assert d >= 3 and p-d < 0 and m+d > n-1
    assert final(2023, 5)["answer"] == "5."


def test_2023_repeated_colors():
    n = 101
    def color(i, j):
        return (i if j % 2 == 0 else None, j)
    assert all(len({color(a, b) for a in (i, i+1) for b in (j, j+1)}) == 3
               for i in range(n-1) for j in range(n-1))
    used = len({color(i, j) for i in range(n) for j in range(n)})
    assert 2*(n*n-used) == (n-1)**2
    assert final(2023, 6)["answer"] == f"{used}."


def test_2024_sequence_and_word():
    from math import comb
    values = []
    for k in range(2, 2026):
        a = 1
        for n in range(1, 2027):
            a = k*n + (-1 if n % 2 else 1)*a
            if a == 2024:
                values.append(k)
                break
    assert values == [3, 15, 27, 75, 135, 675, 2025]
    assert final(2024, 1)["answer"] == f"{len(values)}."
    best = max(left * (20-b-left) * comb(b, 2)
               for b in range(2, 21) for left in range(21-b))
    assert final(2024, 2)["answer"] == f"{best}."


def test_2024_all_replies_in_digit_game():
    digits, bad = set(range(10)), {1, 3, 7, 9}
    for b in digits-{3}:
        a = 9 if b != 9 else 1
        for c in digits-{3, b, a}:
            free = digits-{3, a, b, c}
            if {b, c} & bad:
                moves = (free & bad) or free
            else:
                moves = ({2, 5, 8}, {1}, {0, 6})[(b+c) % 3] & free
            assert moves
            for x in moves:
                for y in free-{x}:
                    n = 300000 + 10000*b + 1000*a + 100*c + 10*x + y
                    assert any(n % d == 0 for d in (2, 3, 5))
    assert final(2024, 3)["answer"] == "Аня."


def test_2024_determinant_pyramid_and_parabolas():
    from fractions import Fraction as F
    assert final(2024, 4)["answer"] == "Нет."
    # Three evaluations determine any polynomial of degree at most two.
    x, y, z = -4, 5, 19
    assert (y-x)*(z-x)*(z-y) != 0
    assert 9**2 + 13**2 - 5**2 == int(final(2024, 5)["answer"].rstrip("."))**2
    row = final(2024, 6)
    assert "y=-2x" in row["text"] and row["answer"].count("y=") == 2
    for a, c in ((F(3, 8), F(3, 2)), (F(1, 8), F(9, 2))):
        b = -F(1, 2)
        for slope in (1, -2):
            x = (slope-b)/(2*a)
            assert a*x*x+b*x+c == slope*x > 0
            assert 2*a*x+b == slope
        if a == F(3, 8):
            assert 4*a+2*b+c == 2
        else:
            assert -b/(2*a) == 2


def test_grade_eleven_paper_picker_includes_all_text_only_final():
    from services.daily_olympiad import practice_variants

    choices = [item for item in practice_variants("kurchatov", 11)
               if item["variant"]["round"] == "Заключительный этап"]
    assert len(choices) == 13 and {c["year"] for c in choices} == set(range(2014, 2027))
    assert all(c["count"] == 6 for c in choices)
    assert len({c["code"] for c in choices}) == len(choices)
    rows = [r for c in choices for r in c["variant"]["tasks"]]
    assert len({r["uid"] for r in rows}) == 78
    assert all(r["answer"] for r in rows)
    assert {(r["year"], r["num"]) for r in rows if r["answer"] == "ч.т.д."} >= {
        (2021, "3"), (2021, "4"), (2021, "6")
    }
    assert all(r["source"] and r["solution"] for r in rows)
