"""Проверки 10 класса «Курчатова» на файлах без приложения, БД и сети."""
from fractions import Fraction as F
from functools import lru_cache
import hashlib
from itertools import combinations, product
import json
from math import cos, factorial, gcd, isqrt, radians
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
ALL = json.loads((ROOT / "data/olymp_catalog/kurchatov.json").read_bytes())
BY_ID = {t["uid"]: t for t in ALL if t["grade"] == "10"}
AUDIT = json.loads((ROOT / "docs/CATALOG_KURCHATOV_10.json").read_bytes())
SAMPLE = json.loads((ROOT / "docs/KURCHATOV_10_FIRST.json").read_bytes())
OVERRIDES = json.loads((ROOT / "data/olympiad_topic_overrides.json").read_bytes())["kurchatov"]["10"]
FINAL, QUAL = "Заключительный этап", "Отборочный этап"
ITEMS = {(t["year"], t["round"], int(t["num"])): t for t in BY_ID.values()}


def _sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def test_k10_sets_and_identifiers():
    assert len({r["uid"] for r in ALL}) == len(ALL)
    expected = {(y, FINAL, n) for y in range(2015, 2026) for n in range(1, 6)}
    expected.update((y, QUAL, n) for y in (2022, 2024) for n in range(1, 7))
    assert len(AUDIT) == len(expected) == 67
    assert {t["uid"] for t in AUDIT} <= set(BY_ID)
    assert all(sum((t["year"], t["round"], int(t["num"])) == key
                   for t in BY_ID.values()) == 1 for key in expected)
    additions = [BY_ID[r["uid"]] for r in AUDIT if r["changes"] == ["new"]]
    assert len(additions) == 19
    for t in additions:
        norm = re.sub(r"[^0-9a-zа-яё]", "", t["text"].lower())[:500]
        key = "|".join((t["olymp"], str(t["year"]), t["round"], "10", "", t["num"], norm))
        assert t["uid"] == _sha(key)
    for n in range(1, 6):
        assert "math2015-final-sols.pdf#page=9" in ITEMS[2015, FINAL, n]["source"]
    assert ITEMS[2015, FINAL, 5]["uid"].startswith("09170b4f")
    assert ITEMS[2016, FINAL, 4]["status"] == "editorial"
    assert ITEMS[2016, FINAL, 4]["answer"] == "918."


def test_k10_evidence_and_methods():
    titles = json.loads((ROOT / "data/theme_titles.json").read_bytes())
    for r in AUDIT:
        t = BY_ID[r["uid"]]
        assert t["source"].startswith("https://") and r["source"] == t["source"]
        assert t["status"] != "needs_review"
        assert t["answer"] == r["answer"] and t["answer"].strip()
        assert _sha(t["text"]) == r["text_sha256"]
        assert _sha(t["solution"]) == r["solution_sha256"]
        assert "Критерии" not in t["solution"] and t["solution"].strip()
        entry = OVERRIDES[t["uid"]]
        assert entry == {key: r[key] for key in ("theme_id", "method")}
        assert len(entry["method"]) >= 35
        key = entry["theme_id"]
        if key is not None:
            assert key.startswith("G10_") and key in titles
    assert {(r["year"], r["round"], r["num"]) for r in AUDIT if r["theme_id"] is None} == {
        (2022, QUAL, "1"), (2022, FINAL, "1")}
    for y, pages in ((2022, [19, 19, 21, 22, 23, 24]), (2024, [1, 1, 2, 2, 5, 6])):
        doc = [ITEMS[y, QUAL, n]["source"].split("#page=") for n in range(1, 7)]
        assert len({url for url, _ in doc}) == 1
        assert [int(p) for _, p in doc] == pages


def test_k10_no_solution_hints():
    table = ITEMS[2025, FINAL, 2]
    assert not table.get("fig_statement") and not table.get("fig_solution")
    rhombus = ITEMS[2025, FINAL, 3]
    assert not rhombus.get("fig_statement") and rhombus["fig_solution"]
    pictures = [r for r in AUDIT if "image" in r]
    assert len(pictures) == 8
    for r in pictures:
        assert BY_ID[r["uid"]]["statement_image"] == r["image"]
        path = ROOT / "static/olymp_figures" / r["image"]
        assert _sha(path.read_bytes()) == r["image_sha256"]


def test_k10_bank_sample_and_archive_path():
    from services.daily_olympiad import archive_example
    from services.real_probnik import variant_codes

    titles = json.loads((ROOT / "data/theme_titles.json").read_bytes())
    groups = {c: v for c, v in variant_codes("kurchatov", 10)}
    tasks = {t["uid"] for v in groups.values() for t in v["tasks"]}
    assert {r["uid"] for r in AUDIT} <= tasks
    context = {"slug": "kurchatov", "grade": 10, "status": "applied", "reviewed_tasks": 67}
    bank = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_text(encoding="utf-8-sig").splitlines():
        task = json.loads(raw)
        if task.get("grade") == 10 and not task.get("failed"):
            key = _sha(task["task_text"]), task["level"], task["topic"]
            bank.setdefault(key, []).append(task)
    assert len(SAMPLE) == len({s["topic"] for s in SAMPLE}) == 5
    for s in SAMPLE:
        title = titles[s["topic"]]
        assert s["grade"] == 10 and _sha(s["task_text"]) == s["bank_sha256"]
        matches = bank[s["bank_sha256"], s["level"], title]
        assert all(str(t["correct_answer"]) == s["answer"] and t["solution"].strip() for t in matches)
        task = BY_ID[s["archive_uid"]]
        assert OVERRIDES[task["uid"]]["theme_id"] == s["topic"]
        assert task["status"] in ("official", "official_found")
        picked = archive_example(context, [{"topic": title, "task_text": s["task_text"]}])
        assert picked["skill"]
        assert picked and picked["text"] == task["text"]
        assert picked["number"] == task["num"]
        assert task["uid"] in {t["uid"] for t in groups[picked["code"]]["tasks"]}
        assert not any(field in picked for field in ("answer", "solution"))
    assert archive_example(context, [{"topic": "G9_T09"}]) is None
    assert archive_example(dict(context, reviewed_tasks=0), [{"topic": "G10_T09"}]) is None


def test_k10_control_answers():
    a, b = 2, 3
    for _ in range(4):
        a, b = b, a+b
    assert [int(s["answer"]) for s in SAMPLE] == [
        b, (180-2*70)//2,
        max(x*y+y*z+z*x for x, y, z in product(range(10), repeat=3) if x+y+z == 9),
        next(n for n in range(1, 20) if factorial(n) % 1024 == 0),
        sum(sum(n % k == 0 for k in range(1, n+1)) == 3 for n in range(1, 100))]


def test_k10_2015_rounds_and_piles():
    sums = [sum((k*n+4)//9 for k in (2, 4, 5)) for n in range(90, 93)]
    assert sums == [110, 111, 112]
    assert r"\frac{91}{9}" in ITEMS[2015, FINAL, 1]["answer"]
    for n in range(2, 200, 2):
        divisors = [d for d in range(1, n+1) if n % d == 0]
        product_of_sums = sum(d for d in divisors if d % 2)*sum(d for d in divisors if not d % 2)
        assert isqrt(product_of_sums)**2 != product_of_sums
    distance = [sum(abs(i-j) for j in range(100)) for i in range(100)]
    assert max(a+b+1 for a in distance for b in distance) == 9901
    assert "целый столбик" in ITEMS[2015, FINAL, 5]["text"]
    assert "9901" in ITEMS[2015, FINAL, 5]["solution"]


def test_k10_2017_spiral_divisibility_and_cube():
    x = y = steps = 0
    for turn in range(90):
        dx, dy = ((1, 0), (0, 1), (-1, 0), (0, -1))[turn % 4]
        length = min(turn//2+1, 2017-steps)
        steps += length
        x, y = x+length*dx, y+length*dy
    assert (x, y) == (15, -22)
    assert "2017" in ITEMS[2017, FINAL, 1]["text"]
    assert [n for n in range(1, 201) if (8**n+n) % (2**n+n) == 0] == [1, 2, 4, 6]
    assert sum(2*sum(v) < 15 < 2*(sum(v)+3) for v in product(range(5), repeat=3)) == 55


def test_k10_2018_2019():
    assert len([k for k in range(4037) if k < 4036-k]) == 2018
    p = lambda x: x*x + x/2 - F(1, 2)
    q = lambda x: x*x + x/2
    roots = set()
    for x in (F(i, 2) for i in range(-20, 20)):
        assert p(x)*q(x) == q(p(x))
        if p(q(x)) == 0:
            roots.add(x)
    assert roots == {-1, F(1, 2)}
    assert not [m for m in range(50) if 99+4*m == 199 and (99-2*m) % 2 == 0]
    matrix = ITEMS[2018, FINAL, 4]["solution"].split(r"\begin{matrix}")[1].split(r"\end{matrix}")[0]
    cells = list(map(int, re.findall(r"\d+", matrix)))
    assert sorted(cells) == list(range(1, 65)) and sum(cells[::9]) == 432
    positions = {v: divmod(i, 8) for i, v in enumerate(cells)}
    assert all(sum(abs(x-y) for x, y in zip(positions[i], positions[i+1])) == 1 for i in range(1, 64))
    for v in range(1, 250):
        t = F(240, v+40)+F(1, 2)
        assert (v*t < 240 and 2*t < 6) == (56 < v < 120)
    assert [k*k for k in range(1, 101) if sum(k*k % i == 0 for i in range(1, k*k+1)) == k] == [1, 9]
    sample = [[int(i < 100)-int(j < 100) for j in range(200)] for i in range(200)]
    assert sum(map(sum, sample)) == 0
    assert {abs(sum(line)) for line in sample} == {abs(sum(col)) for col in zip(*sample)} == {100}


def test_k10_2020_2021():
    assert sorted("345678920") == sorted("234567809")
    assert 345678920 - 234567809 == 111111111
    assert sum(range(3, 9)) == 33 and sum((3, 5, 9)) == sum((4, 6, 7)) == 17
    assert gcd(2019, 9) == 3 and (19+20+61)*3 == 300
    states = {(0, 0)}
    totals = {0}
    for _ in range(10):
        states = {p for x, y in states for p in ((x+1, y+1), (x, y+x))}
        totals.update(y for _, y in states)
    assert totals == set(range(31))
    assert F(100, 57)*F(57, 100) == 1
    pairs = [(1, 27), (2, 4), (3, 6), (5, 25), (7, 21), (8, 16), (9, 18), (10, 20),
             (11, 22), (12, 24), (13, 26), (14, 28), (15, 30), (17, 19), (23, 29)]
    assert sorted(i for p in pairs for i in p) == list(range(1, 31))
    assert sum(b % a == 0 for a, b in pairs) == 13

    @lru_cache(None)
    def winning(m, n):
        return (any(not winning(k, n) and not winning(m-k, n) for k in range(1, m)) or
                any(not winning(m, k) and not winning(m, n-k) for k in range(1, n)))

    for m, n in product(range(1, 32), repeat=2):
        assert winning(m, n) == ((m & -m) != (n & -n))


def test_k10_2022_2023():
    s = 0
    sums = []
    for k in range(38, 144):
        s += cos(radians(k))
        sums.append(s)
    assert min(sums[:-1]) > -1e-10 and sums[-1] < -0.5
    assert [(a, b, 40-a-b) for a, b in product(range(3, 35), repeat=2)
            if a+b <= 37 and a*(a-1) == 10*b*(b-1)] == [(21, 7, 12)]
    primes = [x for x in range(2, 62) if all(x % d for d in range(2, isqrt(x)+1))]
    assert {sum(t) for t in product(primes, repeat=3) if t[0]*t[1]*t[2] == 59*sum(t)} == {77, 93, 122}
    assert F(36, 10)*25 == 90
    assert sum(map(int, str(6669))) == 3*sum(map(int, str(6669*3)))
    assert (12**2+5**2) == 13**2
    assert 50*41//2 == 1025
    assert F(4, 5)*14 == F(112, 10)


def test_k10_2024_2025():
    assert "x^y" in ITEMS[2024, QUAL, 1]["text"]
    assert sum(2**16 % k == 0 for k in range(1, 2**16+1)) == 17
    ds = [2**a*5**b for a, b in product(range(8), repeat=2)]
    assert sum((a+b) % 3 == 0 for a, b in combinations(ds, 2)) == 1024
    assert 12**3//32 == 54
    white = {(i, j) for i, j in product(range(16), repeat=2) if (i//2+j//2) % 2 == 0}
    assert len(white) == 128
    assert all((i+2, j) not in white and (i, j+2) not in white for i, j in white)
    assert next(i+1 for i in range(1, 400) if 1000-3*(i-1) < 0) == 336
    values = [2*x**3-3*x*x+1 for x in range(2, 2025)]
    counts = [sum(isqrt(x-d)**2 == x-d for x in set(values)) for d in (0, 1)]
    assert counts[1]-counts[0] == 1

    def step(v):
        return ((v << 4) ^ (v >> 4) ^ ((v & 0x7777) << 1) ^ ((v & 0xEEEE) >> 1)) & 0xFFFF

    for start in range(65536):
        two = step(step(start))
        assert step(step(two)) == two

    def permutations(used=0, previous=0):
        pos = used.bit_count()+1
        if pos > 10:
            return 1
        return sum(permutations(used | 1 << k, pos*k)
                   for k in range(1, 11) if not used & 1 << k and previous <= pos*k)

    assert permutations() == 89


def test_previously_issued_variants_keep_their_own_numbers_and_do_not_repeat():
    from services import real_probnik as real

    previous = real._prior_variants()
    live = dict(real.variant_codes("kurchatov", 10))
    assert len(live) == 27
    assert len(live["real-kurchatov-2025-qual9x7551-g10"]["tasks"]) == 6
    legacy = {key: data for key, data in previous.items()
              if key.startswith("real-kurchatov-") and key.endswith("-g10")}
    assert len(legacy) == 5
    for old, data in legacy.items():
        new = data["current"]
        assert old not in live and new in live
        assert real._is_used(new, {old}, {real._code_key(old)})
        assert not real._is_used(new, set(), set())
        assert len(data["tasks"]) == (4 if "-qual" in new else 5)
        source = real.figures_for_variant(old)
        actual = real.figures_for_variant(new)
        original_numbers = {task["uid"]: n for n, task in real._variant_task_numbers(live[new]["tasks"])}
        assert set(source) == set(data["tasks"])
        for n, uid in data["tasks"].items():
            assert source[n] == actual[original_numbers[uid]]
