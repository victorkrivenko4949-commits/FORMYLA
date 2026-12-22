"""The test grader diagnoses the first mistake. The reference stays separate."""
import json

import pytest

from services import solution_check_pipeline as pipeline
from services.tutor_diagnosis import MISTAKES


def grade(monkeypatch, mode, *, proof=False, work="Первая строка\nВторая строка", **fields):
    calls = []

    class Checker:
        def generate(self, **kw):
            calls.append(kw)
            data = dict(answer_correct=False, method_correct=True, confidence=0.93,
                        feedback="SECOND-SOLUTION", error_location="SECOND-SOLUTION",
                        error_kind="brackets", error_line=2)
            return json.dumps({**data, **fields})

    monkeypatch.setattr(pipeline, "_pick_deepseek", lambda: (Checker, True))
    verdict = pipeline.check_solution(
        entity_type=mode, user_answer="7", user_solution=work,
        task_text="Докажите утверждение." if proof else "Найдите значение выражения.",
        correct_answer="доказательство" if proof else "777", solution_ref="ONLY-REFERENCE",
    )
    assert len(calls) == 1
    assert "error_kind" in calls[0]["system_prompt"]
    assert "SECOND-SOLUTION" not in str(verdict)
    assert "ONLY-REFERENCE" not in verdict["feedback"] and "777" not in verdict["feedback"]
    assert verdict["solution"] == "ONLY-REFERENCE"
    return verdict


@pytest.mark.parametrize("mode", ["regular", "srez"])
@pytest.mark.parametrize("proof", [False, True])
def test_one_reference_with_actionable_comment(monkeypatch, mode, proof):
    result = grade(monkeypatch, mode, proof=proof)
    assert result["status"] == "success" and result["answer_correct"] is False
    assert result["method_correct"] is True and result["score"] == 0
    assert result["error_kind"] == "brackets"
    assert "Строка 2. " + MISTAKES["brackets"] in result["feedback"]


@pytest.mark.parametrize("fields", [
    {"error_kind": "SECOND-SOLUTION"}, {"error_kind": ["SECOND-SOLUTION"]},
    {"error_kind": None}, {"confidence": 0.4},
])
def test_unknown_diagnosis_does_not_invent_error(monkeypatch, fields):
    result = grade(monkeypatch, "srez", **fields)
    assert result["error_kind"] == "unknown" and "Строка" not in result["feedback"]
    assert MISTAKES["unknown"] in result["feedback"]


def test_no_false_error_on_correct_work_or_made_up_line(monkeypatch):
    ok = grade(monkeypatch, "regular", answer_correct=True)
    assert ok["score"] == 1 and not ok["error_kind"]
    assert MISTAKES["brackets"] not in ok["feedback"]
    assert "Строка" not in grade(monkeypatch, "regular", error_line=12)["feedback"]
    assert grade(monkeypatch, "regular", work="")["error_kind"] == "justification"
    partial = grade(monkeypatch, "srez", answer_correct=True, method_correct=False,
                    error_kind="gap")
    assert partial["score"] == 0.5 and MISTAKES["gap"] in partial["feedback"]


def test_recognized_pages_do_not_claim_an_ocr_line_number(monkeypatch):
    result = grade(monkeypatch, "srez", work="[Распознанное фото-решение]\n2(x+1) = 2x+1")
    assert "Строка" not in result["feedback"] and MISTAKES["brackets"] in result["feedback"]


def test_unavailable_checker_never_copies_reference_into_comment(monkeypatch):
    monkeypatch.setattr(pipeline, "_pick_deepseek", lambda: (None, False))
    result = pipeline.check_solution(entity_type="regular", user_answer="8", user_solution="Я вычислил",
                                     task_text="Задача", correct_answer="777", solution_ref="ONLY-REFERENCE")
    assert result["ai_failure"] and result["answer_correct"] is None
    assert "ONLY-REFERENCE" not in result["feedback"] and "777" not in result["feedback"]


def test_non_test_feedback_unchanged(monkeypatch):
    class Checker:
        def generate(self, **kw):
            assert "error_kind" not in kw["system_prompt"]
            return json.dumps(dict(answer_correct=True, method_correct=True, confidence=1,
                                   feedback="DAILY-COMMENT"))

    monkeypatch.setattr(pipeline, "_pick_deepseek", lambda: (Checker, True))
    result = pipeline.check_solution(entity_type="daily_task", user_answer="12", user_solution="3*4",
                                     task_text="Вычисли произведение.", correct_answer="12")
    assert "DAILY-COMMENT" in result["feedback"]
