# -*- coding: utf-8 -*-
"""
services/daily_task_rotation.py — Связь задач дня с анкетой и level_engine.

Подбор задач дня по логике:
  - количество задач = daily_tasks из анкеты (CuratorState.prep_state.onboarding.daily_tasks), дефолт 5
  - уровень = level_engine.allowed_difficulty(round(mu), source), но не выше route_ceiling
  - разделы: приоритет разделам с наименьшим mu в level_by_section
    раздел без данных считается приоритетным (mu=1.0)
    не более 2 задач подряд из одного раздела
  - исключать task_id, уже выданные этому ученику ранее (диагностика + прошлые задачи дня)
  - каждый ответ пишется в level_engine.record_result с разделом

Также предоставляет build_student_card(user_id) -> dict для промпта куратора DeepSeek.
"""

from __future__ import annotations

import json
import logging
import math
import random
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from flask import current_app
from models import db, AdaptiveTask, AdaptiveTestResult, TaskSolution
from models_curator import CuratorState
from daily_tasks.models import DailyTaskSet, DailyTaskItem

logger = logging.getLogger(__name__)

# Часовой пояс МСК
MSK_TZ = timezone(timedelta(hours=3))

# ЕДИНЫЙ ИСТОЧНИК ПРАВДЫ: сколько задач в день получает ученик.
# ПРАВИЛО:
#   - дни 1..7: утренний срез (5 задач) + задачи дня.
#     Задач дня = max(норма - 5, 5), минимум 5.
#     >часа (10): срез 5 + 5 задач дня = 10
#     час (8):    срез 5 + 5 задач дня = 10 (min 5)
#     30мин (10): срез 5 + 5 задач дня = 10
#     15мин (5):  срез 5 + 0 задач дня → но min 5 → 5
#   - после дня 7: полная норма из анкеты
#   - если цикл не начат -> день 1
CUTOFF_DAILY_TASKS = 5       # минимум в первые 7 дней
DEFAULT_DAILY_TASKS = 5      # legacy-дефолт (используется как fallback)
MIN_DAILY_TASKS = 5          # абсолютный минимум
DAILY_TASKS_PER_DAY = 10     # 2026-10-23: фиксированная норма для ВСЕХ —
                              # вопрос про время убран из анкеты

def get_daily_task_count(user_id: int) -> int:
    """ЕДИНЫЙ ИСТОЧНИК ПРАВДЫ: сколько задач получает ученик сегодня.

    2026-10-23: норма фиксированная — 10 задач в день для всех (вопрос
    про время убран из анкеты, ответ из анкеты игнорируется).

    Правило (виртуальный месяц = 31 день):
      - в день теста (тема дня ещё не протестирована, cycle.blocked)
        ИЛИ в день, когда тест уже пройден (cycle.last_probe_date ==
        сегодня): 5 тест + 5 задач дня = 10;
      - в остальные дни (в т.ч. финальный месяц и повторы 29..31):
        полная норма 10.
    """
    from curator.monthly_cycle import get_cycle_info

    cycle = get_cycle_info(user_id)

    if cycle.get('active'):
        if cycle.get('blocked'):
            # Режим зондирования: тест 5 + задачи дня
            return max(DAILY_TASKS_PER_DAY - 5, MIN_DAILY_TASKS)
        if cycle.get('last_probe_date'):
            try:
                from daily_tasks.services import today_in_user_tz
                if str(cycle.get('last_probe_date'))[:10] == today_in_user_tz().isoformat():
                    # Тест пройден сегодня: 5 тест + 5 задач дня
                    return max(DAILY_TASKS_PER_DAY - 5, MIN_DAILY_TASKS)
            except Exception:
                pass

    # Остальные дни: полная норма
    return DAILY_TASKS_PER_DAY

# Канонические разделы level_engine
CANONICAL_SECTIONS = ('algebra', 'geometry', 'combinatorics', 'logic', 'number_theory')

# Русские названия разделов
SECTION_NAMES_RU: Dict[str, str] = {
    'algebra':        'алгебра',
    'geometry':       'геометрия',
    'combinatorics':  'комбинаторика',
    'logic':          'логика',
    'number_theory':  'теория чисел',
}

# Названия целевых уровней (этапов)
TARGET_LEVEL_NAMES: Dict[int, str] = {
    1: 'Вводный уровень',
    2: 'Школьный этап ВОШ',
    3: 'Муниципальный этап',
    4: 'Региональный этап',
    5: 'Заключительный этап',
}


# ══════════════════════════════════════════════════════════════════════
# ЧАСТЬ 1: pick_daily_set — подбор задач дня
# ══════════════════════════════════════════════════════════════════════


def _get_onboarding(user_id: int) -> Optional[Dict[str, Any]]:
    """Извлечь onboarding из CuratorState.prep_state.

    P9: сначала ищет новый ключ 'intake', затем старый 'onboarding'.
    """
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs or not cs.prep_state:
        return None
    _raw_prep = cs.prep_state
    if isinstance(_raw_prep, dict):
        prep = _raw_prep
    elif isinstance(_raw_prep, str):
        import json as _json_dr
        try:
            prep = _json_dr.loads(_raw_prep)
        except Exception:
            prep = {}
    else:
        prep = {}
    return prep.get('intake') or prep.get('onboarding')


def _get_daily_tasks_count(user_id: int) -> int:
    """Количество задач в день — делегирует единому источнику правды."""
    return get_daily_task_count(user_id)


def _get_route_ceiling(user_id: int) -> int:
    """Потолок маршрута из анкеты (1..4)."""
    onboard = _get_onboarding(user_id)
    if onboard:
        c = onboard.get('route_ceiling')
        if isinstance(c, (int, float)):
            return max(1, min(4, int(c)))
    return 4


def _get_level_state(user_id: int) -> Dict[str, Any]:
    """Обёртка над level_engine.get_state."""
    from services.level_engine import get_state
    return get_state(user_id)


def _get_allowed_difficulty(user_id: int, ceiling: int) -> List[int]:
    """Разрешённые difficulty_level для этого ученика."""
    state = _get_level_state(user_id)
    mu = state.get('mu', 3.0)
    rounded_level = max(1, min(4, int(round(mu))))
    # Берём allowed из level_engine
    from services.level_engine import allowed_difficulty
    allowed = allowed_difficulty(rounded_level, 'formyla_L1_L5_TOP5')
    # Капим потолком
    allowed = [l for l in allowed if l <= ceiling]
    if not allowed:
        allowed = [ceiling]
    return allowed


def _section_priorities(by_section: Dict[str, Any]) -> List[Tuple[str, float]]:
    """Вернуть разделы, отсортированные по mu (наименьший первым).
    Раздел без данных считается приоритетным (mu=1.0)."""
    priorities: List[Tuple[str, float]] = []
    for sec in CANONICAL_SECTIONS:
        sec_data = by_section.get(sec)
        if sec_data and isinstance(sec_data, dict):
            mu_val = float(sec_data.get('mu', 1.0))
        else:
            mu_val = 1.0  # без данных — приоритет
        priorities.append((sec, mu_val))
    priorities.sort(key=lambda x: x[1])
    return priorities


def _get_seen_task_ids(user_id: int) -> Set[int]:
    """Все task_id, уже показанные этому ученику — одним запросом к истории.

    Использует task_assignment_history с индексом ix_tah_user_id.
    """
    from models import TaskAssignmentHistory
    rows = (
        TaskAssignmentHistory.query
        .filter_by(user_id=user_id)
        .with_entities(TaskAssignmentHistory.task_id)
        .all()
    )
    return {int(r[0]) for r in rows if r[0] is not None}


def _record_assignment(
    user_id: int,
    task_id: int,
    source: str = 'daily_set',
    result: Optional[str] = None,
) -> None:
    """Записать выдачу задачи в task_assignment_history (INSERT OR IGNORE)."""
    from models import TaskAssignmentHistory
    today = datetime.now(MSK_TZ).date()
    existing = TaskAssignmentHistory.query.filter_by(
        user_id=user_id, task_id=task_id,
    ).first()
    if existing:
        return
    entry = TaskAssignmentHistory(
        user_id=user_id,
        task_id=task_id,
        assigned_date=today,
        source=source,
        result=result,
    )
    db.session.add(entry)
    # Не коммитим здесь — вызывающая сторона делает commit


def _get_least_assigned_task_ids(
    candidate_task_ids: List[int],
    exclude_user_id: int,
) -> Dict[int, int]:
    """Для списка task_id вернуть {task_id: global_assignment_count},
    отсортированный по возрастанию счётчика.

    Использует GROUP BY с индексом ix_tah_task_id — один запрос.
    Задачи, которые ещё никому не выдавались, получают count=0.
    """
    if not candidate_task_ids:
        return {}
    from models import TaskAssignmentHistory
    from sqlalchemy import func

    # Получаем счётчики выдач для всех кандидатов
    rows = (
        TaskAssignmentHistory.query
        .filter(TaskAssignmentHistory.task_id.in_(candidate_task_ids))
        .with_entities(
            TaskAssignmentHistory.task_id,
            func.count(TaskAssignmentHistory.id).label('cnt'),
        )
        .group_by(TaskAssignmentHistory.task_id)
        .all()
    )
    counts = {int(r[0]): r[1] for r in rows}
    # Задачи без записей в истории получают 0
    result = {}
    for tid in candidate_task_ids:
        result[tid] = counts.get(tid, 0)
    return result


def _normalize_section(raw: str) -> str:
    """Преобразовать topic (русский или латинский) в канонический slug раздела."""
    from services.level_engine import SECTION_RU_TO_SLUG as _map, CANONICAL_SECTIONS as _cs
    s = (raw or '').strip()
    if s in _cs:
        return s
    return _map.get(s, s)


def _classify_section(task: AdaptiveTask) -> str:
    """Определить канонический раздел задачи, используя subject как основной сигнал.

    subject в БД — канонический slug (algebra/geometry/combinatorics/logic/number_theory).
    topic — русское название, которое не всегда содержит ключевые слова (особенно logic).
    Поэтому: subject -> прямой slug (если канонический), иначе topic -> keyword matching.
    """
    # PRIMARY: subject уже канонический slug в БД
    subj = (task.subject or '').strip()
    sec = _normalize_section(subj)
    if sec in CANONICAL_SECTIONS:
        return sec
    # FALLBACK: keyword matching по topic
    return _normalize_section(task.topic or '')


def _pick_tasks_for_section(
    grade: int,
    section: str,
    allowed_levels: List[int],
    seen_ids: Set[int],
    count: int,
    user_id: int = None,
) -> List[Dict[str, Any]]:
    """Выбрать задачи из раздела нужных уровней, исключая seen_ids.

    Сортировка: сначала задачи, которые ещё не видел этот ученик,
    затем среди них — с наименьшим глобальным счётчиком выдач
    (least-assigned-first). Повторы внутри ученика запрещены полностью.
    """
    tasks: List[Dict[str, Any]] = []

    # P7 FIX: убран .limit(500) — он резал кандидатов до фильтрации
    # по разделу и до сортировки least-assigned-first.
    # Вместо этого берём всех кандидатов, фильтруем, сортируем по
    # частоте выдач, и только потом берём нужное количество count.
    candidates = (
        AdaptiveTask.query
        .filter(
            AdaptiveTask.class_level == grade,
            AdaptiveTask.difficulty_level.in_(allowed_levels),
            AdaptiveTask.correct_answer.isnot(None),
            AdaptiveTask.correct_answer != '',
            AdaptiveTask.task_text.isnot(None),
            AdaptiveTask.task_text != '',
            db.or_(
                AdaptiveTask.source.is_(None),
                AdaptiveTask.source != 'formyla_anchors',
            ),
        )
        .order_by(AdaptiveTask.id)
        .all()
    )

    # Фильтруем по разделу, исключаем seen
    section_fresh: List[AdaptiveTask] = []
    for task in candidates:
        if task.id in seen_ids:
            continue
        if _classify_section(task) != section:
            continue
        section_fresh.append(task)

    if not section_fresh:
        return tasks

    # Сортируем по глобальной частоте выдач (least-assigned-first)
    fresh_ids = [t.id for t in section_fresh]
    global_counts = _get_least_assigned_task_ids(fresh_ids, user_id) if fresh_ids else {}
    section_fresh.sort(key=lambda t: global_counts.get(t.id, 0))

    # P7: защитный лимит ПОСЛЕ сортировки — берём достаточно много,
    # чтобы охватить всё разнообразие, но не уйти в бесконечность
    section_fresh = section_fresh[:10000]

    for task in section_fresh:
        if len(tasks) >= count:
            break
        tasks.append({
            'task_id': task.id,
            'task_text': task.task_text,
            'correct_answer': task.correct_answer,
            'solution': task.solution or '',
            'subject': task.subject or '',
            'topic': task.topic or '',
            'method': getattr(task, 'methods_json', None) or '',
            'class_level': task.class_level,
            'difficulty_level': task.difficulty_level,
            'section': section,
        })

    if len(tasks) < count:
        logger.info(
            "shortage: section=%s fresh=%d needed=%d missing=%d",
            section, len(tasks), count, count - len(tasks),
        )

    return tasks


def _get_bank_day(user_id: int) -> int:
    """Детерминированный номер дня для банка задач (1–100).

    Вычисляется от даты начала цикла или даты регистрации пользователя.
    Если ни того ни другого нет — от 2025-09-01 (начало учебного года).
    """
    from datetime import date as dt_date
    from daily_tasks.services import today_in_user_tz
    today = today_in_user_tz()

    # Пробуем дату начала цикла
    try:
        from curator.monthly_cycle import _get_monthly_cycle
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs:
            mc = _get_monthly_cycle(cs)
            started = mc.get('started_at')
            if started:
                from curator.monthly_cycle import _compute_day_index
                return ((_compute_day_index(started) - 1) % 100) + 1
    except Exception:
        pass

    # Пробуем дату регистрации
    try:
        from models import User
        user = User.query.get(user_id)
        if user and user.created_at:
            created_date = user.created_at.date() if hasattr(user.created_at, 'date') else dt_date.fromisoformat(str(user.created_at)[:10])
            delta = (today - created_date).days
            if delta >= 0:
                return (delta % 100) + 1
    except Exception:
        pass

    # Абсолютный fallback: от начала учебного года
    school_start = dt_date(2025, 9, 1)
    delta = (today - school_start).days
    return (max(0, delta) % 100) + 1


def _map_canonical_to_bank_level(canonical_level: int) -> int:
    """Отобразить канонический уровень (1–4) в банковский (1–4).

    Банк задач оперирует уровнями сложности 1–4 (каноническая шкала).
    Отображение: тождественное (bank level = canonical level), зажато в [1, 4].
    """
    return max(1, min(4, canonical_level))


def _current_context(user_id: int):
    """OLYMPIAD_DAILY_V1: текущий контекст выдачи (или None — олимпиада
    не выбрана; тогда сверки не делаем, прежнее поведение)."""
    try:
        from services.daily_olympiad import context_key
        return context_key(user_id)
    except Exception:
        return None


def _context_json(user_id: int) -> Optional[str]:
    ctx = _current_context(user_id)
    if ctx is None:
        return None
    return json.dumps(ctx, ensure_ascii=False)


def _student_task(item) -> Dict[str, Any]:
    """Первичная и повторная выдачи используют ID сохранённой задачи.

    До попытки по конкретной задаче разбор и ответ остаются на сервере.
    """
    task = {
        'task_id': item.id,
        'task_source': 'set',
        'task_text': item.task_text,
        'subject': item.subject,
        'topic': item.topic,
        'difficulty_level': item.difficulty_level,
    }
    if item.user_answer is not None:
        task.update(solution=item.solution, correct_answer=item.correct_answer)
    return task


def _saved_bank_set(user_id: int, today: date) -> Optional[Dict[str, Any]]:
    """Ученик уже получил задания напрямую из банка. Не создаём второй набор."""
    from services.bank_daily import bank_issues_for_day
    from services.daily_bank_source import table_answer, table_solution, table_statement
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    rows = bank_issues_for_day(user_id, today)
    if not rows:
        return None
    result = {'tasks': [], 'subject': 'math', 'shown_date': today.isoformat(), 'count': 0}
    for issue, task in rows:
        # Пробники проверяются отдельно. Нельзя открывать их разбор через этот API.
        if (task is None or (issue.subtopic or '').startswith(PROBNIK_BANK_PREFIX)
                or (task.subtopic or '').startswith(PROBNIK_BANK_PREFIX)):
            return dict(result, tasks=[], empty_reason='bank_already_issued')
        row = {
            'task_id': task.id,
            'task_source': 'bank',
            'task_text': table_statement(task),
            'subject': 'math',
            'topic': task.subtopic,
            'difficulty_level': task.level,
        }
        if issue.user_answer is not None:
            row.update(solution=table_solution(task), correct_answer=table_answer(task))
        result['tasks'].append(row)
    result['count'] = len(rows)
    return result


def _saved_daily_set(user_id: int, today: date) -> Optional[Dict[str, Any]]:
    """Смена цели влияет на следующую выдачу. Начатый набор сохраняется."""
    existing = DailyTaskSet.query.filter_by(user_id=user_id, target_date=today).first()
    if existing is None:
        return _saved_bank_set(user_id, today)
    ctx = _current_context(user_id)
    stale = False
    if ctx is not None:
        try:
            stored = json.loads(existing.olympiad_context) if existing.olympiad_context else None
        except (json.JSONDecodeError, TypeError):
            stored = None
        # An issuance has extra facts (theme, base level) which do not
        # identify the student's chosen plan. Reloading it must stay fresh.
        fields = ('olympiad_slug', 'grade', 'profile_version', 'strategy', 'preferred_round')
        stale = not isinstance(stored, dict) or any(stored.get(k) != ctx.get(k) for k in fields)
    if stale:
        logger.info("daily_rotation: прежняя цель в наборе #%s, user=%d", existing.id, user_id)
    items = (DailyTaskItem.query.filter_by(daily_set_id=existing.id)
             .order_by(DailyTaskItem.position).all())
    tasks = [_student_task(item) for item in items]
    return {
        'tasks': tasks,
        'subject': tasks[0]['subject'] if tasks else 'math',
        'shown_date': today.isoformat(),
        'count': len(tasks),
        'stale_context': stale,
    }


def pick_daily_set(user_id: int, force_regenerate: bool = False,
                   max_tasks: Optional[int] = None) -> Dict[str, Any]:
    """Подобрать набор задач дня в соответствии с анкетой и level_engine.

    Учитываем активный срез, сохранённый набор, тему и уровень ученика.
    При нехватке заданий в банке возвращаем пустой набор. Подмена темы
    и автоматическая генерация не предусмотрены.
    max_tasks ограничивает число задач, если задан.

    Параметры:
        user_id: ID пользователя
        force_regenerate: перепроверить под блокировкой, сохраняя выданные задания

    Возвращает:
        { tasks: [...], subject: str, shown_date: str, count: int }
    """
    today = datetime.now(MSK_TZ).date()

    # Сначала возвращаем начатое, даже если в новом плане требуется тест.
    if force_regenerate:
        from services.daily_bank_link import lock_daily_issuance
        lock_daily_issuance(user_id)
    saved = _saved_daily_set(user_id, today)
    if saved is not None:
        return saved

    # Этим путём пользуется и планировщик без входа на страницу задач.
    from curator.monthly_cycle import apply_olympiad_cycle
    from services.daily_olympiad import daily_context
    status = daily_context(user_id)['status']
    if status == 'pending':
        if not apply_olympiad_cycle(user_id).get('applied'):
            return {'tasks': [], 'subject': 'math', 'count': 0,
                    'shown_date': today.isoformat(), 'empty_reason': 'profile_pending'}

    # ═══════════════════════════════════════════════════════════════
    # ШАГ -1: Утренний срез — если cycle.blocked (первый день темы в
    # 7-темном месяце).  Финальный месяц (< 7 тем) среза не требует.
    # ═══════════════════════════════════════════════════════════════
    try:
        from curator.monthly_cycle import get_cycle_info
        cycle = get_cycle_info(user_id)
        if cycle.get('active') and status in ('no_olympiad', 'no_profile'):
            # У общей подготовки нет статуса pending даже после смены класса.
            # Сверяем уже начатый цикл, не запускаем срез до прохождения анкеты.
            if apply_olympiad_cycle(user_id).get('restored_generic'):
                cycle = get_cycle_info(user_id)
        if cycle.get('active') and cycle.get('blocked'):
            day_idx = cycle.get('day_index', 1)
            current_theme = cycle.get('current_theme')
            if current_theme:
                # Opening a probe is not completing it. The scheduler must
                # wait for its result just as the dashboard does.
                # 2026-11-01 (владелец): тест — функция Premium. Если
                # пользователю тест недоступен (не пилот, без активной
                # Premium-подписки/пробного дня) — срез НЕ блокирует
                # выдачу задач дня, генерируем сет как обычно.
                from services.pilot import can_take_theme_test as _can_test
                try:
                    _user_obj = None
                    from models import User as _User
                    _user_obj = _User.query.get(user_id)
                except Exception:
                    _user_obj = None
                if _user_obj is not None and not _can_test(_user_obj):
                    logger.info(
                        "daily_rotation: срез пропущен для user=%d — тест недоступен "
                        "(бесплатный аккаунт, задачи дня без среза)",
                        user_id,
                    )
                else:
                    # Латентный баг (обнаружен в OLYMPIAD_DAILY_V1): `grade`
                    # определяется ниже по коду, а probe_required возвращался
                    # раньше — UnboundLocalError глотался except и срез
                    # НЕ блокировал выдачу. Чиним: безопасное разрешение класса.
                    try:
                        from services.daily_olympiad import user_cycle_grade as _ucg_probe
                        _probe_grade = int(_ucg_probe(user_id) or 9)
                    except Exception:
                        _probe_grade = 9
                    return {
                        'probe_required': True,
                        'theme_id': current_theme,
                        'theme_name': current_theme,
                        'grade': _probe_grade,
                        'day_index': day_idx,
                        'shown_date': today.isoformat(),
                    }
    except Exception as _pe:
        logger.warning("daily_rotation: probe check failed: %s", _pe)

    # ── Сбор параметров ───────────────────────────────────────────
    count = _get_daily_tasks_count(user_id)
    # LIMITS_V1: кап набора для лимитированного Free
    if max_tasks is not None and max_tasks >= 0:
        count = min(count, max_tasks)
    ceiling = _get_route_ceiling(user_id)
    state = _get_level_state(user_id)
    by_section = state.get('by_section', {})
    allowed_levels = _get_allowed_difficulty(user_id, ceiling)
    seen_ids = _get_seen_task_ids(user_id)

    # Класс ученика
    onboard = _get_onboarding(user_id)
    # OLYMPIAD_DAILY_V1: единый effective_grade (как в профиле олимпиады
    # и контексте): PrepPlan.target_grade → CuratorState.grade → анкета →
    # пользователь. Дефолт 9 — прежнее поведение.
    grade = 9  # дефолт
    _eff_grade = None
    try:
        from services.daily_olympiad import user_cycle_grade as _ucg
        _eff_grade = _ucg(user_id)
    except Exception:
        _eff_grade = None
    if _eff_grade:
        grade = int(_eff_grade)
    elif onboard and onboard.get('grade'):
        try:
            grade = int(onboard['grade'])
        except (ValueError, TypeError):
            grade = 9
    else:
        # Попытка извлечь из User
        from models import User
        user = User.query.get(user_id)
        if user:
            g = getattr(user, 'preferred_grade', None) or getattr(user, 'class_level', None) or getattr(user, 'grade', None)
            try:
                grade = int(g) if g else 9
            except (ValueError, TypeError):
                grade = 9

    # ═══════════════════════════════════════════════════════════════
    # ШАГ 0 — FORMYLA_BANK.jsonl: ПРИОРИТЕТНЫЙ источник «Задач дня».
    # Ключ (grade, topic, level). Заполняется вручную в FORMYLA_BANK.jsonl.
    # ═══════════════════════════════════════════════════════════════
    empty_reason = 'unsupported_grade' if grade < 5 else 'missing_theme'
    try:
        from daily_tasks.formyla_bank import get_tasks as fb_get, has_rows as fb_rows
        fb_rows()
        if grade and grade >= 5:
            from curator.monthly_cycle import get_cycle_info
            cycle = get_cycle_info(user_id)
            current_theme = cycle.get('current_theme') if cycle.get('active') else None
            # Уровень ученика ПО ТЕКУЩЕЙ ТЕМЕ (mu из level_by_theme).
            # Приоритет: level_by_theme[current_theme].mu -> глобальный mu -> 3.
            from services.level_engine import get_level_by_theme as _get_lbt, \
                get_state as _get_state
            _st = _get_state(user_id)
            _global_mu = float(_st.get('mu', 3.0))
            _lbt = _get_lbt(user_id) or {}
            _theme_entry = _lbt.get(current_theme) if current_theme else None
            if isinstance(_theme_entry, dict) and _theme_entry.get('mu') is not None:
                _theme_mu = float(_theme_entry.get('mu'))
            else:
                _theme_mu = _global_mu
            _bank_level = max(1, min(4, int(round(_theme_mu))))
            # topic: банк FORMYLA_BANK.jsonl индексирован по ЧЕЛОВЕЧЕСКОМУ
            # названию темы (например «Многочлены и алгебраические тождества»),
            # а cycle.current_theme — theme_id slug (G9_T05). Переводим slug в
            # название через theme_registry.theme_title, иначе банк не найдёт
            # задачи и дашборд покажет «Задач пока нет».
            _bank_topic = current_theme
            if current_theme:
                try:
                    from services.theme_registry import theme_title as _theme_title
                    _title = _theme_title(current_theme)
                    if _title and _title != current_theme:
                        _bank_topic = _title
                except Exception:
                    pass
            if current_theme:
                # Другая вкладка могла записать первый набор, пока мы готовили
                # параметры. Сверяемся до подбора и вставки даже при выдаче из JSONL.
                from services.daily_bank_link import lock_daily_issuance
                lock_daily_issuance(user_id)
                # Даже принудительная проверка сохраняет уже выданные задания.
                saved = _saved_daily_set(user_id, today)
                if saved is not None:
                    return saved
                # ── anti-repeat (дни 1/8/15/22 — одна тема месяца) ─────
                # Собираем тексты задач, уже выданных этому ученику по
                # этой теме из formyla_bank, чтобы возврат к теме через
                # 7 дней не повторял дословно предыдущую выдачу.
                # Номер дня цикла уходит дневным сидом в перемешку банка.
                day_idx = 0
                try:
                    day_idx = int(cycle.get('day_index') or 0)
                except (TypeError, ValueError):
                    day_idx = 0
                exclude_texts: Set[str] = set()
                try:
                    _hist_rows = (
                        DailyTaskItem.query
                        .join(DailyTaskSet, DailyTaskItem.daily_set_id == DailyTaskSet.id)
                        .filter(
                            DailyTaskSet.user_id == user_id,
                            DailyTaskItem.gemini_spec_json.like('%"formyla_bank"%'),
                        )
                        .all()
                    )
                    for _h in _hist_rows:
                        _t = (_h.task_text or '').strip()
                        if _t:
                            exclude_texts.add(_t)
                except Exception as _hist_err:
                    logger.warning("daily_rotation: formyla_bank history failed: %s", _hist_err)
                empty_reason = 'empty_topic' if count > 0 else 'zero_count'
                practice_context = _current_context(user_id)
                goal = (practice_context or {}).get('olympiad_slug')
                stage = (practice_context or {}).get('preferred_round')
                tasks = fb_get(grade, _bank_topic, _bank_level, count=count,
                               user_id=user_id, exclude_texts=exclude_texts,
                               day_seed=day_idx, use_plan_grade=bool(_eff_grade), olympiad_slug=goal,
                               preferred_round=stage)
                if not tasks:
                    # fallback: попробовать по slug, если в банке вдруг slug-ключи
                    tasks = fb_get(grade, current_theme, _bank_level, count=count,
                                   user_id=user_id, exclude_texts=exclude_texts,
                                   day_seed=day_idx, use_plan_grade=bool(_eff_grade), olympiad_slug=goal,
                                   preferred_round=stage)
                if tasks and len(tasks) >= 1:
                    if practice_context:
                        from services.practice_mix import adapt_practice, avoid_recent_example
                        tasks = adapt_practice(
                            tasks, practice_context.get('strategy'), grade=grade,
                            topic=_bank_topic, level=_bank_level, user_id=user_id,
                            olympiad_slug=goal, exclude_texts=exclude_texts, day_seed=day_idx,
                        )
                        from services.daily_olympiad import practice_history, record_archive_choice
                        try:
                            recent = practice_history(practice_context, grade, user_id, today)
                            if recent is not None and (recent or any(t.get('bank_task_id') for t in tasks)):
                                tasks = avoid_recent_example(
                                    tasks, practice_context, grade=grade, topic=_bank_topic,
                                    level=_bank_level, user_id=user_id, on_date=today,
                                    exclude_texts=exclude_texts, day_seed=day_idx, recent=recent,
                                )
                            record_archive_choice(practice_context, tasks[:count], today, recent,
                                                  user_id=user_id)
                        except (OSError, ValueError, KeyError, TypeError):
                            logger.exception("Could not select an optional archive example")
                        practice_context.update(theme_id=current_theme, base_level=_bank_level)
                    daily_set = DailyTaskSet(
                        user_id=user_id, target_date=today, status='ready',
                        triggered_by='formyla_bank', generated_at=datetime.utcnow(),
                        class_level=grade,
                        olympiad_context=(json.dumps(practice_context, ensure_ascii=False)
                                          if practice_context else None),
                        reason_summary=f'Подобрано {len(tasks)} задач по теме «{_bank_topic}» (уровень {_bank_level})',
                    )
                    db.session.add(daily_set); db.session.flush()
                    from services.daily_bank_link import item_spec
                    created_items = []
                    for pos, t in enumerate(tasks[:count], start=1):
                        _t_svg = (t.get('figure_svg_path') or '').strip()
                        item = DailyTaskItem(
                            daily_set_id=daily_set.id, position=pos,
                            slot_kind='formyla_bank', subject='math',
                            topic=t.get('topic', current_theme),
                            difficulty_level=int(t.get('level', _bank_level)),
                            task_text=t.get('task_text', ''),
                            correct_answer=t.get('correct_answer', ''),
                            solution=t.get('solution', '') or '',
                            hints=json.dumps([], ensure_ascii=False),
                            gemini_spec_json=item_spec(
                                t, grade=grade, topic=current_theme, level=_bank_level,
                                position=t.get('position'), day_index=day_idx,
                            ),
                            status='approved',
                            figure_svg_path=(_t_svg or None),
                        )
                        db.session.add(item)
                        created_items.append(item)
                    db.session.flush()
                    tasks_out = [_student_task(item) for item in created_items]
                    db.session.commit()
                    logger.info("daily_rotation FORMYLA_BANK: user=%d G%d topic=%s L%d count=%d",
                                user_id, grade, current_theme, _bank_level, len(tasks_out))
                    return {
                        'tasks': tasks_out,
                        'subject': 'math',
                        'shown_date': today.isoformat(),
                        'count': len(tasks_out),
                    }
    except Exception as _fb_err:
        db.session.rollback()
        empty_reason = 'rotation_error'
        logger.warning("daily_rotation: formyla_bank failed: %s", _fb_err)

    # ═══════════════════════════════════════════════════════════════
    # ВАЖНО: fallback на jsonl_bank и task_bank УБРАН намеренно.
    # Раньше при нехватке задач в formyla_bank по теме дня они выдавали
    # задачи ЧУЖОЙ темы (или «шаблонные» по номеру дня), из-за чего
    # «Задачи дня» не совпадали с темой месячного цикла. Теперь, если по
    # теме дня нет задач — честно возвращаем пустой набор (без подмены).
    # ═══════════════════════════════════════════════════════════════
    logger.warning(
        "daily_rotation: formyla_bank has no tasks for user=%d grade=%d — "
        "returning empty set (no cross-topic fallback)",
        user_id, grade,
    )
    return {
        'tasks': [],
        'subject': 'math',
        'shown_date': today.isoformat(),
        'count': 0,
        'empty_reason': empty_reason,
    }


def _pick_tasks_fallback(
    grade: int,
    allowed_levels: List[int],
    seen_ids: Set[int],
    count: int,
) -> List[Dict[str, Any]]:
    """Fallback: выбрать любые задачи нужных уровней без фильтрации по разделу."""
    tasks: List[Dict[str, Any]] = []
    # P7 FIX: убран .limit(500) — см. _pick_tasks_for_section
    candidates = (
        AdaptiveTask.query
        .filter(
            AdaptiveTask.class_level == grade,
            AdaptiveTask.difficulty_level.in_(allowed_levels),
            AdaptiveTask.correct_answer.isnot(None),
            AdaptiveTask.correct_answer != '',
            AdaptiveTask.task_text.isnot(None),
            AdaptiveTask.task_text != '',
            db.or_(
                AdaptiveTask.source.is_(None),
                AdaptiveTask.source != 'formyla_anchors',
            ),
        )
        .order_by(AdaptiveTask.id)
        .all()
    )
    for task in candidates:
        if task.id in seen_ids:
            continue
        tasks.append({
            'task_id': task.id,
            'task_text': task.task_text,
            'correct_answer': task.correct_answer,
            'solution': task.solution or '',
            'subject': task.subject or '',
            'topic': task.topic or '',
            'method': getattr(task, 'methods_json', None) or '',
            'class_level': task.class_level,
            'difficulty_level': task.difficulty_level,
            'section': _normalize_section(task.topic or ''),
        })
        if len(tasks) >= count:
            break
    return tasks


def record_daily_answer(user_id: int, item_id: int, correct: bool) -> Dict[str, Any]:
    """Записать результат ответа на задачу дня в level_engine.

    Получает раздел из DailyTaskItem:
      - PRIMARY: _normalize_section(item.topic)
        (новый slot_planner пишет topic = канонический slug раздела)
      - FALLBACK: gemini_spec_json['section']
        (старый LLM-пайплайн мог записать section внутрь JSON)
    """
    item = DailyTaskItem.query.get(item_id)
    if not item:
        return {'error': 'Задача не найдена'}

    # Снимок темы при выдаче точнее заголовка или устаревшего раздела.
    from services.daily_bank_keys import section_of_theme
    from services.theme_level_eval import item_theme, _load_json
    daily = item.daily_set
    if not daily or daily.user_id != user_id:
        return {'error': 'Задача не найдена'}
    tid = item_theme(_load_json(item.gemini_spec_json), item.subtopic, item.topic,
                     daily.class_level, daily.olympiad_context, None)
    section = section_of_theme(tid) or _normalize_section(item.topic or '')

    # FALLBACK: если topic не дал канонический раздел — смотрим gemini_spec_json
    if section not in CANONICAL_SECTIONS and item.gemini_spec_json:
        section = _normalize_section(str(_load_json(item.gemini_spec_json).get('section', '')))

    # Last resort: если раздел определить не удалось — обновляем только глобальный mu
    if section not in CANONICAL_SECTIONS:
        logger.warning(
            "record_daily_answer: cannot determine section for item_id=%d, "
            "topic=%r. Updating global mu only.",
            item_id, (item.topic or ''),
        )
        section = None

    level = item.difficulty_level or 1

    from services.level_engine import record_result
    return record_result(user_id, section, level, correct, daily=True)


# ══════════════════════════════════════════════════════════════════════
# ЧАСТЬ 3: build_student_card — карточка ученика для промпта куратора
# ══════════════════════════════════════════════════════════════════════


def build_student_card(user_id: int) -> Dict[str, Any]:
    """Собрать карточку ученика для промпта куратора DeepSeek.

    Возвращает dict с ключами:
        grade, target_level, target_level_name, level_mu, level_sigma,
        level_by_section (с русскими названиями), weakest_sections (3 самых слабых),
        daily_tasks, deadline_date, days_left, last_test (дата и итог),
        tasks_solved_total, tasks_solved_7d
    """
    card: Dict[str, Any] = {}

    # ── Из анкеты ──────────────────────────────────────────────────
    onboard = _get_onboarding(user_id)
    if onboard:
        card['grade'] = onboard.get('grade')
        card['target_level'] = onboard.get('target_level')
        card['target_level_name'] = TARGET_LEVEL_NAMES.get(
            onboard.get('target_level', 1), f"Уровень {onboard.get('target_level', '?')}"
        )
        card['daily_tasks'] = onboard.get('daily_tasks', DEFAULT_DAILY_TASKS)
        card['deadline_date'] = onboard.get('deadline_date')
        card['days_left'] = onboard.get('days_left')
        card['deadline_bucket'] = onboard.get('deadline_bucket')
    else:
        card['grade'] = None
        card['target_level'] = None
        card['target_level_name'] = 'Неизвестно'
        card['daily_tasks'] = DEFAULT_DAILY_TASKS
        card['deadline_date'] = None
        card['days_left'] = None
        card['deadline_bucket'] = 'none'

    # ── Из level_engine ────────────────────────────────────────────
    from services.level_engine import get_state
    state = get_state(user_id)
    card['level_mu'] = round(state.get('mu', 3.0), 2)
    card['level_sigma'] = round(state.get('sigma', 1.5), 2)

    by_section = state.get('by_section', {})
    by_section_ru: Dict[str, Any] = {}
    for sec in CANONICAL_SECTIONS:
        sec_data = by_section.get(sec, {})
        if isinstance(sec_data, dict):
            by_section_ru[SECTION_NAMES_RU.get(sec, sec)] = {
                'mu': round(float(sec_data.get('mu', 1.0)), 2),
                'sigma': round(float(sec_data.get('sigma', 1.5)), 2),
                'n': int(sec_data.get('n', 0)),
            }
        else:
            by_section_ru[SECTION_NAMES_RU.get(sec, sec)] = {
                'mu': 1.0, 'sigma': 1.5, 'n': 0,
            }
    card['level_by_section'] = by_section_ru

    # Три самых слабых раздела (по mu)
    sorted_sections = sorted(
        by_section_ru.items(),
        key=lambda x: x[1]['mu'],
    )
    card['weakest_sections'] = [
        {'name': name, 'mu': data['mu'], 'n': data['n']}
        for name, data in sorted_sections[:3]
    ]

    # ── Последний тест ─────────────────────────────────────────────
    last_result = (
        AdaptiveTestResult.query
        .filter_by(user_id=user_id)
        .order_by(AdaptiveTestResult.completed_at.desc().nullslast())
        .first()
    )
    if last_result:
        card['last_test'] = {
            'date': last_result.completed_at.isoformat() if last_result.completed_at else None,
            'topic': last_result.topic,
            'correct': last_result.tasks_correct,
            'total': last_result.tasks_total,
            'final_level': last_result.final_level,
        }
    else:
        card['last_test'] = None

    # ── Сколько задач решено всего ─────────────────────────────────
    total_solved = TaskSolution.query.filter_by(user_id=user_id).count()
    card['tasks_solved_total'] = total_solved

    # За 7 дней
    seven_days_ago = datetime.utcnow() - timedelta(days=7)
    solved_7d = (
        TaskSolution.query
        .filter(
            TaskSolution.user_id == user_id,
            TaskSolution.created_at >= seven_days_ago,
        )
        .count()
    )
    # ── Monthly cycle subtopics (for curator system prompt) ─────────
    try:
        from curator.monthly_cycle import get_cycle_info as _gci
        from daily_tasks.monthly_plan import subtopic_title as _st_title
        from services.level_engine import get_level_by_theme as _lbt_fn
        ci = _gci(user_id)
        if ci.get('active'):
            lbt = _lbt_fn(user_id)
            cycle_themes = []
            for tid in ci.get('themes', []):
                t_data = {'id': tid, 'name': _st_title(tid)}
                if tid in lbt:
                    t_data['mu'] = lbt[tid].get('mu')
                cycle_themes.append(t_data)
            card['cycle_themes'] = cycle_themes
            card['cycle_measured_count'] = len(ci.get('done_themes', []))
            card['cycle_total'] = len(ci.get('themes', []))
            card['cycle_current_theme'] = ci.get('current_theme')
            if ci.get('current_theme'):
                card['cycle_current_theme_name'] = _st_title(ci['current_theme'])
    except Exception:
        pass

    card['tasks_solved_7d'] = solved_7d

    return card


def format_student_card_for_prompt(card: Dict[str, Any]) -> str:
    """Форматировать карточку ученика как текст для system_prompt."""
    lines: List[str] = []
    lines.append("=== КАРТОЧКА УЧЕНИКА ===")
    lines.append(f"Класс: {card.get('grade', '?')}")
    lines.append(f"Целевой уровень: {card.get('target_level', '?')}/4 — {card.get('target_level_name', '?')}")
    lines.append(f"Уровень (mu): {card.get('level_mu', '?')} (σ={card.get('level_sigma', '?')})")
    lines.append(f"Задач в день: {card.get('daily_tasks', '?')}")

    if card.get('deadline_date'):
        lines.append(f"Дедлайн: {card['deadline_date']} (осталось {card.get('days_left', '?')} дней)")
    else:
        lines.append("Дедлайн: не установлен")

    lines.append("")
    lines.append("Уровень по разделам (1..4):")
    for name, data in card.get('level_by_section', {}).items():
        lines.append(f"  {name}: mu={data['mu']} σ={data['sigma']} задач={data['n']}")

    lines.append("")
    lines.append("Три самых слабых раздела:")
    for ws in card.get('weakest_sections', []):
        lines.append(f"  {ws['name']}: mu={ws['mu']} (задач: {ws['n']})")

    # ── Monthly cycle subtopics ────────────────────────────────────
    if card.get('cycle_themes'):
        lines.append("")
        lines.append("Подтемы текущего цикла:")
        lines.append(f"  Замерено: {card.get('cycle_measured_count', 0)} из {card.get('cycle_total', 0)}")
        current_tname = card.get('cycle_current_theme_name', '')
        for t in card['cycle_themes']:
            mu_str = f" — уровень {t['mu']:.1f}" if t.get('mu') is not None else ""
            is_today = " <- СЕГОДНЯ" if t['id'] == card.get('cycle_current_theme') else ""
            lines.append(f"  {t['name']}{mu_str}{is_today}")

    lines.append("")
    if card.get('last_test'):
        lt = card['last_test']
        lines.append(f"Последний тест: {lt.get('date', '?')}, тема «{lt.get('topic', '?')}», "
                      f"результат {lt.get('correct', '?')}/{lt.get('total', '?')}, "
                      f"финальный уровень {lt.get('final_level', '?')}")
    else:
        lines.append("Последний тест: не пройден")

    lines.append(f"Решено задач всего: {card.get('tasks_solved_total', 0)}")
    lines.append(f"Решено задач за 7 дней: {card.get('tasks_solved_7d', 0)}")

    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════
# ЧАСТЬ 4: cell_deficit — дефицит ячеек (класс × раздел × уровень)
# ══════════════════════════════════════════════════════════════════════


def cell_deficit_for_student(
    user_id: int,
    grade: int = None,
) -> List[Dict[str, Any]]:
    """Посчитать по каждой ячейке (класс × раздел × уровень),
    сколько задач в пуле и сколько из них ещё не видел ученик.

    Возвращает список dict: {grade, section, level, pool_total, unseen}.
    """
    from models import TaskAssignmentHistory, AdaptiveTask

    if grade is None:
        onboard = _get_onboarding(user_id)
        grade = 9
        if onboard and onboard.get('grade'):
            try:
                grade = int(onboard['grade'])
            except (ValueError, TypeError):
                pass

    # Все задачи пула (без formyla_anchors)
    pool = (
        AdaptiveTask.query
        .filter(
            AdaptiveTask.class_level == grade,
            AdaptiveTask.correct_answer.isnot(None),
            AdaptiveTask.correct_answer != '',
            AdaptiveTask.task_text.isnot(None),
            AdaptiveTask.task_text != '',
            db.or_(
                AdaptiveTask.source.is_(None),
                AdaptiveTask.source != 'formyla_anchors',
            ),
        )
        .all()
    )

    # task_ids, которые ученик уже видел
    seen = _get_seen_task_ids(user_id)

    # Группируем по (section, level)
    from collections import defaultdict
    pool_map: Dict[Tuple[str, int], int] = defaultdict(int)
    unseen_map: Dict[Tuple[str, int], int] = defaultdict(int)

    for task in pool:
        sec = _classify_section(task)
        lvl = task.difficulty_level or 1
        if sec not in CANONICAL_SECTIONS:
            sec = _normalize_section(task.topic or '')
            if sec not in CANONICAL_SECTIONS:
                sec = 'other'
        pool_map[(sec, lvl)] += 1
        if task.id not in seen:
            unseen_map[(sec, lvl)] += 1

    result = []
    for sec in CANONICAL_SECTIONS:
        for lvl in range(1, 5):
            pool_n = pool_map.get((sec, lvl), 0)
            unseen_n = unseen_map.get((sec, lvl), 0)
            result.append({
                'grade': grade,
                'section': sec,
                'level': lvl,
                'pool_total': pool_n,
                'unseen': unseen_n,
            })

    result.sort(key=lambda r: r['unseen'])
    return result


def cell_deficit_report() -> List[Dict[str, Any]]:
    """Общесистемный отчёт: все ячейки всех классов, отсортированы по дефициту.

    Дефицит = pool_total - max(unseen по всем ученикам с этим классом).
    Возвращает список dict: {grade, section, level, pool_total, max_unseen, deficit}.
    """
    from models import AdaptiveTask

    # Все классы в пуле
    grades = (
        AdaptiveTask.query
        .with_entities(AdaptiveTask.class_level)
        .filter(
            AdaptiveTask.correct_answer.isnot(None),
            AdaptiveTask.correct_answer != '',
            AdaptiveTask.task_text.isnot(None),
            AdaptiveTask.task_text != '',
            db.or_(
                AdaptiveTask.source.is_(None),
                AdaptiveTask.source != 'formyla_anchors',
            ),
        )
        .distinct()
        .all()
    )
    grade_list = sorted([g[0] for g in grades if g[0] is not None])

    if not grade_list:
        return []

    result = []
    for grade in grade_list:
        # pool count per cell
        tasks = (
            AdaptiveTask.query
            .filter(
                AdaptiveTask.class_level == grade,
                AdaptiveTask.correct_answer.isnot(None),
                AdaptiveTask.correct_answer != '',
                AdaptiveTask.task_text.isnot(None),
                AdaptiveTask.task_text != '',
                db.or_(
                    AdaptiveTask.source.is_(None),
                    AdaptiveTask.source != 'formyla_anchors',
                ),
            )
            .all()
        )

        from collections import defaultdict
        pool_map: Dict[Tuple[str, int], int] = defaultdict(int)
        for task in tasks:
            sec = _classify_section(task)
            lvl = task.difficulty_level or 1
            if sec not in CANONICAL_SECTIONS:
                sec = _normalize_section(task.topic or '')
                if sec not in CANONICAL_SECTIONS:
                    sec = 'other'
            pool_map[(sec, lvl)] += 1

        for sec in CANONICAL_SECTIONS:
            for lvl in range(1, 5):
                pool_n = pool_map.get((sec, lvl), 0)
                deficit = pool_n  # если пул 0 -> дефицит 0 (но видно пустые ячейки)
                result.append({
                    'grade': grade,
                    'section': sec,
                    'level': lvl,
                    'pool_total': pool_n,
                    'deficit': deficit if pool_n > 0 else 0,
                })

    result.sort(key=lambda r: (r['pool_total'], r['grade'], r['section'], r['level']))
    return result
