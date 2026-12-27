# -*- coding: utf-8 -*-
"""
curator/session_plan.py — SESSION_PLAN_V1 (26.10.2026): план занятий 1-из-6.

Ротация занятий в блоке из шести (регламент тарифов Premium):
  занятие 1 — ИЗУЧЕНИЕ МЕТОДА (70% разбор метода + 3 задачи по методу)
  занятия 2-6 — ПРАКТИКА (задачи дня по теме, которую назначил куратор)

ПРОБНИК УБРАН ИЗ РОТАЦИИ (владелец, 03.11.2026): всем Premium-пользователям
на 6-й позиции блока выдаётся практика, а не пробник. Пробник остаётся
доступен вручную: через олимпиадный каталог и админ-кнопку
force-probnik-day. Вернуть в ротацию — PROBNIK_IN_ROTATION=1.

OLYMPIAD_LADDER_V1 (06.11.2026): какой пробник выдать, решает лестница
под класс (services/olympiad_ladder.py): школьный этап ВсОШ → по
результату муниципальный (или снова школьный) → перечневые от куратора.

Для «Работяги» (6 занятий/нед) блок = 1 неделя: метод + 5 практик.
Для «Спокойного» (3 занятия/нед) блок = 2 недели.
Для «Лёгкого» (1 занятие/нед) блок = 6 недель (в 3× медленнее «Спокойного» и в 6× — «Работяги»).

Правила (см. ревью 26.10.2026, обновление «план на 6 занятий» того же дня):
  * ПЛАН СДВИГАЕТСЯ КАЖДЫЙ ДЕНЬ: тип занятия определяется слотом по счёту
    СОЗДАННЫХ уроков (завершённых и пропущенных), а не только завершённых;
  * ПРОПУЩЕННОЕ ЗАНЯТИЕ — В ДОЛГ: если день прошёл без завершения,
    занятие помечается 'skipped' и показывается в списке долгов; система
    идёт дальше (следующий день — следующий слот);
  * завершение занятия — серверная транзиция: практика — отвечены все
    задачи сета дня; метод — отвечены все задачи метод-сета; пробник —
    сдан пробник (stage_submit). Повторный вызов не двигает прогресс;
  * синхронизация долгов не зависит от захода на дашборд: её вызывают и
    хуки завершения (maybe_complete_*), и чтение плана (session_info);
  * расписание доступно только пилотным аккаунтам (victor, lavrik);
    остальным всё остаётся как было (функции возвращают inactive);
  * тема практики — та, что назначает куратор (ротация цикла
    monthly_cycle), привязанная к выбранной олимпиаде пользователя.
"""
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from models import db
from services.olympiad_scope import is_retired_olympiad

logger = logging.getLogger(__name__)

BLOCK_SIZE = 6


def _today() -> date:
    """The lesson and its daily set must roll over at the same instant."""
    from daily_tasks.services import today_in_user_tz
    return today_in_user_tz()


def probnik_in_rotation(user_id: Optional[int] = None) -> bool:
    """OLYMPIAD_LADDER_V1: пробник на 6-й позиции блока.

    Пробник убран из ротации 03.11.2026. Возвращён ПОКА ТОЛЬКО АДМИНАМ
    (владелец, 06.11.2026) — обкатать лестницу пробников. Всем остальным —
    флагом окружения PROBNIK_IN_ROTATION=1 (по умолчанию выключен).
    """
    import os
    if os.environ.get('PROBNIK_IN_ROTATION', '').strip().lower() in (
            '1', 'true', 'yes', 'on'):
        return True
    if user_id is None:
        return False
    try:
        from models import User
        u = db.session.get(User, int(user_id))
        return bool(u and getattr(u, 'is_admin', False))
    except Exception:  # noqa: BLE001
        return False

# Короткие имена дней недели для полосы «План на 7 дней»
WEEKDAY_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
MONTH_GENITIVE = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
                  'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')
TABLE_NAME = 'curator_lessons'

LESSON_LABELS = {
    'method': 'изучение метода',
    'practice': 'практика',
    'probnik': 'пробник',
}


def ensure_tables() -> None:
    # id: SERIAL для PostgreSQL, AUTOINCREMENT для SQLite (тесты)
    id_col = "SERIAL PRIMARY KEY" if _is_pg() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    db.session.execute(text(f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            id {id_col},
            user_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            lesson_type VARCHAR(16) NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'assigned',
            theme VARCHAR(128),
            method_code VARCHAR(64),
            method_name VARCHAR(256),
            probnik_code VARCHAR(64),
            probnik_title VARCHAR(256),
            olympiad_slug VARCHAR(64),
            assigned_date DATE,
            completed_at TIMESTAMP,
            completed_set_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    # защита от дублей при параллельной синхронизации долгов (user_id, seq)
    db.session.execute(text(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {TABLE_NAME}_user_seq "
        f"ON {TABLE_NAME} (user_id, seq)"
    ))
    # старые установки (до 26.10.2026) могут быть без колонки completed_set_id
    try:
        if _is_pg():
            db.session.execute(text(
                f"ALTER TABLE {TABLE_NAME} ADD COLUMN IF NOT EXISTS completed_set_id INTEGER"
            ))
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] completed_set_id migration failed: %r', e)
    db.session.commit()


def _is_pg() -> bool:
    try:
        return 'postgres' in (db.session.get_bind().dialect.name or '')
    except Exception:  # noqa: BLE001
        return False


def _pilot(user_id: int) -> bool:
    """Пилот потока занятий: аккаунт из пилотного списка ИЛИ активная
    подписка на пилотный тариф (03.11.2026, продажа открыта всем —
    доступ следует за тарифом, не за пилотным списком)."""
    try:
        from services.pilot import has_premium_access
        return bool(has_premium_access(int(user_id)))
    except Exception:
        return False


def _parse_dt(val) -> Optional[datetime]:
    """Безопасно разобрать datetime/date/ISO-строку из БД в naive UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=None) if val.tzinfo else val
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day)
    try:
        s = str(val).strip()
        if not s:
            return None
        s = s.replace('Z', '').replace(' ', 'T')
        if '+' in s[10:]:
            s = s.split('+', 1)[0]
        return datetime.fromisoformat(s)
    except Exception:  # noqa: BLE001
        return None


def _pilot_variant(user_id: int) -> Optional[str]:
    """Активный пилотный тариф (premium_intense / premium_calm) или None.

    Предпочитает уже начавшуюся подписку (started_at <= now) над будущим
    отложенным продлением, чтобы тариф не сбивался до даты начала продления.
    """
    from services.free_access import free_access_enabled
    if free_access_enabled():
        return 'free'
    try:
        rows = db.session.execute(text(
            "SELECT id, plan, started_at, expires_at FROM subscriptions "
            "WHERE user_id = :uid AND status = 'active' "
            "  AND plan IN ('premium_intense', 'premium_calm', 'premium_light') "
            "ORDER BY id DESC"),
            {'uid': int(user_id)}).fetchall()
        if not rows:
            return None
        now = datetime.utcnow()
        grace_now = now + timedelta(seconds=5)
        active_now = []
        active_future = []
        for r in rows:
            exp = _parse_dt(r[3])
            if exp is not None and exp <= now:
                continue
            st = _parse_dt(r[2])
            if st is None or st <= grace_now:
                active_now.append(r[1])
            else:
                active_future.append(r[1])
        if active_now:
            return active_now[0]
        return active_future[0] if active_future else None
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] variant lookup failed: %r', e)
        return None


def _chosen_days(user_id: int, variant: Optional[str]) -> Optional[List[int]]:
    """Дни занятий (0=Пн … 6=Вс), выбранные на /schedule.

    PILOT_SCHEDULE_DAYS_V1: «Работяга» — 6 дней, «Спокойный» — 3.
    Если выбора нет (гейт /schedule ещё не пройден) — дефолт тарифа:
    Пн–Сб для intense, Пн/Ср/Пт для calm. Тариф неизвестен → None
    (все дни считаются днями занятий — прежнее поведение).
    """
    if variant not in ('free', 'premium_intense', 'premium_calm', 'premium_light'):
        return None
    try:
        from services.schedule_days import days_for_plan
        days = days_for_plan(user_id, variant)
        if days:
            return days
    except Exception:
        pass
    # выбора ещё нет — дефолт тарифа
    if variant == 'free':
        return list(range(7))
    if variant == 'premium_intense':
        return [0, 1, 2, 3, 4, 5]
    if variant == 'premium_light':
        return [0]
    return [0, 2, 4]


def _is_rest_day(user_id: int) -> bool:
    """Сегодняшний день — выходной по выбранному расписанию?

    True только когда дни выбраны и сегодня НЕ среди них. Если выбор
    не сделан — False (каждый день может быть занятием, как раньше).
    """
    variant = _pilot_variant(user_id)
    if variant is None:
        return False
    chosen = _chosen_days(user_id, variant)
    if not chosen:
        return False
    return _today().weekday() not in chosen


# ── Выбор олимпиады и класса пользователя ────────────────────────────────

def _user_olympiad(user_id: int) -> Optional[str]:
    """Та же цель, что и у практики. Порядок ступеней пробников сохраняется."""
    from services.daily_olympiad import user_olympiad
    return (user_olympiad(user_id) or {}).get('slug')


def _user_grade(user_id: int) -> Optional[int]:
    from services.daily_olympiad import user_cycle_grade
    return user_cycle_grade(user_id)


def _theme_for_user(user_id: int) -> Optional[str]:
    """Тема, назначенная куратором (ротация monthly_cycle)."""
    try:
        from curator.monthly_cycle import get_today_info
        return get_today_info(user_id).get('subtopic') or None
    except Exception:
        return None


def _theme_title_safe(theme_id: Optional[str]) -> Optional[str]:
    """Человекочитаемое название темы (theme_registry), None при сбоях.

    Тема в curator_lessons хранится слагом (G9_T05); интерфейс и контекст
    ИИ-куратора должны показывать название («Многочлены и алгебраические
    тождества»), а не слаг.
    """
    if not theme_id:
        return None
    try:
        from services.theme_registry import theme_title as _theme_title
        title = _theme_title(str(theme_id))
        return str(title) if title else None
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] theme title failed for %r: %r',
                       theme_id, e)
        return None


# ── Подбор метода и пробника ─────────────────────────────────────────────

def _pick_method(user_id: int) -> Dict[str, str]:
    """Метод недели из method_week.catalog (тот же, что в плане куратора)."""
    try:
        from method_week.catalog import method_for_week
        m = method_for_week(user_id)
        if m:
            return {
                'code': m.get('method_code') or '',
                'name': m.get('method_name') or m.get('name_ru') or '',
            }
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] method pick failed: %r', e)
    return {'code': '', 'name': ''}


def _pick_probnik(user_id: int, olympiad_slug: Optional[str],
                  used_codes: set) -> Optional[Dict[str, str]]:
    """Сначала ищем работу для текущей ступени и класса ученика.

    Если подходящих работ нет, проверяем выбранную олимпиаду.
    Занятие без доступного варианта остаётся без кода. Сдача другой
    работы его не завершает.
    """
    grade = _user_grade(user_id)
    if not grade:
        return None
    if is_retired_olympiad(olympiad_slug):
        olympiad_slug = None
    # OLYMPIAD_LADDER_V1 (06.11.2026): лестница под класс — школьный
    # этап ВсОШ → (по результату) муниципальный → перечневые, которые
    # предлагает куратор. Выбранная учеником олимпиада — первая среди
    # перечневых. Лестница ничего не дала — прежний выбор по prep-плану.
    try:
        from services.olympiad_ladder import pick_next
        p = pick_next(user_id, grade, used_codes, preferred_slug=olympiad_slug)
        if p:
            return p
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] ladder pick failed: %r', e)
    if not olympiad_slug:
        return None
    try:
        from services.real_probnik import next_real_probnik
        return next_real_probnik(olympiad_slug, grade, used_codes)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] real probnik pick failed: %r', e)
        return None



# ── Ротация и запись занятий ──────────────────────────────────────────────

def _lessons(user_id: int) -> List[Dict[str, Any]]:
    ensure_tables()
    rows = db.session.execute(text(
        f"SELECT id, seq, lesson_type, status, theme, method_code, method_name, "
        f"probnik_code, probnik_title, olympiad_slug, assigned_date, completed_at, "
        f"completed_set_id FROM {TABLE_NAME} WHERE user_id = :uid ORDER BY seq"
    ), {'uid': user_id}).fetchall()
    return [dict(zip(
        ('id', 'seq', 'lesson_type', 'status', 'theme', 'method_code',
         'method_name', 'probnik_code', 'probnik_title', 'olympiad_slug',
         'assigned_date', 'completed_at', 'completed_set_id'), r)) for r in rows]


def _completed_count(user_id: int) -> int:
    ensure_tables()
    row = db.session.execute(text(
        f"SELECT count(*) FROM {TABLE_NAME} "
        f"WHERE user_id = :uid AND status = 'completed'"
    ), {'uid': user_id}).fetchone()
    return int(row[0]) if row else 0


def _premium_started_at(user_id: int):
    """Дата начала активной premium-подписки (для правила «неделя 1»).

    Берём самую раннюю УЖЕ НАЧАВШУЮСЯ подписку (started_at <= now) среди
    active/superseded, игнорируя будущие отложенные продления/бонусы, чтобы
    не получать отрицательный «день -19 из 7» (баг 15.11.2026).
    """
    from services.free_access import free_access_enabled
    if free_access_enabled():
        # Неделя диагностики начинается с первого занятия, а не с покупки.
        # Без истории сегодня будет практика, а не внезапная замена задач методом.
        from flask import has_request_context, request
        # План запрашивает дату отдельно для каждой из семи карточек.
        cache = request.environ.setdefault('formyla.lesson_start', {}) if has_request_context() else {}
        if user_id in cache:
            return cache[user_id]
        first = db.session.execute(text(
            f"SELECT MIN(assigned_date) FROM {TABLE_NAME} WHERE user_id = :uid"
        ), {'uid': int(user_id)}).scalar()
        cache[user_id] = _parse_dt(first) or datetime.combine(_today(), datetime.min.time())
        return cache[user_id]
    try:
        rows = db.session.execute(text(
            "SELECT started_at FROM subscriptions "
            "WHERE user_id = :uid AND status IN ('active', 'superseded') "
            "AND plan IN ('premium_intense', 'premium_calm', 'premium_light')"
        ), {'uid': int(user_id)}).fetchall()
        grace_now = datetime.utcnow() + timedelta(seconds=5)
        started_dates = []
        for r in rows:
            dt = _parse_dt(r[0]) if r else None
            if dt is not None and dt <= grace_now:
                started_dates.append(dt)
        if started_dates:
            return min(started_dates)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] started_at lookup failed: %r', e)
    return None


def _in_week_one(user_id: int) -> bool:
    """Правило премиума: первая неделя — диагностическая.

    7 дней с начала premium-подписки — только тест и задачи дня,
    без методов и пробников (см. services/pilot.py, «неделя 1»). Пробный
    день тоже попадает в «неделю 1»: ученик видит диагностику (тест +
    задачи дня), а не метод — это же показывает календарный план куратора.
    """
    # Календарное правило (ревью 28.10.2026): «неделя 1» — 7 календарных
    # дней от ДАТЫ начала premium; время суток не влияет. Единый критерий
    # для типа занятия, долгов и отображения (см. _is_diag_date).
    return _is_diag_date(user_id, _today())


def _week1_end_date(user_id: int) -> Optional[date]:
    """Первый ПОСТдиагностический день или None (premium нет).

    Дата (а не момент времени): правило «неделя 1» — 7 календарных
    дней от ДАТЫ начала premium. Единый критерий для назначения
    занятий, долгов и отображения — независимо от времени суток
    начала подписки (ревью 28.10.2026).
    """
    from services.logic_start import plan_bounds
    _, intro_end = plan_bounds(user_id, _today())
    if intro_end:
        return intro_end
    started = _premium_started_at(user_id)
    if not started:
        return None
    try:
        s = _parse_dt(started)
        if not s:
            return None
        return (s + timedelta(days=7)).date()
    except Exception:
        return None


def _is_diag_date(user_id: int, d: date) -> bool:
    """Диагностический день «недели 1»? (только тест и задачи дня)"""
    w1e = _week1_end_date(user_id)
    if not w1e:
        return False
    from services.logic_start import plan_bounds
    started, _ = plan_bounds(user_id, _today())
    start_d = started or w1e - timedelta(days=7)
    return start_d <= d < w1e


def _diag_count(lessons: List[Dict[str, Any]], week1_end: Optional[date]) -> int:
    """Сколько уроков — диагностика «недели 1».

    Диагностические уроки (тест + задачи дня, без методов и пробников)
    НЕ занимают слоты блока 1-из-6: первый урок после недели 1 —
    слот 1 (метод), пробник — слот 6. Без premium-подписки все уроки
    считаются в блоке как раньше.
    """
    if not week1_end:
        return 0
    n = 0
    for l in lessons:
        d = _to_date(l.get('assigned_date'))
        if d is not None and d < week1_end:
            n += 1
    return n


def _eff_slot(user_id: int, lessons: List[Dict[str, Any]], seq: int) -> int:
    """Слот занятия в блоке 1-из-6 с учётом недели диагностики.

    До 2026-10-28 слот считался от seq напрямую: после 7 диагностических
    уроков недели 1 блок «съезжал» (первый пост-диагностический урок
    получал слот 2 — практика, а не метод). Теперь диагностика недели 1
    исключается из счёта слотов (REAL_PROBNIK_V1).
    """
    diag = _diag_count(lessons, _week1_end_date(user_id))
    return ((seq - diag - 1) % BLOCK_SIZE) + 1


def _lesson_type_for_position(user_id: int, completed: int,
                              on_date: Optional[date] = None) -> str:
    """Занятие 1 блока — метод, остальные (2-6) — практика.

    ПРОБНИК УБРАН ИЗ РОТАЦИИ (владелец, 03.11.2026): 6-я позиция блока —
    практика для всех Premium-пользователей. Пробник доступен вручную
    (каталог, админ-кнопка force-probnik-day).

    НЕДЕЛЯ 1 (диагностическая, 7 календарных дней от ДАТЫ начала
    premium): без методов — только практика (тест + задачи дня).
    Критерий — дата, а не момент: единый для назначения,
    долгов и отображения (ревью 28.10.2026).

    on_date — день занятия (по умолчанию сегодня). Полоса плана передаёт
    дату карточки: иначе на неделе 1 все будущие дни, включая дни ПОСЛЕ
    диагностики, показывались практикой без метода (05.11.2026).
    """
    if _is_diag_date(user_id, on_date or _today()):
        return 'practice'
    pos = (completed % BLOCK_SIZE) + 1
    if pos == 1:
        return 'method'
    if pos == BLOCK_SIZE and probnik_in_rotation(user_id):
        return 'probnik'
    return 'practice'


def _insert_lesson(user_id: int, seq: int, lesson_type: str,
                    status: str = 'assigned',
                    assigned: Optional[date] = None) -> None:
    theme = method_code = method_name = probnik_code = probnik_title = None
    olympiad_slug = _user_olympiad(user_id)
    if lesson_type == 'practice':
        theme = _theme_for_user(user_id)
    elif lesson_type == 'method':
        m = _pick_method(user_id)
        method_code, method_name = m['code'], m['name']
    elif lesson_type == 'probnik':
        used = {l['probnik_code'] for l in _lessons(user_id) if l['probnik_code']}
        p = _pick_probnik(user_id, olympiad_slug, used)
        if p:
            probnik_code, probnik_title = p['code'], p['title']
            olympiad_slug = p.get('slug') or olympiad_slug
    db.session.execute(text(
        f"INSERT INTO {TABLE_NAME} "
        f"(user_id, seq, lesson_type, status, theme, method_code, method_name, "
        f"probnik_code, probnik_title, olympiad_slug, assigned_date) "
        f"VALUES (:uid, :seq, :lt, :st, :theme, :mc, :mn, :pc, :pt, :os, :ad) "
        f"ON CONFLICT (user_id, seq) DO NOTHING"
    ), {
        'uid': user_id, 'seq': seq, 'lt': lesson_type, 'st': status,
        'theme': theme,
        'mc': method_code, 'mn': method_name, 'pc': probnik_code,
        'pt': probnik_title, 'os': olympiad_slug,
        'ad': assigned or _today(),
    })
    db.session.commit()
    logger.info('[session_plan] inserted lesson #%s type=%s status=%s user=%s',
                seq, lesson_type, status, user_id)


def _slot_of(seq: int) -> int:
    """Слот занятия в блоке 1-из-6: каждый созданный урок занимает
    следующий слот (завершён он или пропущен) — поэтому план сдвигается
    каждый день, а пропуски уходят в долг."""
    return ((seq - 1) % BLOCK_SIZE) + 1


def _to_date(v) -> Optional[date]:
    """assigned_date может прийти строкой (SQLite) или date (PostgreSQL)."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return date.fromisoformat(v[:10])
        except (ValueError, TypeError):
            return None
    return None


def _sync(user_id: int) -> None:
    """Безопасная синхронизация расписания с календарём (никогда не бросает).

    При ошибке откатываем транзакцию: в PostgreSQL упавший стейтмент
    «отравляет» транзакцию — без rollback все последующие запросы тоже падали бы.
    """
    try:
        _advance_stale(user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] advance_stale failed: %r', e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass


def _ensure_today_lesson(user_id: int) -> None:
    """Создать сегодняшнее занятие, если его ещё нет.

    Нужно для хуков завершения (метод/пробник сдаются мимо дашборда):
    после синхронизации долгов назначенного занятия может не быть —
    создаём сегодняшнее, НО только если сегодняшний день ещё не закрыт
    (одно занятие в день: повторная сдача не порождает новое занятие).
    """
    try:
        if not _pilot(user_id):
            return
        lessons = _lessons(user_id)
        if lessons and _to_date(lessons[-1].get('assigned_date')) == _today():
            return  # сегодняшний урок уже создан (или день уже закрыт)
        # PILOT_SCHEDULE_DAYS_V1: в выходной (не выбранный день) новое
        # занятие не создаём — оно появится в следующий день занятий
        if _is_rest_day(user_id):
            return
        current_lesson(user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] ensure_today_lesson failed: %r', e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass


def _advance_stale(user_id: int) -> None:
    """Пропущенные занятия — в долг; система идёт дальше (владелец, 26.10).

    Только для пилотов (гейт в начале): не-пилоту нельзя менять его записи.

    Считаем по ДАТЕ последнего созданного урока (любого статуса — назначенного,
    завершённого или пропущенного), а не только по «открытому» занятию:
    если ученик завершил занятие и не заходил несколько дней, пропущенные
    дни всё равно набегают в долг.

    Правила:
      * последний урок назначен на прошлый день и ещё открыт ('assigned')
        → он сам становится долгом;
      * каждый ПОЛНОСТЬЮ пропущенный день между датой последнего урока
        и сегодня → ещё одно занятие в долг (слот по счёту, дата — тот
        пропущенный день);
      * все записи и пометки выполняются ОДНОЙ транзакцией — при обрыве
        ничего не «наполовину начисляется»;
      * INSERT ... ON CONFLICT DO NOTHING + уникальный индекс (user_id, seq)
        защищают от дублей при параллельных запросах;
      * повторный вызов в тот же день — no-op (идемпотентно).

    Сегодняшнее занятие затем создаётся как обычно (current_lesson) —
    план двигается ежедневно.
    """
    if not _pilot(user_id):
        return
    ensure_tables()
    lessons = _lessons(user_id)
    if not lessons:
        return
    last = lessons[-1]
    assigned = _to_date(last.get('assigned_date'))
    if assigned is None or assigned >= _today():
        return  # урок назначен на сегодня (или дата битая) — синхронизировать нечего
    today = _today()
    missed = (today - assigned).days  # сколько дней прошло с последнего урока
    # Short introductory lessons never generate missed-day worksheets.
    from services.logic_start import enrollment
    intro = enrollment(user_id)
    intro_until = (intro.finished or today) if intro else None
    if (intro and last.get('lesson_type') == 'practice'
            and intro.started <= assigned <= intro_until):
        db.session.execute(text(
            f"UPDATE {TABLE_NAME} SET status = 'intro_expired' "
            f"WHERE user_id = :uid AND status = 'assigned' AND assigned_date = :day"
        ), {'uid': user_id, 'day': assigned})
    # 1) незакрытый урок прошлого дня — сам становится долгом
    db.session.execute(text(
        f"UPDATE {TABLE_NAME} SET status = 'skipped' "
        f"WHERE user_id = :uid AND status = 'assigned' AND assigned_date < :today"
    ), {'uid': user_id, 'today': today})
    # 2) полностью пропущенные дни (между последним уроком и сегодня) — по занятию в долг;
    #    незакрытый урок прошлого дня уже посчитан пометкой выше (это день `assigned`),
    #    поэтому долги-вставки — только за дни ПОСЛЕ него
    olympiad_slug = _user_olympiad(user_id)
    # выданные пробники не повторяются: если за пропущенные дни несколько
    # занятий-пробников, каждый получает СВОЙ вариант (без подмен)
    used_codes = {l['probnik_code'] for l in lessons if l['probnik_code']}
    # PILOT_SCHEDULE_DAYS_V1: пропущенные ВЫХОДНЫЕ (дни, НЕ выбранные на
    # /schedule) занятиями не считаются и в долг не уходят
    _chosen = _chosen_days(user_id, _pilot_variant(user_id))
    # тип занятия-долга определяется по ДНЮ пропуска (неделя диагностики
    # не занимает слоты блока): если пропуск пришёлся на «неделю 1» —
    # практика, иначе — слот блока 1-из-6
    w1e = _week1_end_date(user_id)
    diag = _diag_count(lessons, w1e)
    debt_seq = last['seq']  # seq только по ЗАНЯТИЯМ (выходные не занимают seq)
    for i in range(1, missed):
        day = assigned + timedelta(days=i)
        if intro and intro.started <= day <= intro_until:
            continue
        # выходной по выбранному расписанию — пропускаем без долга
        if _chosen and day.weekday() not in _chosen:
            continue
        seq = debt_seq + 1
        debt_seq = seq
        if w1e and day < w1e:
            lesson_type = 'practice'  # диагностический день недели 1
            diag += 1
        else:
            pos = ((seq - diag - 1) % BLOCK_SIZE) + 1
            # пробник убран из ротации (владелец, 03.11.2026): 6-я позиция —
            # практика; _pick_probnik ниже остаётся для обратной совместимости
            lesson_type = 'method' if pos == 1 else 'practice'
            if pos == BLOCK_SIZE and probnik_in_rotation(user_id):
                lesson_type = 'probnik'
        # тема прошлого дня не восстанавливается — не подставляем сегодняшнюю;
        # метод/пробник — детерминированный выбор (как в _insert_lesson)
        theme = method_code = method_name = probnik_code = probnik_title = None
        if lesson_type == 'method':
            m = _pick_method(user_id)
            method_code, method_name = m['code'], m['name']
        elif lesson_type == 'probnik':
            p = _pick_probnik(user_id, olympiad_slug, used_codes)
            if p:
                probnik_code, probnik_title = p['code'], p['title']
                used_codes.add(probnik_code)
        db.session.execute(text(
            f"INSERT INTO {TABLE_NAME} "
            f"(user_id, seq, lesson_type, status, theme, method_code, method_name, "
            f"probnik_code, probnik_title, olympiad_slug, assigned_date) "
            f"VALUES (:uid, :seq, :lt, 'skipped', :theme, :mc, :mn, :pc, :pt, :os, :ad) "
            f"ON CONFLICT (user_id, seq) DO NOTHING"
        ), {
            'uid': user_id, 'seq': seq, 'lt': lesson_type,
            'theme': theme, 'mc': method_code, 'mn': method_name,
            'pc': probnik_code, 'pt': probnik_title, 'os': olympiad_slug,
            'ad': day,
        })
    db.session.commit()  # одна транзакция на всё начисление долгов
    logger.info('[session_plan] user=%s: начислено долгов за %d дн(я/ей)',
                user_id, missed)


def _current_assigned(user_id: int) -> Optional[Dict[str, Any]]:
    """Текущее назначенное занятие БЕЗ создания следующего.

    Важно для хуков завершения: завершение не должно порождать новые
    занятия — иначе один и тот же отвеченный сет мог бы закрывать
    несколько практик подряд (баг 26.10.2026).
    """
    if not _pilot(user_id):
        return None
    ensure_tables()
    lessons = _lessons(user_id)
    assigned = [l for l in lessons if l['status'] == 'assigned']
    return assigned[0] if assigned else None


def method_lesson_today(user_id: int) -> Optional[Dict[str, Any]]:
    """Вернуть назначенный урок метода без создания занятия.

    ЧИТАЮЩАЯ проверка: не создаёт занятия и не начисляет долги — безопасна
    для вызова из глобального контекст-процессора баннера на любой странице.
    Расписание синхронизируется на /daily_tasks (session_info), поэтому там
    сегодняшний урок уже назначен. В день метода ученика не дёргаем тестом
    по теме (срезом): занятие дня — разбор метода + 3 задачи на /method_week
    (владелец, 26.10.2026). Проверяем урок, датированный сегодня, ЛЮБОГО статуса.
    """
    if not _pilot(user_id):
        return None
    try:
        lessons = _lessons(user_id)
        if lessons:
            lesson = lessons[-1]
            if (_to_date(lesson.get('assigned_date')) == _today()
                    and lesson.get('lesson_type') == 'method'):
                return lesson
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] is_method_day failed: %r', e)
    return None


def is_method_day(user_id: int) -> bool:
    return method_lesson_today(user_id) is not None


def scheduled_alternative(user_id: int, *, create_lesson=True) -> Optional[str]:
    """Direct links to a diagnostic or the JSON feed follow the same timetable.

    An existing practice stays accessible if the student edits weekdays. The
    dashboard itself handles assignments and methods before starting a set.
    """
    from services.daily_olympiad import _today_set_exists
    from services.probnik_assign import for_date

    if not _pilot(user_id):
        return None
    if for_date(user_id, _today()) is not None:
        return 'probnik_assignment'
    if _today_set_exists(user_id):
        return None
    if _is_rest_day(user_id):
        return 'rest_day'
    if not create_lesson:
        # A banner on another page must not start a lesson, migrate tables
        # or commit an unrelated transaction. Read today's last row only.
        from sqlalchemy import inspect
        if not inspect(db.session.connection()).has_table(TABLE_NAME):
            return None
        row = db.session.execute(text(
            f"SELECT lesson_type, probnik_code FROM {TABLE_NAME} "
            "WHERE user_id = :uid AND assigned_date = :day ORDER BY seq DESC LIMIT 1"
        ), {"uid": user_id, "day": _today()}).first()
        if row and row[0] == 'method':
            return 'method_day'
        return 'probnik' if row and row[0] == 'probnik' and row[1] else None
    lesson = current_lesson(user_id)
    if lesson and lesson.get('lesson_type') == 'probnik' and lesson.get('probnik_code'):
        return 'probnik'
    if is_method_day(user_id):
        return 'method_day'
    return None


def current_lesson(user_id: int) -> Optional[Dict[str, Any]]:
    """Текущее (незавершённое) занятие. Создаёт следующее, если все готовы.

    Тип следующего занятия — по СЛОТУ (счёт созданных уроков), а не по
    завершённым: пропущенные занятия не тормозят план (уходят в долг).

    ОДНО ЗАНЯТИЕ В ДЕНЬ: если сегодняшний урок уже создан (завершён или
    пропущен), новый НЕ создаётся — иначе простой рефреш дашборда порождал
    бы лишний «обязательный» урок, который завтра ушёл бы в долг. Следующий
    урок создаётся только на следующий день (или при полном отсутствии
    истории). Ревью 26.10.2026.
    """
    if not _pilot(user_id):
        return None
    ensure_tables()
    _sync(user_id)  # перед созданием занятия — начислить долги за пропущенные дни
    lessons = _lessons(user_id)
    assigned = [l for l in lessons if l['status'] == 'assigned']
    if assigned:
        return assigned[0]
    # сегодняшний урок уже создан (завершён/пропущен) — нового не создаём
    if lessons and _to_date(lessons[-1].get('assigned_date')) == _today():
        return None
    # PILOT_SCHEDULE_DAYS_V1: в выходной занятие не создаём — оно будет
    # создано в следующий день занятий
    if _is_rest_day(user_id):
        return None
    # история пуста или последний урок датирован прошлым — создаём следующий по слоту
    seq = (lessons[-1]['seq'] if lessons else 0) + 1
    lesson_type = _lesson_type_for_position(user_id, _eff_slot(user_id, lessons, seq) - 1)
    _insert_lesson(user_id, seq, lesson_type)
    lessons = _lessons(user_id)
    assigned = [l for l in lessons if l['status'] == 'assigned']
    return assigned[0] if assigned else None


def complete_current_lesson(user_id: int, lesson_type: Optional[str] = None,
                            completed_set_id: Optional[int] = None) -> bool:
    """Отметить текущее занятие завершённым (идемпотентно).

    lesson_type — опциональная проверка типа (например, 'probnik' при
    сдаче пробника): если тип не совпадает с текущим, ничего не делаем.
    completed_set_id — источник завершения (для практики: id сета дня),
    чтобы один сет не закрывал несколько занятий подряд.
    Возвращает True, если занятие было отмечено сейчас.
    """
    if not _pilot(user_id):
        return False
    ensure_tables()
    # ВАЖНО: берём уже назначенное занятие БЕЗ создания нового —
    # завершение не должно порождать следующие занятия.
    lesson = _current_assigned(user_id)
    if not lesson:
        return False
    if lesson_type and lesson['lesson_type'] != lesson_type:
        return False
    if lesson['status'] != 'assigned':
        return False
    if completed_set_id is not None and lesson['completed_set_id'] == completed_set_id:
        return False  # этот сет уже закрывал данное занятие
    db.session.execute(text(
        f"UPDATE {TABLE_NAME} SET status = 'completed', "
        f"completed_set_id = :sid, completed_at = :now "
        f"WHERE id = :lid AND status = 'assigned'"
    ), {'now': datetime.utcnow(), 'lid': lesson['id'], 'sid': completed_set_id})
    db.session.commit()
    logger.info('[session_plan] completed lesson #%s (%s) user=%s',
                lesson['seq'], lesson['lesson_type'], user_id)
    return True


# ── Хуки завершения (вызываются из мест сдачи) ───────────────────────────

def maybe_complete_practice(user_id: int, daily_set_id: int) -> bool:
    """Практика завершена, если все задачи сегодняшнего сета отвечены.

    Один сет закрывает РОВНО одно занятие-практику: повторные ответы
    по тому же сету (повторы, ретраи) не двигают прогресс дальше.
    """
    try:
        if not _pilot(user_id):
            return False
        _sync(user_id)  # завершение не должно зависеть от захода на дашборд
        from daily_tasks.models import DailyTaskItem, DailyTaskSet
        # сет должен принадлежать этому ученику и быть СЕГОДНЯШНИМ:
        # старый неучтённый сет или чужой сет не закрывают текущую практику
        s = DailyTaskSet.query.get(daily_set_id)
        if not s or s.user_id != user_id:
            return False
        if s.target_date != _today():
            return False
        items = DailyTaskItem.query.filter_by(daily_set_id=daily_set_id).all()
        if s.triggered_by == "logic_start":
            items = [it for it in items if it.slot_kind == "logic_core"]
        if not items:
            return False
        if not all(it.user_answer is not None for it in items):
            return False
        # этот сет уже закрывал ПРАКТИКУ — повторно не считаем
        # (lesson_type в проверке обязателен: id практик и метод-сетов независимы)
        used = db.session.execute(text(
            f"SELECT 1 FROM {TABLE_NAME} "
            f"WHERE user_id = :uid AND lesson_type = 'practice' "
            f"AND completed_set_id = :sid"
        ), {'uid': user_id, 'sid': daily_set_id}).fetchone()
        if used:
            return False
        # после отсутствия назначенного может не быть — создаём сегодняшнее
        if not _current_assigned(user_id):
            _ensure_today_lesson(user_id)
        return complete_current_lesson(user_id, lesson_type='practice',
                                       completed_set_id=daily_set_id)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] practice hook failed: %r', e)
    return False


def maybe_complete_bank_practice(user_id: int, issue_id: int) -> bool:
    """Закрыть сегодняшнюю практику из прямой выдачи, без фиктивного DailyTaskSet."""
    from daily_tasks.models import DailyTaskSet
    from services.bank_daily import bank_issues_for_day
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    if not _pilot(user_id):
        return False
    today = _today()
    rows = bank_issues_for_day(user_id, today)
    if not any(issue.id == issue_id for issue, _ in rows):
        return False  # чужая выдача или долг за предыдущую дату
    for issue, task in rows:
        if (task is None or issue.user_answer is None or issue.is_correct is None
                or (issue.subtopic or '').startswith(PROBNIK_BANK_PREFIX)
                or (task.subtopic or '').startswith(PROBNIK_BANK_PREFIX)):
            return False
    # В старых данных встречалась зеркальная выдача. Если есть набор,
    # завершить занятие может только сам набор, как на странице задач.
    if DailyTaskSet.query.filter_by(user_id=user_id, target_date=today).first():
        return False
    _sync(user_id)
    _ensure_today_lesson(user_id)
    lesson = _current_assigned(user_id)
    if (not lesson or lesson['lesson_type'] != 'practice'
            or _to_date(lesson['assigned_date']) != today):
        return False
    # Оба последних ответа могут сохраниться до выполнения первого хука.
    # Условный UPDATE засчитывает практику ровно один раз. Идентификаторы
    # BankIssue и DailyTaskSet пересекаются, completed_set_id оставляем NULL.
    result = db.session.execute(text(
        f"UPDATE {TABLE_NAME} SET status = 'completed', completed_at = :now "
        f"WHERE id = :lid AND user_id = :uid AND assigned_date = :day "
        f"AND status = 'assigned' AND lesson_type = 'practice'"
    ), {'lid': lesson['id'], 'uid': user_id, 'day': today, 'now': datetime.utcnow()})
    db.session.commit()
    return result.rowcount == 1


def resolve_skipped_practice_for_date(user_id: int, target_date: date) -> bool:
    """Закрыть пропущенное занятие-практику (status='skipped'), если все
    долговые задачи за эту дату (DailyTaskSet или BankIssue) отвечены."""
    try:
        if not _pilot(user_id) or not target_date:
            return False
        if isinstance(target_date, str):
            target_date = _to_date(target_date)
        if not target_date or target_date >= _today():
            return False
        skipped = [
            l for l in _lessons(user_id)
            if l.get('status') == 'skipped'
            and l.get('lesson_type') == 'practice'
            and _to_date(l.get('assigned_date')) == target_date
        ]
        if not skipped:
            return False
        from daily_tasks.models import DailyTaskItem, DailyTaskSet
        from models import BankIssue
        ds = DailyTaskSet.query.filter_by(user_id=user_id, target_date=target_date).first()
        bank_rows = BankIssue.query.filter_by(user_id=user_id, issued_date=target_date).all()
        answered_any = False
        if ds:
            items = DailyTaskItem.query.filter_by(daily_set_id=ds.id).all()
            if items:
                if not all(it.user_answer is not None for it in items):
                    return False
                answered_any = True
        if bank_rows:
            if not all(bi.user_answer is not None for bi in bank_rows):
                return False
            answered_any = True
        if not answered_any:
            return False
        now = datetime.utcnow()
        for l in skipped:
            db.session.execute(text(
                f"UPDATE {TABLE_NAME} SET status = 'completed', completed_at = :now "
                f"WHERE id = :lid AND status = 'skipped'"
            ), {'now': now, 'lid': l['id']})
        db.session.commit()
        logger.info('[session_plan] resolved %d skipped practice lesson(s) user=%s date=%s',
                    len(skipped), user_id, target_date)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] resolve_skipped_practice failed: %r', e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass
    return False


def _resolve_skipped_method_for_set(user_id: int, s) -> bool:
    """Закрыть пропущенный метод (status='skipped'), если его метод-сет решён."""
    try:
        from method_week.models import MethodWeekAnswer
        import json as _json
        set_method = getattr(s, 'method_code', None)
        if not set_method:
            return False
        skipped = [
            l for l in _lessons(user_id)
            if l.get('status') == 'skipped'
            and l.get('lesson_type') == 'method'
            and l.get('method_code') == set_method
        ]
        if not skipped:
            return False
        tasks = _json.loads(s.tasks_json) if isinstance(s.tasks_json, str) else (s.tasks_json or [])
        if not tasks:
            return False
        answered = {a.position for a in MethodWeekAnswer.query.filter_by(set_id=s.id).all() if a.user_answer}
        if not all(int(t.get('position') or 0) in answered for t in tasks):
            return False
        now = datetime.utcnow()
        for l in skipped:
            db.session.execute(text(
                f"UPDATE {TABLE_NAME} SET status = 'completed', completed_at = :now, "
                f"completed_set_id = :sid WHERE id = :lid AND status = 'skipped'"
            ), {'now': now, 'sid': s.id, 'lid': l['id']})
        db.session.commit()
        logger.info('[session_plan] resolved skipped method=%s user=%s', set_method, user_id)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] resolve_skipped_method failed: %r', e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass
    return False


def maybe_complete_method(user_id: int) -> bool:
    """Метод завершён, если все задачи метод-сета отвечены.

    Проверяем, что отвечен именно тот метод, который назначен текущим
    занятием (lesson.method_code): метод-сет другой недели не должен
    закрывать назначенное занятие. Если закрыт метод из пропущенного
    долга (status='skipped'), закрывает и этот долг.
    """
    try:
        if not _pilot(user_id):
            return False
        _sync(user_id)  # завершение не должно зависеть от захода на дашборд
        # после отсутствия назначенного может не быть — создаём сегодняшнее
        if not _current_assigned(user_id):
            _ensure_today_lesson(user_id)
        from method_week.models import MethodWeekSet, MethodWeekAnswer
        s = MethodWeekSet.query.filter_by(user_id=user_id).order_by(
            MethodWeekSet.id.desc()).first()
        if not s or not s.tasks_json:
            return False
        lesson = _current_assigned(user_id)
        if not lesson or lesson['lesson_type'] != 'method':
            return _resolve_skipped_method_for_set(user_id, s)
        set_method = getattr(s, 'method_code', None)
        if lesson['method_code'] and set_method and lesson['method_code'] != set_method:
            # сет ДРУГОЙ недели не закрывает текущее занятие (прошлая неделя и т.п.),
            # но может закрывать одноимённый пропущенный урок в долгах
            _ws = _today() - timedelta(days=_today().weekday())
            if not s.week_start or s.week_start != _ws:
                return _resolve_skipped_method_for_set(user_id, s)
            # Неделя пересекла границу месяца после создания сета: кнопка и
            # задачи указывают на метод сета — переуказываем метод занятия
            # на фактический (прогресс и ответы не трогаем), иначе занятие
            # никогда не закроется (владелец, 26.10).
            try:
                db.session.execute(text(
                    f"UPDATE {TABLE_NAME} SET method_code = :mc, "
                    f"method_name = :mn WHERE id = :lid"),
                    {'mc': set_method, 'mn': (getattr(s, 'method_name', None) or ''),
                     'lid': lesson['id']})
                db.session.commit()
                lesson['method_code'] = set_method
            except Exception as e:  # noqa: BLE001
                logger.warning('[session_plan] method re-point failed: %r', e)
                return False
        import json as _json
        tasks = _json.loads(s.tasks_json) if isinstance(s.tasks_json, str) else (s.tasks_json or [])
        if not tasks:
            return False
        answered = {a.position for a in MethodWeekAnswer.query.filter_by(
            set_id=s.id).all() if a.user_answer}
        if all(int(t.get('position') or 0) in answered for t in tasks):
            # этот метод-сет уже закрывал ЗАНЯТИЕ-МЕТОД — повторно не считаем
            # (lesson_type в проверке обязателен: id метод-сетов и практик независимы)
            used = db.session.execute(text(
                f"SELECT 1 FROM {TABLE_NAME} "
                f"WHERE user_id = :uid AND lesson_type = 'method' "
                f"AND completed_set_id = :sid"
            ), {'uid': user_id, 'sid': s.id}).fetchone()
            if used:
                return False
            return complete_current_lesson(user_id, lesson_type='method',
                                           completed_set_id=s.id)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] method hook failed: %r', e)
    return False


def maybe_complete_probnik(user_id: int, probnik_code: str) -> bool:
    """Пробник сдан — завершаем занятие-пробник."""
    try:
        if not _pilot(user_id):
            return False
        _sync(user_id)  # завершение не должно зависеть от захода на дашборд
        # после отсутствия назначенного может не быть — создаём сегодняшнее
        if not _current_assigned(user_id):
            _ensure_today_lesson(user_id)
        lesson = _current_assigned(user_id)
        if not lesson or lesson['lesson_type'] != 'probnik':
            return False
        # REAL_PROBNIK_V1: занятие-пробник закрывается только сдачей
        # НАЗНАЧЕННОГО реального варианта. Кода нет (олимпиада не выбрана
        # или вариант недоступен) — занятие не закрывается «любым»
        # пробником: уходит в долг на следующий день. PROBNIK_DAILY_V1:
        # задачи варианта выдаются прямо в задачах дня, занятие
        # завершается, когда на все задачи дан ответ. Никаких подмен.
        if not lesson['probnik_code'] or lesson['probnik_code'] != probnik_code:
            return False
        return complete_current_lesson(user_id, lesson_type='probnik')
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] probnik hook failed: %r', e)
    return False


def current_practice_theme(user_id: int) -> Optional[str]:
    """Тема текущего занятия-практики (для привязки сета дня к ротации).

    Возвращает тему, если текущее занятие ротации — практика с темой;
    во всех остальных случаях (метод, пробник, нет занятия) — None,
    чтобы генерация сета работала как раньше (по слабым местам).
    Занятие НЕ создаёт (только читает уже назначенное).
    """
    try:
        lesson = _current_assigned(user_id)
        if lesson and lesson['lesson_type'] == 'practice' and lesson.get('theme'):
            return str(lesson['theme'])
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] practice theme lookup failed: %r', e)
    return None


# ── Публичная сводка (дашборд задач дня + план куратора) ─────────────────

CTA_FOR_TYPE = {
    # Метод — на страницу метода из базы 102 (/olympiads/methods/<код>):
    # статичный разбор + 3 дипсиковые задачи по методу (владелец, 26.10).
    # ВАЖНО: старые ссылки /olympiad/methods (без «s») вели в 404.
    'method': '/olympiads/methods',
    'practice': '/daily_tasks',
    # PROBNIK_DAILY_V1 (02.11.2026, владелец): задачи пробника выдаются
    # прямо в задачах дня — кнопка ведёт на дашборд задач дня. Отдельная
    # страница пробника и «страница курсов» (/olympiads/course-probnik)
    # из маршрута выдачи убраны.
    'probnik': '/daily_tasks',
}


def session_info(user_id: int) -> Dict[str, Any]:
    """Сводка текущего занятия и плана для интерфейса. Никогда не бросает.

    Сначала — ролловер пропущенных дней (занятия уходят в долг, план
    двигается дальше; ВЫХОДНЫЕ по выбранному расписанию долгами не
    становятся), затем текущее занятие и полоса плана.

    PILOT_SCHEDULE_DAYS_V1: полоса — НЕДЕЛЯ из 7 дней (сегодня + 6):
    выбранные на /schedule дни — карточки занятий ротации 1-из-6,
    остальные — «выходной» («Работяга» 6+1, «Спокойный» 3+4). Если дни
    не выбраны — прежний режим (текущее занятие + 5 следующих слотов).
    """
    if not _pilot(user_id):
        return {'active': False}
    try:
        _sync(user_id)
        # PILOT_SCHEDULE_DAYS_V1: сегодня выходной (не выбранный на
        # /schedule день) — занятие не создаём и не ищем
        variant = _pilot_variant(user_id)
        chosen = _chosen_days(user_id, variant)
        today_rest = bool(chosen) and _today().weekday() not in chosen
        lesson = None if today_rest else current_lesson(user_id)
        lessons = _lessons(user_id)
        today_done = False
        if not lesson:
            # назначенного нет: сегодняшний урок завершён (молодец), сегодня
            # выходной или истории нет вовсе (свежий пилот в выходной) —
            # показываем превью следующего занятия
            if not lessons and not today_rest:
                return {'active': False}
            if lessons:
                last = lessons[-1]
                if (_to_date(last.get('assigned_date')) != _today()
                        and not today_rest):
                    return {'active': False}  # битое состояние — не показываем
                today_done = (_to_date(last.get('assigned_date')) == _today())
                # «текущий» слот для превью — СЛЕДУЮЮЩИЙ (за завершённым или
                # после последнего созданного занятия, если сегодня выходной)
                next_seq = last['seq'] + 1
            else:
                next_seq = 1  # истории нет, сегодня выходной
            cur_slot = _eff_slot(user_id, lessons, next_seq)
            # тип превью — по дате СЛЕДУЮЩЕГО дня занятий, а не сегодняшней
            next_day = _today() + timedelta(days=1)
            if chosen:
                for _i in range(1, 8):
                    _d = _today() + timedelta(days=_i)
                    if _d.weekday() in chosen:
                        next_day = _d
                        break
            t = _lesson_type_for_position(user_id, cur_slot - 1, next_day)
            lesson = {'seq': next_seq, 'lesson_type': t,
                      'theme': None, 'method_name': None,
                      'probnik_title': None, 'method_code': None,
                      'probnik_code': None, 'olympiad_slug': None,
                      'status': 'rest_today' if today_rest else 'done_today'}
        completed = _completed_count(user_id)
        week_one = _in_week_one(user_id)
        if not today_done:
            cur_slot = _eff_slot(user_id, lessons, lesson['seq'])
        t = lesson['lesson_type']
        cta = CTA_FOR_TYPE.get(t, '/daily_tasks')
        if not today_done:
            if t == 'probnik':
                # PROBNIK_DAILY_V1: задачи варианта — прямо в задачах дня,
                # отдельная ссылка на страницу пробника не нужна.
                cta = '/daily_tasks'
            elif t == 'method':
                # сюда попадают только пилоты: session_info целиком за
                # входным пилот-гейтом (не-пилоты получают {'active': False}).
                # если недельный сет уже создан — задачи в нём по его методу
                # (неделя может пересечь границу месяца после создания сета)
                eff = None
                try:
                    from method_week.catalog import week_set_method
                    eff = week_set_method(user_id)
                except Exception:
                    eff = None
                eff = eff or lesson.get('method_code')
                if eff:
                    # новый дизайн каталога 102 методов — атлас (раздел
                    # «Олимпиады»); обёртка передаёт #/methods/<код> в iframe
                    cta = f"/olympiads/methods#/methods/{eff}"
        # ── Полоса плана: НЕДЕЛЯ из 7 дней (сегодня + 6) ────────────────
        # PILOT_SCHEDULE_DAYS_V1: выбранные на /schedule дни — карточки
        # занятий (ротация 1-из-6), остальные — «выходной»:
        # «Работяга» — 6 занятий + 1 выходной, «Спокойный» — 3 + 4.
        plan = []
        next_lesson_day = None
        next_lesson_label = None
        if chosen:
            # Неделя 1 (диагностика) не занимает слоты блока: первый урок
            # после неё — слот 1 (метод). Пока сегодня диагностика, _eff_slot
            # даёт для сегодняшнего урока артефакт «6 из 6» — начинаем с 1.
            slot_cursor = 1 if _is_diag_date(user_id, _today()) else cur_slot
            for i in range(7):
                day = _today() + timedelta(days=i)
                wd = day.weekday()
                if wd not in chosen:
                    plan.append({
                        'slot': None,
                        'lesson_type': 'rest',
                        'lesson_label': 'выходной',
                        'state': 'rest',
                        'day_label': WEEKDAY_SHORT[wd],
                        'is_today': (i == 0),
                    })
                    continue
                diag_day = _is_diag_date(user_id, day)
                lt = _lesson_type_for_position(user_id, slot_cursor - 1, day)
                entry = {
                    # день диагностики — без номера в блоке 1-из-6
                    'slot': None if diag_day else slot_cursor,
                    'diag': diag_day,
                    'lesson_type': lt,
                    'lesson_label': LESSON_LABELS.get(lt, lt),
                    'state': (('current' if not today_rest else 'tomorrow')
                              if not today_done else 'tomorrow') if i == 0
                    else 'upcoming',
                    'day_label': WEEKDAY_SHORT[wd],
                    'is_today': (i == 0),
                }
                if i == 0 and not today_done and not today_rest:
                    entry['theme'] = lesson['theme']
                    entry['theme_title'] = _theme_title_safe(lesson['theme'])
                    entry['method_name'] = lesson['method_name']
                    entry['probnik_title'] = lesson['probnik_title']
                plan.append(entry)
                if not diag_day:
                    slot_cursor = (slot_cursor % BLOCK_SIZE) + 1
            # ближайший следующий день занятий (для баннера в выходной)
            for i in range(1, 8):
                d = _today() + timedelta(days=i)
                if d.weekday() in chosen:
                    next_lesson_day = WEEKDAY_SHORT[d.weekday()]
                    next_lesson_label = f'{d.day} {MONTH_GENITIVE[d.month - 1]}, {next_lesson_day.lower()}'
                    break
        else:
            # дни не выбраны (гейт /schedule не пройден) — прежний режим:
            # текущее занятие + 5 следующих слотов ротации
            for i in range(BLOCK_SIZE):
                slot = ((cur_slot - 1 + i) % BLOCK_SIZE) + 1
                lt = _lesson_type_for_position(user_id, slot - 1)
                entry = {
                    'slot': slot,
                    'lesson_type': lt,
                    'lesson_label': LESSON_LABELS.get(lt, lt),
                    'state': ('tomorrow' if today_done else 'current') if i == 0 else 'upcoming',
                }
                if i == 0 and not today_done:
                    entry['theme'] = lesson['theme']
                    entry['theme_title'] = _theme_title_safe(lesson['theme'])
                    entry['method_name'] = lesson['method_name']
                    entry['probnik_title'] = lesson['probnik_title']
                plan.append(entry)
        # ── Долги: пропущенные занятия ────────────────────────────────
        debts = [{
            'seq': l['seq'],
            'lesson_type': l['lesson_type'],
            'lesson_label': LESSON_LABELS.get(l['lesson_type'], l['lesson_type']),
            'theme': l['theme'],
            'method_code': l.get('method_code'),
            'theme_title': _theme_title_safe(l['theme']),
            'method_name': l['method_name'],
            'probnik_code': l.get('probnik_code'),
            'probnik_title': l['probnik_title'],
            'cta_url': (
                (f"/olympiads/methods#/methods/{l['method_code']}"
                 if l.get('method_code') else '/olympiads/methods')
                if l['lesson_type'] == 'method'
                else ('/daily_tasks' if l['lesson_type'] == 'practice' else '/probnik')
            ),
            'assigned_date': (l['assigned_date'].isoformat()
                              if hasattr(l['assigned_date'], 'isoformat')
                              else str(l['assigned_date'] or '')),
        } for l in lessons if l['status'] == 'skipped']
        _w1e_diag = _week1_end_date(user_id) if week_one else None
        _diag_day_num = (
            max(1, min(7, (_today() - (_w1e_diag - timedelta(days=7))).days + 1))
            if (week_one and _w1e_diag) else None
        )
        return {
            'active': True,
            'seq': lesson['seq'],
            'lesson_type': t,
            'lesson_label': LESSON_LABELS.get(t, t),
            'position_in_block': cur_slot,
            'block_size': BLOCK_SIZE,
            'completed_lessons': completed,
            'week_one': week_one,
            # день диагностики N из 7 (для текста «Сегодня — диагностика»)
            'diag_day_num': _diag_day_num,
            'theme': lesson['theme'],
            'theme_title': _theme_title_safe(lesson['theme']),
            'method_name': lesson['method_name'],
            'probnik_code': lesson['probnik_code'],
            'probnik_title': lesson['probnik_title'],
            'olympiad_slug': lesson['olympiad_slug'],
            'cta_url': cta,
            'status': lesson['status'],
            'today_done': today_done,
            'plan': plan,
            'debts': debts,
            'debts_count': len(debts),
            # PILOT_SCHEDULE_DAYS_V1: недельная полоса
            'today_rest': today_rest,
            'lessons_per_week': (len(chosen) if chosen else BLOCK_SIZE),
            'rest_days_count': ((7 - len(chosen)) if chosen else 0),
            'next_lesson_day': next_lesson_day,
            'next_lesson_label': next_lesson_label,
        }
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] session_info failed: %r', e)
        return {'active': False}


def upcoming_probnik_preview(user_id: int) -> Optional[Dict[str, str]]:
    """Какой реальный пробник ждёт ученика следующим (БЕЗ записи в БД).

    Для контекста куратора (services/curator_chat.py): WeeklyAI видит
    заранее, какой вариант выбранной олимпиады будет на занятии-пробнике,
    и упоминает его в недельном сообщении — даже если занятие ещё
    не создано. Пилот-гейт, не бросает.
    """
    try:
        if not _pilot(user_id):
            return None
        slug = _user_olympiad(user_id)
        grade = _user_grade(user_id)
        if not grade:
            return None
        used = {l['probnik_code'] for l in _lessons(user_id) if l['probnik_code']}
        try:
            from services.olympiad_ladder import pick_next
            p = pick_next(user_id, grade, used, preferred_slug=slug, create=False)
            if p:
                return p
        except Exception as e:  # noqa: BLE001
            logger.warning('[session_plan] ladder preview failed: %r', e)
        if not slug:
            return None
        from services.real_probnik import peek_next_probnik
        return peek_next_probnik(slug, grade, used)
    except Exception as e:  # noqa: BLE001
        logger.warning('[session_plan] probnik preview failed: %r', e)
        return None
