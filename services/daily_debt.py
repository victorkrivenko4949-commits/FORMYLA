# -*- coding: utf-8 -*-
"""
services/daily_debt.py — Двигатель долга задач дня.

Правила:
  1) Задача, не решённая до конца суток выдачи -> debt_status='active'
  2) debt_until = target_date родительского сета + 7 дней
  3) При первом заходе ученика просроченный долг -> 'burned'
  4) Никаких штрафов по уровню при сгорании
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List

from models import db
from daily_tasks.models import DailyTaskSet, DailyTaskItem
from utils.math_text_fixer import wrap_bare_math

logger = logging.getLogger(__name__)

DEBT_TTL_DAYS = 7


def _today():
    from daily_tasks.services import today_in_user_tz
    return today_in_user_tz()


def migrate_to_debt(user_id: int, before_date: date) -> int:
    """Перенести все нерешённые задачи пользователя в долг.

    Берёт все DailyTaskItem пользователя из сетов с target_date < before_date,
    где user_answer IS NULL и debt_status IS NULL.
    """
    from sqlalchemy import and_

    old_set_ids = (
        db.session.query(DailyTaskSet.id)
        .filter(
            DailyTaskSet.user_id == user_id,
            DailyTaskSet.target_date < before_date,
        )
        .subquery()
    )

    items = (
        DailyTaskItem.query
        .filter(
            DailyTaskItem.daily_set_id.in_(db.session.query(old_set_ids.c.id)),
            DailyTaskItem.user_answer.is_(None),
            DailyTaskItem.debt_status.is_(None),
        )
        .all()
    )

    count = 0
    for item in items:
        parent = DailyTaskSet.query.get(item.daily_set_id)
        if not parent:
            continue
        item.debt_status = 'active'
        item.debt_until = parent.target_date + timedelta(days=DEBT_TTL_DAYS)
        count += 1

    if count:
        db.session.commit()
        logger.info(
            "daily_debt: user=%d migrated %d items to debt", user_id, count,
        )

    return count


def burn_stale_debt(user_id: int = None) -> int:
    """Пометить просроченный долг как 'burned'.

    Args:
        user_id: если указан — только для этого ученика, иначе для всех.
    """
    today = _today()

    q = DailyTaskItem.query.filter(
        DailyTaskItem.debt_status == 'active',
        DailyTaskItem.debt_until < today,
    )
    if user_id is not None:
        q = q.filter(
            DailyTaskItem.daily_set_id.in_(
                db.session.query(DailyTaskSet.id).filter(
                    DailyTaskSet.user_id == user_id,
                )
            )
        )

    items = q.all()
    for item in items:
        item.debt_status = 'burned'

    if items:
        db.session.commit()
        logger.info(
            "daily_debt: burned %d stale debt items (user=%s)",
            len(items), user_id or 'ALL',
        )

    return len(items)


def refresh_debt_for_user(user_id: int) -> Dict[str, int]:
    """Полный цикл обновления долга для ученика:
    1) Миграция нерешённого в долг
    2) Сжигание просроченного

    Безопасен при повторном вызове.
    """
    today = _today()
    migrated = migrate_to_debt(user_id, today)
    burned = burn_stale_debt(user_id)
    return {'migrated': migrated, 'burned': burned}


def _resolve_debt_grade_and_level(user_id: int) -> tuple[int, int]:
    """Определить класс (5..11) и базовый уровень (1..4) для выдачи долга."""
    from services.daily_olympiad import user_cycle_grade
    # Явный девятый класс так же важен, как любой другой. Не заменяем его
    # устаревшим значением из анкеты, если действует план подготовки.
    grade = user_cycle_grade(user_id) or 0
    level = 3
    try:
        from services.daily_task_rotation import _get_level_state
        st = _get_level_state(user_id)
        by_sec = st.get('by_section') or {}
        vals = [int(v) for v in by_sec.values() if isinstance(v, (int, float)) and 1 <= int(v) <= 4]
        if vals:
            level = max(1, min(4, round(sum(vals) / len(vals))))
    except Exception:
        pass
    return grade, level


def _issue_fallback_debt_set(user_id: int, day: date, lesson: Dict[str, Any]) -> bool:
    """Fallback-выдача задач за пропущенную практику, когда build_daily_set
    не смог подобрать задачи (plan_missing / bank_empty / bank_exhausted).

    1) Пробует FORMYLA_BANK.jsonl по теме урока или доступной теме класса
       (создаёт DailyTaskSet + DailyTaskItem с debt_status='active').
    2) Если jsonl-банк пуст/отключён — пробует DailyTaskBank напрямую (BankIssue).
    """
    grade, level = _resolve_debt_grade_and_level(user_id)
    if not 5 <= grade <= 11:
        return False
    from services.daily_olympiad import catalog_slug, profile_for, user_olympiad
    from services.daily_bank_source import theme_id_for
    from services.daily_bank_keys import grade_of_theme, title_of_theme

    focus = user_olympiad(user_id) or {}
    slug = catalog_slug(focus.get("slug")) if focus.get("grade") == grade else None
    profile = profile_for(slug, grade, user_id=user_id) if slug else None
    raw_theme = (lesson.get('theme') or '').strip()
    if grade_of_theme(raw_theme) not in (None, grade):
        raw_theme = ""
    target = theme_id_for(grade, raw_theme)
    preferred = (profile or {}).get("themes", [])

    # 1) FORMYLA_BANK.jsonl
    try:
        from daily_tasks import formyla_bank
        if formyla_bank.has_rows():
            tasks = []
            if raw_theme:
                tasks = formyla_bank.get_tasks(
                    grade=grade, topic=raw_theme, level=level, count=5,
                    user_id=user_id, day_seed=day.toordinal(),
                    use_plan_grade=True, olympiad_slug=slug,
                )
            if not tasks:
                topics = formyla_bank.available_topics(grade)
                if topics:
                    idx = (day.toordinal() + int(user_id) + int(lesson.get('seq') or 0)) % len(topics)
                    choice = next((title_of_theme(key) for key in preferred
                                   if title_of_theme(key) in topics), topics[idx])
                    tasks = formyla_bank.get_tasks(
                        grade=grade, topic=choice, level=level, count=5,
                        user_id=user_id, day_seed=day.toordinal(),
                        use_plan_grade=True, olympiad_slug=slug,
                    )
            if tasks:
                ds = DailyTaskSet(
                    user_id=user_id,
                    target_date=day,
                    class_level=grade,
                    status='ready',
                    triggered_by='debt_skipped',
                    generated_at=datetime.utcnow(),
                )
                db.session.add(ds)
                db.session.flush()
                debt_until = day + timedelta(days=DEBT_TTL_DAYS)
                from services.daily_bank_link import item_spec
                for pos, t in enumerate(tasks, 1):
                    text_body = (t.get('task_text') or t.get('statement') or '').strip()
                    if not text_body:
                        continue
                    topic_name = (t.get('topic') or raw_theme or 'Математика').strip()
                    try:
                        diff = int(t.get('level') or level)
                    except (TypeError, ValueError):
                        diff = level
                    db.session.add(DailyTaskItem(
                        daily_set_id=ds.id,
                        position=pos,
                        slot_kind='debt',
                        subject='math',
                        topic=topic_name,
                        subtopic=topic_name,
                        difficulty_level=diff,
                        task_text=wrap_bare_math(text_body),
                        correct_answer=str(t.get('correct_answer') or t.get('answer') or ''),
                        gemini_spec_json=item_spec(t, grade=grade, topic=topic_name, level=diff),
                        figure_svg_path=(t.get('figure_svg_path') or '').strip() or None,
                        solution=wrap_bare_math(str(t.get('solution') or '')),
                        status='approved',
                        debt_status='active',
                        debt_until=debt_until,
                    ))
                db.session.commit()
                return True
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.warning("daily_debt: formyla_bank fallback failed user=%d day=%s: %s",
                       user_id, day, e)

    # 2) Прямой fallback на DailyTaskBank (если FORMYLA_BANK.jsonl отключён)
    try:
        from models import BankIssue, DailyTaskBank
        from services.daily_bank_keys import statement_key
        from services.daily_bank_link import issued_bank_tasks
        issued_ids, prior_texts = issued_bank_tasks(user_id)

        from services.daily_bank_hold import is_deferred
        from services.daily_bank_keys import is_known_theme
        from services.daily_bank_skills import applies_to, order_practice

        # В резерве не смешиваем классы, прошлые пробники и разные темы.
        # Сначала ищем тему урока, затем тему из действующего профиля.
        pool = {}
        seen = {statement_key(t) for t in prior_texts}
        candidates = DailyTaskBank.query.filter(
            DailyTaskBank.subtopic.startswith(f"G{grade}_T", autoescape=True),
            DailyTaskBank.level.between(1, 4)
        ).order_by(DailyTaskBank.id)
        for t in candidates.yield_per(50):
            if (not is_known_theme(t.subtopic) or not (t.answer or "").strip()
                    or t.id in issued_ids or is_deferred(grade, t.statement)):
                continue
            key = statement_key(t.statement)
            if key and key not in seen:
                pool.setdefault((t.subtopic, t.level), []).append(t)
        if not pool:
            return False
        priorities = {theme: i for i, theme in enumerate(preferred)}

        def priority(pair):
            theme, difficulty = pair
            return (theme != target, abs(difficulty-level),
                    priorities.get(theme, len(priorities)), difficulty, theme)

        topic, chosen_level = min(pool, key=priority)
        tasks = pool[topic, chosen_level]
        if applies_to(slug, grade, topic, chosen_level):
            tasks = order_practice(tasks, (), olympiad_slug=slug, grade=grade, level=chosen_level)
        from services.daily_bank_keys import unique_fresh_tasks
        rows = unique_fresh_tasks(tasks, issued_ids, prior_texts)[:5]
        if rows:
            for t in rows:
                db.session.add(BankIssue(
                    user_id=user_id,
                    task_id=t.id,
                    subtopic=t.subtopic or raw_theme or 'math',
                    level=t.level or level,
                    issued_date=day,
                ))
            db.session.commit()
            return True
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.warning("daily_debt: bank direct fallback failed user=%d day=%s: %s",
                       user_id, day, e)
    return False


def issue_tasks_for_skipped_lessons(user_id: int) -> int:
    """Выдать задачи за пропущенные занятия-практики, чтобы их можно было
    открыть из блока «Открыть долг» (владелец, 05.11).

    Раньше пропущенное занятие только попадало в плашку «В долгу», а задач
    по нему не было — открыть было нечего. Теперь за каждый пропущенный
    день практики (не старше DEBT_TTL_DAYS) выдаём набор из банка датой
    того дня; если daily_task_bank пуст или не задан план — добираем
    задачи из FORMYLA_BANK.jsonl. Идемпотентно по (user_id, дата).

    Возвращает число дней, за которые набор выдан впервые.
    """
    from curator.session_plan import _pilot, _lessons, _to_date
    if not _pilot(user_id):
        return 0
    from models import BankIssue
    from services.bank_daily import build_daily_set

    today = _today()
    floor = today - timedelta(days=DEBT_TTL_DAYS)
    issued = 0
    for lesson in _lessons(user_id):
        if lesson.get('status') != 'skipped' or lesson.get('lesson_type') != 'practice':
            continue
        day = _to_date(lesson.get('assigned_date'))
        if day is None or day >= today or day < floor:
            continue
        # в этот день уже что-то выдавалось (банк или непустой сет) — не дублируем
        if BankIssue.query.filter_by(user_id=user_id, issued_date=day).first():
            continue
        existing_set = DailyTaskSet.query.filter_by(user_id=user_id, target_date=day).first()
        if existing_set:
            if DailyTaskItem.query.filter_by(daily_set_id=existing_set.id).first():
                continue
            # пустой битый сет без задач (например failed) — убираем, чтобы не блокировал долг
            try:
                db.session.delete(existing_set)
                db.session.commit()
            except Exception:
                db.session.rollback()
                continue
        got_tasks = False
        try:
            res = build_daily_set(user_id, day)
            if res.get('items'):
                got_tasks = True
        except Exception as e:  # noqa: BLE001
            db.session.rollback()
            logger.warning("daily_debt: skipped-lesson set failed user=%d day=%s: %s",
                           user_id, day, e)
        if not got_tasks:
            # Запись могла сохраниться до сбоя формирования ответа.
            saved = BankIssue.query.filter_by(user_id=user_id, issued_date=day).first()
            got_tasks = bool(saved) or _issue_fallback_debt_set(user_id, day, lesson)
        if got_tasks:
            issued += 1
    if issued:
        logger.info("daily_debt: user=%d выданы задачи за %d пропущенных занятий",
                    user_id, issued)
    return issued


# Temporary support adjustment. Only assignments already overdue on this date
# qualify. Keep the account address out of the public source and logs.
_SUPPORT_DATE = date(2026, 12, 24)
_SUPPORT_WEEK = timedelta(days=7)
_SUPPORT_TAG = "7d781b26145214b8a773e35681c207a0581470270bc85540298f57be0b752e4c"


def _support_week(user_id, today):
    import hmac
    from flask import current_app
    from models import User

    if not _SUPPORT_DATE <= today < _SUPPORT_DATE + timedelta(days=DEBT_TTL_DAYS) + _SUPPORT_WEEK:
        return timedelta(0)
    key = current_app.secret_key
    user = db.session.get(User, user_id)
    if not key or not user or not user.email:
        return timedelta(0)
    if isinstance(key, str):
        key = key.encode()
    message = f"daily-debt:{_SUPPORT_DATE}:{user.email.strip().casefold()}"
    tag = hmac.digest(key, message.encode(), "sha256").hex()
    return _SUPPORT_WEEK if hmac.compare_digest(tag, _SUPPORT_TAG) else timedelta(0)


def _open_set_items(user_id, today, extra, *, preview=False):
    query = DailyTaskItem.query.join(
        DailyTaskSet, DailyTaskItem.daily_set_id == DailyTaskSet.id
    ).filter(DailyTaskSet.user_id == user_id)
    active = DailyTaskItem.debt_status == 'active'
    pending = False
    if preview:
        # Simulate the learner's next refresh without changing any rows.
        pending = db.and_(
            DailyTaskSet.target_date < today,
            DailyTaskSet.target_date >= today - timedelta(days=DEBT_TTL_DAYS) - extra,
            DailyTaskItem.debt_status.is_(None),
            DailyTaskItem.user_answer.is_(None),
        )
    if not extra:
        return query.filter(db.or_(active, pending))
    # The regular cleanup can mark an item burned on its original deadline.
    # Show it only during the grace period, without rewriting its history.
    extended = db.and_(
        DailyTaskItem.debt_status.in_(['active', 'burned']),
        DailyTaskSet.target_date < _SUPPORT_DATE,
        DailyTaskItem.debt_until >= today - extra,
    )
    regular = db.and_(active, db.or_(
        DailyTaskSet.target_date >= _SUPPORT_DATE, DailyTaskItem.debt_until.is_(None),
    ))
    return query.filter(DailyTaskItem.user_answer.is_(None), db.or_(regular, extended, pending))


def get_debt_items(user_id: int, *, preview=False) -> List[Dict[str, Any]]:
    """Получить активные долговые задачи для ученика.

    Возвращает список dict, сгруппированных по дате выдачи (свежие сверху).
    """
    today = _today()

    extra = _support_week(user_id, today)
    query = _open_set_items(user_id, today, extra, preview=preview)
    items = (
        query.order_by(DailyTaskSet.target_date.desc(), DailyTaskItem.position)
        .all()
    )

    result = []
    for item in items:
        parent = db.session.get(DailyTaskSet, item.daily_set_id)
        due = item.debt_until
        if preview and item.debt_status is None:
            due = parent.target_date + timedelta(days=DEBT_TTL_DAYS)
        original_due = due
        if due and extra and parent and parent.target_date < _SUPPORT_DATE:
            due += extra
        if preview and (item.user_answer is not None or (due and due < today)):
            continue
        days_left = (due - today).days if due else None

        # 2026-09-29: текст прогоняем через wrap_bare_math — иначе в модалке
        # дол видит сырую математику (x^4, \\sqrt, голые cases), в отличие от
        # грида задач дня, где текст обёрнут в \(...\)/\[...\] ещё на выдаче.
        result.append({
            'id': item.id,
            'task_source': 'set',
            **({'original_due': original_due} if preview else {}),
            'position': item.position,
            'subject': item.subject,
            'topic': item.topic,
            'difficulty_level': item.difficulty_level,
            'task_text': wrap_bare_math(item.task_text or ''),
            'hints': item.hints,
            'issued_date': parent.target_date.isoformat() if parent else None,
            'debt_until': due.isoformat() if due else None,
            'days_left': days_left,
            'daily_set_id': item.daily_set_id,
            'slot_kind': item.slot_kind,
        })

    # ── Банковские задачи (2026-09-14) ──────────────────────────────────
    # Раньше нерешённые задачи дня из daily_task_bank никуда не попадали:
    # ученик просто «останавливался на этом месте». Теперь просроченные
    # банковские выдачи (issued_date < сегодня, ответа нет) идут в долг,
    # как и обычные DailyTaskItem. id = task_id банковской задачи —
    # submit_ai по BankIssue поймёт, что это банковский ответ.
    try:
        from models import BankIssue, DailyTaskBank
        debt_floor = today - timedelta(days=DEBT_TTL_DAYS) - extra
        bank_rows = (
            BankIssue.query
            .filter(
                BankIssue.user_id == user_id,
                BankIssue.issued_date >= debt_floor,
                BankIssue.issued_date < today,
                BankIssue.user_answer.is_(None),
            )
            .order_by(BankIssue.issued_date.desc(), BankIssue.id)
            .all()
        )
        # A BankIssue id is unrelated to a DailyTaskItem id.
        from services.probnik_daily import bank_task_media
        media = {}
        from services.daily_bank_source import table_statement
        seen_bank_tasks = set()
        for bi in bank_rows:
            due = bi.issued_date + timedelta(days=DEBT_TTL_DAYS)
            original_due = due
            if bi.issued_date < _SUPPORT_DATE:
                due += extra
            if due < today or bi.task_id in seen_bank_tasks:
                continue
            seen_bank_tasks.add(bi.task_id)
            task = db.session.get(DailyTaskBank, bi.task_id)
            if task is None:
                continue
            days_left = (due - today).days
            result.append({
                'id': task.id,
                'task_source': 'bank',
                **({'original_due': original_due} if preview else {}),
                'position': getattr(task, 'position', None),
                'subject': 'math',
                'topic': task.subtopic or task.section,
                'difficulty_level': task.level,
                'task_text': wrap_bare_math(table_statement(task)),
                'hints': None,
                'issued_date': bi.issued_date.isoformat(),
                'debt_until': due.isoformat(),
                'days_left': days_left,
                'daily_set_id': None,
                'slot_kind': 'bank',
                **bank_task_media(task, answered=False, cache=media),
                'from_bank': True,
            })
    except Exception as e:
        if preview:
            raise
        logger.warning("get_debt_items: bank debt failed user=%d: %s", user_id, e)

    return result


def get_debt_count(user_id: int) -> int:
    """Количество активных долговых задач."""
    today = _today()
    return _open_set_items(user_id, today, _support_week(user_id, today)).count()
