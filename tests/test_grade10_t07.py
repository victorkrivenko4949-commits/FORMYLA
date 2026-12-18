"""Проверка решений, разметки и архивных примеров по оценкам в 10 классе."""
from collections import Counter
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
from json import loads
from math import factorial, lcm
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOPIC = "Неравенства и экстремальные оценки"


def digest(data):
    return sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def read(path):
    return loads(path.read_text(encoding="utf-8-sig"))


def package(tag):
    return read(ROOT / ("data" if tag == "FIRST" else "docs") / f"G10_T07_{tag}.json")


BANK = (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
ALL_ROWS = {i: loads(raw) for i, raw in enumerate(BANK, 1)
        if TOPIC.encode() in raw and loads(raw)["grade"] == 10 and loads(raw)["level"] in (1, 2, 3)}
ADDED = {r["task_text_sha256"] for r in read(ROOT / "data/G10_METHOD_LINKS.json").values()
         if r["theme_id"] == "G10_T07"}
ROWS = {i: row for i, row in ALL_ROWS.items() if digest(row["task_text"]) not in ADDED}
FIX = {r["line"]: r for r in package("FIXES")}
FIRST = package("FIRST")


def test_review_complete_and_stable():
    rows = package("AUDIT")
    assert len(ALL_ROWS) == 113 and len(ADDED) == 9
    assert len(rows) == len(ROWS) == 104
    assert {r["line"] for r in rows} == set(ROWS)
    assert Counter((r["level"], r["suggested_level"]) for r in rows) == {
        (1, 1): 29, (1, 2): 6, (2, 1): 13, (2, 2): 19, (2, 3): 3,
        (3, 1): 4, (3, 2): 20, (3, 3): 10,
    }
    for r in rows:
        n = r["line"]
        assert digest(BANK[n - 1]) == r["record_sha256"]
        assert digest(ROWS[n]["task_text"]) == r["task_text_sha256"]
        assert r["answer"] == ROWS[n]["correct_answer"]
        assert r["level"] == ROWS[n]["level"]
        assert r["math_check"] and r["answer_math"] == "confirmed"
        assert set(r["related_lines"]) <= ROWS.keys() - {n}
        assert r["proof_review"] == FIX.get(n, {}).get("category", "ok")


def test_changes_only_replace_answer_or_solution():
    assert len(FIX) == len(package("FIXES")) == 13
    assert {n for n, f in FIX.items() if f["category"] == "proof"} == {14939}
    assert {n for n, f in FIX.items() if "solution" in f["replace"]} == {
        14939, 14940, 14934, 14886, 14916, 14948, 14950}
    for n, f in FIX.items():
        assert f["record_sha256"] != digest(BANK[n-1])
        r = ROWS[n]
        assert f["task_text_sha256"] == digest(r["task_text"])
        changes = f["replace"]
        assert set(changes) and set(changes) <= {"correct_answer", "solution"}
        assert all(v and r[k] == v for k, v in changes.items())
        new = {**r, **changes}
        assert new["grade"] == 10 and new["level"] == r["level"]
        assert new["solution"].count("$") % 2 == 0
        assert new["solution"].count(r"\[") == new["solution"].count(r"\]")
        assert new["solution"].count("{") == new["solution"].count("}")
    assert "случайная выборка" not in FIX[14934]["replace"]["solution"]
    assert FIX[14939]["replace"]["correct_answer"] == "83"
    assert FIX[14940]["replace"]["correct_answer"] == "40"


def test_harmonic_exact_and_printed_bounds():
    h, s = F(0), 0
    sums, integers = {}, {}
    for k in range(1, 84):
        h += F(1, k)
        s += 100000 // k
        assert s <= 100000*h < s+k
        integers[k], sums[k] = s, h
    assert sums[10] == F(7381, 2520) < 3 < F(83711, 27720) == sums[11]
    assert sums[82] < 5 < sums[83]
    assert [int(10**7 * F(1, k)) for k in [164, 166]] == [60975, 60240]
    assert [int(10**6 * sums[k]) for k in [20, 70]] == [3597739, 4832836]
    checks = [integers[k] for k in list(range(10, 81, 10)) + [82, 83]]
    assert checks == [292895,359768,399488,427840,449901,467962,483254,496513,498966,500170]
    assert all(str(n) in FIX[14939]["replace"]["solution"] for n in checks)
    assert [100000//k for k in (81, 82, 83)] == [1234, 1219, 1204]
    assert integers[82]+82 == 499048 < 500000 < integers[83]


def test_numerical_thresholds():
    assert 2**9 < 1000 < 2**10 and 3**6 < 1000 < 3**7
    assert factorial(9) < 10**6 < factorial(10)
    assert 3**21 == 10460353203 < 10737418240 == 5*2**31
    assert 3**16 == 43046721 > 33554432 == 2**25
    assert 3**63 < 2**100 < 3**64
    assert 31**31 < 2**155 < 3**100 < 32**32
    assert [x*(10-2*x)**2 for x in range(1,5)] == [64,72,48,16]
    assert max(lcm(x, 100-x) for x in range(1,100)) == 2499
    assert max(a*b*c for a,b,c in product(range(10),repeat=3) if a+b+c==15) == 125
    assert max(i for i in range(31) if 5*i+2*(30-i) <= 120) == 20
    assert min(a+b for a in range(1,49) for b in range(1,49) if 12*(a+b)==a*b) == 48


def test_discrete_upper_bounds_constructive():
    # 14912. Независимый поиск всех масок без пары x и 2x.
    bad = [(1<<(i-1)) | (1<<(2*i-1)) for i in range(1,11)]
    assert max(m.bit_count() for m in range(1<<20)
               if all((m & p) != p for p in bad)) == 14
    # 14947. Двадцать пять непересекающихся запрещённых пар и пример.
    pairs = [(r+10*j, r+10*j+5) for j in range(5) for r in range(1,6)]
    assert len(pairs) == 25 and {k for p in pairs for k in p} == set(range(1,51))
    assert all(a%2 != b%2 and b-a == 5 for a,b in pairs)


def test_equality_and_algebra_in_replacements():
    for k in range(-80, 81):
        x = F(k,10)
        u = 1/(1+x*x)
        assert (x**4+x*x+5)*u**2 == 5*(u-F(1,10))**2+F(19,20)
        if abs(x)==3:
            assert u == F(1,10)
        if x>0:
            assert 25*x+16/x-40 == (5*x-4)**2/x >= 0
        if 0<x<1:
            y = 1-x
            assert x/(1+y)+y/(1+x)-F(2,3) == 2*(x-y)**2/(3*(2+x*y)) >= 0
        # Рациональная параметризация единичной окружности.
        a,b = (1-x*x)/(1+x*x), 2*x/(1+x*x)
        assert (1+a)*(1+b) == (a+b+1)**2/2
        assert (a+b)**2 <= 2
    assert F(4,12) < F(4,5) < F(3,2)  # 3 < pi < 4.
    assert 25*F(4,5)+16/F(4,5)==40
    for a in range(1,10):
        for b in range(1,10):
            for c in range(1,10):
                assert (a+b)*(a+c)*(b+c) >= 8*a*b*c
                assert ((a+b)*(a+c)*(b+c)==8*a*b*c) == (a==b==c)
                t = F(a, b*b+1)-a+F(a*b,2)
                assert t == F(a*b*(b-1)**2,2*(b*b+1)) >= 0


def test_updated_answer_witnesses():
    vals = {k:v["replace"].get("correct_answer") for k,v in FIX.items()}
    assert vals[14928] == "81" and 3**4 == 81
    assert vals[14929]=="Наибольшее значение 9, наименьшее 1."
    # Для x²+xy+y²=3 имеем 9−F=2(x+y)² и 3(F−1)=2(x−y)².
    assert vals[14930] == "3/2" and 3*F(1,2)==F(3,2)
    assert vals[14934] == "8" and (3-1)**3==8
    assert vals[14935] == r"$3\sqrt{3}$" and 3**3 == 3*3**2
    assert vals[14942] == r"$18\sqrt{3}$" and 9*3*3==81 and 9+3*3==18
    assert vals[14944] == "31" and 31**31<3**100<32**32


def test_archive_links_and_reviewed_uids():
    reviewed = read(ROOT / "data/olympiad_topic_overrides.json")
    records = package("ARCHIVE")
    assert len(records) == len({r["uid"] for r in records}) == 62
    for slug, counts in [("kurchatov", (3,3,4)), ("rosatom", (17,27,8))]:
        archive = [r for r in records if r["slug"]==slug]
        catalog = {r["uid"]:r for r in read(ROOT / "data/olymp_catalog" / (slug+".json"))}
        ids = {uid for uid, item in reviewed[slug]["10"].items()
               if item["theme_id"]=="G10_T07"}
        assert ids == {r["uid"] for r in archive}
        assert tuple(sum(r["coverage"]==c for r in archive)
                     for c in ("core","partial","absent")) == counts
        for r in archive:
            assert r["method"] and r["source"].startswith(("https://", "olimpiada.ru/activity/411#411__"))
            original = catalog[r["uid"]]
            assert str(original["grade"]) == "10"
            assert str(original["year"]) == str(r["year"])
            assert str(original["num"]) == str(r["num"])
            assert original["round"] == r["round"]
            if slug == "rosatom":
                assert original["source"] == r["source"]
            assert (r["coverage"]=="absent") == (not r["bank_lines"])
            assert set(r["bank_lines"]) <= ROWS.keys()
        s = FIRST[slug]
        assert s["archive_uid"] in ids
        assert (ROOT/s["image"].lstrip("/")).exists()
        assert [x["level"] for x in s["steps"]] == [1,2,3]
        for x in s["steps"]:
            n = x["line"]
            assert x["record_sha256"] == digest(BANK[n-1]) and n not in FIX
            assert x["text"]==ROWS[n]["task_text"] and x["expected"]==ROWS[n]["correct_answer"]
            assert x["expected"].isdecimal()


def test_kurchatov_first_day():
    assert [int(x["expected"]) for x in FIRST["kurchatov"]["steps"]] == [18,27,9]
    for x,y,z in product(range(-6,7), repeat=3):
        q = x*x+y*y+z*z
        d = (x-y)**2+(y-z)**2+(z-x)**2
        assert 2*(x*x+y*y)==(x+y)**2+(x-y)**2
        assert 2*((x+y+z)**2-3*(x*y+y*z+z*x)) == d == 3*q-(x+y+z)**2
        assert 2*d-3*(x-y)**2 == (x+y-2*z)**2
    assert 3**2+3**2==18 and 3*3**2==27
    assert 2*F(3,2)==3 and 6*F(3,2)==9
    # Архив. s=x+y=4/3, p=xy=1/9, z=2/3. Дискриминант даёт d².
    s,p,z = F(4,3),F(1,9),F(2,3)
    assert s+z==2 and p+s*z==1 and s*s-4*p==F(4,3)
    assert 2*(3*(2**2-2)-2**2)==3*(s*s-4*p)


def test_rosatom_first_day():
    assert [int(x["expected"]) for x in FIRST["rosatom"]["steps"]] == [25,8,16]
    assert 5*5==25 and 4*2==8 and 2*2*(2+2)==16
    for i,j in product(range(-12,13),repeat=2):
        x,y = F(i,8),F(j,8)
        assert (x+y)**2-4*x*y == (x-y)**2
        assert (x+2*y)**2-8*x*y == (x-2*y)**2
        if x<=1 and y<=1 and x+y>=F(1,2):
            u,v = 1-x,1-y
            assert x*y-x-y==u*v-1 <= (u+v)**2/4-1 <= F(-7,16)
            assert (x*y-x-y==F(-7,16)) == (x==y==F(1,4))


def test_archive_choices_and_exact_scalar_hints():
    from services.daily_olympiad import archive_example
    from services.daily_scalar_answers import compare_daily_scalar
    from services.daily_bank_keys import statement_key

    verified = read(ROOT / "data/daily_scalar_answers.json")["G10_T07"]
    assert len(verified) == 6 + len(ADDED)
    for slug, group in FIRST.items():
        context = dict(slug=slug, grade=10, status="applied", reviewed_tasks=1)
        actual = archive_example(context, [dict(topic="G10_T07")])
        assert (actual["code"], actual["image"], actual["number"]) == (
            group["archive_code"], group["image"], group["number"])
        for task in group["steps"]:
            value, statement = task["expected"], task["text"]
            key = digest(statement_key(statement))
            assert verified[key] == {"answer_sha256":digest(value), "canonical":value}
            assert compare_daily_scalar(value+".0", value, task_text=statement) is True
            assert compare_daily_scalar(str(int(value)+1), value, task_text=statement) is False
            assert compare_daily_scalar(value, value+"0", task_text=statement) is None
            assert compare_daily_scalar(value, value, task_text=statement+"?") is None
