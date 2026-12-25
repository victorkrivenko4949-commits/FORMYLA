# -*- coding: utf-8 -*-
"""
services/level_engine.py — Единый держатель канонического уровня FORMYLA.net.

Шкала: 1..4 (каноническая). Всё остальное — производное.

Источники задач и их шкалы определены по результатам ШАГА 1 аудита
(см. docs/LEVEL_ENGINE_PLAN.md):
  - formyla_L1_L5_TOP5  -> четырёхуровневая шкала (difficulty_level 1..4)

Восьмибалльные источники (curator diagnostic, profile-based движок)
будут добавлены в EIGHT_POINT_SOURCES при их появлении в пуле.
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from models import db
from models_curator import CuratorState

logger = logging.getLogger(__name__)

# ════════════════════════════════════════════════════════════════════
# Константы — источники задач и их шкалы (определены ШАГОМ 1)
# ════════════════════════════════════════════════════════════════════

# Источники с четырёхуровневой шкалой (difficulty_level in {1, 2, 3, 4})
FIVE_POINT_SOURCES: set = {
    'formyla_L1_L5_TOP5',
}

# ════════════════════════════════════════════════════════════════════
# Маппинг канонического уровня (1..4) -> список difficulty_level
#
# P3 BAND FIX (2026-07-31):
#   Каждый уровень отдаёт основной + соседние уровни выше и ниже,
#   с предпочтением основного (он первый в списке).
#   Полоса не зависит от того, сколько задач осталось.
#   Диапазон зажат в 1..4.
# ════════════════════════════════════════════════════════════════════

FIVE_POINT_MAP: Dict[int, List[int]] = {
    1: [1, 2],
    2: [2, 1, 3],
    3: [3, 2, 4],
    4: [4, 3],
}

# ════════════════════════════════════════════════════════════════════
# Внутренние константы
# ════════════════════════════════════════════════════════════════════

# Коэффициенты обновления mu/sigma
CORRECT_DELTA_FACTOR = 0.22
WRONG_DELTA_FACTOR = 0.28
SIGMA_OFFSET = 0.3
SIGMA_DECAY = 0.94
MIN_SIGMA = 0.35
MIN_MU = 1.0
MAX_MU = 4.0

# ════════════════════════════════════════════════════════════════════
# Маппинг русских названий разделов из JSONL -> латинские slug'и
# (канонические ключи level_by_section, на них же завязан радар)
# ════════════════════════════════════════════════════════════════════

SECTION_RU_TO_SLUG: Dict[str, str] = {
    'Алгебра':            'algebra',
    'Алгебра и анализ':   'algebra',
    'Арифметика':         'algebra',
    'Геометрия':          'geometry',
    'Комбинаторика':      'combinatorics',
    'Логика и методы':    'logic',
    'Текстовые задачи':   'algebra',
    'Теория чисел':       'number_theory',
}

CANONICAL_SECTIONS: tuple = ('algebra', 'geometry', 'combinatorics', 'logic', 'number_theory')

# Шаг 8.3: названия тем задач дня (item.topic у DailyTaskItem — русское название,
# например «Углы и вписанные конфигурации») тоже должны разрешаться в раздел,
# иначе record_result получает section=None и уровень по разделу не двигается.
# Карта строится из data/theme_titles.json + data/theme_to_section.json,
# неоднозначные названия исключены. Любая ошибка — словарь остаётся прежним.
try:
    from services.daily_bank_keys import title_section_map as _title_section_map
    for _title, _sec in _title_section_map().items():
        if _sec in CANONICAL_SECTIONS:
            SECTION_RU_TO_SLUG.setdefault(_title, _sec)
except Exception:  # pragma: no cover
    pass

def _normalize_section(raw: str) -> str:
    """Преобразовать русское название раздела (из JSONL) в латинский slug.
    Если строка уже латинский slug — вернуть как есть."""
    s = raw.strip()
    if s in CANONICAL_SECTIONS:
        return s
    return SECTION_RU_TO_SLUG.get(s, s)

# Значения по умолчанию (если записи CuratorState нет)
DEFAULT_MU = 3.0
DEFAULT_SIGMA = 1.5


# ════════════════════════════════════════════════════════════════════
# Публичный API
# ════════════════════════════════════════════════════════════════════

def maybe_weekly_level_up(user_id: int) -> Dict[str, Any]:
    """Недельное повышение уровня: если за последние 7 дней пользователь
    решил верно >= 70% задач дня (минимум 5 попыток), уровень поднимается
    на +1. Срабатывает не чаще раза в 7 дней. Возвращает результат проверки.

    Пометка о последнем повышении хранится в prep_state['last_weekly_boost']
    (ISO-дата), чтобы не требовать миграции БД.
    """
    from datetime import datetime, timedelta

    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if cs is None or cs.level_mu is None:
        return {'boosted': False, 'reason': 'no_state'}

    prep = cs.prep_state or {}
    today = datetime.utcnow().date()
    last_boost = None
    try:
        lb = prep.get('last_weekly_boost')
        if lb:
            last_boost = datetime.strptime(str(lb), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        last_boost = None

    if last_boost is not None and (today - last_boost).days < 7:
        return {'boosted': False, 'reason': 'cooldown', 'last_boost': str(last_boost)}

    # Считаем точность за последние 7 дней по задачам дня
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    week_ago = datetime.utcnow() - timedelta(days=7)
    items = (DailyTaskItem.query
             .join(DailyTaskSet, DailyTaskItem.daily_set_id == DailyTaskSet.id)
             .filter(DailyTaskSet.user_id == user_id,
                     db.or_(DailyTaskSet.triggered_by.is_(None), DailyTaskSet.triggered_by != 'logic_start'),
                     DailyTaskItem.answered_at.isnot(None),
                     DailyTaskItem.answered_at >= week_ago)
             .all())
    total = len(items)
    if total < 5:
        return {'boosted': False, 'reason': 'too_few', 'total': total}

    correct = sum(1 for i in items if i.is_correct)
    accuracy = correct / total
    if accuracy < 0.70:
        return {'boosted': False, 'reason': 'low_accuracy',
                'accuracy': round(accuracy, 3), 'total': total}

    state = get_state(user_id)
    old_level = state['level']
    if old_level >= 4:
        return {'boosted': False, 'reason': 'max_level', 'level': old_level}

    new_level = old_level + 1
    # Поднимаем mu до следующего целого уровня. by_section не трогаем —
    # история по разделам сохраняется.
    cs.level_mu = float(new_level)
    cs.level_sigma = max(MIN_SIGMA, float(cs.level_sigma))
    cs.level_updated_at = datetime.utcnow().isoformat()

    prep = dict(cs.prep_state or {})
    prep['last_weekly_boost'] = today.isoformat()
    cs.prep_state = prep
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(cs, 'prep_state')
    db.session.commit()

    logger.info(
        'weekly_level_up: user=%d %d -> %d (accuracy=%.2f, %d/%d)',
        user_id, old_level, new_level, accuracy, correct, total,
    )
    return {'boosted': True, 'old_level': old_level, 'new_level': new_level,
            'accuracy': round(accuracy, 3), 'correct': correct, 'total': total}


def get_state(user_id: int) -> Dict[str, Any]:
    """Получить текущее состояние уровня ученика.

    Возвращает:
        {
            "mu": float,           # оценка уровня (1.0..4.0)
            "sigma": float,        # неопределённость (≥ 0.35)
            "level": int,          # округлённый уровень (1..4)
            "by_section": dict,    # {section: {mu, sigma, n}, ...}
            "updated_at": str|None # ISO-строка последнего обновления
        }
    """
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        return {
            "mu": DEFAULT_MU,
            "sigma": DEFAULT_SIGMA,
            "level": int(round(DEFAULT_MU)),
            "by_section": {},
            "updated_at": None,
        }

    by_section = {}
    if cs.level_by_section:
        try:
            by_section = json.loads(cs.level_by_section)
        except (json.JSONDecodeError, TypeError):
            by_section = {}

    mu = float(cs.level_mu or DEFAULT_MU)
    level = max(1, min(4, int(round(mu))))

    return {
        "mu": mu,
        "sigma": float(cs.level_sigma or DEFAULT_SIGMA),
        "level": level,
        "by_section": by_section,
        "updated_at": cs.level_updated_at,
    }


def apply_prior(cs: CuratorState, mu: float, sigma: float) -> None:
    """Обновить уровень в транзакции вызывающего кода."""
    cs.level_mu = max(MIN_MU, min(MAX_MU, float(mu)))
    cs.level_sigma = max(MIN_SIGMA, float(sigma))
    cs.level_by_section = "{}"
    cs.level_updated_at = datetime.utcnow().isoformat()

    if not cs.onboarding_done:
        cs.onboarding_done = True


def set_prior(user_id: int, mu: float, sigma: float,
              source: str = "") -> Dict[str, Any]:
    """Задать начальное значение уровня (вызывается анкетой или вручную).

    Параметры:
        user_id: ID пользователя
        mu:      начальная оценка уровня (будет зажата в [1.0, 4.0])
        sigma:   начальная неопределённость (будет зажата ≥ 0.35)
        source:  строка-источник (для логов, не сохраняется)

    Возвращает:
        Результат get_state() после установки.
    """
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if cs is None:
        cs = CuratorState(user_id=user_id)
        db.session.add(cs)

    apply_prior(cs, mu, sigma)
    mu, sigma = cs.level_mu, cs.level_sigma
    db.session.commit()
    logger.info(f"level_engine set_prior: user={user_id} mu={mu:.3f} "
                f"sigma={sigma:.3f} source={source!r}")

    return get_state(user_id)


def lock_level_state(user_id: int) -> Optional[CuratorState]:
    """Сериализуем запись профиля со срезом и перечитываем даже кэшированный объект."""
    if db.session.get_bind().dialect.name == 'sqlite':
        from services.daily_bank_link import lock_daily_issuance
        lock_daily_issuance(user_id)
    return (CuratorState.query.filter_by(user_id=user_id)
            .populate_existing().with_for_update().first())


def record_result(user_id: int, section: Optional[str], level_shown: int,
                  correct: bool, *, daily: bool = False) -> Dict[str, Any]:
    """Записать результат решения одной задачи.

    Обновляет mu/sigma глобально и по разделу по формулам:
      верно   -> mu += 0.22 * (sigma + 0.3)
      неверно -> mu -= 0.28 * (sigma + 0.3)
      sigma   -> max(0.35, sigma * 0.94)
      mu      -> clamp(1.0, 4.0)
      level   -> int(round(mu)), clamp(1, 4)

    Параметры:
        user_id:     ID пользователя
        section:     имя раздела (например, 'algebra', 'geometry').
                     Если None — обновляется только глобальный mu,
                     by_section не трогается.
        level_shown: уровень задачи, которую показывали (1..4)
        correct:     True если решена верно

    Возвращает:
        Результат get_state() после обновления.
    """
    cs = lock_level_state(user_id)
    if cs is None:
        cs = CuratorState(user_id=user_id)
        db.session.add(cs)
    if cs.level_mu is None:
        cs.onboarding_done = True
    # Срез мог измерить тему и заполнить mu, не задав sigma. Сохраняем
    # остальную диагностику и не делаем промежуточный commit.
    mu = float(cs.level_mu or DEFAULT_MU)
    sigma_old = float(cs.level_sigma or DEFAULT_SIGMA)

    # ── Обновление глобального mu/sigma ──
    delta = (sigma_old + SIGMA_OFFSET)
    if correct:
        mu += CORRECT_DELTA_FACTOR * delta
    else:
        mu -= WRONG_DELTA_FACTOR * delta

    sigma_new = max(MIN_SIGMA, sigma_old * SIGMA_DECAY)
    mu = max(MIN_MU, min(MAX_MU, mu))

    cs.level_mu = mu
    cs.level_sigma = sigma_new
    cs.level_updated_at = datetime.utcnow().isoformat()

    # ── Обновление by_section (только если section передан) ──
    if section is not None:
        by_section = {}
        if cs.level_by_section:
            try:
                by_section = json.loads(cs.level_by_section)
            except (json.JSONDecodeError, TypeError):
                by_section = {}

        section = _normalize_section(str(section))
        sec = by_section.get(section)
        if not isinstance(sec, dict):
            sec = {}
        sec["n"] = int(sec.get("n") or 0) + 1
        sec_mu = float(sec.get("mu") or DEFAULT_MU)
        sec_sigma = float(sec.get("sigma") or DEFAULT_SIGMA)

        sec_delta = (sec_sigma + SIGMA_OFFSET)
        if correct:
            sec_mu += CORRECT_DELTA_FACTOR * sec_delta
        else:
            sec_mu -= WRONG_DELTA_FACTOR * sec_delta

        sec_sigma = max(MIN_SIGMA, sec_sigma * SIGMA_DECAY)
        sec_mu = max(MIN_MU, min(MAX_MU, sec_mu))

        sec["mu"] = sec_mu
        sec["sigma"] = sec_sigma
        by_section[section] = sec
        cs.level_by_section = json.dumps(by_section, ensure_ascii=False)

    if daily:
        from services.theme_level_eval import update_from_answers
        update_from_answers(cs)
    db.session.commit()

    return get_state(user_id)


def allowed_difficulty(level_5: int, source: str) -> List[int]:
    """Перевести канонический уровень (1..4) в список допустимых
    difficulty_level для заданного источника задач.

    Маппинг — явный словарь, без интерполяции:
      - Четырёхуровневые источники: 1->[1] 2->[2] 3->[3] 4->[4]

    Параметры:
        level_5: канонический уровень (1..4, будет зажат)
        source:  строка-источник из adaptive_tasks.source

    Возвращает:
        Список допустимых значений difficulty_level (list[int]).
    """
    level_5 = max(1, min(4, int(level_5)))

    if source not in FIVE_POINT_SOURCES and source:
        logger.warning(
            "level_engine.allowed_difficulty: unknown source %r, "
            "treating as 4-point", source
        )

    return list(FIVE_POINT_MAP.get(level_5, [level_5]))


def get_level_by_theme(user_id: int) -> Dict[str, Any]:
    """Return level_by_theme dict from CuratorState, or {}."""
    import json as _json
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs or not cs.level_by_theme:
        return {}
    try:
        return _json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
    except (_json.JSONDecodeError, TypeError):
        return {}


def _theme_prior_mu(user_id: int, theme_id: str) -> float:
    """Resolve prior mu for a theme.

    Priority: level_by_theme -> level_by_section -> global mu -> default 3.0
    """
    from services.theme_registry import section_of_theme as _sec

    lbt = get_level_by_theme(user_id)
    if theme_id in lbt:
        mu_val = lbt[theme_id].get('mu')
        if mu_val is not None:
            return float(mu_val)

    # Try section
    section = _sec(theme_id)
    if section:
        state = get_state(user_id)
        by_section = state.get('by_section', {})
        sec_data = by_section.get(section, {})
        sec_mu = sec_data.get('mu')
        if sec_mu is not None:
            return float(sec_mu)

    # Global
    state = get_state(user_id)
    return float(state.get('mu', DEFAULT_MU))


def weakest_themes(user_id: int, grade: int, k: int) -> List[str]:
    """Return k theme_ids with the lowest mu for the given grade.

    Unmeasured themes receive their prior mu (section -> global -> 3.0).
    """
    from services.theme_registry import themes_of_grade as _tog

    all_themes = _tog(grade)
    if not all_themes:
        return []

    scored = [(tid, _theme_prior_mu(user_id, tid)) for tid in all_themes]
    scored.sort(key=lambda x: x[1])

    return [tid for tid, _ in scored[:k]]
