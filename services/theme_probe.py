# -*- coding: utf-8 -*-
"""
services/theme_probe.py — 5-task morning probe for a single subtopic.

Implements the "лесенка" (ladder) adaptive test:
  - 5 tasks from one subtopic, delivered one-by-one
  - Start level = max(start_level from questionnaire, 1), capped at route_ceiling
  - After each answer: correct -> +1, partial -> 0, wrong -> -2
    (the ladder only picks the difficulty of the NEXT task)
  - Level clamped [1, 4] and ≤ route_ceiling
  - Final mu = highest CONFIRMED level (see _final_level) -> saved to
    level_by_theme. It is NOT the ladder position after the 5th answer:
    one mistake in the last task must not drop a 4-level student to 2.
  - State is persisted AFTER EVERY OPERATION so user can close tab and resume
  - "Продолжить утренний срез" returns to the exact same question

V3 FIXES:
  - is_flagged NULL treated as NOT flagged (was: .is_(False) missed 8738 NULL rows)
  - Fallback: if no tasks in grade+level, try same section other themes,
    then same section any grade, then any task
  - Save probe state AFTER every task selection (previously only on answer)
"""
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from models import db, AdaptiveTask
from models_curator import CuratorState

logger = logging.getLogger(__name__)


def _srez_figure(raw: Dict[str, Any]) -> Optional[str]:
    """Вернуть SVG-чертёж задачи среза (по task_uid), если он есть."""
    try:
        from services.srez_bank import load_figure_svg
        return load_figure_svg((raw or {}).get("task_uid") or "")
    except Exception:  # pragma: no cover
        return None

# ══════════════════════════════════════════════════════════════════════
# Constants
# ══════════════════════════════════════════════════════════════════════

PROBE_SIZE = 5           # exact 5 tasks per probe
ROUTE_CEILING = 4        # max level regardless of questionnaire
MIN_LEVEL = 1
MAX_LEVEL = 4

CORRECT_DELTA = +1
PARTIAL_DELTA = 0
WRONG_DELTA = -2

# ══════════════════════════════════════════════════════════════════════
# Helper: is_flagged filter (treats NULL as NOT flagged)
# ══════════════════════════════════════════════════════════════════════

def _not_flagged():
    """Filter: task is NOT flagged (NULL or False)."""
    return db.or_(
        AdaptiveTask.is_flagged.is_(False),
        AdaptiveTask.is_flagged.is_(None),
    )


def _not_anchor():
    """Filter: task is not an anchor (source is NULL or not 'formyla_anchors')."""
    return db.or_(
        AdaptiveTask.source.is_(None),
        AdaptiveTask.source != 'formyla_anchors',
    )


# ══════════════════════════════════════════════════════════════════════
# Probe state helpers
# ══════════════════════════════════════════════════════════════════════


def _get_probe_state(cs: CuratorState) -> Optional[Dict[str, Any]]:
    """Get active probe state from CuratorState, or None.

    Uses a separate text field if available, otherwise prep_state JSON.
    """
    import json as _json

    # Primary: check dedicated probe_json field
    raw = getattr(cs, 'probe_json', None)
    if raw and isinstance(raw, str):
        try:
            return _json.loads(raw)
        except (_json.JSONDecodeError, TypeError):
            pass

    # Fallback: prep_state['active_probe']
    ps = cs.prep_state or {}
    if isinstance(ps, str):
        try:
            ps = _json.loads(ps)
        except (_json.JSONDecodeError, TypeError):
            ps = {}
    probe = ps.get('active_probe')
    if isinstance(probe, dict):
        return probe
    return None


def _save_probe_state(cs: CuratorState, probe: Optional[Dict[str, Any]]):
    """Save probe state into CuratorState.probe_json (dedicated field)."""
    import json as _json
    from sqlalchemy.orm.attributes import flag_modified

    if probe is None:
        cs.probe_json = None
    else:
        cs.probe_json = _json.dumps(probe, ensure_ascii=False)

    # Also update prep_state for backward compat
    # prep_state на проде — JSON-строка (TEXT), а не dict. Парсим оба варианта.
    _raw = cs.prep_state
    if isinstance(_raw, dict):
        ps = _raw
    elif isinstance(_raw, str):
        try:
            ps = _json.loads(_raw)
        except (_json.JSONDecodeError, TypeError):
            ps = {}
    else:
        ps = {}
    if not isinstance(ps, dict):
        ps = {}
    if probe is None:
        ps.pop('active_probe', None)
    else:
        ps['active_probe'] = probe
    cs.prep_state = ps
    flag_modified(cs, 'prep_state')


# ══════════════════════════════════════════════════════════════════════
# Public API
# ══════════════════════════════════════════════════════════════════════


def has_active_probe(user_id: int, min_answered: int = 0) -> bool:
    """Check if the student has an unfinished probe.

    min_answered=1 — для баннера «Вернуться в срез»: срез считается активным,
    только если ученик реально начал решать (дан хотя бы один ответ). Срез,
    который просто открыли и закрыли без ответов, баннером не напоминаем.
    """
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        return False
    probe = _get_probe_state(cs)
    if not probe:
        return False
    idx = probe.get('current_index', 0)
    return min_answered <= idx < PROBE_SIZE


def get_active_probe_theme(user_id: int) -> Optional[str]:
    """Return the theme_id of the active probe, or None."""
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        return None
    probe = _get_probe_state(cs)
    if probe and probe.get('current_index', 0) < PROBE_SIZE:
        return probe.get('theme_id')
    return None


def task_matches_theme(task_topic: str, theme_id: str) -> bool:
    """Проверить, что задача относится к теме среза (по её полю topic).

    Положительные id в seen_task_ids — задачи AdaptiveTask, которые старый
    код подбирал БЕЗ фильтра темы (cross-topic fallback, удалён в 429d1f06).
    Считаем задачу соответствующей теме, если её topic совпадает с theme_id
    или с человеческим названием темы из theme_registry. Пустой/незнакомый
    topic трактуем как несоответствие: такая задача заменяется строгой
    выборкой из FORMYLA_SREZ.jsonl.
    """
    topic = (task_topic or '').strip().lower()
    if not topic or not theme_id:
        return False
    if topic == theme_id.strip().lower():
        return True
    try:
        from services.theme_registry import theme_title as _theme_title
        title = (_theme_title(theme_id) or '').strip().lower()
        if title and topic == title:
            return True
    except Exception:
        pass
    return False


def cancel_probe(user_id: int) -> None:
    """Сбросить активный срез (например, если он относится к прошлой теме цикла)."""
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        return
    _save_probe_state(cs, None)
    db.session.commit()


def resolve_start_level(user_id: int, theme_id: str, grade: int) -> int:
    """Resolve the starting level for a theme probe.

    Priority:
      1. If theme already measured -> its past mu (rounded)
      2. Questionnaire start_level, capped at route_ceiling
      3. Section mu from level_by_section
      4. Global mu from level_engine
      5. Default: 2
    """
    from services.level_engine import get_state as _get_level_state
    from services.theme_registry import section_of_theme as _sec

    cs = CuratorState.query.filter_by(user_id=user_id).first()

    # 1. Already measured?
    if cs and cs.level_by_theme:
        try:
            lbt = json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
            if theme_id in lbt:
                mu = float(lbt[theme_id].get('mu', 2))
                return max(1, min(ROUTE_CEILING, int(round(mu))))
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    # 2. Questionnaire start_level
    try:
        from services.questionnaire_storage import get_questionnaire_level
        q_level = get_questionnaire_level(user_id)
        if q_level is not None:
            return max(1, min(ROUTE_CEILING, int(q_level)))
    except Exception:
        pass

    # 3. Section mu
    section = _sec(theme_id)
    if section:
        try:
            lvl_state = _get_level_state(user_id)
            by_section = lvl_state.get('by_section', {})
            sec_data = by_section.get(section, {})
            sec_mu = sec_data.get('mu')
            if sec_mu is not None:
                return max(1, min(ROUTE_CEILING, int(round(float(sec_mu)))))
        except Exception:
            pass

    # 4. Неизмеренная тема в неизмеренном разделе — стартуем со среднего
    #    уровня 2. НЕ используем глобальный mu: он может быть завышен
    #    измерением другой темы (например алгебры), и тогда новая тема
    #    (например геометрия) ошибочно начиналась бы с 4 уровня.
    return 2


def start_probe(user_id: int, theme_id: str, grade: int) -> Dict[str, Any]:
    """Start a new probe for a theme. Returns first task or error."""
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        cs = CuratorState(user_id=user_id)
        db.session.add(cs)

    # Check for existing active probe
    existing = _get_probe_state(cs)
    if existing and existing.get('current_index', 0) < PROBE_SIZE:
        if existing.get('theme_id') == theme_id:
            # Resume — just return the current task
            return _current_task_state(cs, existing, grade)
        # Different theme – silently replace? No, block.
        return {
            'error': 'active_probe_exists',
            'current_theme': existing.get('theme_id'),
            'current_index': existing.get('current_index', 0),
        }

    start_level = resolve_start_level(user_id, theme_id, grade)

    probe_id = int(datetime.now(timezone.utc).timestamp() * 1_000_000)
    probe = {
        'probe_id': probe_id,
        'theme_id': theme_id,
        'grade': grade,
        'current_index': 0,
        'current_level': start_level,
        'seen_task_ids': [],
        'answers': [],
        'started_at': datetime.now(timezone.utc).isoformat(),
    }

    # Select first task and save state immediately
    result = _select_and_advance(cs, probe, grade)
    if result.get('error'):
        return result
    return result


def _current_task_state(cs: CuratorState, probe: Dict[str, Any], grade: int) -> Dict[str, Any]:
    """Return the current task state without selecting a new task (for resume)."""
    theme_id = probe['theme_id']
    current_level = probe['current_level']
    seen_ids = probe.get('seen_task_ids', [])
    idx = probe['current_index']

    if _current_probe_task_id(probe) is None:
        # No task selected yet — select one
        return _select_and_advance(cs, probe, grade)

    # Return the current (last seen) task.
    last_task_id = seen_ids[-1]

    # Отрицательный pseudo-id → задача из банка среза (_srez_tasks).
    if last_task_id < 0:
        srez_tasks = probe.get('_srez_tasks', {}) or {}
        raw = srez_tasks.get(last_task_id) or srez_tasks.get(str(last_task_id))
        if isinstance(raw, dict):
            return {
                'probe_id': probe.get('probe_id'),
                'theme_id': theme_id,
                'current_index': idx,
                'total': PROBE_SIZE,
                'current_level': current_level,
                'task': {
                    'id': last_task_id,
                    'task_text': raw.get('text') or raw.get('statement', ''),
                    'difficulty_level': int(raw.get('level', current_level) or current_level),
                    'topic': raw.get('theme', theme_id),
                    'correct_answer': raw.get('answer', ''),
                    'solution': raw.get('solution', ''),
                    'task_uid': str(raw.get('task_uid') or ''),
                    'figure_svg': _srez_figure(raw),
                },
            }
        # pseudo-id не найден в _srez_tasks — выбираем новую
        return _select_and_advance(cs, probe, grade)

    task = db.session.get(AdaptiveTask, last_task_id)
    if not task:
        # Task deleted — select new one
        return _select_and_advance(cs, probe, grade)

    # LEGACY-GUARD: положительный id — задача AdaptiveTask, подобранная ещё
    # до удаления cross-topic fallback. Такая задача может не относиться к
    # теме среза (например, геометрия внутри среза по комбинаторике) и при
    # этом бесконечно показываться из сохранённого состояния среза.
    # Проверяем соответствие теме; чужую задачу выбрасываем из seen и
    # выбираем новую строго из банка среза.
    if not task_matches_theme(getattr(task, 'topic', '') or '', theme_id):
        logger.warning(
            "theme_probe: off-theme AdaptiveTask #%s (topic=%r) in probe "
            "theme=%s — replacing via strict bank selection",
            last_task_id, getattr(task, 'topic', None), theme_id,
        )
        probe['seen_task_ids'] = seen_ids[:-1]
        _save_probe_state(cs, probe)
        db.session.commit()
        return _select_and_advance(cs, probe, grade)

    return {
        'probe_id': probe.get('probe_id'),
        'theme_id': theme_id,
        'current_index': idx,
        'total': PROBE_SIZE,
        'current_level': current_level,
        'task': {
            'id': task.id,
            'task_text': task.task_text,
            'difficulty_level': task.difficulty_level,
            'topic': task.topic,
        },
    }


def _select_and_advance(cs: CuratorState, probe: Dict[str, Any], grade: int) -> Dict[str, Any]:
    """Select the next task, save state, and return result.

    V3: Multi-stage fallback ensures probe always finds tasks:
      1. Same grade + same level (±0, ±1, ±2)
      2. Same grade, any level
      3. Same section (from theme), nearby grades, any level
      4. Any non-flagged, non-anchor task
    Also saves probe state immediately after selection.
    """
    theme_id = probe['theme_id']
    current_level = probe['current_level']
    seen_ids = set(probe.get('seen_task_ids', []))
    idx = probe['current_index']

    task = None
    srez_task = None

    # ── ПРИОРИТЕТ: FORMYLA_SREZ.jsonl (утренний срез) ───────────────────
    try:
        from services.srez_bank import get_tasks as _srez_get, has_rows as _srez_rows
        _srez_rows()
        seen_texts = set()
        # Тексты уже показанных задач среза (pseudo-id → _srez_tasks).
        # Банк среза хранит условие в поле 'statement' (или 'text'), поэтому
        # учитываем ОБА поля, иначе исключение повторов не работает и
        # ученику выдаются одинаковые задачи.
        for st in probe.get('_srez_tasks', {}).values():
            if isinstance(st, dict):
                _st_txt = (st.get('statement') or st.get('text') or '').strip()
                if _st_txt:
                    seen_texts.add(_st_txt)
        # Тексты задач из AdaptiveTask (старый путь)
        for tid in probe.get('seen_task_ids', []):
            if isinstance(tid, int) and tid > 0:
                t_ = db.session.get(AdaptiveTask, tid)
                if t_ is not None:
                    seen_texts.add((t_.task_text or '').strip())
        srez_tasks = _srez_get(
            grade=grade, theme_id=theme_id, level=current_level,
            count=1, exclude_texts=seen_texts,
        )
        if srez_tasks:
            srez_task = srez_tasks[0]
    except Exception as _srez_err:
        logger.warning("[probe] srez_bank lookup failed: %s", _srez_err)

    if srez_task:
        # Сохраняем состояние среза с псевдо-id (отрицательный) и текстом.
        pseudo_id = -int(datetime.now(timezone.utc).timestamp() * 1_000_000)
        probe.setdefault('_srez_tasks', {})[pseudo_id] = srez_task
        probe['seen_task_ids'] = list(seen_ids) + [pseudo_id]
        _save_probe_state(cs, probe)
        db.session.commit()
        return {
            'probe_id': probe.get('probe_id'),
            'theme_id': theme_id,
            'current_index': idx,
            'total': PROBE_SIZE,
            'current_level': current_level,
            'task': {
                'id': pseudo_id,
                'task_text': srez_task.get('text') or srez_task.get('statement', ''),
                'difficulty_level': int(srez_task.get('level', current_level)),
                'topic': srez_task.get('theme', theme_id),
                'correct_answer': srez_task.get('answer', ''),
                'solution': srez_task.get('solution', ''),
                'task_uid': str(srez_task.get('task_uid') or ''),
                'figure_svg': _srez_figure(srez_task),
            },
        }

    # ВАЖНО: fallback на AdaptiveTask УБРАН намеренно. Раньше при нехватке
    # задач в FORMYLA_SREZ.jsonl по теме дня срез подставлял случайную
    # задачу ИЗ ДРУГОЙ ТЕМЫ (по классу/уровню без фильтра темы) — из-за
    # этого «Комбинаторный подсчёт» показывал геометрическую задачу.
    # Теперь, если задач по теме среза нет — честно завершаем срез
    # (или возвращаем ошибку no_tasks), не подмешивая чужую тему.
    return {'error': 'no_tasks', 'theme_id': theme_id, 'current_index': idx}

    # Save seen task IDs to probe state
    probe['seen_task_ids'] = list(seen_ids) + [task.id]
    # Save state IMMEDIATELY (V3 fix: previously only saved on answer)
    _save_probe_state(cs, probe)
    db.session.commit()

    return {
        'probe_id': probe.get('probe_id'),
        'theme_id': theme_id,
        'current_index': idx,
        'total': PROBE_SIZE,
        'current_level': current_level,
        'task': {
            'id': task.id,
            'task_text': task.task_text,
            'difficulty_level': task.difficulty_level,
            'topic': task.topic,
        },
    }


def _current_probe_task_id(probe):
    if not probe:
        return None
    ids = probe.get("seen_task_ids") or []
    index = int(probe.get("current_index", 0))
    if not 0 <= index < PROBE_SIZE or len(ids) <= index:
        return None
    # Если задача удалена или заменена, число выданных ID больше номера шага.
    latest = str(ids[-1])
    if any(str(answer.get("task_id")) == latest for answer in probe.get("answers", [])):
        return None
    return latest


def record_answer(user_id: int, task_id: int, verdict: str,
                  user_solution: str = '') -> Dict[str, Any]:
    """Record an answer for the current probe task.

    verdict: 'correct', 'partial', or 'wrong'
    user_solution: text of student's solution (for partial detection)

    Returns the next task or probe-completion result.
    """
    # После проверки решения заново читаем актуальный шаг.
    # В PostgreSQL эта блокировка удерживается до сохранения результата.
    cs = (CuratorState.query.filter_by(user_id=user_id)
          .populate_existing().with_for_update().first())
    if not cs:
        return {'error': 'no_state'}

    probe = _get_probe_state(cs)
    if not probe:
        return {'error': 'no_active_probe'}

    idx = probe['current_index']
    current_level = probe['current_level']

    # Повторный клик, устаревшая вкладка или ещё не выданный следующий шаг.
    if _current_probe_task_id(probe) != str(task_id):
        return {"error": "stale_probe_task"}

    from curator.monthly_cycle import get_cycle_info
    cycle = get_cycle_info(user_id)
    if not cycle.get("blocked") or cycle.get("current_theme") != probe.get("theme_id"):
        return {"error": "stale_probe_task"}

    # Record answer
    answers = list(probe.get('answers', []))
    answers.append({
        'task_id': task_id,
        'verdict': verdict,
        'level_shown': current_level,
    })
    probe['answers'] = answers

    # Update level
    if verdict == 'correct':
        new_level = current_level + CORRECT_DELTA
    elif verdict == 'partial':
        new_level = current_level + PARTIAL_DELTA
    else:
        new_level = current_level + WRONG_DELTA

    new_level = max(MIN_LEVEL, min(min(MAX_LEVEL, ROUTE_CEILING), new_level))
    probe['current_level'] = new_level
    probe['current_index'] = idx + 1

    if probe['current_index'] >= PROBE_SIZE:
        # Probe complete
        return _finish_probe(cs, probe, user_id)

    _save_probe_state(cs, probe)
    # Ученик уже ответил. Сбой банка не должен предлагать ответить второй раз.
    result = _select_and_advance(cs, probe, probe.get('grade', 9))
    if result.get("error") == "no_tasks":
        db.session.commit()
        return {"probe_id": probe.get("probe_id"), "next_unavailable": True}
    return result


def _final_level(probe: Dict[str, Any]) -> int:
    """Итоговый уровень среза = высший ПОДТВЕРЖДЁННЫЙ уровень.

    Уровень подтверждён, если на задачах этого уровня верных ответов
    не меньше, чем неверных (и есть хотя бы один верный). Частичные
    ответы не считаются ни верными, ни неверными.

    Раньше итогом была позиция лесенки после 5-го ответа, поэтому
    «4 верно + ошибка в последней» давало 2 (4 - 2), а те же ответы с
    ошибкой в первой задаче — 4. Теперь порядок ответов на итог не влияет:
      верно, верно, верно, верно, неверно (уровни 2,3,4,4,4) -> 4
      неверно, верно, верно, верно, верно (уровни 2,1,2,3,4) -> 4

    Если ни один уровень не подтверждён (нет верных ответов либо на
    каждом уровне ошибок больше) — берём позицию лесенки, как раньше.
    """
    ceiling = min(MAX_LEVEL, ROUTE_CEILING)
    try:
        ladder = int(probe.get('current_level', MIN_LEVEL))
    except (TypeError, ValueError):
        ladder = MIN_LEVEL

    ok: Dict[int, int] = {}
    bad: Dict[int, int] = {}
    for a in probe.get('answers', []) or []:
        if not isinstance(a, dict):
            continue
        try:
            lvl = int(a.get('level_shown'))
        except (TypeError, ValueError):
            continue
        verdict = a.get('verdict')
        if verdict == 'correct':
            ok[lvl] = ok.get(lvl, 0) + 1
        elif verdict != 'partial':
            bad[lvl] = bad.get(lvl, 0) + 1

    confirmed = [lvl for lvl, n in ok.items() if n >= bad.get(lvl, 0)]
    level = max(confirmed) if confirmed else ladder
    return max(MIN_LEVEL, min(ceiling, level))


def _finish_probe(cs: CuratorState, probe: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    """Finalize the probe: record mu and return result."""
    from services.theme_registry import section_of_theme as _sec

    theme_id = probe['theme_id']
    final_mu = float(_final_level(probe))
    section = _sec(theme_id)

    # Save to level_by_theme
    lbt = {}
    if cs.level_by_theme:
        try:
            lbt = json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
        except (json.JSONDecodeError, TypeError):
            lbt = {}

    now_iso = datetime.now(timezone.utc).isoformat()
    lbt[theme_id] = {
        'mu': final_mu,
        'n': int(lbt.get(theme_id, {}).get('n', 0)) + 1,
        'measured_at': now_iso,
    }
    cs.level_by_theme = json.dumps(lbt, ensure_ascii=False)

    # Recompute section mu
    if section:
        _recalc_section_mu(cs, section)

    # Sync global level with measured themes (was stuck at questionnaire prior)
    try:
        if lbt:
            mus = [float(d['mu']) for d in lbt.values() if isinstance(d, dict) and d.get('mu') is not None]
            if mus:
                global_mu = round(sum(mus) / len(mus), 3)
                cs.level_mu = max(1.0, min(4.0, global_mu))
                cs.level_updated_at = now_iso
    except Exception as _gm_err:
        logger.warning("[probe] global mu sync failed: %s", _gm_err)

    # Mark probe as done
    _save_probe_state(cs, None)

    # +20 рейтинга за прохождение среза
    try:
        from models import User as _User
        _u = db.session.get(_User, user_id)
        if _u is not None:
            _u.experience_points = (_u.experience_points or 0) + 20
    except Exception as _xp_err:
        logger.warning(f"[probe] +XP за срез не начислен user={user_id}: {_xp_err}")

    # advance_day сохраняет тему в той же транзакции, что и результат среза.
    # При ошибке сохраняется пятый вопрос. Не начинаем тест заново с +20 XP.
    try:
        from curator.monthly_cycle import advance_day as _advance_day
        progress = _advance_day(user_id)
        if progress.get("error"):
            db.session.rollback()
            return {"error": "stale_probe_task"}
    except Exception:
        db.session.rollback()
        logger.exception("[probe] failed to save completion user=%s", user_id)
        return {"error": "probe_finish_failed"}

    return {
        'done': True,
        'probe_id': probe.get('probe_id'),
        'theme_id': theme_id,
        'section': section,
        'final_mu': final_mu,
        'answers': probe.get('answers', []),
        'level_by_theme': lbt,
    }


def _recalc_section_mu(cs: CuratorState, section: str):
    """Recalculate section mu as average of measured themes in that section."""
    from services.theme_registry import all_themes
    import json as _json

    if not cs.level_by_theme:
        return

    try:
        lbt = _json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
    except (_json.JSONDecodeError, TypeError):
        return

    # Get all themes in this section
    section_themes = {tid for tid, sec in all_themes() if sec == section}
    measured = {tid: data for tid, data in lbt.items() if tid in section_themes}

    if not measured:
        return

    avg_mu = sum(float(d['mu']) for d in measured.values()) / len(measured)

    # Update level_by_section
    by_section = {}
    if cs.level_by_section:
        try:
            by_section = _json.loads(cs.level_by_section) if isinstance(cs.level_by_section, str) else cs.level_by_section
        except (_json.JSONDecodeError, TypeError):
            by_section = {}

    if section not in by_section:
        by_section[section] = {}

    by_section[section]['mu'] = round(avg_mu, 3)
    by_section[section]['n'] = len(measured)
    cs.level_by_section = _json.dumps(by_section, ensure_ascii=False)
