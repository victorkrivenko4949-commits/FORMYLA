"""Проверки по неизменным UID и содержимому самих файлов, без приложения и БД."""
import json
from hashlib import sha256
from pathlib import Path
import struct
import re


BASE = Path(__file__).resolve().parents[1]
META = json.loads((BASE / "docs" / "CATALOG_V6_KR910.json").read_bytes())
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


def test_kr_grade10_sums_and_coefficients():
    # Корни P — попарные суммы корней Q, поэтому P(x) = -Q(-2-x).
    row = card("5ffd233b")
    assert "ax^2+bx+c" in row["text"].replace(" ", "")
    assert "сумм" in row["text"] and "2x^2-3x-1" in row["text"]
    assert row["num"] == "2 (вар. 1)"
    for x in range(-5, 6):
        y = -2 - x
        assert x**3 + 4*x*x + x - 5 == -(y**3 + 2*y*y - 3*y - 1)


def test_kr_grade10_moscow_and_inequality():
    from math import sqrt, isclose
    assert {card(u)["num"] for u in ("a4a60ffd", "288b8d2b")} == {
        "3 (вар. Москва-1)", "5 (вар. Москва-1)"
    }
    a = b = 1
    for n in range(1, 2021):
        a, b = (sqrt(3)*a - b)/2, (a + sqrt(3)*b)/2
        if n <= 12:
            assert (isclose(a, 1) and isclose(b, 1)) == (n == 12)
    assert isclose(a, -(1 + sqrt(3))/2) and isclose(b, (sqrt(3) - 1)/2)
    h = 2*sqrt(2) - sqrt(5)
    assert isclose((1-h*h)/(2*h), 2*h/(1+sqrt(1+h*h)))
    hits = [
        n for n in range(1, 101)
        if sum(15*x*x - 2*(n+15)*x + (n-6)*(20-n) <= 0 for x in range(-40, 41)) == 3
    ]
    assert hits == [6, 15, 16, 17]


def test_kr_common_exercises():
    from math import lcm
    n = lcm(*(i for i in range(1, 151) if i not in (127, 128)))
    assert [i for i in range(1, 151) if n % i] == [127, 128]
    assert card("72c4d539")["text"] == card("0755fdd6")["text"]
    assert sum(map(int, str(6669))) == 3 * sum(map(int, str(3 * 6669)))
    assert {2, 0, -2, 1, -1} == set(range(-2, 3))
    assert all(2*x*x-2 == 0 for x in (-1, 1))
    assert card("da7bd56b")["statement_image"] == card("adc9fe98")["statement_image"]
    assert card("b254cedd")["num"] == "2" and "af(x)" in card("b254cedd")["text"]
    assert card("09170b4f")["num"] == "5" and "9999" in card("09170b4f")["text"]
    assert 1 + 2 * sum(range(1, 100)) == 9901 < 10000
    for n in range(2, 302, 2):
        divs = [x for x in range(1, n+1) if n % x == 0]
        product = sum(x for x in divs if x % 2)*sum(x for x in divs if x % 2 == 0)
        while product % 4 == 0:
            product //= 4
        assert product % 4 == 2


def test_kr9_bisectors():
    # Независимая точная проверка положения H по отношению CH/HM.
    from fractions import Fraction as F
    for h in range(2, 30):
        t = h*h
        lam = F(4, 1+t)
        mu = F(t-3, 2*(t-1))
        m = (lam-1, h*lam)
        n = (mu, h*(1-mu))
        assert (m[0]-1)**2 + m[1]**2 == 4
        assert (m[0]-n[0])**2 + (m[1]-n[1])**2 == mu**2 * (1+t)
        assert mu + (1-mu)*m[0] == 0
        assert 0 < (1-mu)*m[1] < h
    assert card("8246d6db")["source"].endswith("7122068-ans-math-9-final-15-6.pdf#page=3")


def test_kr9_all_three_color_counts():
    assert card("55a958f6")["source"].endswith("7122068-ans-math-9-final-15-6.pdf#page=5")
    for a in range(33):
        for b in range(a+1):
            c = 64-a-b
            if not (0 <= c <= b):
                continue
            squares = [(r, x) for r in range(8) for x in range(8)]
            first = [(r, x) for r, x in squares if (r+x) % 2 == 0 and r < 3][:32-a]
            last = [(r, x) for r, x in squares if (r+x) % 2 == 1 and r >= 4][:32-b]
            colors = {(r, x): 2 if (r, x) in first + last else (r+x) % 2 for r, x in squares}
            assert [list(colors.values()).count(i) for i in range(3)] == [a, b, c]
            for r, x in squares:
                for adjacent in ((r+1, x), (r, x+1)):
                    assert colors[(r, x)] != colors.get(adjacent)
