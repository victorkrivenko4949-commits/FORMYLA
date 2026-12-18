"""Run the daily review pipeline with a local model double only."""
import json

import pytest

from services import ai_tutor_review as tutor
from services import solution_check_pipeline as grading


@pytest.fixture
def local_checker(monkeypatch):
    class Checker:
        prompts = []
        output = {"answer_correct": False, "method_correct": True, "confidence": 0.9,
                  "feedback": "Проверь достижимость границы."}

        def generate(self, *, prompt, **kwargs):
            self.prompts.append(prompt)
            return json.dumps(self.output)

    monkeypatch.setattr(grading, "_pick_deepseek", lambda: (Checker, True))
    return Checker


@pytest.mark.parametrize("signal", [True, False, None])
def test_local_number_is_only_a_hint(local_checker, monkeypatch, signal):
    calls = []

    def compare(value, reference, **kw):
        calls.append((value, reference, kw["task_text"]))
        return signal

    def unexpected(*args):
        pytest.fail("daily answer was sent to the old number matcher")

    monkeypatch.setattr("services.daily_scalar_answers.compare_daily_scalar", compare)
    monkeypatch.setattr(tutor, "_HAS_SYMPY", True)
    monkeypatch.setattr(tutor, "_compare_with_sympy", unexpected)
    monkeypatch.setattr(tutor, "math_equivalent", unexpected)
    result = grading.check_solution(entity_type="daily_task", task_text="Найдите максимум.",
                                    correct_answer="5", user_answer="5", user_solution="Я получил 5.")
    assert calls == [("5", "5", "Найдите максимум.")]
    assert len(local_checker.prompts) == 1
    prompt = local_checker.prompts[0]
    assert ("Точное сравнение числа" in prompt) == (signal is not None)
    if signal is not None:
        assert ("различаются" in prompt) == (not signal)
    assert result["status"] == "success" and result["is_correct"] is False
    assert result["method_correct"] is True


def test_daily_proof_never_gets_numeric_hint(local_checker, monkeypatch):
    monkeypatch.setattr("services.daily_scalar_answers.compare_daily_scalar", lambda *a, **k: True)
    monkeypatch.setattr(tutor, "is_proof_task", lambda *a: True)
    grading.check_solution(entity_type="daily_task", task_text="Докажите утверждение.",
                           correct_answer="да", user_answer="да", user_solution="Подробное доказательство")
    assert len(local_checker.prompts) == 1
    assert "Точное сравнение числа" not in local_checker.prompts[0]


@pytest.mark.parametrize("mode", ["regular", "srez"])
def test_other_modes_keep_original_review_api(monkeypatch, mode):
    calls = []

    def other(**kw):
        calls.append(kw)
        return dict(is_correct=False, score=0, confidence=1, category="incorrect")

    monkeypatch.setattr(tutor, "review_attempt", other)
    monkeypatch.setattr(grading, "_pick_deepseek", lambda: (None, False))
    grading.check_solution(entity_type=mode, task_text="Сумма?", correct_answer="5",
                           user_answer="2", user_solution="Расчёт")
    assert len(calls) == 1 and "daily_scalar_signal" not in calls[0]


@pytest.mark.parametrize("value", [
    {}, {"answer_correct": 1, "method_correct": True},
    {"answer_correct": "false", "method_correct": False},
    {"answer_correct": True, "method_correct": "false"},
    {"answer_correct": True, "method_correct": True, "confidence": "NaN"},
    {"answer_correct": True, "method_correct": True, "confidence": 1.1},
])
def test_malformed_model_json_cannot_award_or_consume_an_attempt(local_checker, value):
    local_checker.output = value
    result = grading.check_solution(entity_type="daily_task", task_text="Найдите максимум.",
                                    correct_answer="5", user_answer="5", user_solution="Подробное решение")
    assert result["status"] == "failed" and result["ai_failure"]
    assert result["is_correct"] is False
