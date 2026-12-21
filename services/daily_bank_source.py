# -*- coding: utf-8 -*-
"""services/daily_bank_source.py — основной банк как источник внутри единой выдачи (шаг 8.2).

Вызывается из daily_tasks.formyla_bank.get_tasks() ПЕРЕД выборкой из JSONL:
если в daily_task_bank есть задачи по ключу (класс, тема, уровень) — берутся они,
недостающее добирает JSONL. Так основной банк становится приоритетным хранилищем
позади уже работающего алгоритма (тема дня по циклу, уровень ученика, норма из анкеты),
а не второй системой со своим планом и расписанием.

Правила:
  * тема передаётся русским названием (как в JSONL) — здесь переводится в theme_id
    через data/theme_titles.json с учётом класса; класс из ключа обязан совпасть;
  * берётся только ТОЧНЫЙ уровень (соседние уровни добирает JSONL по своим правилам);
  * учитываем выдачи из bank_issues и привязанные к банку DailyTaskItem;
  * при сборке DailyTaskSet владельцем ответа будет его DailyTaskItem.
    Самостоятельный вызов по-прежнему регистрирует BankIssue без commit;
  * любая ошибка (нет app context, нет таблицы) -> пустой список, выдача идёт из JSONL.

Отключение без деплоя: DAILY_BANK_PRIORITY=0.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return (os.environ.get("DAILY_BANK_PRIORITY") or "1").strip() != "0"


@lru_cache(maxsize=1)
def _proof_corrections():
    try:
        path = Path(__file__).resolve().parents[1] / "data/daily_proof_corrections.json"
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        logger.exception("Could not read reviewed proof corrections")
        return {}


def _reviewed_correction(task):
    """Only supersede the original record. Preserve teacher edits and saved sets."""
    from services.daily_bank_keys import statement_key
    solution = task.solution or ""
    if not solution:
        return None
    key = hashlib.sha256(statement_key(task.statement).encode()).hexdigest()
    correction = _proof_corrections().get(key)
    if not correction or task.level != correction["level"]:
        return None
    if "previous_answer" in correction and task.answer != correction["previous_answer"]:
        return None
    raw = solution.strip().replace("\r\n", "\n")
    if hashlib.sha256(raw.encode()).hexdigest() == correction["previous"]:
        return correction
    return None


def table_solution(task) -> str:
    return (_reviewed_correction(task) or {}).get("solution", task.solution or "")


def table_answer(task) -> str:
    return (_reviewed_correction(task) or {}).get("answer", task.answer or "")


def table_statement(task) -> str:
    from services.daily_bank_keys import practice_statement
    return practice_statement(task.statement)


@lru_cache(maxsize=1)
def _title_index() -> Dict[tuple, str]:
    """(grade, title) -> theme_id по data/theme_titles.json."""
    try:
        from services.daily_bank_keys import _theme_titles, parse_theme_id
    except Exception:
        return {}
    out: Dict[tuple, str] = {}
    for tid, title in _theme_titles().items():
        parsed = parse_theme_id(tid)
        if parsed and title:
            out[(parsed[0], title.strip())] = tid
    return out


def theme_id_for(grade: int, topic: str) -> Optional[str]:
    """Принимает theme_id или русское название; возвращает theme_id нужного класса или None."""
    from services.daily_bank_keys import parse_theme_id
    t = (topic or "").strip()
    if not t:
        return None
    parsed = parse_theme_id(t)
    if parsed:
        return t if parsed[0] == int(grade) else None
    return _title_index().get((int(grade), t))


def _msk_today():
    return (datetime.utcnow() + timedelta(hours=3)).date()


def pick_from_table(grade: int, topic: str, level: int, count: Optional[int], user_id: int,
                    exclude_texts: Optional[Set[str]] = None, *,
                    for_daily_set: bool = False,
                    history_texts: Optional[Set[str]] = None,
                    olympiad_slug: Optional[str] = None,
                    preferred_round: Optional[str] = None) -> List[Dict[str, Any]]:
    """Задачи точного уровня из daily_task_bank в формате formyla_bank (list[dict]).

    Пустой список — если выключено, тема не распознана, таблица пуста или произошла ошибка.
    """
    # A full candidate pool is read-only. Never issue the whole table.
    if not enabled() or user_id is None:
        return []
    if count is None and not for_daily_set:
        return []
    if count is not None and count <= 0:
        return []
    theme_id = theme_id_for(grade, topic)
    if not theme_id:
        return []

    from models import db, DailyTaskBank, BankIssue

    from services.daily_bank_link import issued_bank_tasks
    issued, prior_texts = issued_bank_tasks(user_id)
    if history_texts is not None:
        history_texts.update(prior_texts)
    rows = (DailyTaskBank.query
            .filter_by(subtopic=theme_id, level=int(level))
            .all())
    from services.daily_bank_keys import unique_fresh_tasks
    rows.sort(key=lambda t: hashlib.md5(f"{user_id}:{t.id}".encode("utf-8")).hexdigest())
    previous = prior_texts.union(exclude_texts or ())
    chosen = unique_fresh_tasks([t for t in rows if (t.answer or "").strip()], issued, previous)
    from services.daily_bank_skills import applies_to, order_practice
    if applies_to(olympiad_slug, grade, theme_id, level):
        chosen = order_practice(chosen, (), olympiad_slug=olympiad_slug, grade=grade, level=level,
                                preferred_round=preferred_round, previous=previous)
    chosen = chosen[:count]
    if not chosen:
        return []

    if not for_daily_set:
        today = _msk_today()
        for t in chosen:
            db.session.add(BankIssue(user_id=user_id, task_id=t.id, subtopic=t.subtopic,
                                     level=t.level, issued_date=today))
        db.session.flush()

    out: List[Dict[str, Any]] = []
    for t in chosen:
        out.append({
            "grade": int(grade),
            "task_text": table_statement(t),
            "correct_answer": table_answer(t),
            "solution": table_solution(t),
            "level": int(t.level),
            "position": t.position,
            "topic": (topic or "").strip(),
            "figure_svg_path": t.svg_path or "",
            "source": "daily_task_bank",
            "bank_task_id": t.id,
        })
    logger.info("daily_bank_source: user=%s %s L%s -> %d из таблицы (нужно %s)",
                user_id, theme_id, level, len(out), count)
    return out
