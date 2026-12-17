"""Регрессии по опубликованным вариантам «Курчатова» 2024/25."""
from pathlib import Path
import json

import pytest

from services import real_probnik

CATALOG = Path(__file__).resolve().parents[1] / "data" / "olymp_catalog"
FINAL = "Заключительный этап"
QUAL = "Отборочный этап"
FINAL_SOURCE = "https://olimpiadakurchatov.ru/upload/files/2025/final_tasks/Kurchatov_Math_2025.pdf"


def _variant(grade, stage):
    matches = [
        v for _, v in real_probnik.variant_codes("kurchatov", grade)
        if v["year"] == 2025 and v["round"] == stage
    ]
    assert len(matches) == 1
    return sorted(matches[0]["tasks"], key=lambda t: int(t["num"]))


@pytest.mark.parametrize("grade, size", [(7, 5), (8, 5), (9, 5), (10, 5), (11, 6)])
def test_2025_finals_are_complete(grade, size):
    tasks = _variant(grade, FINAL)
    assert [str(t["num"]) for t in tasks] == [str(i) for i in range(1, size + 1)]
    for task in tasks:
        assert int(task["grade"]) == grade
        assert task["source"] and task["text"] and task["solution"]
        assert task["answer"].strip("* .")
        assert task["status"] != "needs_review"


def test_grade_nine_teacher_answer_and_missing_last_problem():
    tasks = _variant(9, FINAL)
    assert all(t["source"].split("#")[0] == FINAL_SOURCE for t in tasks)
    teacher = tasks[1]
    assert teacher["uid"].startswith("69e7f83c")
    assert "(p,0)" in teacher["answer"] and "(1,-2)" in teacher["answer"]
    assert "кузнечик" not in teacher["solution"].lower()
    assert "n^2" in tasks[4]["text"]


@pytest.mark.parametrize("grade, answers", [
    (7, ["1012", "3448", "8", "717", "6", "72"]),
    (9, ["17", "6,24", "961", "12788", "12", "8097"]),
])
def test_first_qualifier_variant_does_not_mix_grades(grade, answers):
    tasks = _variant(grade, QUAL)
    assert [t["answer"] for t in tasks] == answers
    assert [int(t["num"]) for t in tasks] == list(range(1, 7))
    assert len({t["source"].split("#")[0] for t in tasks}) == 1


def test_catalog_index_and_uids():
    tasks = json.loads((CATALOG / "kurchatov.json").read_text(encoding="utf-8"))
    index = json.loads((CATALOG / "_index.json").read_text(encoding="utf-8"))
    entry = next(s for s in index if s["slug"] == "kurchatov")
    assert len(tasks) == entry["count"] == len({t["uid"] for t in tasks})
    assert entry["with_figs"] == sum(bool(t["fig_statement"] or t["fig_solution"]) for t in tasks)
