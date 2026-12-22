# -*- coding: utf-8 -*-
"""
Tests for services/ai_tutor_review.py — the AI tutor review pipeline.

Covers 5 scenarios:
  1. blank answer      -> score=0.0, category="blank"
  2. sympy-correct as a numerical hint for the grader
  3. grader unavailable -> neutral score even with a numerical hint
  4. AI-correct        -> mocked DeepSeek says correct
  5. AI-wrong          -> mocked DeepSeek says wrong

These are pure unit tests — no DB, no actual API calls.
"""

import json
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from services.ai_tutor_review import (
    _compute_score,
    _pick_category,
    review_attempt,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _call_review(
    *,
    user_answer: str = "5",
    correct_answer: str = "5",
    solution_ref: str = "",
    user_solution: str = "",
    difficulty_level: int = 5,
    deepseek_available: bool = True,
    deepseek_client_cls: Any = None,
    **kwargs,
) -> Dict[str, Any]:
    """Thin wrapper to reduce boilerplate in tests."""
    return review_attempt(
        task_text="Решите уравнение x + 2 = 7.",
        correct_answer=correct_answer,
        solution_ref=solution_ref,
        user_answer=user_answer,
        user_solution=user_solution,
        difficulty_level=difficulty_level,
        deepseek_available=deepseek_available,
        deepseek_client_cls=deepseek_client_cls,
        **kwargs,
    )


def _mock_deepseek(json_payload: dict) -> type:
    """Build a mock *class* whose .generate() returns a JSON string."""
    raw = json.dumps(json_payload, ensure_ascii=False)
    instance = MagicMock()
    instance.generate.return_value = raw
    cls = MagicMock()
    cls.return_value = instance
    return cls


# ---------------------------------------------------------------------------
# 1) Blank answer
# ---------------------------------------------------------------------------

def test_blank_answer():
    """Empty / whitespace-only answer -> score=0.0, category='blank'."""
    result = _call_review(user_answer="")
    assert result["score"] == 0.0
    assert result["is_correct"] is False
    assert result["category"] == "blank"
    assert result["answer_correct"] is False
    assert result["method_correct"] is False
    assert result["confidence"] == 1.0
    assert result["error_location"] is None
    assert result["needs_escalation"] is False

    # Whitespace-only also counts as blank
    result2 = _call_review(user_answer="   ")
    assert result2["score"] == 0.0
    assert result2["category"] == "blank"


# ---------------------------------------------------------------------------
# 2) The grader receives a numerical hint and decides whether the work is correct
# ---------------------------------------------------------------------------

@patch("services.ai_tutor_review._HAS_SYMPY", True)
@patch("services.ai_tutor_review._compare_with_sympy")
def test_sympy_correct_with_solution(mock_compare):
    """A positive numerical hint and a confirmed method yield full credit."""
    mock_compare.return_value = (True, False)  # (is_correct, needs_ai)
    result = _call_review(
        user_answer="5",
        correct_answer="5",
        user_solution="x = 7 - 2 = 5",
        difficulty_level=5,
        deepseek_client_cls=_mock_deepseek(dict(answer_correct=True, method_correct=True, confidence=1.0)),
    )
    assert result["score"] == 1.0
    assert result["is_correct"] is True
    assert result["answer_correct"] is True
    assert result["method_correct"] is True
    assert result["category"] == "correct"
    assert result["confidence"] == 1.0
    assert result["needs_escalation"] is False


@patch("services.ai_tutor_review._HAS_SYMPY", True)
@patch("services.ai_tutor_review._compare_with_sympy")
def test_sympy_correct_no_solution_high_level(mock_compare):
    """ТЗ FORMYLA: верный ответ без обоснования всегда даёт минимум +1 (score=0.5)."""
    mock_compare.return_value = (True, False)
    result = _call_review(
        user_answer="5",
        correct_answer="5",
        user_solution="",
        difficulty_level=7,
        deepseek_client_cls=_mock_deepseek(dict(answer_correct=True, method_correct=True, confidence=1.0)),
    )
    # По ТЗ FORMYLA: верный ответ без решения -> 0.5 (+1 балл)
    assert result["score"] == 0.5
    assert result["is_correct"] is True
    assert result["answer_correct"] is True
    assert result["method_correct"] is True
    assert result["category"] == "suspicious"
    assert result["needs_escalation"] is False


# ---------------------------------------------------------------------------
# 3) No model verdict
# ---------------------------------------------------------------------------

@patch("services.ai_tutor_review._HAS_SYMPY", True)
@patch("services.ai_tutor_review._compare_with_sympy")
@pytest.mark.parametrize("matched", [False, True])
def test_sympy_hint_cannot_replace_unavailable_grader(mock_compare, matched):
    """Neither a match nor a mismatch settles the grade if the model fails."""
    mock_compare.return_value = (matched, False)
    result = _call_review(
        user_answer="5" if matched else "42",
        correct_answer="5",
        user_solution="",
        deepseek_available=False,
        deepseek_client_cls=None,
        difficulty_level=5,
    )
    mock_compare.assert_called_once()
    assert result["score"] == 0.0
    assert result["is_correct"] is False
    assert result["answer_correct"] is None and result["method_correct"] is None
    assert result["confidence"] == 0.0 and result["category"] == "suspicious"
    assert result["needs_escalation"] is False
    assert "уровень без изменений" in result["feedback"]
    assert "недоступна" in result["feedback"]


# ---------------------------------------------------------------------------
# 4) AI-correct (mocked)
# ---------------------------------------------------------------------------

@patch("services.ai_tutor_review._HAS_SYMPY", False)
@patch("services.ai_tutor_review.math_equivalent", return_value=False)
def test_ai_correct(mock_math):
    """AI returns answer_correct=true, method_correct=true -> score=1.0."""
    mock_ai = _mock_deepseek({
        "answer_correct": True,
        "method_correct": True,
        "confidence": 0.95,
        "error_location": None,
        "feedback": "Отличное решение! Всё верно.",
    })
    result = _call_review(
        user_answer="5",
        correct_answer="5",
        user_solution="x = 7 - 2, x = 5",
        deepseek_client_cls=mock_ai,
        difficulty_level=5,
    )
    assert result["score"] == 1.0
    assert result["is_correct"] is True
    assert result["answer_correct"] is True
    assert result["method_correct"] is True
    assert result["confidence"] == 0.95
    assert result["needs_escalation"] is False
    assert "Отличное" in result["feedback"]


def test_ai_correct_low_confidence_escalation():
    """AI returns low confidence on a proof task at level 7 -> needs_escalation=True."""
    mock_ai = _mock_deepseek({
        "answer_correct": True,
        "method_correct": True,
        "confidence": 0.5,
        "error_location": None,
        "feedback": "Похоже на правду, но не уверен.",
    })
    # proof_mode is auto-detected; use a task_text that triggers proof detection
    result = review_attempt(
        task_text="Докажите, что число 5 является корнем уравнения x + 2 = 7.",
        correct_answer="5",
        solution_ref="",
        user_answer="5",
        user_solution="подстановка x=5: 5+2=7, верно",
        deepseek_client_cls=mock_ai,
        difficulty_level=7,
    )
    # confidence=0.5 < 0.6 AND proof_mode AND level>=7 -> needs_escalation
    assert result["needs_escalation"] is True
    assert result["is_correct"] is True  # score >= 0.5


# ---------------------------------------------------------------------------
# 5) AI-wrong (mocked)
# ---------------------------------------------------------------------------

def test_ai_wrong():
    """ТЗ FORMYLA: неверный ответ -> score=0.0 (минимум 0)."""
    mock_ai = _mock_deepseek({
        "answer_correct": False,
        "method_correct": False,
        "confidence": 0.9,
        "error_location": "Ошибка в раскрытии скобок",
        "feedback": "Неправильно. Начни заново.",
    })
    result = _call_review(
        user_answer="7",
        correct_answer="5",
        user_solution="x = 7 + 2",
        deepseek_client_cls=mock_ai,
        difficulty_level=5,
    )
    assert result["score"] == 0.0
    assert result["is_correct"] is False
    assert result["answer_correct"] is False
    assert result["method_correct"] is False
    assert result["error_location"] == "Ошибка в раскрытии скобок"
    assert result["needs_escalation"] is False


def test_ai_wrong_good_method():
    """ТЗ FORMYLA: неверный ответ -> score=0.0 даже при верном методе."""
    mock_ai = _mock_deepseek({
        "answer_correct": False,
        "method_correct": True,
        "confidence": 0.85,
        "error_location": "Арифметическая ошибка",
        "feedback": "Ход мыслей верный, но в вычислениях ошибка.",
    })
    result = _call_review(
        user_answer="6",
        correct_answer="5",
        user_solution="x = 7 - 2 = 6",
        deepseek_client_cls=mock_ai,
        difficulty_level=5,
    )
    # По ТЗ: ответ НЕверный -> 0.0 (не 0.5)
    assert result["score"] == 0.0
    assert result["is_correct"] is False
    assert result["answer_correct"] is False
    assert result["method_correct"] is True


# ---------------------------------------------------------------------------
# Unit tests for _compute_score
# ---------------------------------------------------------------------------

class TestComputeScore:
    """Прямые unit-тесты для функции оценки (новая шкала ТЗ FORMYLA).

    Шкала:
        неверный ответ                        -> 0.0
        верный ответ + решение + верный метод -> 1.0
        верный ответ без полного решения      -> 0.5  (минимум +1 балл)
    """

    def test_wrong_answer_wrong_method(self):
        # Неверный ответ -> 0.0 (а не −1.0).
        assert _compute_score(answer_correct=False, method_correct=False, has_solution=False, difficulty_level=5) == 0.0

    def test_wrong_answer_good_method(self):
        # Неверный ответ остаётся неверным даже при верном методе -> 0.0.
        assert _compute_score(answer_correct=False, method_correct=True, has_solution=False, difficulty_level=5) == 0.0

    def test_correct_with_solution(self):
        assert _compute_score(answer_correct=True, method_correct=True, has_solution=True, difficulty_level=5) == 1.0

    def test_correct_no_solution_low_level(self):
        # Верный ответ без обоснования -> 0.5 (+1 балл) независимо от уровня.
        assert _compute_score(answer_correct=True, method_correct=True, has_solution=False, difficulty_level=4) == 0.5

    def test_correct_no_solution_mid_level(self):
        assert _compute_score(answer_correct=True, method_correct=True, has_solution=False, difficulty_level=5) == 0.5
        assert _compute_score(answer_correct=True, method_correct=True, has_solution=False, difficulty_level=6) == 0.5

    def test_correct_no_solution_high_level(self):
        # Главный сценарий ТЗ: верный ответ без решения = +1 балл (0.5), не −1.
        assert _compute_score(answer_correct=True, method_correct=True, has_solution=False, difficulty_level=7) == 0.5
        assert _compute_score(answer_correct=True, method_correct=True, has_solution=False, difficulty_level=8) == 0.5


# ---------------------------------------------------------------------------
# Unit tests for _pick_category
# ---------------------------------------------------------------------------

class TestPickCategory:
    """Direct unit tests for the category picker."""

    def test_blank(self):
        assert _pick_category(answer_correct=False, method_correct=False, has_solution=False, difficulty_level=5, score=0.0) == "blank"

    def test_correct(self):
        assert _pick_category(answer_correct=True, method_correct=True, has_solution=True, difficulty_level=5, score=1.0) == "correct"

    @pytest.mark.parametrize("difficulty, category", [
        (3, "correct_no_justification"), (4, "suspicious"), (5, "suspicious"),
    ])
    def test_correct_no_justification(self, difficulty, category):
        assert _pick_category(answer_correct=True, method_correct=True, has_solution=False,
                              difficulty_level=difficulty, score=0.5) == category

    def test_suspicious(self):
        assert _pick_category(answer_correct=True, method_correct=True, has_solution=False, difficulty_level=7, score=0.3) == "suspicious"

    def test_wrong_answer_good_method(self):
        assert _pick_category(answer_correct=False, method_correct=True, has_solution=False, difficulty_level=5, score=0.5) == "wrong_answer_good_method"

    def test_wrong_answer_wrong_method(self):
        assert _pick_category(answer_correct=False, method_correct=False, has_solution=False, difficulty_level=5, score=-1.0) == "wrong_answer_wrong_method"
