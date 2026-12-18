"""Exercise the production worksheet index and selection without Flask or a DB."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "FORMYLA_BANK.jsonl"


def _module(name):
    path = ROOT / "teacher" / "worksheets" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


@pytest.fixture
def index(monkeypatch):
    # The normal package imports application routes. This module only needs its path.
    bank = ModuleType("daily_tasks.formyla_bank")
    bank._BANK_PATH = BANK
    monkeypatch.setitem(sys.modules, "daily_tasks.formyla_bank", bank)
    return _module("bank_index")


def _selector(index, monkeypatch):
    worksheets = ModuleType("teacher.worksheets")
    worksheets.bank_index = index
    worksheets.history = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "teacher.worksheets", worksheets)
    return _module("selector")


def _jsonl(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def _row(text, **extra):
    return dict(grade=9, topic="Углы", level=3, task_text=text, **extra)


def test_real_bank_and_saved_worksheets(index, tmp_path, monkeypatch):
    before = hashlib.sha256(BANK.read_bytes()).digest()
    index.load()
    # Сохранённая ссылка открывает ту же задачу о среднем после уточнения.
    clarified = index.get(782718577)
    assert clarified["task_text"] == 'Среднее арифметическое десяти чисел равно $7$, причём первые девять чисел не меньше $5$. Каким наибольшим может быть десятое число?'
    assert clarified["correct_answer"] == "$25$"
    # Frozen before the switch. Any reassignment of a historical task changes this checksum.
    old_texts = [index.get(i)["task_text"] for i in range(1, 16)]
    assert hashlib.sha256("\n".join(old_texts).encode()).hexdigest() == (
        "a28f343b592d1fab63e48f3f8172be0b3e73c188ee0662f3260a9ebdb9695748"
    )
    with BANK.open(encoding="utf-8") as stream:
        texts = {json.loads(line)["task_text"] for line in stream if line.strip()}
    assert len(texts) >= 18_724
    assert {r["task_text"] for r in index.by_id.values()} == texts
    assert all(0 < tid < 2 ** 31 and r[index.ID_FIELD] == tid for tid, r in index.by_id.items())
    assert all(index.topics_for_grade(grade) for grade in range(5, 12))
    assert hashlib.sha256(BANK.read_bytes()).digest() == before

    selector = _selector(index, monkeypatch)
    theme = "Углы и вписанные конфигурации"
    tasks, _ = selector.select_tasks(9, [theme], n=5, level_min=3, level_max=3, seed=7)
    assert len({t["task_id"] for t in tasks}) == 5
    assert all(t["grade"] == 9 and t["level"] == 3 for t in tasks)
    assert all(index.get(t["task_id"])["task_text"] == t["statement"] for t in tasks)
    # Rebuild from reordered rows with another position=1 at the front.
    lookup = {tid: index.get(tid)["task_text"] for tid in range(1, 16)}
    lookup.update({t["task_id"]: t["statement"] for t in tasks})
    subset = [dict(index.get(tid)) for tid in reversed(lookup)]
    index.reset()
    index.load(path=_jsonl(tmp_path / "reordered.jsonl", [_row("Новое условие", position=1)] + subset))
    assert all(index.get(tid)["task_text"] == text for tid, text in lookup.items())


def test_missing_repeated_positions_and_edits(index, tmp_path, monkeypatch):
    path = tmp_path / "merged.jsonl"
    monkeypatch.setattr(index, "BANK_PATH", path)
    original = [_row("А", position=1), _row("Б", position=1), _row("В")]
    _jsonl(path, original)
    index.load()
    saved = {t["task_text"]: tid for tid, t in index.by_id.items()}
    assert len(saved) == 3 and index.get(1) is None
    changed = [
        _row("Г", position=1), _row("В", position=9), _row("Б", solution="Пояснение"),
        dict(original[0], level=2, correct_answer="5"),
    ]
    _jsonl(path, changed)
    index.reset()
    index.load()
    assert len(index.by_id) == 4
    for text, tid in saved.items():
        assert index.get(tid)["task_text"] == text


def test_independently_numbered_bank(index, tmp_path):
    rows = [_row("А", position=1), _row("Б", position=58)]
    index.load(path=_jsonl(tmp_path / "numbered.jsonl", rows))
    assert index.by_id == {1: rows[0], 58: rows[1]}


def test_identity_collision_never_serves_another_problem(index, tmp_path, monkeypatch):
    rows = [_row("А"), _row("Б"), _row("В")]
    keep = index._fingerprint(9, "Углы", "В")
    monkeypatch.setattr(index, "_worksheet_id", lambda key: 1002 if key == keep else 1001)
    index.load(path=_jsonl(tmp_path / "colliding.jsonl", rows))
    assert index.get(1001) is None
    assert [r["task_text"] for r in index.candidates(9, 3)] == ["В"]


def test_malformed_line_does_not_hide_valid_tasks(index, tmp_path):
    p = _jsonl(tmp_path / "with_bad_line.jsonl", [_row("А")])
    with p.open("a", encoding="utf-8") as stream:
        stream.write("not json\n" + json.dumps(_row("Б")) + "\n")
    index.load(path=p)
    assert {t["task_text"] for t in index.by_id.values()} == {"А", "Б"}


def test_standard_library_returns_the_same_ids(index, tmp_path, monkeypatch):
    p = _jsonl(tmp_path / "jsonl.jsonl", [_row("А"), _row("Б", position=1)])
    index.load(path=p)
    saved = index.by_id.copy()
    index.reset()
    monkeypatch.setitem(sys.modules, "msgspec", None)
    index.load(path=p)
    assert index.by_id == saved
