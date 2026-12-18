"""Проверки отдельных привязок без Flask и базы данных."""
from collections import Counter
import csv
from itertools import product
import json
from math import isqrt, prod
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT

from services import daily_reviewed_topics as link

TITLES = json.loads((BANK / "data/theme_titles.json").read_bytes())
ALL_ACTIVE = json.loads((ROOT / "data/daily_reviewed_topics.json").read_bytes())["tasks"]
with (ROOT / "docs/DAILY_NONCANONICAL_DECISIONS.tsv").open(encoding="utf-8") as f:
    DECISIONS = list(csv.DictReader(f, delimiter="\t"))
INDEX = {row["statement_sha256"]: row for row in DECISIONS}
ACTIVE = {k: v for k, v in ALL_ACTIVE.items() if k in INDEX}


@pytest.fixture(scope="module")
def bank():
    return [json.loads(line) for line in (BANK / "FORMYLA_BANK.jsonl").read_bytes().splitlines() if line.strip()]


@pytest.fixture(scope="module")
def examples(bank):
    found = {}
    for row in bank:
        sid = link.statement_sha256(row["task_text"])
        decision = INDEX.get(sid)
        if decision and row["grade"] == int(decision["grade"]):
            # Это исторический указатель для аудита, а не позиция в текущем JSONL.
            audit_id = int(decision["audit_row"])
            assert audit_id not in found
            found[audit_id] = row
    return found


def test_review_manifest_covers_complete_sample(examples):
    assert link._load()[2] == ALL_ACTIVE
    assert len(DECISIONS) == len(INDEX) == len(examples) == 376
    assert Counter(row["grade"] for row in DECISIONS) == {"5":135, "7":54, "8":50, "9":137}
    assert {k for k, row in INDEX.items() if row["decision"] == "include"} == set(ACTIVE)
    for row in examples.values():
        review = INDEX[link.statement_sha256(row["task_text"])]
        assert review["content_sha256"] == link.content_sha256(row)
        assert review["reason"].strip()
        assert review["topic"] == row["topic"]
        assert review["level"] == str(row["level"])
        expected = review["theme_id"] or None
        assert link.reviewed_theme_id(row) == expected
        if expected:
            assert TITLES[expected] == ACTIVE[review["statement_sha256"]]["target_title"]
            assert link.grade_of_theme(expected) == row["grade"]


def test_exact_positive_and_negative_controls(examples):
    approved = {
        1087: "G5_T11", 1088: "G5_T11", 1114: "G5_T11", 1928: "G5_T12",
        1929: "G5_T12", 1932: "G5_T12", 1934: "G5_T12", 1944: "G5_T12",
        1956: "G5_T12", 1979: "G5_T12", 6230: "G7_T11", 6238: "G7_T11",
        6241: "G7_T11", 6250: "G7_T11", 6257: "G7_T11", 6261: "G7_T11",
        6281: "G7_T11", 8870: "G8_T11", 8871: "G8_T11", 8874: "G8_T11",
        8886: "G8_T11", 8895: "G8_T11", 8904: "G8_T11", 8919: "G8_T11",
        13025: "G9_T01", 13027: "G9_T01", 13029: "G9_T02", 13030: "G9_T04",
        13032: "G9_T02", 13033: "G9_T04", 13035: "G9_T02", 13036: "G9_T01",
        13038: "G9_T01", 13043: "G9_T14", 13069: "G9_T01",
    }
    assert len(ACTIVE) == len(approved)
    assert {i: link.reviewed_theme_id(row) for i, row in examples.items()
            if link.reviewed_theme_id(row)} == approved
    # Ни один из случаев нельзя восстановить по названию темы или простому совпадению слов.
    for i in [1084, 1109, 1152, 1920, 1939, 6275, 8905, 12947, 12985,
              13031, 13039, 13047, 13053, 13055, 13057, 13060, 13066, 13070, 13072, 13073, 13079]:
        assert link.reviewed_theme_id(examples[i]) is None


def test_no_grade_leaks_or_incidental_duplicates(bank):
    valid = {(link.grade_of_theme(key), name) for key, name in TITLES.items()}
    keys = Counter()
    permitted = Counter()
    for row in reversed(bank):
        key = (row["grade"], link.statement_sha256(row["task_text"]))
        keys[key] += 1
        target = link.reviewed_theme_id(row)
        if target:
            assert (row["grade"], row["topic"]) not in valid
            assert link.grade_of_theme(target) == row["grade"]
            permitted[key] += 1
    assert len(permitted) == len(ALL_ACTIVE) == 170
    assert all(keys[key] == count == 1 for key, count in permitted.items())


def test_changes_fail_closed_without_binding_positions(examples):
    for row in examples.values():
        actual = link.reviewed_theme_id(row)
        if not actual:
            continue
        assert link.reviewed_theme_id(dict(row, position=-700, generated_at="2029-01-01")) == actual
        for key, new in (("grade", 10), ("grade", str(row["grade"])), ("level", True),
                         ("level", 5-row["level"]), ("topic", TITLES[actual]),
                         ("topic", row["topic"]+" "), ("task_text", row["task_text"]+"!"),
                         ("task_text", row["task_text"]+"$"), ("solution", "Другое решение"),
                         ("correct_answer", "0!"), ("figure_svg_path", "other.svg"),
                         ("verified", False), ("failed", True)):
            assert link.reviewed_theme_id({**row, key:new}) is None
        for field in ("task_text", "topic", "grade", "level", "correct_answer", "solution"):
            assert link.reviewed_theme_id({k:v for k,v in row.items() if k != field}) is None
    assert link.reviewed_theme_id(None) is None


def test_reject_broken_target(examples, monkeypatch):
    row = examples[13030]
    sid = link.statement_sha256(row["task_text"])
    record = ACTIVE[sid]
    for target in ("G10_T04", "G9_T99", "G9_T01", "g9_t04", None):
        entry = dict(record, theme_id=target)
        monkeypatch.setattr(link, "_load", lambda: (TITLES, set(), {sid:entry}))
        assert link.reviewed_theme_id(row) is None


def test_junior_math(examples):
    # Разные постановки с одинаковым методом проверяем без подстановки поля ответа.
    def check(i, value):
        assert examples[i]["correct_answer"] == str(value)

    check(1087, len(range(10, 100)))
    check(1088, len(set(product("ОР", repeat=7))))
    check(1114, sum(1 for a in range(9) for b in range(a+1, 9) if b-a not in (1, 8)))
    for i, colors, wanted in ((1928,12,2), (1929,7,3), (6241,6,2), (6261,4,3), (8919,12,3)):
        check(i, colors * (wanted-1) + 1)
    for i, modulus in ((1932,7), (1934,6), (6250,9), (8886,5), (8895,4)):
        assert len({n % modulus for n in range(1, modulus+1)}) == modulus
        check(i, modulus+1)
    assert examples[1944]["correct_answer"] == "Да" and 9 > 8
    for i, n, k in ((1956,22,6), (1979,53,12), (6230,21,4), (6238,64,12),
                    (6257,28,4), (6281,29,7), (8870,21,5), (8871,53,4),
                    (8874,16,7), (8904,70,12)):
        q, r = divmod(n, k)
        allocation = [q+1]*r + [q]*(k-r)
        assert sum(allocation) == n > k*(max(allocation)-1)
        check(i, max(allocation))


def test_grade9_divisibility_and_processes(examples):
    def digits(n):
        return sum(map(int, str(n)))

    for n in range(6000):
        assert (n-digits(n)) % 9 == 0
        if n % 9 == 0:
            assert (n+digits(n)) % 9 == 0
        if n > 0:
            assert n+digits(n) > n
    assert examples[13025]["correct_answer"].startswith("Нет")
    values = []
    for i in range(100):
        r7 = 0 if i < 10 else (1 if i < 40 else 2)
        r13 = 0 if i < 20 else (1 if i < 60 else 2)
        offset = next(k for k in range(91) if k % 7 == r7 and k % 13 == r13)
        values.append(91*(i+3) + offset)
    assert len(set(values)) == 100
    assert [sum(n % p == r for n in values) for p in (7,13) for r in (0,1)] == [10,30,20,40]
    assert sum(100<n<200 for n in values) == int(examples[13027]["correct_answer"]) == 0
    least = next(n for length in range(1, 7) for t in product("35", repeat=length)
                 if (n:=int("".join(t))) % 77 == 0)
    assert least == int(examples[13036]["correct_answer"]) == 333333
    first = next(n for n in range(10, 113) if all(j % digits(j) == 0 for j in range(n, n+3)))
    assert str(first) in examples[13038]["correct_answer"] and first == 110
    counts = Counter(k % 11 for k in range(1,101))
    size = 1+sum(max(counts[i], counts[-i%11]) for i in range(1,6))
    assert size == int(examples[13069]["correct_answer"]) == 47
    # Две крайние стратегии слияния вместо подстановки итоговой формулы.
    for reverse in [True, False]:
        values = list(range(1, 10))
        while len(values) > 1:
            values.sort(reverse=reverse)
            a, b = values.pop(), values.pop()
            values.append(a*b+a+b)
        assert values == [3628799] and str(values[0]) in examples[13043]["correct_answer"]


def test_grade9_digits_and_factors(examples):
    squares = {n for n in range(1,51) if any(n % (d*d)==0 for d in range(2, isqrt(n)+1))}
    first = min(n for n in squares if {n+1,n+2} <= squares)
    assert first == 48 and f"n={first}" in examples[13029]["correct_answer"]
    mirrors = [n for n in range(1000,10000) if str(n)==str(n)[::-1] and n%13==0]
    assert sum(mirrors)%1000 == int(examples[13030]["correct_answer"]) == 45
    def divisors(n):
        return sum(n % k == 0 for k in range(1,n+1))
    composite = [n for n in range(1,120) if divisors(n)>2]
    impossible = set(range(1,120))-{x+y for x in composite for y in composite}
    assert max(impossible) == 11 and examples[13032]["correct_answer"] == "11."
    digits = [list(map(int, str(n))) for n in range(1000,10000)]
    assert sum(sum(row)==prod(row) for row in digits) == int(examples[13033]["correct_answer"]) == 12
    first = next(n for n in range(1,36) if divisors(n) == divisors(n+1) == divisors(n+2))
    assert first == int(examples[13035]["correct_answer"]) == 33


def test_all_239_junior_answers_under_intended_interpretation(examples):
    """Проверка ответов в исходной выборке. На состав списка включения не влияет."""
    from math import comb, perm
    import re

    checked = 0
    for audit_id, row in examples.items():
        if row["grade"] == 9:
            continue
        s = row["task_text"].lower().replace("$", "")
        args = [int(n) for n in re.findall(r"\d+", s)]
        if "колоды" in s or "мороженого" in s:
            expected = comb(*args)
        elif "выбрать" in s and "предмет" in s:
            expected = comb(*reversed(args))
        elif "диагоналей" in s:
            expected = comb(args[0], 2)-args[0]
        elif "монету" in s:
            expected = 2 ** args[0]
        elif "сколько всего существует" in s:
            expected = 90 if "двузначных" in s else 900
        elif "если цифры" in s:
            expected = (args[1]-args[0]+1) ** (2 if "двузначных" in s else 3)
        elif "команд" in s or "рукопожатий" in s:
            expected = comb(args[0], 2)
        elif "стульях" in s:
            expected = perm(*reversed(args))
        elif "носк" in s:
            target = 3 if "три носка" in s else 2 if "два носка" in s else args[-1]
            assert target in {2,3,4}
            expected = args[0]*(target-1)+1
        elif "остатком" in s:
            expected = args[0]+1
        elif "разность которых" in s:
            expected = "Да" if args[0] > args[1] else "Нет"
        else:
            assert any(word in s for word in ("шар", "месяц", "день недели", "сезон"))
            k = 7 if "день недели" in s else 12 if "месяц" in s else 4 if "сезон" in s else args[1]
            expected = (args[0]+k-1)//k
        assert str(expected) == row["correct_answer"], (audit_id, s)
        checked += 1
    assert checked == 239


def test_only_approved_exercises_reach_a_canonical_index(tmp_path, monkeypatch, examples):
    from daily_tasks import formyla_bank as reader

    path = tmp_path / "legacy.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in examples.values()), encoding="utf-8")
    monkeypatch.setattr(reader, "_BANK_PATH", path)
    monkeypatch.setattr(reader, "_loaded", False)
    monkeypatch.setattr(reader, "_index", {})
    monkeypatch.setattr(reader, "_fallback_disabled", lambda: False)
    reader.load()
    for row in examples.values():
        topic = link.reviewed_theme_id(row)
        historic = (row["grade"], row["topic"], row["level"])
        assert row in reader._index[historic]
        if topic:
            target = TITLES[topic]
            options = reader._collect(row["grade"], target, [row["level"]], None)[row["level"]]
            assert any(r["task_text"] == row["task_text"] and r["topic"] == target for r in options)
    included = [link.statement_sha256(row["task_text"])
                for (grade, title, level), group in reader._index.items()
                if any(name == title and link.grade_of_theme(k) == grade
                       for k, name in TITLES.items())
                for row in group]
    assert set(included) == set(ACTIVE) and len(included) == len(ACTIVE)
