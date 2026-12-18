"""Morning diagnostic texts, exclusions and same-topic fallback."""
import json
from zipfile import ZipFile

import pytest

from services import srez_bank as bank


@pytest.fixture
def rows(monkeypatch):
    monkeypatch.setattr(bank, "_index", {})
    monkeypatch.setattr(bank, "_loaded", False)

    def put(*tasks):
        lines = [json.dumps({"grade": 9, "theme_id": "G9_T07", "level": 2, **t})
                 for t in tasks]
        monkeypatch.setattr(bank, "_read_bank_lines", lambda: lines)

    return put


def test_archived_problem_states_essential_zero_case(rows):
    with ZipFile(bank._BANK_ZIP) as archive, archive.open("FORMYLA_SREZ.jsonl") as stream:
        raw = next(json.loads(line) for line in stream if bank._APPLES_UID.encode() in line)
    rows(raw)
    task, = bank.get_tasks(9, "G9_T07", 2)
    assert task["statement"] == bank._APPLES_CLARIFIED != raw["statement"]
    assert "яблок может не быть" in task["statement"]
    assert task["solution"] == raw["solution"] and task["task_uid"] == raw["task_uid"]
    # 20 disjoint pairs give the lower bound. The alternating sequence attains it.
    example = [0, 2027] * 20 + [0]
    assert all(a + b >= 2027 for a, b in zip(example, example[1:]))
    assert sum(example) == 20 * 2027 == int(task["answer"])
    for previous in (raw["statement"], task["statement"]):
        assert not bank.get_tasks(9, "G9_T07", 2, exclude_texts={previous})


def test_future_revisions_and_other_questions_are_untouched(rows):
    rows(dict(task_uid=bank._APPLES_UID, text="Новое условие", answer=40540),
         dict(task_uid="other", text=bank._APPLES_ORIGINAL, answer=40540))
    assert [t["text"] for t in bank.get_tasks(9, "G9_T07", 2)] == [
        "Новое условие", bank._APPLES_ORIGINAL,
    ]


def test_fill_after_removing_duplicates_and_seen_texts(rows):
    rows(dict(text="старое"), dict(statement="первое"), dict(text=" первое "),
         dict(text=""), dict(level=1, text="старое"), dict(level=1, text="второе"),
         dict(level=3, text="третье"), dict(grade=8, text="иной класс"),
         dict(theme_id="G9_T08", text="другая тема"))
    seen = {"старое"}
    result = bank.get_tasks(9, "G9_T07", 2, count=3, exclude_texts=seen)
    assert [t.get("text") or t["statement"] for t in result] == ["первое", "второе", "третье"]
    assert seen == {"старое"}
    assert not bank.get_tasks(9, "G9_T07", 2, count=0)
