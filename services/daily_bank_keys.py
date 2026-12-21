# -*- coding: utf-8 -*-
"""services/daily_bank_keys.py — единый ключ темы для основного банка (шаг 8, вариант Б).

Решение: ключ темы в daily_task_bank.subtopic — theme_id вида G9_T16, тот же,
что в monthly_cycle, data/theme_to_section.json и data/theme_titles.json.
Класс зашит в префикс, поэтому отдельная колонка grade не требуется, а
задачи одного класса не могут утечь другому: grade_of_theme() сверяется
с классом ученика при выборке.

Чистые функции без Flask/БД — используются загрузчиком, выдачей и тестами.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from functools import lru_cache
from typing import Dict, Optional, Tuple

THEME_RE = re.compile(r"^G(?P<grade>\d{1,2})_T(?P<num>\d{2})$")
CANONICAL_SECTIONS = ("algebra", "number_theory", "geometry", "combinatorics", "logic")
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def parse_theme_id(theme_id: Optional[str]) -> Optional[Tuple[int, int]]:
    """'G9_T16' -> (9, 16); иначе None. Регистр НЕ нормализуется: ключи в
    справочниках в верхнем регистре, и строка 'g9_t16' считается невалидной."""
    if not theme_id:
        return None
    m = THEME_RE.match(theme_id.strip())
    if not m:
        return None
    grade, num = int(m.group("grade")), int(m.group("num"))
    if not (5 <= grade <= 11):
        return None
    return grade, num


def grade_of_theme(theme_id: Optional[str]) -> Optional[int]:
    parsed = parse_theme_id(theme_id)
    return parsed[0] if parsed else None


@lru_cache(maxsize=1)
def _theme_to_section() -> Dict[str, str]:
    path = os.path.join(_DATA_DIR, "theme_to_section.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=1)
def _theme_titles() -> Dict[str, str]:
    path = os.path.join(_DATA_DIR, "theme_titles.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def section_of_theme(theme_id: Optional[str]) -> Optional[str]:
    """Раздел по theme_id из data/theme_to_section.json, регистр ключа сохраняется."""
    if not theme_id:
        return None
    sec = _theme_to_section().get(theme_id.strip())
    return sec if sec in CANONICAL_SECTIONS else None


def title_of_theme(theme_id: Optional[str]) -> Optional[str]:
    if not theme_id:
        return None
    return _theme_titles().get(theme_id.strip())


def is_known_theme(theme_id: Optional[str]) -> bool:
    return parse_theme_id(theme_id) is not None and theme_id.strip() in _theme_to_section()


def title_section_map() -> Dict[str, str]:
    """Русское название темы -> канонический раздел (по theme_titles + theme_to_section).

    Нужно для записи ответов в движок уровня: у задач дня item.topic — это название
    темы, а не раздел (дефект U6 этапа 4). Названия, которые в разных классах
    относятся к разным разделам, НЕ включаются (неоднозначность -> пусть решает
    вызывающий код), поэтому карта безопасна для подмешивания в SECTION_RU_TO_SLUG.
    """
    sections = _theme_to_section()
    out: Dict[str, str] = {}
    conflict: set = set()
    for tid, title in _theme_titles().items():
        sec = sections.get(tid)
        t = (title or "").strip()
        if not t or sec not in CANONICAL_SECTIONS:
            continue
        if t in out and out[t] != sec:
            conflict.add(t)
        out.setdefault(t, sec)
    for t in conflict:
        out.pop(t, None)
    return out


def section_of_title(title: Optional[str]) -> Optional[str]:
    if not title:
        return None
    return title_section_map().get(title.strip())


@lru_cache(maxsize=1)
def _statement_corrections():
    try:
        path = os.path.join(_DATA_DIR, "daily_statement_corrections.json")
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        return data["corrected"], data["same_assignment"]
    except (OSError, ValueError, KeyError, TypeError):
        logging.getLogger(__name__).exception("Reviewed statement corrections unavailable")
        return {}, {}


def practice_statement(text: str) -> str:
    """Keep old SQL rows equivalent to their corrected exercise in the file."""
    text = (text or "").replace("последовательно отразили относительно прямых прямой",
                                "последовательно отразили относительно прямой")
    fixes, _ = _statement_corrections()
    return fixes.get(text, text)


def statement_key(text: str) -> str:
    """Один ключ для условий в JSONL и БД. Сохраняет регистр, числа и знаки."""
    return ' '.join(practice_statement(text).replace('$', '').replace(r'\(', '').replace(r'\)', '').split())


@lru_cache(maxsize=4096)
def assignment_keys(text: str):
    """Match both the source and the math formatting saved by DailyTaskItem.

    Keep statement_key unchanged for reviewed methods and catalogue hashes.
    """
    from services.daily_math_normalize import normalize_math_full

    _, duplicate = _statement_corrections()
    keys = {statement_key(text), statement_key(normalize_math_full(text))}
    return frozenset(keys | {duplicate[k] for k in keys if k in duplicate})


@lru_cache(maxsize=1)
def _reviewed_families():
    """Only group exact, reviewed statements. Never infer a method from a keyword."""
    try:
        with open(os.path.join(_DATA_DIR, "daily_exercise_families.json"), encoding="utf-8") as f:
            data = json.load(f)
        return {key: name for name, keys in data.items() for key in keys}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


PILOT_THEME = "G9_T07"


@lru_cache(maxsize=1)
def reviewed_pilot_skills():
    """Одна разметка методов для очередности внутри занятия и истории выдачи."""
    try:
        with open(os.path.join(_DATA_DIR, "daily_bank_skills.json"), encoding="utf-8") as f:
            data = json.load(f)[PILOT_THEME]
        return {key: info for key, info in data.items() if isinstance(info, dict)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logging.getLogger(__name__).exception("Reviewed skills unavailable")
        return {}


def reviewed_family(text):
    key = hashlib.sha256(statement_key(text).encode()).hexdigest()
    family = _reviewed_families().get(key)
    if family:
        return family
    pilot_family = reviewed_pilot_skills().get(key, {}).get("family")
    return f"{PILOT_THEME}:{pilot_family}" if pilot_family else None


# These exact, reviewed exercises are useful as a reserve at their recorded
# level, but only require direct substitution into a formula.
WARMUP_FAMILIES = frozenset({"parallelogram_base_height", "cube_surface"})
WARMUP_PATTERNS = frozenset("reviewed:" + family for family in WARMUP_FAMILIES)


def _number_pattern(text: str) -> str:
    family = reviewed_family(text)
    if family:
        return "reviewed:" + family
    return re.sub(r"\d+", "#", statement_key(text))


def prefer_different_patterns(tasks, text_of, previous=(), assigned=()):
    """Prefer a mix of statements without dropping valid numerical variations.

    A change of numbers alone can produce a new problem. Keep such tasks as
    reserves at the same grade and difficulty, preserving the seeded order.
    """
    past = {_number_pattern(text) for text in previous}
    seen = {_number_pattern(text) for text in assigned}
    new, familiar, reserves, warmups = [], [], [], []
    for task in tasks:
        pattern = _number_pattern(text_of(task))
        if pattern in WARMUP_PATTERNS:
            warmups.append(task)
        elif pattern in seen:
            reserves.append(task)
        elif pattern in past:
            familiar.append(task)
        else:
            new.append(task)
        seen.add(pattern)
    return new + familiar + reserves + warmups


def unique_fresh_tasks(tasks, issued, exclude_texts=()):
    """Исключить дубли до записи BankIssue, сохраняя порядок отбора."""
    from services.daily_bank_hold import is_deferred

    seen = {key for text in exclude_texts for key in assignment_keys(text)}
    seen.update(key for t in tasks if t.id in issued for key in assignment_keys(t.statement))
    history = seen.copy()
    result = []
    # Prefer the original with its reviewed archive link over a rewording.
    _, duplicates = _statement_corrections()
    for task in sorted(tasks, key=lambda row: statement_key(row.statement) in duplicates):
        keys = assignment_keys(task.statement)
        grade = grade_of_theme(getattr(task, 'subtopic', None))
        if "" not in keys and seen.isdisjoint(keys) and not is_deferred(grade, task.statement):
            seen.update(keys)
            result.append(task)
    return prefer_different_patterns(result, lambda t: t.statement, previous=history)
