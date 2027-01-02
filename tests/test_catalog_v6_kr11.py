"""Проверки по неизменным UID и содержимому самих файлов, без приложения и БД."""
import json
from hashlib import sha256
from pathlib import Path
import struct
import re


BASE = Path(__file__).resolve().parents[1]
META = json.loads((BASE / "docs" / "CATALOG_V6_KR11.json").read_bytes())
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


def test_kr11_complete_and_distinct():
    years = {2015, 2016, 2017, 2018, 2020}
    assert len(META) == 30
    assert {m["year"] for m in META} == years
    assert len([m for m in META if m.get("file")]) == 7
    for year in years:
        rows = [r for r in TASKS.values() if r["year"] == year and r["grade"] == "11"
                and r["round"] == "Заключительный этап"]
        assert len(rows) == 6 and {t["num"] for t in rows} == set("123456")
        assert all(t["status"] in ("official", "official_found") for t in rows)
        assert all("#page=" in t["source"] for t in rows)
        assert len({t["uid"] for t in rows}) == 6
        new, = [t for t in rows if t["num"] == "6"]
        norm = re.sub(r"[^0-9a-zа-яё]", "", new["text"].lower())[:500]
        key = "|".join((new["olymp"], str(year), new["round"], "11", "", "6", norm))
        assert sha256(key.encode()).hexdigest() == new["uid"]
    assert {card(u)["num"] for u in ("ce9ba521", "2935a166")} == {"3", "5"}
    assert not card("b29c9847").get("statement_image", "").startswith(("v6/05899d47","v6/0e012a5b","v6/12a11f9f"))


def test_kr11_2015():
    from math import pi, sin, isclose
    from fractions import Fraction as F
    assert [k for k in range(250) if sum(round(F(i*k, 9)) for i in [2, 4, 5]) == 120] == [98]
    for b in (F(1, 200), 1, 31):
        def h(x):
            return x**3-9*x+b*(x**3-5*x*x+1)
        assert h(-3) < 0 < h(0) and h(3) < 0 < h(5)
    assert 5*sin(2*pi/5)/28 > 1/6
    assert isclose(1/2 + (1/2)**2, 3/4)  # Радиус описанной сферы для ребра куба 1.
    for k in range(100):
        assert sum(abs(k-j) for j in range(100)) <= 4950


def test_kr11_2016():
    assert next(n for n in range(1, 190) if 2015*n % 360 == 0 or 2017*n % 360 == 180) == 72
    a = b = 1
    for _ in range(10):
        assert b <= 144 - a
        a, b = b, a+b
    assert (a, b) == (89, 144)
    for n in range(1, 2001):
        start = 2016 * 10**len(str(n))
        b = (start+n-1)//n
        d = b*10**len(str(2016*n)) + 2016
        assert str(n*d).startswith("2016") and str(d).endswith("2016")
    assert "2016" in card("de9ab348")["text"]


def test_kr11_2017():
    from math import factorial, isclose, isqrt, sqrt
    from fractions import Fraction as F
    from itertools import chain
    assert [(k, m) for k in range(1, 43) for m in range(-80, 81)
            if k*m+15 == (k+1)*(m+2) and k*m+16 == (k+2)*(m+1)] == [(4, 5)]
    levels = [F(1,3)+k for k in range(-4, 4)]
    assert sum(2 for t in levels if t != 0 and (t-2)**2-4*t*t > 0) == 6
    rem = 2017
    for _ in range(10):
        rem -= rem//2+1
    assert rem == 0
    n = factorial(10)
    small = [d for d in range(1, isqrt(n)+1) if n%d == 0]
    divisors = list(chain(small, (n//d for d in small)))
    assert len(divisors) == 270
    assert isclose(sum(1/(d+sqrt(n)) for d in divisors), 3/(16*sqrt(7)))
    assert r"\sqrt{10!}" in card("1dbdfe69")["text"]
    assert r"\frac3{16\sqrt7}" in card("1dbdfe69")["answer"]


def test_kr11_2018():
    from fractions import Fraction as F
    roots = set()
    for m in range(1, 5):
        for j in [2*m, 2*m+1]:
            x = m + F(1,m) + F(1,j) - F(2,5)
            if int(x) == m and int(2*x) == j:
                roots.add(x)
    assert roots == {F(29,15), F(47,20), F(31,10)}
    a, b = 2018**2, 2017
    assert a*a+a+1 == (b*b+b+1)*(2018**2+2018+1)
    assert 3**2+3+1 != (1+1+1)*(2018**2+2018+1)
    assert "2018^2" in card("8ec175c2")["answer"] and "2017" in card("8ec175c2")["answer"]
    # Обе операции. Промежуточные значения вправе превысить 2018.
    found = {0}
    todo = [0]
    while todo:
        n = todo.pop()
        for x in (4*n+1, n//2):
            if x <= 4*2018+1 and x not in found:
                found.add(x)
                todo.append(x)
    hits = {n for n in found if 0 < n <= 2018}
    assert hits == {n for n in range(1, 2019) if not n & (n<<1)}
    assert len(hits) == 232
    for n in range(2, 13):
        grid = {(i, j) for i in range(n) for j in range(n)}
        rare = min(range(3), key=lambda k: sum((i+j)%3 == k for i,j in grid))
        rest = {(i, j) for i, j in grid if (i+j)%3 != rare}
        assert 3*(n*n-len(rest)) <= n*n
        while rest:
            leaves = {(i, j) for i, j in rest if len(rest & {
                (i+1, j), (i-1, j), (i, j+1), (i, j-1)}) < 2}
            assert leaves
            rest -= leaves


def test_kr11_2020():
    from math import isqrt, prod
    from fractions import Fraction as F
    from bisect import bisect_right
    assert 2 ** (1 + len([1, 11, 13, 17, 19])) - 2 == 62
    primes = [i for i in range(2, 2021) if all(i % j for j in range(2,isqrt(i)+1))]
    assert primes[-2:] == [2011,2017]
    left = primes[:-1]
    while len(left) > 1:
        b, a = left.pop(), left.pop()
        p = primes[bisect_right(primes, isqrt(a*a-a*b+b*b))-1]
        assert p == a
        left.append(p)
    assert primes[bisect_right(primes, isqrt(2**2-2*2017+2017**2))-1] == 2011
    assert r"\sqrt{a^2-ab+b^2}" in card("0fd2f4ac")["text"]
    for start in [4,5]:
        p, q = (6,4) if start == 4 else (12,10)
        for n in range(start, 102, 2):
            assert p*q == prod(range(1,n+1))
            assert 1 <= F(p,q) <= F(n-1,n-2)
            p, q = sorted((p*(n+1), q*(n+2)), reverse=True)
    total = F(0)
    lengths = [2**(k*(k-1)//2) for k in range(1, 17)]
    prev = (1,1)
    for k, (l, r) in enumerate(zip(lengths, lengths[1:]), 1):
        pair = (l, r) if k % 2 else (r, l)
        assert all(a <= b for a,b in zip(prev, pair))
        total += F(l, max(pair))
        assert total == 1-F(1,2**k)
        prev = pair


def test_previously_issued_grade_11_papers_keep_numbers_and_uids():
    from services import real_probnik as real

    live = dict(real.variant_codes("kurchatov", 11))
    history = {old: h for old, h in real._prior_variants().items()
               if old.startswith("real-kurchatov-") and old.endswith("-g11")}
    assert len(history) == 10
    for old, data in history.items():
        new = data["current"]
        assert old not in live and new in live
        assert real._is_used(new, {old}, {real._code_key(old)})
        assert len(live[new]["tasks"]) == 6
        previous = real.figures_for_variant(old)
        current = real.figures_for_variant(new)
        numbers = {row["uid"]: n for n, row in real._variant_task_numbers(live[new]["tasks"])}
        assert set(previous) == set(data["tasks"]) >= set("12345")
        for n, uid in data["tasks"].items():
            assert previous[n] == current[numbers[uid]]
