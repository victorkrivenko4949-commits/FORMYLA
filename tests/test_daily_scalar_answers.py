"""Local exact values for a daily answer, independent of AI, app and database."""
from collections import Counter
from fractions import Fraction
import hashlib
import json
from pathlib import Path

import pytest

from services.daily_bank_keys import statement_key
from services import daily_scalar_answers as scalar


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests/fixtures/daily_scalar_answers.jsonl"
RECORDS = [json.loads(line) for line in SAMPLE.read_bytes().splitlines() if line]


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cases():
    for record in RECORDS:
        groups = (
            ("main", [record["canonical"]], True),
            ("equivalent", record["also_valid"], True),
            ("wrong", record["invalid"], False),
            ("unknown", record["ambiguous_or_unsupported"], None),
        )
        for name, entries, expected in groups:
            for index, value in enumerate(entries):
                tag = "{}-{}-{}".format(record["row"], name, index)
                yield pytest.param(record["statement_sha256"], value, expected, id=tag)


@pytest.fixture(scope="module")
def bank():
    titles = json.loads((ROOT / "data/theme_titles.json").read_bytes())
    wanted = {r["statement_sha256"]: r for r in RECORDS}
    assert len(wanted) == len(RECORDS) == 103
    assert len(list(cases())) == 249
    assert Counter(r["level"] for r in RECORDS) == {1: 34, 2: 34, 3: 35}
    assert set(scalar._reviewed()) >= set(wanted)
    found = {}
    with (ROOT / "FORMYLA_BANK.jsonl").open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["grade"] != 9 or row["topic"] != titles["G9_T07"]:
                continue
            key = digest(statement_key(row["task_text"]))
            if key not in wanted:
                continue
            assert key not in found
            record = wanted[key]
            assert (row["level"], row["correct_answer"]) == (record["level"], record["original"])
            assert scalar._reviewed()[key]["answer_sha256"] == digest(record["original"])
            assert scalar._reviewed()[key]["canonical"] == record["canonical"]
            found[key] = row
    assert set(found) == set(wanted)
    return found


@pytest.mark.parametrize("key,entered,expected", cases())
def test_reviewed_inputs(bank, key, entered, expected):
    row = bank[key]
    signal = scalar.compare_daily_scalar(
        entered, row["correct_answer"], task_text=row["task_text"]
    )
    assert signal is expected


def explicit(text, canonical, **kw):
    return scalar.compare_daily_scalar(text, canonical, single_value=True, **kw)


def test_refuse_unreviewed_or_stale_reference(bank):
    row = next(iter(bank.values()))
    s = row["task_text"]
    correct = row["correct_answer"]
    assert scalar.compare_daily_scalar("5", "5") is None
    assert scalar.compare_daily_scalar(correct, correct, task_text=s + " другой пример") is None
    assert scalar.compare_daily_scalar("0", "0", task_text=s) is None
    assert scalar.compare_daily_scalar("0", "0", task_text=s, single_value=True) is None
    assert scalar.compare_daily_scalar("5", "5", single_value="yes") is None
    assert scalar.compare_daily_scalar("1,2", "1,2") is None


def test_missing_profile_does_not_authorize_unmarked_answers(tmp_path, monkeypatch):
    path = tmp_path / "not_here.json"
    monkeypatch.setattr(scalar, "_PROFILE", path)
    scalar._reviewed.cache_clear()
    try:
        assert scalar.compare_daily_scalar("5", "5", task_text="задача") is None
        path.write_text("[]", encoding="utf-8")
        scalar._reviewed.cache_clear()
        assert scalar.compare_daily_scalar("5", "5", task_text="задача") is None
        assert explicit("1/4", "0,25") is True
    finally:
        scalar._reviewed.cache_clear()


@pytest.mark.parametrize("value,correct", [
    (" +0.125 ", "1/8"),
    ("Ответ: −12,50", "-25/2"),
    (r"\frac{-1}{2}", "-0,5"),
    (r"\(\dfrac{15}{6}\)", r"$2{,}5$"),
    ("1/2+1/3", "5/6"),
    (r"2\cdot5", "10"),
    ("2 × 5", "10"),
    ("√72", "6√2"),
    (r"\sqrt{108}", "6sqrt(3)"),
    (r"\frac{\sqrt{6}}{6}", "1/√6"),
    ("√2+√8", r"3\sqrt2"),
    ("sqrt(3)+sqrt(2)-sqrt(3)", "√2"),
    ("-√4", "−2"),
    ("√0", "0"),
    ("⁴√0", "0"),
    ("⁴√4", "√2"),
    ("-⁴√16", "-2"),
    (r"\sqrt[4]{8}", "2^(3/4)"),
    ("27^{1/4}", "3^{3/4}"),
    ("√1000000", "1000"),
])
def test_exact_equalities(value, correct):
    assert explicit(value, correct) is True
    assert explicit(correct, value) is True


@pytest.mark.parametrize("value,correct", [
    ("25/2", "25"),
    ("25+1", "25"),
    ("25.0000000001", "25"),
    (r"2\cdot5", "25"),
    ("√25", "25"),
    ("3*3", "3√3"),
    ("6+2", "6√2"),
    ("33", "3√3"),
    ("2+√2", "2-√2"),
    ("⁴√16", "-2"),
    ("√3+√6", "√2+√7"),
    ("1/3", "0,3333333333"),
])
def test_distinct_values(value, correct):
    assert explicit(value, correct) is False


@pytest.mark.parametrize("s", [
    "", " ", "2 5", "25 или 27", "25; 27", "25, 27", "25,0,1", "25=27",
    "25 см", "25\n27", "- 2 5", "25.", "25±1", "25%", "[25]", "{25}",
    "1/0", "0/0", "5/√0", r"\frac{1}{0}", "1/2/3", "1//2", "2**4",
    "sqrt(-1)", "√-3", "√(1+2)", "√(2", r"\sqrt12", r"\frac{1}{2",
    "√2√2", "25x", "25;", "\x0025", "25...", "+", "25++1", "25+",
    "1e25", "NaN", "inf", "a=25", "2^(3/4)+1", "2^3/4", "3+4i",
    "(25)", "0x19", "x", "sin(25)", "25;25", "25+0, 0", "25,00.0",
    25, None, [], {}, True,
])
def test_unrecognised_values_are_not_rejections(s):
    assert explicit(s, "25") is None
    assert explicit("25", s) is None


def test_variable_is_trusted_metadata():
    assert explicit("n = 25", "25", variable="n") is True
    assert explicit("x = 25", "25", variable="n") is None
    assert explicit("n = 25", "25") is None
    assert explicit("25", "25", variable="n|x") is None
    assert explicit("25", "25", variable=[]) is None


def test_resource_limits():
    for text in (
        " " * scalar._MAX_INPUT + "1",
        "9" * (scalar._MAX_DIGITS + 1),
        "√1000001",
        "1000001^(3/4)",
        "1+1+1+1+1",
        "+" * (scalar._MAX_TOKENS + 1),
        "(" * 10000 + "1" + ")" * 10000,
        "2^10000000000",
        r"\sqrt{" * 20 + "1" + "}" * 20,
    ):
        assert explicit(text, "1") is None
    assert explicit("1", "1", task_text="x" * (scalar._MAX_STATEMENT + 1)) is None
    assert explicit("1", "1" * (scalar._MAX_REFERENCE + 1)) is None
    assert explicit("25", "25", task_text="\ud800") is None


def test_rational_grid_and_exact_radicals():
    for a in range(-10, 11):
        for b in range(1, 21):
            value = Fraction(a, b)
            assert explicit(f"{3*a}/{3*b}", str(value)) is True
            assert explicit(f"{3*a+1}/{3*b}", str(value)) is False
    for m in (1, 2, 3, 5, 6, 10, 15, 30):
        for k in range(1, 11):
            assert explicit(f"√{m*k*k}", f"{k}√{m}") is True
            assert explicit(f"√{m}", f"{m}/√{m}") is True
            assert explicit(f"⁴√{m*m}", f"√{m}") is True


def test_grade_nine_new_geometry_and_corrected_polynomial_answers():
    values = json.loads((ROOT / "data/daily_scalar_answers.json").read_bytes())
    expected = values["G9_T18"] | values["G9_T05"]
    assert len(values["G9_T18"]) == 11 and 1 <= len(values["G9_T05"]) <= 2
    seen = set()
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        text, answer = task["task_text"], task["correct_answer"]
        key = digest(statement_key(text))
        if key in expected:
            assert key not in seen
            seen.add(key)
            assert scalar.compare_daily_scalar(answer, answer, task_text=text) is True
            assert scalar.compare_daily_scalar("-1", answer, task_text=text) is False
            assert scalar.compare_daily_scalar(answer, answer, task_text=text+"?") is None
            if answer == "16,25":
                assert scalar.compare_daily_scalar("65/4", answer, task_text=text) is True
            if answer == "60":
                assert scalar.compare_daily_scalar("49", answer, task_text=text) is False
    assert seen == set(expected)
