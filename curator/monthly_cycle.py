# -*- coding: utf-8 -*-
"""
curator/monthly_cycle.py — Monthly preparation cycle (new version).

The calendar measures the month. Pupils with a schedule advance through
topics on practice dates only, independently of the six-lesson timetable.

Key concepts:
  - 7 themes per cycle
  - level_by_theme records mu per theme_id
  - monthly_cycle in prep_state tracks progress

Rollover safety (2026-10-11): selection of next-month themes must NEVER
raise. Previously _select_subsequent_cycle_themes could pick 3-4 themes
from one section, the CYCLE GUARD raised RuntimeError inside
get_cycle_info, callers swallowed it and /daily_tasks showed
«Задач пока нет». Now: max 2 themes per section when picking from weak
sections, and _safe_next_themes falls back to a simple section-diverse
selection on any error. If no themes remain, the current themes keep
rotating instead of returning current_theme=None.
"""
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from models import db
from models_curator import CuratorState

logger = logging.getLogger(__name__)

# ─── Constants ──────────────────────────────────────────────────────────

ACTIVE_DAYS = 7
MONTH_DAYS = 31
THEME_DAYS = 1
REVIEW_DAYS = 3
MAX_PER_SECTION = 2
CANONICAL_SECTIONS = ('algebra', 'geometry', 'combinatorics', 'logic', 'number_theory')

# ─── Prep state helpers ─────────────────────────────────────────────────


def _default_monthly_cycle() -> Dict[str, Any]:
    return {
        'started_at': None,
        'themes': [],
        'day_index': 1,
        'done_themes': [],
        'finished_at': None,
        'covered_themes': [],
    }


def _prep_state_dict(cs: CuratorState) -> Dict[str, Any]:
    raw = getattr(cs, 'prep_state', None)
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def _get_monthly_cycle(cs: CuratorState) -> Dict[str, Any]:
    ps = _prep_state_dict(cs)
    mc = ps.get('monthly_cycle')
    if not isinstance(mc, dict) or not mc.get('themes'):
        return _default_monthly_cycle()
    return mc


def _save_monthly_cycle(cs: CuratorState, mc: Dict[str, Any]):
    from sqlalchemy.orm.attributes import flag_modified
    ps = _prep_state_dict(cs)
    ps['monthly_cycle'] = mc
    cs.prep_state = ps
    flag_modified(cs, 'prep_state')


# ─── Theme selection ────────────────────────────────────────────────────


def _t_number(tid: str) -> int:
    try:
        for p in tid.split('_'):
            if p.startswith('T') and p[1:].isdigit():
                return int(p[1:])
    except Exception:
        pass
    return 999


def _section_aware_extras(all_grade_themes, selected, grade, section_order,
                          section_mus=None, max_per_section=MAX_PER_SECTION):
    from services.theme_registry import section_of_theme, themes_of_section

    section_counts: Dict[str, int] = {}
    for tid in selected:
        sec = section_of_theme(tid) or ''
        section_counts[sec] = section_counts.get(sec, 0) + 1

    needed = 7 - len(selected)
    if needed <= 0:
        return selected

    def section_priority(sec):
        if section_mus:
            return section_mus.get(sec, 3.0)
        return 0

    sorted_sections = sorted(CANONICAL_SECTIONS, key=lambda s: (section_priority(s), s))

    allowed = set(all_grade_themes)
    extra_count = 0
    while extra_count < needed:
        picked_this_round = False
        for sec in sorted_sections:
            if extra_count >= needed:
                break
            if section_counts.get(sec, 0) >= max_per_section:
                continue
            sec_themes = [t for t in themes_of_section(grade, sec) if t in allowed]
            if not sec_themes:
                continue
            sec_themes.sort(key=_t_number)
            for t in sec_themes:
                if t not in selected:
                    selected.append(t)
                    section_counts[sec] = section_counts.get(sec, 0) + 1
                    extra_count += 1
                    picked_this_round = True
                    break
        if not picked_this_round:
            break

    return selected


def _validate_selection(selected: List[str], grade: int) -> None:
    from services.theme_registry import section_of_theme
    grade_prefix = f"G{grade}_"
    for tid in selected:
        if not tid.startswith(grade_prefix):
            raise RuntimeError(
                f"GRADE GUARD: theme {tid} does not start with {grade_prefix} (grade={grade})"
            )
    sec_counts: Dict[str, int] = {}
    for tid in selected:
        sec = section_of_theme(tid) or '?'
        sec_counts[sec] = sec_counts.get(sec, 0) + 1
    for sec, cnt in sec_counts.items():
        if cnt > MAX_PER_SECTION:
            raise RuntimeError(
                f"CYCLE GUARD: section '{sec}' has {cnt} themes (max {MAX_PER_SECTION}). Selected: {selected}"
            )


def _select_first_cycle_themes(grade: int) -> List[str]:
    from services.theme_registry import themes_of_section, themes_of_grade

    all_grade_themes = themes_of_grade(grade)
    if not all_grade_themes:
        return []

    selected: List[str] = []
    for section in CANONICAL_SECTIONS:
        sec_themes = themes_of_section(grade, section)
        if not sec_themes:
            continue
        sec_themes.sort(key=_t_number)
        selected.append(sec_themes[0])

    _section_aware_extras(all_grade_themes, selected, grade, CANONICAL_SECTIONS, section_mus=None)
    _validate_selection(selected, grade)
    return selected[:7]


def _select_subsequent_cycle_themes(user_id: int, grade: int,
                                    exclude: Optional[set] = None) -> List[str]:
    """Up to 7 themes for subsequent cycles, strictly within the grade.

    Rule: up to 4 from the weakest sections (max 2 per section), rest with
    section diversity. Themes in ``exclude`` are never reused.
    """
    from services.theme_registry import themes_of_grade, themes_of_section, section_of_theme
    from services.level_engine import get_state as _get_level_state

    exclude = set(exclude or ())
    grade_themes = [t for t in themes_of_grade(grade) if t not in exclude]
    if not grade_themes:
        return []

    cs = CuratorState.query.filter_by(user_id=user_id).first()
    measured_themes: Dict[str, float] = {}
    if cs and cs.level_by_theme:
        try:
            lbt = json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
            measured_themes = {k: float(v.get('mu', 3)) for k, v in lbt.items() if isinstance(v, dict)}
        except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
            pass

    section_mus: Dict[str, float] = {}
    try:
        by_section = _get_level_state(user_id).get('by_section', {}) or {}
    except Exception:
        by_section = {}
    for sec in CANONICAL_SECTIONS:
        sec_data = by_section.get(sec, {}) if isinstance(by_section, dict) else {}
        try:
            section_mus[sec] = float(sec_data.get('mu', 3.0))
        except (TypeError, ValueError, AttributeError):
            section_mus[sec] = 3.0

    weakest_sections = sorted(CANONICAL_SECTIONS, key=lambda s: section_mus.get(s, 3.0))

    selected: List[str] = []
    section_counts: Dict[str, int] = {}
    needed_from_weak = 4
    for sec in weakest_sections:
        if len(selected) >= needed_from_weak:
            break
        sec_themes = [t for t in themes_of_section(grade, sec) if t not in exclude]
        sec_themes.sort(key=lambda t: measured_themes.get(t, 5.0))
        for t in sec_themes:
            if len(selected) >= needed_from_weak:
                break
            if section_counts.get(sec, 0) >= MAX_PER_SECTION:
                break
            if t not in selected:
                selected.append(t)
                section_counts[sec] = section_counts.get(sec, 0) + 1

    _section_aware_extras(grade_themes, selected, grade, CANONICAL_SECTIONS, section_mus=section_mus)
    _validate_selection(selected, grade)
    return selected[:7]


def _simple_diverse_themes(grade: int, covered: set) -> List[str]:
    """Fallback selection without level data: one per section, then the rest."""
    from services.theme_registry import themes_of_grade, section_of_theme

    remaining = [t for t in themes_of_grade(grade) if t not in covered]
    remaining.sort(key=_t_number)
    if len(remaining) <= 7:
        return remaining
    selected: List[str] = []
    counts: Dict[str, int] = {}
    for _round in range(MAX_PER_SECTION):
        for sec in CANONICAL_SECTIONS:
            if len(selected) >= 7:
                break
            for t in remaining:
                if t in selected or (section_of_theme(t) or '?') != sec:
                    continue
                if counts.get(sec, 0) > _round:
                    break
                selected.append(t)
                counts[sec] = counts.get(sec, 0) + 1
                break
    for t in remaining:
        if len(selected) >= 7:
            break
        if t not in selected:
            selected.append(t)
    return selected[:7]


def _safe_next_themes(user_id: int, grade: int, covered: set) -> List[str]:
    """Themes for the next month. Never raises.

    < 7 remaining -> all remaining (final month). Otherwise weakness-based
    selection; on any error -> simple section-diverse fallback.
    """
    try:
        from services.theme_registry import themes_of_grade
        remaining = [t for t in themes_of_grade(grade) if t not in covered]
    except Exception as exc:
        logger.error("monthly_cycle: themes_of_grade failed grade=%s: %s", grade, exc)
        return []
    if not remaining:
        return []
    if len(remaining) < 7:
        return sorted(remaining, key=_t_number)
    try:
        themes = _select_subsequent_cycle_themes(user_id, grade, exclude=covered)
        if themes:
            return themes
    except Exception as exc:
        logger.warning("monthly_cycle: weakness selection failed user=%s grade=%s: %s — fallback",
                       user_id, grade, exc)
    try:
        return _simple_diverse_themes(grade, covered)
    except Exception as exc:
        logger.error("monthly_cycle: fallback selection failed user=%s: %s", user_id, exc)
        return sorted(remaining, key=_t_number)[:7]


def _next_month_themes(user_id: int, grade: int, covered: set,
                       mc: Optional[Dict[str, Any]] = None) -> List[str]:
    # OLYMPIAD_DAILY_V1: сначала профиль олимпиады ученика (если задан) —
    # затем общий алгоритм. Никогда не бросает.
    olympiad = _olympiad_cycle_themes(user_id, grade, covered, mc=mc)
    if olympiad:
        return olympiad[0]
    return _safe_next_themes(user_id, grade, covered)


# ─── OLYMPIAD_DAILY_V1: темы месяца из профиля олимпиады ────────────────


def _measured_themes_for_user(user_id: int) -> Dict[str, float]:
    """mu по темам из level_by_theme куратора (тема → mu)."""
    try:
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs and cs.level_by_theme:
            lbt = json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
            return {k: float(v.get('mu', 3)) for k, v in lbt.items() if isinstance(v, dict)}
    except Exception:
        pass
    return {}


def _opening_practice(themes, pool, pinned, slug, grade):
    """Keep the first priority and offer a worked method in the first two lessons.

    Only used on a new profile before any assessment. Prefer the selected
    window. A topic from later in the profile can replace a non-pinned
    topic only if the section limits still hold.
    """
    from services.daily_bank_skills import method_links
    from services.daily_olympiad import _reviewed_by_uid, catalog_slug
    from services.theme_registry import section_of_theme

    if len(themes) < 2:
        return themes
    key = catalog_slug(slug)
    cards = _reviewed_by_uid(key, grade)
    usable = set()
    for rule in method_links().get(key, {}).values():
        if rule.get('stage_only') or rule['level'] not in (2, 3):
            continue
        for ref in rule['options']:
            example = cards.get(ref['uid'])
            if not example:
                continue
            if rule['theme_id'] == themes[0]:
                return themes
            # The first day's same-topic fallback may use this example.
            if example[0] != themes[0]:
                usable.add(rule['theme_id'])
    for i, theme in enumerate(themes[1:], 1):
        if theme in usable:
            return [themes[0], theme, *themes[1:i], *themes[i+1:]]
    for theme in pool:
        if theme not in usable:
            continue
        section = section_of_theme(theme)
        full = sum(section_of_theme(t) == section for t in themes) >= MAX_PER_SECTION
        for i in range(len(themes) - 1, 0, -1):
            if themes[i] in pinned or (full and section_of_theme(themes[i]) != section):
                continue
            return [themes[0], theme, *themes[1:i], *themes[i+1:]]
    return themes


def _olympiad_cycle_themes(user_id: int, grade: int, covered: set, mc: Optional[Dict[str, Any]] = None):
    """Темы месяца из профиля олимпиады ученика. Никогда не бросает.

    Возвращает (themes, mark) или None (профиль не задан/не покрывает
    класс/ошибка — тогда вызывающая сторона использует общий алгоритм,
    а статус no_profile отдаётся явно через daily_context).

    Правила (согласованы с ревью 2026-10-28, раунд 4):
    * РОТАЦИЯ ПО ОФСЕТУ: месяц берёт «окно» из 7 тем профиля со сдвигом
      olympiad_offset (растёт каждый месяц на размер окна), поэтому хвост
      профиля ротируется между месяцами и «залипшей» семёрки не бывает;
    * слабость первична: измеренная тема сортируется по своему mu,
      неизмеренная — по mu СВОЕГО РАЗДЕЛА (level_engine.by_section)
      как резерв, полностью неизмеренная — редакционный порядок;
      сильная измеренная тема не опережает темы слабого раздела;
    * точные theme_id: профиль обязан целиком состоять из тем реестра
      этого класса, иначе ошибка в лог и None (не молча пропускать);
    * MAX_PER_SECTION действует строго (как в общем алгоритме),
      без безусловного добора; если окно даёт меньше 7 тем — так тому
      и быть: ротация месяца корректна при любом числе тем.
    """
    try:
        from services.daily_olympiad import user_olympiad, profile_for
        uo = user_olympiad(user_id)
        if not uo:
            return None
        grade = uo['grade']
        prof = profile_for(uo['slug'], grade, user_id=user_id)
        if not prof or not prof['themes']:
            return None
        pool = list(prof['themes'])
        try:
            from services.theme_registry import themes_of_grade
            valid = set(themes_of_grade(grade))
        except Exception:
            logger.exception('monthly_cycle: themes_of_grade failed grade=%s', grade)
            return None
        unknown = [t for t in pool if t not in valid]
        if unknown:
            logger.error(
                'daily_olympiad: профиль %s (класс %s) содержит темы вне реестра: %s',
                uo['slug'], grade, unknown,
            )
            return None

        # ── окно ротации ─────────────────────────────────────────
        # Берём темы по порядку от offset, ПОКА не наберём 7 с соблюдением
        # MAX_PER_SECTION (строго): если очередная тема превышает лимит
        # своей секции — пропускаем и берём следующую по порядку (окно
        # растёт). Так хвост профиля ротируется между месяцами и
        # «залипшей» семёрки не бывает, а лимит секций не ослабляется.
        # A rollover can happen before the dashboard applies a changed plan.
        # Only the previous window of the same profile supplies a cursor.
        previous = mc or {}
        if previous.get('olympiad_slug') and (
            previous['olympiad_slug'] != prof['slug']
            or previous.get('olympiad_grade') != grade
            or previous.get('olympiad_profile_version') != prof['version']
        ):
            previous = {}
        try:
            offset = int(previous.get('olympiad_offset') or 0)
        except (TypeError, ValueError):
            offset = 0
        # OLYMPIAD_FREQ_V1: самые частые темы олимпиады (pinned) идут в
        # КАЖДЫЙ месяц, по кругу ротируется только остальной пул
        pinned = [t for t in (prof.get('pinned') or []) if t in pool]
        rest = [t for t in pool if t not in pinned] or list(pool)
        offset %= len(rest)
        rotated = pinned + rest[offset:] + rest[:offset]

        # ── слабость: тема → свой mu → mu раздела → редакция ──────
        measured = _measured_themes_for_user(user_id)
        section_mus: Dict[str, float] = {}
        try:
            from services.level_engine import get_state as _lvl_state
            by_section = (_lvl_state(user_id).get('by_section', {}) or {})
        except Exception:
            by_section = {}
        if isinstance(by_section, dict):
            for sec, sec_data in by_section.items():
                try:
                    section_mus[str(sec)] = float((sec_data or {}).get('mu', 3.0))
                except (TypeError, ValueError, AttributeError):
                    pass
        try:
            from services.theme_registry import section_of_theme
        except Exception:
            section_of_theme = None  # type: ignore
        idx = {t: i for i, t in enumerate(pool)}

        def _weakness(t: str) -> float:
            m = measured.get(t)
            if m is not None:
                return float(m)
            if section_of_theme:
                sec = section_of_theme(t)
                if sec and sec in section_mus:
                    return section_mus[sec]
            return 3.0

        def _key(t: str):
            return (_weakness(t), idx.get(t, 99))

        # позиционное окно с соблюдением лимита секций (порядок — ротация)
        window: List[str] = []
        counts: Dict[str, int] = {}
        first_skipped: Optional[int] = None   # позиция в ротации rest
        last_taken = -1
        n_pinned = len(pinned)
        for pos, t in enumerate(rotated):
            if len(window) >= 7:
                break
            sec = (section_of_theme(t) if section_of_theme else '') or '?'
            if counts.get(sec, 0) >= MAX_PER_SECTION:
                if pos >= n_pinned and first_skipped is None:
                    first_skipped = pos - n_pinned
                continue
            window.append(t)
            counts[sec] = counts.get(sec, 0) + 1
            if pos >= n_pinned:
                last_taken = pos - n_pinned
        if not window:
            return None
        # слабость упорядочивает темы ВНУТРИ месяца (день 1 — слабейшая)
        selected = sorted(window, key=_key)
        if (not previous.get('olympiad_slug') and not covered and not measured
                and not section_mus and not offset):
            try:
                selected = _opening_practice(selected, pool, pinned, prof['slug'], grade)
            except Exception:
                logger.exception('Could not check the opening practice, keeping the profile order')
        # Следующий месяц начинается с первой темы, пропущенной из-за
        # лимита раздела (иначе она терялась бы при сдвиге), а если таких
        # нет — сразу после последней взятой.
        # (пока только для частотных профилей — у остальных прежний сдвиг)
        if prof.get('source') != 'catalog_frequency':
            step = len(window)
        elif first_skipped is not None and first_skipped > 0:
            step = first_skipped
        else:
            step = last_taken + 1
        new_offset = (offset + max(step, 1)) % len(rest)
        mark = {
            'olympiad_slug': prof['slug'],
            'olympiad_profile_version': prof['version'],
            'olympiad_grade': int(grade),
            'olympiad_offset': new_offset,
        }
        return selected, mark
    except Exception:
        logger.exception('monthly_cycle._olympiad_cycle_themes failed user=%s', user_id)
        return None


def _rotate_themes_to_day(themes: List[str], cur: str, day_idx: int) -> List[str]:
    """Циклический сдвиг списка тем, чтобы тема дня cur оказалась на
    позиции (day_idx-1) % len (текущий день не ломаем при пересборке)."""
    if cur not in themes:
        return themes
    i = themes.index(cur)
    k = (day_idx - 1) % len(themes)
    shift = (i - k) % len(themes)
    return themes[shift:] + themes[:shift]


def apply_olympiad_cycle(user_id: int) -> Dict[str, Any]:
    """Применить профиль олимпиады к месячному циклу ученика.

    Вызывается при создании/смене плана подготовки и лениво со страницы
    задач дня (ПОСЛЕ teacher-guard). Идемпотентно. Месячный цикл
    перестраивается С УЧЁТОМ ТЕМЫ ДНЯ (если она в новом списке — день не
    ломаем: проба и выданные задачи сохраняются). История выдач не
    трогается вовсе.

    Полный жизненный цикл (ревью 2026-10-28, раунд 4):
    * нет цикла → штатное создание (учтёт профиль автоматически);
    * олимпиада не выбрана / профиль не покрывает, а цикл был профильным
      → восстанавливается ОБЩИЙ цикл (UI обещание «общая подготовка»
      соответствует действительности);
    * неподдерживаемая олимпиада при общем цикле → пометка
      olympiad_unsupported (честный no_profile, без тихой подмены).
    """
    try:
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        from services.daily_olympiad import user_olympiad, profile_for, user_cycle_grade
        grade = user_cycle_grade(user_id)
        if not cs or not grade:
            return {'applied': False, 'reason': 'no_grade'}
        uo = user_olympiad(user_id)
        mc = _get_monthly_cycle(cs)

        if uo:
            prof = profile_for(uo['slug'], grade, user_id=user_id)
        else:
            prof = None

        # Не расходуем первый день новой цели на уже выданный набор.
        # При следующем входе без набора соберём цикл с учётом свежих ответов.
        if prof and prof['source'] == 'catalog_frequency':
            from services.daily_olympiad import daily_context
            if daily_context(user_id)['status'] == 'stale_set':
                return {'applied': False, 'reason': 'next_issue'}

        # ── нет полноценного цикла → штатное создание ─────────────
        if not mc.get('themes') or not mc.get('started_at'):
            built = build_or_get_cycle(user_id, grade)
            ok = bool(built.get('themes'))
            return {
                'applied': ok and bool(prof),
                'reason': 'created' if ok else 'no_cycle',
            }

        day_idx = _compute_day_index(mc.get('started_at'))
        position = _practice_position(user_id, mc, day_idx)
        cur = mc['themes'][position % len(mc['themes'])] if mc.get('themes') else None

        # ── олимпиада выбрана и профиль поддерживается ──────────
        if prof:
            mark = {
                'olympiad_slug': prof['slug'],
                'olympiad_profile_version': prof['version'],
                'olympiad_grade': grade,
            }
            same = all(mc.get(k) == v for k, v in mark.items())
            if same:
                return {'applied': True, 'reason': 'already'}
            # Новая цель начинает ротацию с её приоритетов, а не с
            # позиции, на которой остановилась предыдущая олимпиада.
            res = _olympiad_cycle_themes(user_id, grade, covered=set())
            if res:
                themes, res_mark = res
                # тема дня: если она в пуле нового профиля, но не попала в
                # окно месяца — включаем её вместо последней темы окна
                # (сохранение дня приоритетнее лимита секций в момент
                # пересборки; сам месяц уже пересобран)
                if prof['source'] == 'catalog_frequency':
                    # Все темы класса входят в частотный пул. Сохранение
                    # произвольной старой темы вытеснило бы приоритетную.
                    # Уже выданные задания хранятся отдельно, их не меняем.
                    shift = 0 if _uses_lessons(user_id) else (day_idx - 1) % len(themes)
                    themes = themes[-shift:] + themes[:-shift]
                    cur = None
                if cur and cur in prof['themes'] and cur not in themes:
                    themes = [cur] + themes[:len(themes) - 1]
                if cur:
                    themes = _rotate_themes_to_day(themes, cur, 1 if _uses_lessons(user_id) else day_idx)
                new_mc = dict(mc)
                # Replacing an expired plan and then rolling it forward would
                # skip the first week of the newly selected olympiad entirely.
                if day_idx > MONTH_DAYS or mc.get('finished_at'):
                    new_mc = _default_monthly_cycle()
                    new_mc['started_at'] = datetime.now(timezone.utc).isoformat()
                    new_mc['covered_themes'] = sorted(set(mc.get('covered_themes') or [])
                                                      | set(mc.get('themes') or []))
                    themes = res[0]
                elif prof['source'] == 'catalog_frequency' and MONTH_DAYS - day_idx + 1 < len(themes):
                    # Новая цель должна успеть показать каждую тему хотя бы раз
                    # до смены окна. Уже пройденные срезы остаются в текущем цикле.
                    new_mc['started_at'] = datetime.now(timezone.utc).isoformat()
                    new_mc['day_index'] = 1
                    themes = res[0]
                new_mc['themes'] = themes
                _restart_practice_order(new_mc)
                new_mc.update(res_mark)
                new_mc.pop('olympiad_unsupported', None)
                _save_monthly_cycle(cs, new_mc)
                db.session.commit()
                return {'applied': True, 'reason': 'rebuilt', 'themes': themes}

        # ── олимпиады нет ИЛИ профиль не поддерживается ─────────
        had_profile = any(
            mc.get(k) is not None
            for k in ('olympiad_slug', 'olympiad_profile_version', 'olympiad_grade', 'olympiad_offset')
        )
        if had_profile or _different_grade(mc, grade):
            # цикл был профильным, а профиль больше не действует —
            # восстанавливаем общий цикл (как и обещает UI)
            generic = None
            try:
                generic = _safe_next_themes(user_id, grade, covered=set())
            except Exception:
                generic = None
            if not generic:
                try:
                    generic = _select_first_cycle_themes(grade)
                except Exception:
                    generic = None
            if generic:
                themes = list(generic)
                if cur and cur in themes:
                    themes = _rotate_themes_to_day(themes, cur, 1 if _uses_lessons(user_id) else day_idx)
                new_mc = dict(mc)
                new_mc['themes'] = themes
                _restart_practice_order(new_mc)
                for k in ('olympiad_slug', 'olympiad_profile_version',
                          'olympiad_grade', 'olympiad_offset', 'olympiad_unsupported'):
                    new_mc.pop(k, None)
                _save_monthly_cycle(cs, new_mc)
                db.session.commit()
                reason = 'no_profile' if uo else 'no_olympiad'
                return {'applied': False, 'reason': reason, 'restored_generic': True}

        # общий цикл остаётся общим; помечаем статус явно, не молча
        if mc.get('themes'):
            if uo and not prof:
                new_mc = dict(mc)
                new_mc['olympiad_unsupported'] = True
                if new_mc != mc:
                    _save_monthly_cycle(cs, new_mc)
                    db.session.commit()
                return {'applied': False, 'reason': 'no_profile', 'slug': uo['slug']}
            return {'applied': False, 'reason': 'no_olympiad'}
        return {'applied': False, 'reason': 'no_cycle'}
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.exception('monthly_cycle.apply_olympiad_cycle failed user=%s', user_id)
        return {'applied': False, 'reason': 'error'}


def _different_grade(mc: Dict[str, Any], grade: int) -> bool:
    # Theme ids include the class. Leave legacy free-form names untouched.
    return any(isinstance(t, str) and t.startswith('G') and '_T' in t
               and not t.startswith(f'G{grade}_T') for t in mc.get('themes') or [])


def build_or_get_cycle(user_id: int, grade: int, force_new: bool = False) -> Dict[str, Any]:
    from services.daily_olympiad import user_cycle_grade
    grade = user_cycle_grade(user_id) or grade
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        cs = CuratorState(user_id=user_id)
        db.session.add(cs)
        db.session.commit()

    mc = _get_monthly_cycle(cs)
    if _different_grade(mc, grade):
        from services.daily_olympiad import _today_set_exists
        if _today_set_exists(user_id):
            return mc
        force_new = True
    covered = set(mc.get('covered_themes') or [])

    if mc.get('themes') and mc.get('finished_at') and not force_new:
        covered |= set(mc.get('themes') or [])
        olympiad = _olympiad_cycle_themes(user_id, grade, covered, mc=mc)
        next_themes = olympiad[0] if olympiad else _safe_next_themes(user_id, grade, covered)
        if next_themes:
            mc = {
                'started_at': datetime.now(timezone.utc).isoformat(),
                'themes': next_themes,
                'day_index': 1,
                'done_themes': [],
                'finished_at': None,
                'covered_themes': sorted(covered),
            }
            if olympiad:
                mc.update(olympiad[1])
            _save_monthly_cycle(cs, mc)
            db.session.commit()
            return mc
        return mc

    if mc.get('themes') and not force_new:
        return mc

    had_prev = bool(mc.get('finished_at')) or bool(mc.get('done_themes')) or bool(covered)
    themes: List[str] = []
    olympiad = _olympiad_cycle_themes(user_id, grade, covered, mc=mc)
    if olympiad:
        themes = olympiad[0]
    elif had_prev:
        themes = _safe_next_themes(user_id, grade, covered)
    if not themes:
        try:
            themes = _select_first_cycle_themes(grade)
        except Exception as exc:
            logger.warning("monthly_cycle: first-cycle selection failed grade=%s: %s — fallback", grade, exc)
            themes = _simple_diverse_themes(grade, set())

    mc = {
        'started_at': datetime.now(timezone.utc).isoformat(),
        'themes': themes,
        'day_index': 1,
        'done_themes': [],
        'finished_at': None,
        'covered_themes': sorted(covered),
    }
    if olympiad:
        mc.update(olympiad[1])
    _save_monthly_cycle(cs, mc)
    db.session.commit()

    try:
        _on_cycle_activated(user_id)
    except Exception:
        pass

    return mc


# ─── Public API ─────────────────────────────────────────────────────────


def _compute_day_index(started_at_iso: Optional[str], themes_count: int = 0) -> int:
    if not started_at_iso:
        return 1
    try:
        from daily_tasks.services import DAILY_TASKS_TZ, today_in_user_tz
        started = datetime.fromisoformat(started_at_iso)
        if started.tzinfo is not None:
            started = started.astimezone(DAILY_TASKS_TZ)
        delta = (today_in_user_tz() - started.date()).days
        if delta < 0:
            return 1
        return delta + 1
    except Exception:
        return 1


def _uses_lessons(user_id: int) -> bool:
    from curator.session_plan import _pilot
    return _pilot(user_id)


def _restart_practice_order(mc):
    from daily_tasks.services import today_in_user_tz
    # A new goal has its own first practice. Earlier tests may still count
    # towards mastery, but their dates don't advance the new rotation.
    mc['practice_since'] = today_in_user_tz().isoformat()
    mc.pop('probe_days', None)


def _practice_position(user_id: int, mc: dict, calendar_day: int) -> int:
    """Zero-based number of earlier practice dates, never GET requests.

    An actual set and its probe count once. Synthetic debts for absences,
    methods and assigned papers never consume a topic. For older cycles
    recover practice from saved sets without a data migration. Don't
    reconstruct the past from today's (possibly edited) weekday selection.
    """
    if calendar_day <= 1 or not _uses_lessons(user_id):
        return calendar_day - 1
    from daily_tasks.models import DailyTaskSet
    from daily_tasks.services import today_in_user_tz

    today = today_in_user_tz()
    start = today - timedelta(days=calendar_day - 1)
    if mc.get('practice_since'):
        start = max(start, date.fromisoformat(mc['practice_since']))
    if start >= today:
        return 0
    days = {day for day in mc.get('probe_days', ())
            if start.isoformat() <= day < today.isoformat()}
    # The scheduled olympiad path always saves a DailyTaskSet, including
    # tasks taken from daily_task_bank. Other sets can be retroactive debt.
    for (day,) in db.session.query(DailyTaskSet.target_date).filter(
        DailyTaskSet.user_id == user_id,
        DailyTaskSet.target_date >= start, DailyTaskSet.target_date < today,
        DailyTaskSet.triggered_by == 'formyla_bank',
        DailyTaskSet.status.in_(('ready', 'partial', 'expired')),
    ):
        days.add(day.isoformat())
    return len(days)


def _window_expired(mc, calendar_day, position):
    """Keep partially studied windows until a first pass, even on a weekly plan."""
    return calendar_day > MONTH_DAYS and (
        bool(mc.get('finished_at')) or position == 0 or position >= len(mc.get('themes', ()))
    )


def _order_themes_worst_first(user_id: int, themes: List[str]) -> List[str]:
    from services.level_engine import get_level_by_theme

    try:
        lbt = get_level_by_theme(user_id) or {}
    except Exception:
        lbt = {}

    def sort_key(t: str):
        entry = lbt.get(t)
        mu = entry.get('mu') if isinstance(entry, dict) else None
        try:
            mu = float(mu) if mu is not None else None
        except (TypeError, ValueError):
            mu = None
        if mu is None:
            return (1, 0.0)
        return (0, mu)

    return sorted(themes, key=sort_key)


def _worst_themes(user_id: int, themes: List[str], k: int = REVIEW_DAYS) -> List[str]:
    return _order_themes_worst_first(user_id, themes)[:k]


def _cycle_payload(mc: Dict[str, Any], themes: List[str], done: List[str],
                   day_idx: int, finished: bool, current_theme: Optional[str]) -> Dict[str, Any]:
    # 2026-10-23: тест (бывший «утренний срез») снова включён.
    # blocked=True, пока тема дня ещё не протестирована: задачи дня
    # выдаются только после прохождения теста по теме.
    blocked = bool(current_theme) and not finished and current_theme not in done
    return {
        'active': True,
        'started_at': mc.get('started_at'),
        'day_index': day_idx,
        'themes': themes,
        'done_themes': done,
        'finished': finished,
        'current_theme': current_theme,
        'blocked': blocked,
        # Дата (ISO) последнего пройденного теста — чтобы в этот день
        # выдавать 5 задач дня (5 тест + 5 задач = 10).
        'last_probe_date': mc.get('last_probe_date'),
    }


def get_cycle_info(user_id: int) -> Dict[str, Any]:
    """Current cycle status. Never raises; always yields a current_theme
    while the user has at least one theme in the cycle."""
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        return {'active': False}

    mc = _get_monthly_cycle(cs)
    themes = list(mc.get('themes', []) or [])
    if not themes:
        return {'active': False}

    done = list(mc.get('done_themes', []) or [])
    day_idx = _compute_day_index(mc.get('started_at'))

    position = _practice_position(user_id, mc, day_idx)
    # One or two lessons per week can make the first pass longer than
    # 31 days. Let the student reach every topic before replacing the list.
    if _window_expired(mc, day_idx, position):
        from services.daily_olympiad import user_cycle_grade
        grade = user_cycle_grade(user_id)
        covered = set(mc.get('covered_themes') or []) | set(themes)
        olympiad = _olympiad_cycle_themes(user_id, grade, covered, mc=mc) if grade else None
        next_themes = (olympiad[0] if olympiad else
                       _safe_next_themes(user_id, grade, covered)) if grade else []
        if next_themes:
            try:
                mc = {
                    'started_at': datetime.now(timezone.utc).isoformat(),
                    'themes': next_themes,
                    'day_index': 1,
                    'done_themes': [],
                    'finished_at': None,
                    'covered_themes': sorted(covered),
                }
                if olympiad:
                    mc.update(olympiad[1])
                _save_monthly_cycle(cs, mc)
                db.session.commit()
                themes, done, day_idx, position = next_themes, [], 1, 0
            except Exception as exc:
                db.session.rollback()
                logger.error("monthly_cycle: rollover save failed user=%s: %s — keep rotating", user_id, exc)
        else:
            # Все темы класса пройдены (или класс неизвестен): продолжаем
            # крутить темы текущего месяца, чтобы задачи дня не пропадали.
            try:
                if not mc.get('finished_at'):
                    mc['finished_at'] = datetime.now(timezone.utc).isoformat()
                    _save_monthly_cycle(cs, mc)
                    db.session.commit()
            except Exception:
                db.session.rollback()
            current_theme = themes[position % len(themes)]
            return _cycle_payload(mc, themes, done, day_idx, True, current_theme)

    current_theme = themes[position % len(themes)]
    return _cycle_payload(mc, themes, done, day_idx, False, current_theme)


def advance_day(user_id: int) -> Dict[str, Any]:
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        return {'error': 'no_state'}

    mc = _get_monthly_cycle(cs)
    day_idx = _compute_day_index(mc.get('started_at'))
    themes = mc.get('themes', [])
    done = list(mc.get('done_themes', []))

    position = _practice_position(user_id, mc, day_idx)
    if _window_expired(mc, day_idx, position):
        return {'error': 'cycle_already_done'}

    # 2026-10-23: ограничение day_idx <= ACTIVE_DAYS убрано — тест
    # завершается пометкой темы в done в ЛЮБОЙ день цикла (раньше после
    # 7-го дня тема не помечалась, и тест мог требоваться бесконечно).
    if len(themes) > 0:
        current_theme = themes[position % len(themes)]
        if current_theme and current_theme not in done:
            done.append(current_theme)

    mc['done_themes'] = done
    # День, в который пройден тест (для нормы задач дня: 5 вместо 10).
    from daily_tasks.services import today_in_user_tz
    mc['last_probe_date'] = today_in_user_tz().isoformat()
    mc['probe_days'] = sorted(set(mc.get('probe_days', ())) | {mc['last_probe_date']})
    _save_monthly_cycle(cs, mc)
    db.session.commit()

    return {
        'day_index': day_idx,
        'done_count': len(done),
        'finished': False,
        'current_theme': None,
    }


def get_today_info(user_id: int) -> Dict[str, Any]:
    info = get_cycle_info(user_id)
    if not info.get('active'):
        return {}

    current_theme = info.get('current_theme')
    if not current_theme:
        return {}

    from services.theme_registry import theme_title as _theme_title

    subtopic_title = _theme_title(current_theme)
    is_test_day = info.get('blocked', False)
    tested = current_theme in info.get('done_themes', [])

    has_tasks = False
    try:
        from daily_tasks.models import DailyTaskSet
        from daily_tasks.services import today_in_user_tz
        has_tasks = DailyTaskSet.query.filter_by(
            user_id=user_id, target_date=today_in_user_tz()
        ).first() is not None
    except Exception:
        pass

    level = 2
    try:
        from services.level_engine import get_state as _get_level_state
        level = max(1, min(7, int(_get_level_state(user_id).get('mu', 2))))
    except Exception:
        pass

    return {
        'subtopic': current_theme,
        'subtopic_title': subtopic_title,
        'is_test_day': is_test_day,
        'tested': tested,
        'has_tasks': has_tasks,
        'level': level,
    }


def generate_tasks_only(user_id: int, subtopic: str = None) -> Dict[str, Any]:
    level = 2
    try:
        from services.level_engine import get_state as _get_level_state
        level = max(1, min(7, int(_get_level_state(user_id).get('mu', 2))))
    except Exception:
        pass

    if subtopic is None:
        info = get_today_info(user_id)
        subtopic = info.get('subtopic', '')

    return {
        'success': False,
        'subtopic': subtopic,
        'level': level,
        'generation_queued': False,
        'message': 'AI-генерация задач дня отключена (выдача из банка)',
    }


def _on_cycle_activated(user_id: int) -> bool:
    return False
