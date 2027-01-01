# -*- coding: utf-8 -*-
"""Подбор стартовой сложности по тем данным, которые ученик сообщил сам.

Для быстрого старта достаточно класса. Ответы для настройки можно добавить
позже. Полная диагностика остаётся при повторном прохождении и для учеников,
которые уже начали её до появления быстрого старта.
"""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

# ══════════════════════════════════════════════════════════════════════
# ВОПРОС 1: КЛАСС / РОЛЬ
# ══════════════════════════════════════════════════════════════════════

Q1_CLASS = {
    "id": "class",
    "text": "В каком ты классе?",
    "options": [
        {"key": "teacher", "label": "Я учитель",     "value": "teacher", "role": "teacher"},
        {"key": "parent",  "label": "Я родитель",     "value": "parent",  "role": "parent"},
        {"key": "5",       "label": "5 класс",        "value": 5         },
        {"key": "6",       "label": "6 класс",        "value": 6         },
        {"key": "7",       "label": "7 класс",        "value": 7         },
        {"key": "8",       "label": "8 класс",        "value": 8         },
        {"key": "9",       "label": "9 класс",        "value": 9         },
        {"key": "10",      "label": "10 класс",       "value": 10        },
        {"key": "11",      "label": "11 класс",       "value": 11        },
    ],
}

# ══════════════════════════════════════════════════════════════════════
# ВОПРОС 2: ЦЕЛЬ
# ══════════════════════════════════════════════════════════════════════

Q2_GOAL = {
    "id": "goal",
    "text": "Какая у тебя цель?",
    "options": [
        {"key": "school_muni",   "label": "Победить на школьном или муниципальном этапе"},
        {"key": "region",        "label": "Выйти на региональный этап"},
        {"key": "region_prize",  "label": "Стать призёром регионального этапа"},
        {"key": "perechnevye",   "label": "Готовиться к перечневым олимпиадам"},
        {"key": "just_grow",     "label": "Просто регулярно решать и расти"},
        {"key": "dont_know",     "label": "Не знаю"},
    ],
}

# ══════════════════════════════════════════════════════════════════════
# ВОПРОС 3: ОПЫТ ОЛИМПИАД
# ══════════════════════════════════════════════════════════════════════

Q3_EXPERIENCE = {
    "id": "experience",
    "text": "Какой у тебя опыт участия в олимпиадах?",
    "options": [
        {"key": "none",          "label": "Не участвовал"},
        {"key": "participated",  "label": "Участвовал, без результатов"},
        {"key": "school_prize",  "label": "Есть призовые места на школьном или муниципальном этапе"},
        {"key": "region_plus",   "label": "Есть результаты на региональном и выше"},
    ],
}

# ══════════════════════════════════════════════════════════════════════
# ВОПРОС 4: ВРЕМЯ — УБРАН ИЗ АНКЕТЫ (2026-10-23)
# Норма задач фиксированная — 10 в день для всех. Определение оставлено
# для обратной совместимости (старые завершённые сессии/ответы).
# ══════════════════════════════════════════════════════════════════════

Q4_TIME = {
    "id": "time",
    "text": "Сколько времени в день готов уделять занятиям?",
    "options": [
        {"key": "m30",   "label": "30 минут",    "tasks_per_day": 5},
        {"key": "m60",   "label": "Час",          "tasks_per_day": 8},
        {"key": "m90",   "label": "Больше часа",  "tasks_per_day": 10},
    ],
    "removed": True,
}

# ══════════════════════════════════════════════════════════════════════
# ВОПРОС 5: СЛАБЫЕ РАЗДЕЛЫ (можно выбрать несколько)
# ══════════════════════════════════════════════════════════════════════

Q5_WEAK_SECTIONS = {
    "id": "weak_sections",
    "text": "Какие разделы даются сложнее всего? Можно выбрать несколько.",
    "multi": True,
    "options": [
        {"key": "algebra",        "label": "Алгебра"},
        {"key": "number_theory",  "label": "Теория чисел"},
        {"key": "geometry",       "label": "Геометрия"},
        {"key": "combinatorics",  "label": "Комбинаторика"},
        {"key": "logic",          "label": "Логика"},
        {"key": "dont_know",      "label": "Не знаю"},
    ],
}

# ══════════════════════════════════════════════════════════════════════
# ЯКОРНЫЙ ПЛАН (без изменений из P4)
# ══════════════════════════════════════════════════════════════════════

ANCHOR_PLAN = {
    "mu_shift_correct": +0.55,
    "mu_shift_wrong":   -0.65,
    "sigma_gain":        0.30,
}

ANCHOR_SECTION_ORDER = ('algebra', 'number_theory', 'geometry', 'combinatorics', 'logic')

CANONICAL_SECTIONS = ('algebra', 'geometry', 'combinatorics', 'logic', 'number_theory')

SECTION_RU = {
    'algebra': 'алгебра',
    'geometry': 'геометрия',
    'combinatorics': 'комбинаторика',
    'logic': 'логика',
    'number_theory': 'теория чисел',
}

# ══════════════════════════════════════════════════════════════════════
# РЕЗУЛЬТАТ АНКЕТЫ
# ══════════════════════════════════════════════════════════════════════


@dataclass
class IntakeResult:
    """Результат новой анкеты входа."""
    class_level: int                    # 5..11
    goal: Optional[str]                 # None, пока нет выбранной цели
    goal_auto: bool                     # True если цель назначена автоматически
    experience: Optional[str]           # None, пока не спрашивали об опыте
    daily_tasks: int                    # норма основного плана
    weak_sections: List[str]            # список слабых разделов (может быть пустым)
    weak_priority: bool                 # True если приоритет слабых применяется
    prior_mu: float                     # ожидаемый уровень (из якорей)
    prior_sigma: float                  # неопределённость
    anchors: List[dict] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_json(self):
        return asdict(self)


# ══════════════════════════════════════════════════════════════════════
# ВЫЧИСЛЕНИЕ PRIOR (как в onboarding_tree.py, без изменений механики)
# ══════════════════════════════════════════════════════════════════════

# mu из опыта — соответствует старым Q3_OLYMP_REACH значениям
EXPERIENCE_PRIOR = {
    "none":          {"mu": 1.6, "w": 0.9},
    "participated":  {"mu": 2.1, "w": 0.9},
    "school_prize":  {"mu": 2.9, "w": 1.0},
    "region_plus":   {"mu": 3.9, "w": 1.1},
}


def compute_prior(answers: Dict[str, Any], anchors: List[Dict]) -> IntakeResult:
    """Вычислить итоговый результат анкеты.
    
    answers — словарь ответов:
        {"class": "9", "goal": "region", "experience": "school_prize",
         "time": "m60", "weak_sections": ["geometry", "logic"]}
    
    anchors — список результатов якорей:
        [{"correct": True, "section": "algebra", "level": 3, "task_id": 1234}, ...]
    """
    # ── Класс ─────────────────────────────────────────────────────
    class_level = int(answers.get("class", 9))

    # «Не знаю» и пропуск не означают согласия с автоматически выбранной целью.
    goal = answers.get("goal")
    if goal == "dont_know":
        goal = None
    exp_key = answers.get("experience")
    exp_opt = EXPERIENCE_PRIOR.get(exp_key)
    # Середина шкалы 1–4 с высокой неопределённостью. Уровень первого
    # задания на логику всегда 1 и не зависит от этой оценки.
    mu = exp_opt["mu"] if exp_opt else 2.5
    sigma = 1.35 if exp_opt and exp_opt["w"] >= 0.8 else 1.9

    for a in anchors:
        if a.get("skipped"):
            continue
        ok = a.get("correct", False)
        mu += ANCHOR_PLAN["mu_shift_correct"] if ok else ANCHOR_PLAN["mu_shift_wrong"]
        sigma = max(0.45, sigma - ANCHOR_PLAN["sigma_gain"])

    mu = min(4.0, max(1.0, mu))

    # ── Время -> дневная норма ─────────────────────────────────────
    # 2026-10-23: вопрос про время убран из анкеты, норма фиксированная —
    # 10 задач в день для всех (см. services/daily_task_rotation.py).
    daily_tasks = 10

    # ── Слабые разделы ────────────────────────────────────────────
    weak_raw = answers.get("weak_sections", [])
    if isinstance(weak_raw, str):
        weak_raw = [w.strip() for w in weak_raw.split(',') if w.strip()]
    elif isinstance(weak_raw, list):
        # Flatten any nested comma-joined strings within list elements
        flat = []
        for item in weak_raw:
            if isinstance(item, str) and ',' in item:
                flat.extend([w.strip() for w in item.split(',') if w.strip()])
            else:
                flat.append(str(item).strip())
        weak_raw = flat
    weak_sections = [w for w in weak_raw if w != "dont_know"]
    weak_priority = len(weak_sections) > 0 and "dont_know" not in weak_raw

    return IntakeResult(
        class_level=class_level,
        goal=goal,
        goal_auto=False,
        experience=exp_key,
        daily_tasks=daily_tasks,
        weak_sections=weak_sections,
        weak_priority=weak_priority,
        prior_mu=round(mu, 2),
        prior_sigma=round(sigma, 2),
        anchors=anchors,
        raw={"answers": answers, "anchors": anchors},
    )
