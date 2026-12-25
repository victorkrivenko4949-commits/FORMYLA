# -*- coding: utf-8 -*-
"""
services/theme_level_eval.py — THEME_EVAL_V1 (18.10.2026).

Итог по теме после каждых 10 решённых задач дня из банка.

Правило (L — уровень задач в последней десятке, round(mean), 1..4;
C — сколько из этих 10 решено верно):
    C >= 8  -> L + 1  (не выше 4)
    C 6..7  -> L
    C 4..5  -> L - 1  (не ниже 1)
    C 2..3  -> L - 2  (не ниже 1)
    C 0..1  -> 1
Пример: задачи уровня 3, верно 0 -> итог 1.

Десятка объединяет ответы BankIssue и DailyTaskItem. Статистика хранит
всю историю, уровень учитывает полные десятки только после последнего
среза конкретной темы. Раздел учитывает и другие измеренные темы класса.
"""
from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import datetime, time, timezone
from typing import Any, Dict, List, Optional

from models import db
from services.daily_bank_keys import grade_of_theme, is_known_theme, section_of_theme

logger = logging.getLogger(__name__)

BLOCK = 10
EVAL_SIGMA = 0.35


def verdict(level: int, correct: int) -> int:
    """Итоговый уровень темы по десятке: уровень задач + сколько верно."""
    L = max(1, min(4, int(level)))
    c = max(0, min(BLOCK, int(correct)))
    if c >= 8:
        v = L + 1
    elif c >= 6:
        v = L
    elif c >= 4:
        v = L - 1
    elif c >= 2:
        v = L - 2
    else:
        v = 1
    return max(1, min(4, v))


def _norm(s: str) -> str:
    return ' '.join((s or '').replace('ё', 'е').lower().split())


_TITLE_INDEX: Optional[Dict[str, List[str]]] = None


def _title_index() -> Dict[str, List[str]]:
    """normalized title -> [theme_id, ...] (одно название бывает у нескольких классов)."""
    global _TITLE_INDEX
    if _TITLE_INDEX is not None:
        return _TITLE_INDEX
    idx: Dict[str, List[str]] = defaultdict(list)
    try:
        from services.theme_registry import all_themes, theme_title
        for tid, _sec in all_themes():
            idx[_norm(theme_title(tid))].append(tid)
    except Exception as e:  # noqa: BLE001
        logger.warning('[theme_eval] title index failed: %r', e)
    _TITLE_INDEX = dict(idx)
    return _TITLE_INDEX


def theme_id_for(subtopic: str, grade: Optional[int]) -> Optional[str]:
    """Распознать тему. Одноимённые темы разных классов не взаимозаменяемы."""
    raw = subtopic.strip() if isinstance(subtopic, str) else ''
    if is_known_theme(raw):
        return raw if grade is None or grade_of_theme(raw) == grade else None
    ids = _title_index().get(_norm(raw), [])
    if grade is not None:
        ids = [tid for tid in ids if grade_of_theme(tid) == grade]
    return ids[0] if len(ids) == 1 else None


def _load_json(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def _grade(*values):
    for value in values:
        try:
            if 5 <= int(value) <= 11:
                return int(value)
        except (ValueError, TypeError):
            pass
    return None


def _resolve_theme(topics, issued_grade, fallback_grade):
    # Код выдачи содержит класс. У отсутствовавших в старых данных полей
    # класс профиля служит последним резервом для русскоязычных названий.
    for raw in topics:
        if isinstance(raw, str) and is_known_theme(raw.strip()):
            return theme_id_for(raw, issued_grade)
    for raw in topics:
        tid = theme_id_for(raw, issued_grade or fallback_grade)
        if tid:
            return tid
    return None


def item_theme(spec, subtopic, topic, class_level, context, fallback_grade):
    grade = _grade(spec.get('grade'), class_level, _load_json(context).get('grade'))
    return _resolve_theme((spec.get('topic'), subtopic, topic), grade, fallback_grade)


def _answers(user_id, grade):
    """Только проверенные ответы по математике, включая закрытые долги.

    Личные ответы, решения и тексты не нужны для пересчёта. Идентификаторы
    двух таблиц независимы. Только явная связь с банком означает дубль.
    """
    from daily_tasks.models import DailyTaskItem as Item, DailyTaskSet as Daily
    from models import BankIssue as Issue, DailyTaskBank as Bank
    from services.daily_bank_link import linked_task_id
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    direct = (db.session.query(
        Issue.id, Issue.task_id, Issue.subtopic, Issue.level, Issue.is_correct,
        Issue.answered_at, Issue.issued_date, Issue.olympiad_context,
        Bank.subtopic.label('bank_topic'), Bank.level.label('bank_level'))
        .outerjoin(Bank, Bank.id == Issue.task_id)
        .filter(Issue.user_id == user_id, Issue.user_answer.isnot(None),
                Issue.is_correct.isnot(None)))
    for row in direct:
        if any((topic or '').startswith(PROBNIK_BANK_PREFIX)
               for topic in (row.subtopic, row.bank_topic)):
            continue
        tid = _resolve_theme((row.subtopic, row.bank_topic),
                             _grade(_load_json(row.olympiad_context).get('grade')), grade)
        if tid:
            yield (row.answered_at or datetime.combine(row.issued_date, time.min),
                   0, row.id, row.task_id, tid, row.level or row.bank_level, row.is_correct)

    saved = (db.session.query(
        Item.id, Item.subtopic, Item.topic, Item.difficulty_level, Item.is_correct,
        Item.answered_at, Item.gemini_spec_json, Daily.class_level,
        Daily.target_date, Daily.olympiad_context)
        .join(Daily, Daily.id == Item.daily_set_id)
        .filter(Daily.user_id == user_id, Item.user_answer.isnot(None),
                db.or_(Daily.triggered_by.is_(None), Daily.triggered_by != 'logic_start'),
                Item.is_correct.isnot(None), Item.is_calibration.isnot(True),
                Item.is_flagged.isnot(True), Item.status.notin_(('flagged', 'skipped'))))
    for row in saved:
        spec = _load_json(row.gemini_spec_json)
        tid = item_theme(spec, row.subtopic, row.topic, row.class_level, row.olympiad_context, grade)
        if tid:
            yield (row.answered_at or datetime.combine(row.target_date, time.min),
                   1, row.id, linked_task_id(row.gemini_spec_json), tid,
                   row.difficulty_level or spec.get('level'), row.is_correct)


def _measurement(previous):
    """answered_at хранится как наивное UTC. Срез пишет ISO с часовым поясом."""
    try:
        stamp = datetime.fromisoformat(previous.get('measured_at'))
        return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp
    except (ValueError, TypeError, AttributeError):
        return datetime.min


def _collect(user_id, grade, measured):
    from services.theme_registry import theme_title

    groups = defaultdict(list)
    seen = set()
    for stamp, _, _, bank_id, tid, level, correct in sorted(_answers(user_id, grade)):
        if bank_id is not None and bank_id in seen:
            continue
        try:
            level = int(level)
        except (TypeError, ValueError):
            continue
        if not 1 <= level <= 4:
            continue
        if bank_id is not None:
            seen.add(bank_id)
        groups[tid].append((stamp, level, correct))

    title_counts = Counter(theme_title(tid) for tid in groups)
    out = {}
    for tid, history in groups.items():
        # Новый срез задаёт точку отсчёта. Старые ответы остаются видны
        # в статистике, но не могут изменить только что измеренный уровень.
        cutoff = _measurement(measured.get(tid))
        items = [item for item in history if item[0] > cutoff]
        blocks, remainder = divmod(len(items), BLOCK)
        title = theme_title(tid)
        if title_counts[title] > 1:
            title = f'{title} · {grade_of_theme(tid)} класс'
        res = {
            'title': title, 'theme_id': tid, 'section': section_of_theme(tid),
            'answered': len(history), 'correct_total': sum(int(c) for _, _, c in history),
            'blocks': blocks, 'to_next': BLOCK - remainder, 'level': None,
            'last10_level': None, 'last10_correct': None,
        }
        if blocks:
            end = blocks * BLOCK
            last = items[end - BLOCK:end]
            lvl = round(sum(level for _, level, _ in last) / BLOCK)
            cor = sum(int(c) for _, _, c in last)
            res.update(last10_level=lvl, last10_correct=cor, level=verdict(lvl, cor),
                       block_end=last[-1][0].isoformat())
        out[tid] = res
    return {'answered_total': sum(t['answered'] for t in out.values()), 'themes': out}


def collect(user_id: int) -> Dict[str, Any]:
    """Сводка по обоим путям выдачи без записи в базу."""
    from models_curator import CuratorState
    from services.daily_olympiad import user_cycle_grade

    cs = CuratorState.query.filter_by(user_id=user_id).first()
    return _collect(user_id, user_cycle_grade(user_id), _load_json(cs.level_by_theme if cs else None))


def update_from_answers(cs, force: bool = False) -> Dict[str, Any]:
    """Вызов после захвата строки профиля. Транзакцией управляет вызывающая сторона."""
    from services.daily_olympiad import user_cycle_grade

    grade = user_cycle_grade(cs.user_id)
    lbt = _load_json(cs.level_by_theme)
    data = _collect(cs.user_id, grade, lbt)
    now = datetime.utcnow().isoformat()
    touched = set()
    for tid, t in data['themes'].items():
        if t['level'] is None:
            continue
        prev = lbt.get(tid) if isinstance(lbt.get(tid), dict) else {}
        # 11-й ответ не должен повторно применять результат первой десятки.
        # Не перезаписываем prep_state, где параллельно сохраняются цели и учебный цикл.
        if not force and prev.get('block_end') == t['block_end'] and (
                prev.get('last10_level'), prev.get('last10_correct')) == (
                    t['last10_level'], t['last10_correct']):
            continue
        lbt[tid] = {
            **prev, 'mu': float(t['level']), 'sigma': EVAL_SIGMA, 'n': t['answered'],
            'source': 'bank10', 'last10_level': t['last10_level'],
            'last10_correct': t['last10_correct'], 'block_end': t['block_end'], 'updated_at': now,
        }
        touched.add(tid)

    if not touched:
        return data

    lbs = _load_json(cs.level_by_section)
    sections = {section_of_theme(tid) for tid in touched
                if grade is None or grade_of_theme(tid) == grade}
    # Не выбрасываем другие темы, в том числе измеренные только срезом.
    for section in sections:
        levels = []
        for tid, entry in lbt.items():
            if section_of_theme(tid) != section or (grade and grade_of_theme(tid) != grade):
                continue
            try:
                mu = float(entry['mu'])
            except (TypeError, ValueError, KeyError):
                continue
            if 1 <= mu <= 4:
                levels.append(mu)
        if levels:
            prev = lbs.get(section) if isinstance(lbs.get(section), dict) else {}
            lbs[section] = {
                **prev, 'mu': round(sum(levels) / len(levels), 3), 'sigma': EVAL_SIGMA,
                'themes_evaluated': len(levels), 'source': 'bank10', 'updated_at': now,
            }

    cs.level_by_theme = json.dumps(lbt, ensure_ascii=False)
    cs.level_by_section = json.dumps(lbs, ensure_ascii=False)
    cs.level_updated_at = now
    return data


def evaluate_user(user_id: int, force: bool = False) -> Dict[str, Any]:
    """Пересчитать в статистике, в том числе для уже сохранённых исторических ответов."""
    from services.level_engine import lock_level_state

    try:
        cs = lock_level_state(user_id)
        data = update_from_answers(cs, force=force) if cs else collect(user_id)
        db.session.commit()
        return data
    except Exception:
        db.session.rollback()
        logger.exception('[theme_eval] save failed user=%s', user_id)
        raise
