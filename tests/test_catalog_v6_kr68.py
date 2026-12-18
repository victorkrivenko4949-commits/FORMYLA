"""Проверки по неизменным UID и содержимому самих файлов, без приложения и БД."""
import json
from hashlib import sha256
from pathlib import Path
import struct
import re


BASE = Path(__file__).resolve().parents[1]
META = json.loads((BASE / "docs" / "CATALOG_V6_KR68.json").read_bytes())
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


def test_kr68_variant_numbers():
    expected = {(2017,"6"):{1}, (2017,"8"):{2,3}, (2019,"6"):{4}, (2019,"7"):{5}, (2023,"8"):{2}}
    for (year, grade), ids in expected.items():
        rows = [r for r in TASKS.values() if r["year"] == year and r["grade"] == grade
                and r["round"] == "Заключительный этап"]
        assert len(rows) == 5 and {t["num"] for t in rows} == set("12345")
        assert ids <= {int(t["num"]) for t in rows if t.get("statement_image")}
        for t in rows:
            assert t["solution"].strip() and t["answer"].strip()
            assert not re.search(r"Критерии|баллов|рис\.\?\?|\*\*", t["solution"])
    assert not card("167c54a6")["fig_statement"]


def test_kr68_2017():
    assert 287*3 == 861 and 287*2 == 574 and 287*23 == 6601
    assert "61" in card("0b5db579")["text"] and "01" in card("0b5db579")["text"]
    piles = [27, 6, 44]
    for i in [0, 1, 2]:
        for j in range(3):
            if j != i:
                assert piles[j] % 2 == 0
                piles[j] //= 2
                piles[i] += piles[j]
    assert piles == [13, 20, 44] and sum(piles) == 77
    assert sum(4*d for d in range(1,2018,2)) == 2018**2 == 4072324
    first, last = 9_999_992, 10_000_007
    assert last-first+1 == 16
    assert [n for n in range(first,last+1) if sum(map(int,str(n)))%8==0] == [first,last]
    for a in range(8):
        for b in range(8):
            left = max(i for i in range(10) if (a+i)%8==0)
            right = min(i for i in range(10) if (b+i)%8==0)
            assert 10+right-left <= 15
    assert len([i for i in range(-48,49) if -8 < i+0.5 < 8]) == 16
    assert all((2*x+y)*(2*y+x)%3 != pow(2017,2017,3) for x in range(3) for y in range(3))
    assert next(n for n in range(3,2020) if (n-2)%31 == (n-2)%65 == 0) == 2017
    assert 6*(6*5//2) < 14*13//2


def test_kr68_2019():
    from math import isqrt
    n = 101**3
    assert n == 1_030_301 and "101^3" in card("b8aaa3ac")["answer"]
    lower = [i for i in range(1, isqrt(n)+1) if n%i==0]
    divs = sorted(lower+[n//k for k in lower])
    assert divs[-2] == 101*divs[1]
    assert sum(int("182736459"[i:i+2])%9 == 0 for i in range(8)) == 4
    # Рассмотрены все возможные внутренние клетки с учётом вынужденной ложной рамки.
    counts = []
    for mask in range(512):
        knights = {(i//3+1,i%3+1) for i in range(9) if mask & (1<<i)}
        for p in range(25):
            i, j = divmod(p, 5)
            adj = {(a,b) for a,b in [(i+1,j),(i-1,j),(i,j-1),(i,j+1)] if 0<=a<5 and 0<=b<5}
            if ((i,j) in knights) != (2*len(adj & knights)==len(adj)):
                break
        else:
            counts.append(len(knights))
    assert max(counts) == 8
    # Симметричное разбиение треугольника стороны 3 на три поворота одной трапеции.
    tri = {(i,j,k) for i in range(3) for j in range(3) for k in range(3) if i+j+k in (1,2)}
    piece = {(2,0,0), (1,0,0), (1,1,0)}
    assert len(tri)==9
    assert piece | {(b,c,a) for a,b,c in piece} | {(c,a,b) for a,b,c in piece} == tri
    assert [x for x in range(100000,333334) if 3*x == 10*(x%100000)+x//100000] == [142857,285714]
    chests = [1001*i for i in range(1,6)]
    for dest in [0]*397+[1]*2589:
        chests = [v + (4 if i == dest else -1) for i,v in enumerate(chests)]
        assert min(chests) >= 0
    assert chests[0] == 0 and chests[-1] == 2019
    rows = re.findall(r"\\\[(.+?)\\\]", card("5f7b65f9")["solution"])
    pos = {}
    for i,row in enumerate(rows):
        for j,num in enumerate(row.split(r"\;")):
            if num.isdigit():
                pos[int(num)] = (i,j)
    assert set(pos) == set(range(1,35))
    for n in range(1,34):
        a,b = pos[n]
        c,d = pos[n+1]
        assert a==c or b==d
        assert abs(a-c)+abs(b-d) == 1+(n+1)%2


def test_kr68_2023():
    assert 49-10*9//2 == 4
    assert card("57e28401")["statement_image"] == card("51827b3b")["statement_image"]
    assert "2^{99}" in card("e360052c")["text"]
    assert "2^{99}-1" in card("e360052c")["answer"]
    for k in range(2, 12):
        total = (1<<k)-1
        assert len({abs(total-2*i) for i in range(1,total)}) == (1<<(k-1))-1
    assert 5*5+12*12 == 13*13
