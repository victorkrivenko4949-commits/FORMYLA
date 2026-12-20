# -*- coding: utf-8 -*-
"""
services/bank_daily.py — выдача задач дня из предзаполненного банка.

Банк daily_task_bank наполняет человек (132 подтемы x 4 уровня x 35 задач).
Этот модуль НЕ генерирует задачи и не обращается к внешним моделям: только
SQLAlchemy-чтение daily_task_bank и запись в bank_issues.

Шаг 8 (вариант Б): ключ подтемы — theme_id вида G9_T16 (services/daily_bank_keys.py).
Запасной FORMYLA_BANK.jsonl включён (daily_tasks/formyla_bank.py) и остаётся страховкой:
этот модуль НЕ единственный источник задач дня.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func

from models import db, DailyTaskBank, BankIssue
from services.curator_plan_service import get_active_subtopics

logger = logging.getLogger(__name__)

# Раскладка месяца: неделя 1 — одна подтема и 5 задач,
# недели 2, 3, 4 — по две подтемы и 10 задач.
WEEK_TOPIC_COUNTS: Tuple[int, int, int, int] = (1, 2, 2, 2)
TASKS_PER_SUBTOPIC = 5

CANONICAL_SECTIONS = ("algebra", "number_theory", "geometry", "combinatorics", "logic")

_SECTION_ALIASES: Dict[str, str] = {
    "алгебра": "algebra",
    "алгебра и анализ": "algebra",
    "арифметика": "algebra",
    "текстовые задачи": "algebra",
    "геометрия": "geometry",
    "комбинаторика": "combinatorics",
    "логика": "logic",
    "логика и методы": "logic",
    "логика и игры": "logic",
    "теория чисел": "number_theory",
}


def _section_for_subtopic(subtopic: str) -> str:
    """Определить раздел подтемы по ключу.

    Порядок: theme_id (G9_T16) в исходном регистре через data/theme_to_section.json;
    подтема сама по себе канонический раздел; русский алиас; эвристика по префиксу
    латинских ключей старой таксономии. Fallback — 'algebra'.

    Исправление дефекта D1 (этап 2): раньше ключ приводился к нижнему регистру ДО
    поиска в справочнике, где все ключи в верхнем регистре, поэтому для любого
    theme_id раздел получался 'algebra', а уровень по геометрии считался по алгебре.
    """
    raw = (subtopic or "").strip()
    if not raw:
        return "algebra"

    try:
        from services.daily_bank_keys import section_of_theme as _sec_by_key
        sec = _sec_by_key(raw)
        if sec in CANONICAL_SECTIONS:
            return sec
    except Exception:
        pass

    s = raw.lower()
    if s in CANONICAL_SECTIONS:
        return s
    if s in _SECTION_ALIASES:
        return _SECTION_ALIASES[s]

    try:
        from services.theme_registry import section_of_theme
        sec = section_of_theme(raw)
        if sec in CANONICAL_SECTIONS:
            return sec
    except Exception:
        pass

    # Эвристика по префиксу латинских ключей подтем (topic_taxonomy.py).
    prefixes = (
        ("geometry", ("geometry", "grid_", "cutting_", "tiling_", "angle",
                      "triangle", "circle", "area_", "perimeter", "vector",
                      "stereometry", "polygon", "quadrilateral")),
        ("number_theory", ("number_theory", "divisibility", "remainder",
                           "gcd", "lcm", "prime", "coprime", "modular",
                           "diophantine", "last_digit", "parity", "digit",
                           "cryptarithmetic")),
        ("combinatorics", ("combinatorics", "counting_", "pigeonhole",
                           "graph_", "weighing", "pouring", "tiling",
                           "invariant", "invariants")),
        ("logic", ("logic", "knights", "liars", "deduction", "paradox",
                   "strategy", "games")),
        ("algebra", ("algebra", "equation", "inequalit", "function",
                     "polynomial", "quadratic", "linear", "expression",
                     "motion", "work_", "reverse", "fraction", "percent",
                     "proportion", "sequence", "series", "system")),
    )
    for section, keys in prefixes:
        if any(s.startswith(k) for k in keys):
            return section
    return "algebra"


def user_level(user_id: int, subtopic: str) -> int:
    """Подтверждённая тема приоритетнее оценки раздела и общего уровня."""
    from services.daily_bank_keys import is_known_theme
    from services.daily_olympiad import user_cycle_grade
    from services.level_engine import get_level_by_theme
    from services.theme_level_eval import theme_id_for

    topic = subtopic
    try:
        if not is_known_theme(topic):
            topic = theme_id_for(subtopic, user_cycle_grade(user_id)) or subtopic
        measured = get_level_by_theme(user_id) or {}
        entry = measured.get(topic)
        if isinstance(entry, dict) and entry.get('mu') is not None:
            return max(1, min(4, round(float(entry['mu']))))
    except (ValueError, TypeError, AttributeError, OverflowError):
        logger.warning('Invalid theme level for user=%s theme=%s', user_id, topic)
    section = _section_for_subtopic(topic)
    try:
        from services.level_engine import get_state
        state = get_state(user_id)
    except Exception as _exc:
        logger.warning("user_level: level_engine.get_state failed: %s", _exc)
        return 3

    by_section = state.get("by_section", {}) or {}
    sec_data = by_section.get(section) if isinstance(by_section, dict) else None
    mu = None
    if isinstance(sec_data, dict):
        try:
            mu = float(sec_data.get("mu"))
        except (TypeError, ValueError):
            mu = None
    if mu is None:
        try:
            mu = float(state.get("mu", 3.0))
        except (TypeError, ValueError):
            mu = 3.0

    return max(1, min(4, int(round(mu))))


def _bank_has_rows() -> bool:
    return db.session.query(func.count(DailyTaskBank.id)).scalar() > 0


def pick_tasks(user_id: int, subtopic: str, level: int, count: int):
    """Вернуть задачи из daily_task_bank по паре подтема-уровень.

    Порядок детерминированно перемешан по ученику: сортировка по
    md5(str(user_id) + ':' + str(task_id)), взять первые count.
    Уже выданные через банк или DailyTaskSet исключаются.
    Возвращает (список DailyTaskBank, bank_exhausted: bool).
    """
    level = max(1, min(4, int(level)))
    from services.daily_bank_link import issued_bank_tasks
    issued, prior_texts = issued_bank_tasks(user_id)

    candidates = (
        DailyTaskBank.query
        .filter_by(subtopic=subtopic, level=level)
        .all()
    )

    from services.daily_bank_keys import unique_fresh_tasks
    candidates.sort(key=lambda task: hashlib.md5(
        f"{user_id}:{task.id}".encode("utf-8")).hexdigest())
    fresh = unique_fresh_tasks(candidates, issued, prior_texts)

    if candidates and not fresh:
        # Задачи есть, но ученик видел все -> нужен более глубокий запас.
        return [], True

    return fresh[:count], False


def _week_number(target_date: date, anchor: Optional[date]) -> int:
    """Номер недели внутри месяца (1..4) по 28-дневному циклу от anchor."""
    if anchor is None:
        anchor = target_date
    days = max(0, (target_date - anchor).days)
    return (days // 7) % 4 + 1


def _subtopics_for_week(assignments: List[Any], week_number: int) -> List[str]:
    """Взять подтемы недели по раскладке (1/2/2/2) из семи подтем месяца."""
    subs = [str(a.subtopic) for a in assignments]
    if not subs:
        return []

    starts = []
    cursor = 0
    for c in WEEK_TOPIC_COUNTS:
        starts.append(cursor)
        cursor += c

    start = starts[week_number - 1]
    count = WEEK_TOPIC_COUNTS[week_number - 1]
    # Если план неполный — берём столько, сколько реально есть подряд.
    return subs[start:start + count]


def _existing_issues_for_date(user_id: int, target_date: date) -> Dict[int, List[int]]:
    """{subtopic_index: [task_id]} для уже выданных задач на дату.

    Ключ — порядковый номер подтемы в выдаче дня (не ID подтемы).
    """
    issues = (
        BankIssue.query
        .filter_by(user_id=user_id, issued_date=target_date)
        .all()
    )
    # Восстанавливаем порядок по subtopic: группируем task_id по subtopic,
    # но для идемпотентности важен детерминированный порядок подтем недели.
    return issues


def _issued_dashboard_tasks(user_id: int, target_date: date):
    return (DailyTaskBank.query.join(BankIssue, BankIssue.task_id == DailyTaskBank.id)
            .filter(BankIssue.user_id == user_id, BankIssue.issued_date == target_date)
            .order_by(BankIssue.id).all())


def dashboard_practice(user_id: int, target_date: date, context: dict,
                       max_items: Optional[int] = None) -> Dict[str, Any]:
    """Выбрать один источник. У старых DailyTaskSet могли остаться BankIssue."""
    from daily_tasks.models import DailyTaskSet
    has_set = DailyTaskSet.query.filter_by(
        user_id=user_id, target_date=target_date,
    ).filter(DailyTaskSet.status.in_(('ready', 'partial'))).first()
    if has_set:
        return {'items': [], 'plan_missing': True}
    if context.get('status') in ('applied', 'stale_set'):
        # Старые задания возвращаем как есть, даже если недельный план
        # уже сменился. В отсутствие набора маршрут вызовет pick_daily_set
        # по теме цикла (точный класс, таблица с добором из JSONL).
        prior = _issued_dashboard_tasks(user_id, target_date)
        return {'items': prior, 'plan_missing': not prior}
    result = build_daily_set(user_id, target_date, max_items=max_items)
    if result.get("plan_missing") and not result.get("items"):
        # План мог исчезнуть после выдачи. В build_daily_set проверка плана
        # предшествует поиску старых задач. Повторно ничего не назначаем.
        prior = _issued_dashboard_tasks(user_id, target_date)
        if prior:
            from services.probnik_daily import PROBNIK_BANK_PREFIX
            count = BankIssue.query.filter_by(user_id=user_id, issued_date=target_date).count()
            if len(prior) == count and not any(
                (task.subtopic or "").startswith(PROBNIK_BANK_PREFIX) for task in prior
            ):
                return dict(result, items=prior, plan_missing=False, bank_empty=False)
    return result


def bank_issues_for_day(user_id, target_date):
    """Порядок выдачи сохраняется даже при пропуске записи в банке."""
    return (db.session.query(BankIssue, DailyTaskBank)
            .outerjoin(DailyTaskBank, DailyTaskBank.id == BankIssue.task_id)
            .filter(BankIssue.user_id == user_id, BankIssue.issued_date == target_date)
            .order_by(BankIssue.id).all())


def _today_selection(user_id, target_date, topics, max_items):
    """Вернуть сохранённые задания по порядку и признак необходимости добора."""
    from services.free_access import free_access_enabled

    rows = bank_issues_for_day(user_id, target_date)
    if not rows:
        return [], True
    tasks = [task for _, task in rows if task is not None]
    # Не дополняем чужой план, пробник или выдачу с утерянными записями.
    top_up = (max_items is None and len(tasks) == len(rows) < TASKS_PER_SUBTOPIC * len(topics)
              and all(issue.subtopic in topics for issue, _ in rows)
              and free_access_enabled())
    return tasks, top_up


def build_daily_set(user_id: int, target_date: date, max_items: Optional[int] = None) -> Dict[str, Any]:
    """Собрать набор задач дня для ученика и даты.

    max_items: LIMITS_V1 — ограничение набора для лимитированного Free
    (1 задача в день с 28.10.2026). None — без ограничения (прежнее поведение).

    Возвращает dict с ключами:
        items: list[DailyTaskBank],
        plan_missing: bool,
        bank_exhausted: bool,
        bank_empty: bool,
        week_number: int,
        subtopics: list[str],
    Идемпотентно: повторный вызов на ту же дату возвращает тот же набор
    и не создаёт новых строк в bank_issues.
    """
    bank_empty = not _bank_has_rows()

    assignments, status = get_active_subtopics(user_id)
    if status.get("plan_missing") or not assignments:
        # Автоактивация: план куратора на месяц задан, но ученику его ещё не
        # скопировали в user_subtopic_assignments (новый ученик / смена месяца).
        # Раньше это тихо уводило выдачу в запасной FORMYLA_BANK.jsonl.
        try:
            from services.curator_plan_service import activate_month
            cm = int(status.get("month") or 1)
            act = activate_month(user_id, cm)
            if not act.get("plan_missing"):
                assignments, status = get_active_subtopics(user_id)
                logger.info("build_daily_set: user=%d month=%d план активирован автоматически (%d подтем)",
                            user_id, cm, len(assignments))
        except Exception as _act_err:
            logger.warning("build_daily_set: автоактивация плана не удалась user=%d: %s", user_id, _act_err)
    if status.get("plan_missing") or not assignments:
        logger.warning("build_daily_set: user=%d date=%s план на месяц не задан",
                       user_id, target_date)
        return {
            "items": [],
            "plan_missing": True,
            "bank_exhausted": False,
            "bank_empty": bank_empty,
            "week_number": None,
            "subtopics": [],
        }

    # Номер недели от anchor-даты плана (get_active_subtopics отдаёт месяц,
    # но anchor живёт в curator_state.prep_plan / monthly_plan).
    try:
        from daily_tasks.monthly_plan import get_or_build_plan
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs is not None:
            plan = get_or_build_plan(cs, getattr(cs, "grade", None) or 1, target_date)
            anchor_raw = plan.get("anchor_date") if isinstance(plan, dict) else None
            anchor = date.fromisoformat(str(anchor_raw)) if anchor_raw else None
        else:
            anchor = None
    except Exception:
        anchor = None

    week_number = _week_number(target_date, anchor)
    week_subtopics = _subtopics_for_week(assignments, week_number)

    if not week_subtopics:
        logger.warning("build_daily_set: user=%d date=%s неделя %d не дала подтем",
                       user_id, target_date, week_number)
        return {
            "items": [],
            "plan_missing": True,
            "bank_exhausted": False,
            "bank_empty": bank_empty,
            "week_number": week_number,
            "subtopics": [],
        }

    # Сохранённую пятёрку можно читать без блокировки. Если предстоит
    # запись, перечитываем набор после ожидания параллельной вкладки.
    previous, needs_more = _today_selection(user_id, target_date, week_subtopics, max_items)
    if needs_more:
        from services.daily_bank_link import lock_daily_issuance
        lock_daily_issuance(user_id)
        # За время ожидания другой запрос мог сохранить набор по теме цикла.
        from daily_tasks.models import DailyTaskSet
        if (DailyTaskSet.query.filter_by(user_id=user_id, target_date=target_date)
                .filter(DailyTaskSet.status.in_(('ready', 'partial'))).first()):
            return {
                "items": [], "plan_missing": True, "bank_exhausted": False,
                "bank_empty": bank_empty, "week_number": week_number,
                "subtopics": week_subtopics,
            }
        previous, needs_more = _today_selection(user_id, target_date, week_subtopics, max_items)
    if not needs_more:
        return {
            "items": previous,
            "plan_missing": False,
            "bank_exhausted": False,
            "bank_empty": bank_empty,
            "week_number": week_number,
            "subtopics": week_subtopics,
        }

    bank_exhausted = False
    items: List[DailyTaskBank] = []
    for subtopic in week_subtopics:
        missing = TASKS_PER_SUBTOPIC - sum(t.subtopic == subtopic for t in previous)
        if missing <= 0:
            continue
        level = user_level(user_id, subtopic)
        tasks, exhausted = pick_tasks(user_id, subtopic, level, missing)
        items.extend(tasks)
        if exhausted:
            bank_exhausted = True

    # LIMITS_V1: кап набора для лимитированного Free (само списание — в маршруте,
    # атомарный try_consume до выдачи; здесь только форма набора)
    if max_items is not None and max_items >= 0 and len(items) > max_items:
        items = items[:max_items]

    # Записываем выданное в bank_issues.
    # OLYMPIAD_DAILY_V1: штампуем контекст олимпиады на момент выдачи —
    # бан-поток маршрута не создаёт DailyTaskSet, без штампа смена
    # олимпиады осталась бы незамеченной (нет honest stale_set).
    try:
        from services.daily_task_rotation import _context_json as _ctx_json
        _bank_ctx = _ctx_json(user_id)
    except Exception:
        _bank_ctx = None
    for task in items:
        db.session.add(BankIssue(
            user_id=user_id,
            task_id=task.id,
            subtopic=task.subtopic,
            level=task.level,
            issued_date=target_date,
            olympiad_context=_bank_ctx,
        ))
    db.session.commit()

    return {
        "items": previous + items,
        "plan_missing": False,
        "bank_exhausted": bank_exhausted,
        "bank_empty": bank_empty,
        "week_number": week_number,
        "subtopics": week_subtopics,
    }


def bank_stats(subtopic: Optional[str] = None, level: Optional[int] = None) -> Dict[str, Any]:
    """Статистика банка для проверки заливки человеком.

    Без аргументов — по всему банку. С аргументами — по одной паре
    плюс сколько задач пары ещё никем не выдано.
    """
    q = db.session.query(DailyTaskBank)
    if subtopic is not None:
        q = q.filter(DailyTaskBank.subtopic == subtopic)
    if level is not None:
        q = q.filter(DailyTaskBank.level == level)

    total = q.count()
    pairs = (
        db.session.query(DailyTaskBank.subtopic, DailyTaskBank.level)
        .distinct()
        .count()
    ) if subtopic is None and level is None else None

    solution_count = q.filter(DailyTaskBank.solution.isnot(None), DailyTaskBank.solution != "").count()
    svg_count = q.filter(DailyTaskBank.svg_path.isnot(None), DailyTaskBank.svg_path != "").count()
    figure_count = q.filter(DailyTaskBank.needs_figure.is_(True)).count()

    stats: Dict[str, Any] = {
        "total": total,
        "solution_nonempty": solution_count,
        "svg_nonempty": svg_count,
        "needs_figure": figure_count,
    }
    if pairs is not None:
        stats["pairs_filled"] = pairs

    if subtopic is not None and level is not None:
        issued = (
            db.session.query(func.count(BankIssue.id))
            .join(DailyTaskBank, BankIssue.task_id == DailyTaskBank.id)
            .filter(DailyTaskBank.subtopic == subtopic, DailyTaskBank.level == level)
            .scalar()
        )
        stats["issued_anywhere"] = int(issued or 0)
        stats["not_issued_anywhere"] = total - int(issued or 0)

    return stats
