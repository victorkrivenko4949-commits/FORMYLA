# -*- coding: utf-8 -*-
"""Единая выдача задач дня: daily_task_bank (приоритет) + FORMYLA_BANK.jsonl (страховка).

Шаг 8.2 (вариант Б). get_tasks() — единственная точка выборки для pick_daily_set:
  1. сначала задачи ТОЧНОГО уровня из таблицы daily_task_bank по ключу
     (класс, тема, уровень) через services.daily_bank_source (DAILY_BANK_PRIORITY=0 выключает);
  2. недостающее — из FORMYLA_BANK.jsonl по прежним правилам.
Таблица пуста или недоступна -> поведение байт в байт как раньше.

JSONL включён по умолчанию, отключается только явно: FORMYLA_JSONL_FALLBACK=0
-> has_rows() -> False и JSONL-часть get_tasks() -> [].

Логика выборки из JSONL: точный уровень, затем смесь из соседних уровней,
затем level±2, затем повторы.

Доля соседей при нехватке точного уровня:
  * ячейка точного уровня есть, но задач не хватает -> LOWER_SHARE (70% снизу);
  * ячейка точного уровня ПУСТАЯ (дырка в банке, например геометрия L3 после
    чисток #36/#116) -> HOLE_LOWER_SHARE (по умолчанию 40% снизу, 60% сверху),
    чтобы ученик уровня 3 не получал подборку почти целиком из уровня 2.
    Переопределяется переменной окружения FORMYLA_BANK_HOLE_LOWER_SHARE (0..1).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from services.daily_bank_keys import assignment_keys, prefer_different_patterns

logger = logging.getLogger(__name__)
_BANK_PATH: Path = Path(__file__).resolve().parents[1] / "FORMYLA_BANK.jsonl"
_index: Dict[Tuple[int, str, int], List[Dict[str, Any]]] = {}
_loaded = False
_disabled_logged = False

# jsonl-банк включён по умолчанию; выключается только FORMYLA_JSONL_FALLBACK=0.
FALLBACK_ENABLED = os.environ.get("FORMYLA_JSONL_FALLBACK", "1").strip() != "0"

# Доля добора из уровня ниже при нехватке точного уровня (остальное — из уровня выше).
LOWER_SHARE = 0.7


def _hole_lower_share() -> float:
    """Доля добора снизу, когда ячейка точного уровня пуста целиком."""
    raw = (os.environ.get("FORMYLA_BANK_HOLE_LOWER_SHARE") or "").strip()
    try:
        val = float(raw) if raw else 0.4
    except ValueError:
        val = 0.4
    return max(0.0, min(1.0, val))


HOLE_LOWER_SHARE = _hole_lower_share()


def _fallback_disabled() -> bool:
    global _disabled_logged
    if FALLBACK_ENABLED:
        return False
    if not _disabled_logged:
        logger.info("formyla_bank: FORMYLA_BANK.jsonl отключён (FORMYLA_JSONL_FALLBACK=0)")
        _disabled_logged = True
    return True


def load() -> None:
    """Load and index the JSONL bank once per process."""
    global _loaded, _index
    if _loaded or _fallback_disabled():
        return
    if not _BANK_PATH.exists():
        logger.warning("formyla_bank: %s not found", _BANK_PATH)
        return
    index: Dict[Tuple[int, str, int], List[Dict[str, Any]]] = {}
    from services.daily_bank_keys import title_of_theme
    from services.daily_bank_source import theme_id_for
    from services.daily_reviewed_topics import reviewed_theme_id
    from services.daily_bank_hold import is_deferred

    aliases = 0
    with open(_BANK_PATH, "r", encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
                if not isinstance(d, dict):
                    continue
                topic = (d.get("topic") or "").strip()
                if not topic:
                    continue
                key = (int(d["grade"]), topic, int(d["level"]))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                continue
            if is_deferred(key[0], d.get("task_text") or ""):
                continue
            index.setdefault(key, []).append(d)
            if theme_id_for(key[0], topic) is None:
                title = title_of_theme(reviewed_theme_id(d))
                if title and title != topic:
                    # Keep historical topic lookups and worksheet identities intact.
                    index.setdefault((key[0], title, key[2]), []).append(dict(d, topic=title))
                    aliases += 1
    _index = index
    _loaded = True
    logger.info("formyla_bank: loaded %d tasks for %d keys",
                sum(map(len, _index.values())) - aliases, len(_index))


def has_rows() -> bool:
    if _fallback_disabled():
        return False
    load()
    return bool(_index)


def _student_grade(user_id: Optional[int], supplied_grade: int) -> int:
    """Prefer the completed intake class over an outdated caller default."""
    if user_id is None:
        return supplied_grade
    try:
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if not cs:
            return supplied_grade
        prep = cs.prep_state
        if isinstance(prep, str):
            prep = json.loads(prep)
        if not isinstance(prep, dict):
            return supplied_grade
        intake = prep.get("intake") or prep.get("onboarding") or {}
        if not isinstance(intake, dict) or not intake.get("completed"):
            return supplied_grade
        class_level = intake.get("class_level") or intake.get("grade")
        if class_level is None:
            return supplied_grade
        grade = int(class_level)
        if 5 <= grade <= 11:
            if grade != supplied_grade:
                logger.warning("formyla_bank: correcting caller grade %s -> %s for user %s",
                               supplied_grade, grade, user_id)
            return grade
    except (ValueError, TypeError, json.JSONDecodeError):
        pass
    except Exception:
        logger.exception("formyla_bank: could not read intake grade for user %s", user_id)
    return supplied_grade


def _task_text(task: Dict[str, Any]) -> str:
    return (task.get("task_text") or task.get("statement") or "").strip()


def _collect(grade: int, topic: str, levels: List[int],
             exclude_positions: Optional[Set[int]]) -> Dict[int, List[Dict[str, Any]]]:
    seen_positions: Set[Tuple[int, int]] = set()
    seen_texts: Set[str] = set()
    out: Dict[int, List[Dict[str, Any]]] = {lv: [] for lv in levels}
    for lv in levels:
        for task in _index.get((grade, topic, lv), ()):
            keys = assignment_keys(_task_text(task))
            if "" in keys or not seen_texts.isdisjoint(keys):
                continue
            try:
                position = int(task.get("position"))
            except (ValueError, TypeError):
                position = None
            if exclude_positions and position in exclude_positions:
                continue
            key = (lv, position) if position is not None else None
            if key is not None and key in seen_positions:
                continue
            if key is not None:
                seen_positions.add(key)
            seen_texts.update(keys)
            out[lv].append(task)
    return out


def _shuffle(tasks: List[Dict[str, Any]], lv: int, user_id: Optional[int], day_part: int) -> List[Dict[str, Any]]:
    if user_id is None:
        return sorted(tasks, key=lambda t: int(t.get("position") or 0))

    def order(task):
        key = task.get('position')
        if key is None:
            key = _task_text(task)
        return hashlib.md5(f"{user_id}:{day_part}:{lv}:{key}".encode("utf-8")).hexdigest()

    return sorted(tasks, key=order)


def _take(pool: Dict[int, List[Dict[str, Any]]], lv: int, n: int) -> List[Dict[str, Any]]:
    if n <= 0 or lv not in pool:
        return []
    picked, pool[lv] = pool[lv][:n], pool[lv][n:]
    return picked


def _from_main_bank(grade: int, topic: str, level: int, count: Optional[int],
                    user_id: Optional[int], exclude_texts: Optional[Set[str]],
                    history_texts: Set[str], *,
                    olympiad_slug: Optional[str] = None,
                    preferred_round: Optional[str] = None) -> List[Dict[str, Any]]:
    """Шаг 8.2: задачи точного уровня из daily_task_bank. Любая ошибка -> []."""
    if user_id is None or (count is not None and count <= 0):
        return []
    try:
        from services.daily_bank_source import pick_from_table
        return list(pick_from_table(grade, topic, level, count, user_id, exclude_texts,
                                    for_daily_set=True, history_texts=history_texts,
                                    olympiad_slug=olympiad_slug, preferred_round=preferred_round) or [])
    except Exception as _tbl_err:
        logger.warning("formyla_bank: daily_task_bank недоступен, выдача из JSONL: %s", _tbl_err)
        return []


def fresh_level_candidates(grade, topic, level, *, user_id, exclude_texts, day_seed):
    """Scan one exact cell without issuing tasks or borrowing from other levels."""
    from services.daily_bank_keys import assignment_keys

    history = set()
    rows = _from_main_bank(grade, topic, level, None, user_id, exclude_texts, history)
    if _fallback_disabled():
        return rows
    load()
    seen = {key for text in history.union(exclude_texts or ()) for key in assignment_keys(text)}
    for row in rows:
        seen.update(assignment_keys(_task_text(row)))
    fresh = _collect(grade, topic, [level], None)[level]
    return rows + [t for t in _shuffle(fresh, level, user_id, day_seed or 0)
                   if seen.isdisjoint(assignment_keys(_task_text(t)))]


def _replaceable_table_rows(tasks, previous):
    """Replace duplicate variants before touching the first one in a set."""
    from services.daily_bank_keys import WARMUP_FAMILIES, reviewed_family

    seen = set()
    repeats = []
    reserves = []
    for i, task in enumerate(tasks):
        family = reviewed_family(_task_text(task))
        if not family:
            continue
        if family in seen:
            repeats.append(i)
        elif family in WARMUP_FAMILIES or (
            family in {"point_reflections", "cyclic_apb"}
            and any(reviewed_family(s) == family for s in previous)
        ):
            reserves.append(i)
        seen.add(family)
    return repeats + reserves


def _vary_reviewed_tasks(tasks, replaceable, fresh, count):
    # Reserve open slots first. Swap only for the exact-level rows that
    # will actually be drawn, even if archive ranking promoted an old pattern.
    from services.daily_bank_keys import WARMUP_PATTERNS, _number_pattern
    used = {_number_pattern(_task_text(row)) for row in tasks}
    available, reserve = [], []
    for row in fresh:
        key = _number_pattern(_task_text(row))
        if key in used or key in WARMUP_PATTERNS:
            reserve.append(row)
            continue
        available.append(row)
        used.add(key)
    room = max(0, len(available) - (count - len(tasks)))
    if not room:
        return tasks, fresh
    replaced = set(replaceable[:room])
    kept = [task for i, task in enumerate(tasks) if i not in replaced]
    return kept, available + reserve


def get_tasks(grade: int, topic: str, level: int,
              count: int = 5, user_id: Optional[int] = None,
              exclude_positions: Optional[Set[int]] = None,
              exclude_texts: Optional[Set[str]] = None,
              day_seed: Optional[int] = None, *,
              use_plan_grade: bool = False,
              olympiad_slug: Optional[str] = None,
              preferred_round: Optional[str] = None) -> List[Dict[str, Any]]:
    """Pick same-grade, same-topic tasks of the requested level.

    Сначала daily_task_bank (точный уровень), затем добор из JSONL.
    """
    if count <= 0:
        return []
    if not use_plan_grade:
        grade = _student_grade(user_id, grade)
    topic = (topic or "").strip()
    if not topic:
        return []
    if topic.startswith(f"G{grade}_T"):
        try:
            from services.theme_registry import theme_title
            topic = theme_title(topic)
        except ImportError:
            pass

    # ── 1. Основной банк: точный уровень ────────────────────────────────
    history_texts: Set[str] = set()
    from_table = _from_main_bank(grade, topic, level, count, user_id, exclude_texts,
                                 history_texts, olympiad_slug=olympiad_slug, preferred_round=preferred_round)
    from_table = from_table[:count]
    replaceable = _replaceable_table_rows(from_table, history_texts.union(exclude_texts or ()))
    if len(from_table) == count and not replaceable:
        return from_table

    # ── 2. JSONL: добор ─────────────────────────────────────────────
    if _fallback_disabled():
        return from_table
    load()

    levels = [level] + [lv for lv in (level - 1, level + 1, level - 2, level + 2)
                        if 1 <= lv <= 4 and lv != level]
    day_part = int(day_seed) if day_seed else 0
    excluded = {key for text in (exclude_texts or ()) for key in assignment_keys(text)}
    current_texts = {key for t in from_table for key in assignment_keys(_task_text(t))}
    # Запасные повторы из JSONL не дублируют задачи, уже выданные из таблицы.
    current_texts.update(key for text in history_texts for key in assignment_keys(text))
    by_level = _collect(grade, topic, levels, exclude_positions)
    fresh: Dict[int, List[Dict[str, Any]]] = {}
    repeats: Dict[int, List[Dict[str, Any]]] = {}
    for lv in levels:
        f, r = [], []
        for task in by_level[lv]:
            keys = assignment_keys(_task_text(task))
            if current_texts.isdisjoint(keys):
                (f if excluded.isdisjoint(keys) else r).append(task)
        fresh[lv] = prefer_different_patterns(
            _shuffle(f, lv, user_id, day_part), _task_text, previous=excluded, assigned=current_texts,
        )
        repeats[lv] = prefer_different_patterns(
            _shuffle(r, lv, user_id, day_part), _task_text, assigned=current_texts,
        )

    from services.daily_bank_skills import applies_to, order_practice
    if applies_to(olympiad_slug, grade, topic, level):
        fresh[level] = order_practice(
            fresh[level], from_table, olympiad_slug=olympiad_slug, grade=grade, level=level,
            preferred_round=preferred_round, previous=excluded.union(history_texts),
        )

    if replaceable:
        from_table, fresh[level] = _vary_reviewed_tasks(from_table, replaceable, fresh[level], count)
    need_jsonl = count - len(from_table)
    picked: List[Tuple[int, Dict[str, Any]]] = []

    def add(lv: int, items: List[Dict[str, Any]]) -> None:
        picked.extend((lv, t) for t in items)

    add(level, _take(fresh, level, need_jsonl))

    need = need_jsonl - len(picked)
    if need > 0:
        lower, upper = level - 1, level + 1
        rnd = 0.5 if day_part % 2 == 0 else 0.0
        # Пустая ячейка точного уровня (ни свежих, ни повторов) — дырка в банке:
        # добираем преимущественно сверху, а не снизу.
        exact_cell_empty = not by_level.get(level)
        share = HOLE_LOWER_SHARE if exact_cell_empty else LOWER_SHARE
        want_lower = int(need * share + rnd) if upper in fresh else need
        want_upper = need - want_lower if upper in fresh else 0
        if lower not in fresh:
            want_lower, want_upper = 0, need
        got_lower = _take(fresh, lower, want_lower)
        got_upper = _take(fresh, upper, want_upper)
        short = need - len(got_lower) - len(got_upper)
        if short > 0:
            got_lower += _take(fresh, lower, short)
            short = need - len(got_lower) - len(got_upper)
        if short > 0:
            got_upper += _take(fresh, upper, short)
        add(lower, got_lower)
        add(upper, got_upper)

    for lv in (level - 2, level + 2):
        need = need_jsonl - len(picked)
        if need <= 0:
            break
        add(lv, _take(fresh, lv, need))

    for lv in levels:
        need = need_jsonl - len(picked)
        if need <= 0:
            break
        add(lv, _take(repeats, lv, need))

    jsonl_part = [t for _, t in picked]
    result = from_table + jsonl_part
    if not result:
        logger.warning("formyla_bank: no tasks for grade=%s topic=%r level=%s", grade, topic, level)
    else:
        off = [lv for lv, _ in picked if lv != level]
        if off:
            logger.warning(
                "formyla_bank: level shortage grade=%s topic=%r level=%s: table=%d, exact=%d, mix=%s, hole=%s",
                grade, topic, level, len(from_table), len(picked) - len(off),
                {lv: off.count(lv) for lv in sorted(set(off))},
                not by_level.get(level),
            )
    return result


def available_topics(grade: int) -> List[str]:
    if _fallback_disabled():
        return []
    load()
    return sorted({topic for (g, topic, _), rows in _index.items() if g == grade and rows})


def task_count(grade: int, topic: str, level: int) -> int:
    if _fallback_disabled():
        return 0
    load()
    return len(_index.get((grade, (topic or "").strip(), level), ()))
