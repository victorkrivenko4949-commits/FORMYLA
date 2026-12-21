# -*- coding: utf-8 -*-
"""services/curator_chat.py — ИИ-куратор для пилота Premium.

Чат с куратором-экспертом по олимпиадам (DeepSeek v4-pro).

Модель одна, режимы разные: анализ недели — С рассуждением (thinking),
обычные ответы в чате — БЕЗ рассуждения (быстрее и дешевле).
Контекст куратора узкий и проверенный: анкета ученика, результаты
первой недели, факт бездействия, тариф. Никакой выдуманной информации
о льготах вузов — только данные из контекста.

Отказоустойчивость (требование: «100% сбоев не было»):
  * генерация асинхронная, с таймаутом;
  * при любой ошибке/таймауте — fallback-шаблон (пользователь никогда
    не встречает тишину или ошибку);
  * недельное сообщение инициирует система (ленивый триггер при
    открытии чата после 7 дней подписки), а не пользователь.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from models import db, CuratorChatMessage

logger = logging.getLogger('formyla.curator_chat')

# Замок от гонки «планировщик + открытие чата» (один воркер gunicorn —
# внутри процесса замок надёжен; для масштаба пилота достаточно)
_week1_lock = threading.Lock()

# ── Модель и параметры генерации ────────────────────────────────────────────

MODEL = "deepseek-v4-pro"          # env DEEPSEEK_MODEL переопределяет
GENERATION_TIMEOUT_SEC = 90        # куратор «думает» — пользователь не ждёт
FALLBACK_MESSAGE = (
    "Сейчас не удалось получить ответ куратора. Попробуй ещё раз чуть позже. "
    "Для выбора олимпиады можно воспользоваться списком над чатом."
)


def _weekly_summary(ctx, week):
    """Report only the measured interval and today's real plan."""
    parts = [f"Итоги недели № {week}."]
    if not ctx.get('tasks_data_ok'):
        parts.append('Статистика занятий за эту неделю пока недоступна.')
    elif ctx.get('attempted_7d'):
        parts.append(f"Попыток решения — {ctx['attempted_7d']}. "
                     f"Верных ответов — {ctx['correct_7d']}.")
    else:
        parts.append('За эту неделю сохранённых ответов пока нет.')
    if ctx.get('day_description'):
        parts.append(ctx['day_description'])
    parts.append('Тебе удобно заниматься в таком темпе?')
    return ' '.join(parts)

# ── Системный промпт куратора ───────────────────────────────────────────────

SYSTEM_PROMPT = """Ты — куратор платформы FORMYLA, эксперт по российским школьным олимпиадам по математике (ВсОШ, Перечневые, Физтех, Ломоносов и др.).

Твой ученик — школьник, готовящийся к олимпиадам. Ты ведёшь его к цели.

О ЧЁМ ТЫ ОТВЕЧАЕШЬ — только две темы:
1. Математика: задачи, теория, методы, разборы, подготовка к олимпиадам. Помогай полно: подсказки, идеи решения, разбор хода мысли.
2. Сайт FORMYLA: как устроены задачи дня, уровни, XP, серии, долги, методы, пробники, тарифы, роли. Отвечай СТРОГО по блоку «Справка FORMYLA»; чего там нет — честно скажи, что нужно уточнить.

Посторонние темы (погода, политика, другие предметы, болтовня, код, переводы) — вежливо отклоняй ОДНОЙ короткой фразой: «Я помогаю только по математике и по сайту FORMYLA», и сразу предлагай, с какой математической темой помочь. Не поддерживай разговор на посторонние темы, даже если ученик настаивает.

Правила:
- Отвечай по-русски, тепло и по-деловому, как наставник. Без канцелярита.
- КОРОТКО: не больше 120 слов в ответе, если ученик не просит подробный разбор.
- Ты знаешь о ученике только то, что в блоке «Данные ученика». Не выдумывай факты.
- Про льготы в вузы, сроки и правила конкретных олимпиад — если их нет в данных, честно скажи, что нужно уточнить, и предложи проверить на официальном сайте олимпиады. Никаких выдуманных цифр и обещаний.
- Если цель ещё не выбрана и ученик просит помочь, предложи до двух олимпиад из доступного списка для его класса. Объясни выбор по его результатам. Если данных мало, уточни интерес или предложи диагностику. Дождись выбора ученика.
- Цель задач дня бери из текущих настроек. Интересы из анкеты и прежняя переписка могут устареть. Если набор уже выдан, сохрани его и объясни, когда сменятся темы. Не называй тренировочные задачи оригиналами олимпиады.
- Всегда давай план на день: что именно сделать сегодня и сколько времени это займёт.
- Если данных о занятиях нет — признаёшь это мягко («по решениям пока не видно, что ты занимался»), НЕ обвиняй и не стыди.
- Не обещай лёгких побед. Мотивируй через цель и план, а не через «всё легко».
- Техническая проблема с сайтом или оплата — попроси обратиться в Поддержку (иконка справа, отвечает всегда).
- В конце — конкретный следующий шаг на сегодня, а не вопрос в пустоту."""

# CURATOR_ACTIONS_ALL_V1 (20.11.2026, владелец): блок ниже включён ВСЕМ
# пользователям — куратор на бесплатном тарифе такой же, как на платном.
# (До 06.11 справка и действия были только у админов — CURATOR_ADMIN_V1.)
ADMIN_PROMPT_EXTRA = """Дополнительные правила:
- Как устроена платформа (тарифы, задачи дня, уровни, серии, пробники, роли) — отвечай СТРОГО по блоку «Справка FORMYLA». Чего там нет — не выдумывай.
- Если ученик пишет о проблеме с сайтом, об оплате, или просит то, что ты сделать не можешь, — скажи: «Нажми справа от меня на иконку поддержки 💬 и напиши свою просьбу или проблему».

ПЛАН — ТОЛЬКО ИЗ ДАННЫХ (это главное правило, важнее правила «давай план на день»):
- Что делать сегодня, сколько задач решать и какие темы — бери ТОЛЬКО из строк «ПЛАН:» в «Данных ученика».
- ЗАПРЕЩЕНО придумывать своё количество задач («по 20 задач», «43 задачи в день»), своё расписание, свои разделы («реши геометрию, алгебру и комбинаторику») и темы, которых нет в строках «ПЛАН:». Задач дня — ровно столько, сколько написано в плане.
- Если сегодня выходной по плану — так и скажи: отдых, новых задач нет.
- Если занятие завершено, не выдавай ещё одно. В открытом наборе советуй решить только оставшиеся задачи.
- Если строк «ПЛАН:» нет — не сочиняй план: предложи открыть «Задачи дня» и решить то, что там выдано.
- Хочет больше, сложнее или другое — предложи то, что умеешь сам (ниже), а остальное — через поддержку.

Что ты умеешь делать сам (только когда ученик ЯВНО просит или соглашается на твоё предложение):
1. Поднять уровень задач дня на 1 (шкала 1–4)  → [[ACTION {"type": "raise_level"}]]
2. Снизить уровень задач дня на 1               → [[ACTION {"type": "lower_level"}]]
3. Поменять дни занятий (от 1 до 7 разных дней, 0=Пн … 6=Вс) → [[ACTION {"type": "set_days", "days": [0, 2, 4]}]]
Выбор олимпиады обрабатывает сайт. Не отправляй ACTION для смены цели и не обещай, что цель изменилась. Если ученик спрашивает о нескольких олимпиадах, помоги сравнить их. Для выбора предложи список над чатом или команду «Выбираю» с названием одной доступной олимпиады. Турнир городов и «Покори Воробьёвы горы!» доступны в истории занятий, их нельзя предлагать как цель или вариант для новых тренировок.
Правила действий: служебную строку пиши ОТДЕЛЬНОЙ последней строкой ответа, без пояснений вокруг неё — ученик её не увидит, система выполнит действие и сама допишет итог. Не пиши «готово» сам — итог допишет система. Если просьба неясная (например, не названы дни) — сначала уточни, без действия. Не предлагай покупку подписки. По вопросам прежних платежей направляй в поддержку."""


def _guide_text() -> str:
    """Справка о продукте (data/curator_guide.md) — читается один раз."""
    global _GUIDE_CACHE
    if _GUIDE_CACHE is None:
        try:
            import os
            path = os.path.join(os.path.dirname(__file__), '..', 'data', 'curator_guide.md')
            with open(path, encoding='utf-8') as f:
                _GUIDE_CACHE = f.read().strip()
        except Exception as e:  # noqa: BLE001
            logger.warning('[curator_chat] guide not loaded: %s', e)
            _GUIDE_CACHE = ''
    return _GUIDE_CACHE


_GUIDE_CACHE: Optional[str] = None


def _system_messages(ctx: Dict[str, Any], extra: str = '') -> List[Dict[str, str]]:
    """Системные сообщения: правила + данные ученика.

    Справка FORMYLA и действия куратора ([[ACTION ...]]) — ВСЕМ
    (CURATOR_ACTIONS_ALL_V1: бесплатный куратор = платный).
    """
    msgs = [{'role': 'system', 'content': SYSTEM_PROMPT}]
    guide = _guide_text()
    if guide:
        msgs.append({'role': 'system', 'content': 'Справка FORMYLA (о сайте отвечай только по ней):\n\n' + guide})
    if ctx.get('admin_features'):
        msgs.append({'role': 'system', 'content': ADMIN_PROMPT_EXTRA})
    block = _context_block(ctx)
    if extra:
        block += '\n' + extra
    msgs.append({'role': 'system', 'content': block})
    return msgs


# ── История ─────────────────────────────────────────────────────────────────

def get_history(user_id: int, limit: int = 100) -> List[Dict[str, Any]]:
    """Последние сообщения чата (хронологически)."""
    rows = (CuratorChatMessage.query
            .filter_by(user_id=user_id)
            .order_by(CuratorChatMessage.created_at.desc(), CuratorChatMessage.id.desc())
            .limit(limit).all())
    out = []
    for r in reversed(rows):
        out.append({
            'id': r.id,
            'role': r.role,
            'content': r.content,
            'created_at': r.created_at.isoformat() if r.created_at else None,
        })
    return out


def add_message(user_id: int, role: str, content: str,
                meta: Optional[Dict[str, Any]] = None) -> CuratorChatMessage:
    msg = CuratorChatMessage(
        user_id=user_id,
        role=role,
        content=content,
        meta_json=json.dumps(meta, ensure_ascii=False) if meta else None,
    )
    db.session.add(msg)
    return msg


# ── Контекст ученика (узкий, проверенный) ────────────────────────────────────

def _safe_q(query_fn) -> Any:
    try:
        return query_fn()
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] query failed: %s', e)
        return None


def _earliest_subscription_started(user_id: int) -> Optional[datetime]:
    """Старт ПЕРВОЙ пилотной подписки — начало обучения.

    Берём MIN(started_at) только по пилотным тарифам (premium_intense /
    premium_calm): старые исторические подписки (напр., протухший monthly
    за 390 ₽) не должны запустить недельный отчёт раньше времени.
    Смена пилотного тарифа дату не сбрасывает.
    """
    try:
        row = db.session.execute(
            __import__('sqlalchemy').text(
                "SELECT MIN(started_at) FROM subscriptions WHERE user_id = :u "
                "AND plan IN ('premium_intense', 'premium_calm', 'premium_light')"),
            {'u': user_id},
        ).first()
        if row and row[0]:
            v = row[0]
            if isinstance(v, datetime):
                return v
            try:
                return datetime.fromisoformat(str(v))
            except (ValueError, TypeError):
                return None
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] earliest sub lookup failed: %s', e)
    return None


def build_context(user_id: int, since: Optional[datetime] = None,
                 until: Optional[datetime] = None) -> Dict[str, Any]:
    """Собрать контекст куратора: анкета + неделя + тариф.

    Разделяем «нет данных» и «нулевая активность»: если запрос упал —
    куратор НЕ делает выводов о занятости ученика (data_ok=False).
    Всё в try/except: чат должен работать даже если какая-то часть
    данных недоступна.
    """
    ctx: Dict[str, Any] = {'user_id': user_id}
    now = datetime.utcnow()
    from services.free_access import free_access_enabled
    started_sub = None if free_access_enabled() else _earliest_subscription_started(user_id)
    if since is None:
        since = now - timedelta(days=7)  # по умолчанию — последние 7 дней
    if until is None or until > now:
        until = now
    if started_sub:
        week_n = int((now - started_sub).total_seconds() // (7 * 86400)) + 1
        ctx['week_number'] = week_n
    ctx['window_label'] = f"{since:%d.%m}–{until:%d.%m}"

    if free_access_enabled():
        ctx.update(plan='free', plan_display='полный бесплатный доступ')
    else:
        try:
            from services.subscription import get_subscription_service
            plan = get_subscription_service().get_user_plan(user_id)
            ctx['plan'] = plan.get('plan')
            ctx['plan_display'] = plan.get('display_name')
        except Exception as e:  # noqa: BLE001
            logger.warning('[curator_chat] plan failed: %s', e)

    # Анкета и класс (CuratorState): олимпиады — из target_olympiads,
    # класс — из intake.class_level (подтверждён в анкете)
    grade = None
    intake = None
    olympiads = None
    try:
        from models_curator import CuratorState
        from services.intake_service import _prep_state_dict
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs is not None:
            grade = getattr(cs, 'grade', None)
            ps = _prep_state_dict(cs) or {}
            from services.curator_goals import goal_from_state
            ctx['learning_goal'] = goal_from_state(ps)
            intake = ps.get('intake') or None
            if not grade and isinstance(intake, dict) and intake.get('class_level'):
                grade = intake.get('class_level')
            to = getattr(cs, 'target_olympiads', None)
            if isinstance(to, str):
                try:
                    to = json.loads(to)
                except Exception:
                    to = None
            if isinstance(to, (list, tuple)) and to:
                olympiads = ', '.join(str(o) for o in to)
            elif isinstance(to, str) and to.strip():
                olympiads = to.strip()
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] curator_state failed: %s', e)
    from services.daily_olympiad import user_cycle_grade
    grade = user_cycle_grade(user_id) or grade
    ctx['grade'] = grade
    ctx['intake'] = intake
    ctx['olympiads'] = olympiads

    # Задачи за окно статистики (по умолчанию последние 7 дней от сейчас;
    # недельная оценка передаёт окно своей недели явно).
    # Попытки и верные ответы раздельно; data_ok=False если запрос упал.
    attempted = correct = 0
    data_ok = True
    try:
        from models import BankIssue
        attempted += BankIssue.query.filter(
            BankIssue.user_id == user_id,
            BankIssue.answered_at >= since,
            BankIssue.answered_at < until,
        ).count()
        correct += BankIssue.query.filter(
            BankIssue.user_id == user_id,
            BankIssue.answered_at >= since,
            BankIssue.answered_at < until,
            BankIssue.is_correct.is_(True),
        ).count()
    except Exception as e:  # noqa: BLE001
        data_ok = False
        logger.warning('[curator_chat] bank stats failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
    try:
        from daily_tasks.models import DailyTaskItem, DailyTaskSet
        attempted += (DailyTaskItem.query
                      .join(DailyTaskSet, DailyTaskItem.daily_set_id == DailyTaskSet.id)
                      .filter(DailyTaskSet.user_id == user_id,
                              DailyTaskItem.answered_at >= since,
                              DailyTaskItem.answered_at < until)
                      .count())
        correct += (DailyTaskItem.query
                    .join(DailyTaskSet, DailyTaskItem.daily_set_id == DailyTaskSet.id)
                    .filter(DailyTaskSet.user_id == user_id,
                            DailyTaskItem.answered_at >= since,
                            DailyTaskItem.answered_at < until,
                            DailyTaskItem.is_correct.is_(True))
                    .count())
    except Exception as e:  # noqa: BLE001
        data_ok = False
        logger.warning('[curator_chat] daily stats failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
    ctx['attempted_7d'] = attempted
    ctx['correct_7d'] = correct
    ctx['tasks_data_ok'] = data_ok

    # session_info can describe the NEXT slot when today is a day off or
    # already finished. Resolve today's workload once for every chat prompt.
    day = context = None
    try:
        from curator.session_plan import session_info, probnik_in_rotation, upcoming_probnik_preview
        from services.curator_day import student_day
        from services.daily_olympiad import daily_context
        context = daily_context(user_id)
        s = session_info(user_id)
        day = student_day(user_id, s, context)
        ctx['day_kind'] = day.kind
        ctx['day_description'] = day.description
        ctx['daily_count'] = day.quota
        if day.has_set and day.quota is not None:
            ctx['daily_remaining'] = max(0, day.quota - day.answered)
        if s.get('active'):
            rot = ctx['rotation'] = {
                'completed': s.get('completed_lessons', 0),
                'debts_count': s.get('debts_count', 0),
            }
            if (not s.get('today_rest') and not s.get('today_done')
                    and day.kind in ('probe', 'practice', 'method')
                    and s.get('lesson_type') == ('method' if day.kind == 'method' else 'practice')):
                rot.update(position=s.get('position_in_block'), current_type=s.get('lesson_label'))
            if day.kind == 'mock' and s.get('lesson_type') == 'probnik' and not s.get('today_rest'):
                rot['probnik_title'] = s.get('probnik_title')
            elif day.kind in ('practice', 'probe') and probnik_in_rotation(user_id):
                nxt = upcoming_probnik_preview(user_id)
                if nxt:
                    rot['next_probnik_title'] = nxt.get('title')
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] rotation ctx failed: %r', e)

    # Заходы за первую неделю (логины — прокси; отдельный флаг доступности)
    visits = 0
    visits_ok = True
    try:
        from sqlalchemy import text
        row = db.session.execute(text(
            'SELECT COUNT(*) FROM site_events '
            'WHERE user_id = :u AND kind = :k AND ts >= :since AND ts < :until'),
            {'u': user_id, 'k': 'login', 'since': since, 'until': until},
        ).first()
        visits = int(row[0]) if row else 0
    except Exception as e:  # noqa: BLE001
        visits_ok = False
        logger.warning('[curator_chat] visits failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
    ctx['logins_7d'] = visits
    ctx['visits_data_ok'] = visits_ok
    ctx['inactive'] = bool(visits_ok and visits <= 2)

    # Уровень, дни занятий, олимпиада и её частые темы — то, что куратор
    # может поменять сам (services/curator_actions.py).
    # CURATOR_ACTIONS_ALL_V1 (20.11.2026, владелец): куратор на бесплатном
    # тарифе такой же, как на платном — действия и план-правила включены
    # ВСЕМ (раньше — только админам, CURATOR_ADMIN_V1). Единственная
    # разница free/paid — число задач дня в плане (см.
    # curator_actions.daily_task_count: бесплатнику куратор говорит
    # ровно про его 1 задачу, а не про норму 10).
    try:
        from services.curator_actions import state_lines
        ctx['admin_features'] = True
        ctx['state_lines'] = state_lines(user_id, grade, day=day, context=context)
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] state lines failed: %r', e)

    if ctx.get('learning_goal') or (context or {}).get('strategy'):
        from services.practice_strategy import practice_strategy
        live = practice_strategy(user_id)
        ctx['practice_strategy'] = live
        if day and day.has_set and context.get('status') == 'applied':
            saved = context.get('strategy') or {}
            ctx['goal_changed'] = any(saved.get(k) != live.get(k) for k in ('goal', 'deadline'))
    return ctx


def _context_block(ctx: Dict[str, Any]) -> str:
    """Собрать текстовый блок «Данные ученика» для промпта."""
    lines = ['Данные ученика:']
    # PROBNIK_ASSIGN_V1: результаты назначенных пробников и отправленный план
    try:
        from services.probnik_assign import context_lines as _pa_lines
        lines.extend(_pa_lines(ctx.get('user_id')) if ctx.get('user_id') else [])
    except Exception:  # noqa: BLE001
        pass
    if ctx.get('grade'):
        lines.append(f"- класс: {ctx['grade']}")
    if ctx.get('plan_display'):
        lines.append(f"- доступ: {ctx['plan_display']}")
    if ctx.get('learning_goal'):
        goal = ctx['learning_goal']
        strategy = ctx.get('practice_strategy') or {}
        give_tip = ctx.get('day_kind') in (None, 'practice', 'probe') and not ctx.get('goal_changed')
        tip = ''
        if goal.get('key') == 'admission':
            tip = goal['step']
        elif give_tip and strategy.get('phase') not in ('review', 'expired'):
            tip = goal['step']
            if goal.get('key') in ('win', 'diploma'):
                if 'daily_remaining' in ctx:
                    tip = 'В открытой подборке проверь полноту доказательства.'
                elif strategy.get('challenge_count') == 1 or ctx.get('daily_count') == 1:
                    tip = 'Попробуй одну задачу повышенной сложности, если она есть в подборке.'
        lines.append(f"- Личная цель ученика — {goal['title']}. {tip} "
                     'Учитывай цель в совете. Её можно поменять в форме над чатом.')
        if strategy.get('deadline'):
            lines.append(f"- Ученик выбрал срок подготовки {strategy['deadline']}. "
                         f"Дней до него по Москве — {strategy['days_left']}. "
                         "Официальную дату олимпиады уточняй отдельно.")
        if strategy.get('advice') and (give_tip or strategy.get('phase') in ('review', 'expired')):
            lines.append(f"- Совет по темпу. {strategy['advice']}")
    if ctx.get('goal_changed'):
        lines.append('- ПЛАН: изменение цели или срока учтём со следующей выдачи. Открытый набор сохранён.')
    if ctx.get('progress_detail'):
        lines.append(ctx['progress_detail'])
    if ctx.get('olympiads'):
        lines.append(f"- прежние интересы из анкеты: {ctx['olympiads']}")
    elif isinstance(ctx.get('intake'), dict):
        # запасной вариант — старое место хранения
        olympiads = ctx['intake'].get('olympiads') or ctx['intake'].get('target_olympiads')
        if olympiads:
            if isinstance(olympiads, (list, tuple)):
                olympiads = ', '.join(str(o) for o in olympiads)
            lines.append(f"- прежние интересы из анкеты: {olympiads}")
    if ctx.get('tasks_data_ok'):
        lines.append(
            f"- за период {ctx.get('window_label', '—')}: "
            f"попыток задач {ctx.get('attempted_7d', 0)}, "
            f"верных ответов {ctx.get('correct_7d', 0)} (попытка ≠ верно)")
    else:
        lines.append("- данных о решённых задачах за неделю НЕТ — не делай выводов о занятости ученика")
    if ctx.get('visits_data_ok'):
        lines.append(f"- заходов на сайт за период: {ctx.get('logins_7d', 0)}")
    else:
        lines.append("- данных о заходах нет")
    rot = ctx.get('rotation')
    if rot:
        lines.append(f"- завершено занятий — {rot.get('completed', 0)}")
        if rot.get('current_type') and rot.get('position'):
            lines.append(f"- сейчас занятие {rot['position']} из 6 — {rot['current_type']}")
        if rot.get('probnik_title'):
            lines.append(f"- назначенный пробник: {rot['probnik_title']}")
        elif rot.get('next_probnik_title'):
            lines.append(
                f"- ближайший пробник (по плану): {rot['next_probnik_title']}")
        if rot.get('debts_count'):
            lines.append(
                f"- ПРОПУЩЕННЫЕ ЗАНЯТИЯ (записаны в долг): {rot['debts_count']} — "
                f"упомяни мягко, без давления и без требований закрыть: план уже идёт дальше")
    if ctx.get('week_number'):
        lines.append(f"- сейчас идёт неделя {ctx['week_number']} занятий")
    if ctx.get('inactive') and ctx.get('day_kind') not in ('rest', 'done'):
        lines.append("- Заходов было мало. Учитывай ответы ученика и план на сегодня, избегай давления.")
    lines.extend(ctx.get('state_lines') or [])
    return '\n'.join(lines)


# ── Генерация ответа (DeepSeek, асинхронно, с fallback) ──────────────────────

# CURATOR_TOPICS_V1 (19.11.2026): куратор отвечает ТОЛЬКО на вопросы по
# математике и по сайту FORMYLA. Перед генерацией — один дешёвый вызов
# модели-классификатора (строгий JSON). Посторонняя тема — вежливый отказ
# без обращения к основному промпту. При сбое классификации не блокируем
# ученика: отвечаем как обычно (правила отказа остаются в SYSTEM_PROMPT).
TOPIC_MATH = 'math'
TOPIC_SITE = 'site'
TOPIC_OFF = 'off'
_PROVIDER_UNAVAILABLE = 'provider_unavailable'

TOPIC_CLASSIFIER_PROMPT = (
    "Ты — классификатор сообщений для куратора сайта FORMYLA.net "
    "(российская платформа подготовки к олимпиадам по математике).\n"
    "Определи тему сообщения пользователя и верни СТРОГО JSON без markdown:\n"
    '{"topic": "math"} — математика: задачи, уравнения, доказательства, '
    "теория, методы, олимпиады по математике, подготовка к ним;\n"
    '{"topic": "site"} — вопросы о сайте FORMYLA: как работает, разделы, '
    "задачи дня, уровни, XP, серии, долги, методы, пробники, тарифы, роли, оплата;\n"
    '{"topic": "off"} — всё остальное: погода, новости, политика, другие '
    "школьные предметы, программирование, переводы, болтовня.\n"
    "Сомневаешься между math и site — выбирай по главному смыслу вопроса. "
    "Только JSON, без пояснений."
)

OFF_TOPIC_MESSAGE = (
    "Я куратор FORMYLA и помогаю только по математике и по самому сайту: "
    "разбор задач, теория, подготовка к олимпиадам, вопросы про задачи дня, "
    "уровни, тарифы и разделы сайта.\n"
    "С каким математическим вопросом тебе помочь?"
)


def _parse_topic(raw: Optional[str]) -> Optional[str]:
    """Разобрать ответ классификатора: math / site / off или None."""
    if not raw:
        return None
    import re as _re
    cleaned = raw.strip()
    if cleaned.startswith('```'):
        cleaned = _re.sub(r'^```(?:json)?\s*', '', cleaned)
        cleaned = _re.sub(r'\s*```$', '', cleaned)
    m = _re.search(r'\{[^}]*\}', cleaned, _re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None
    topic = str((data or {}).get('topic', '')).strip().lower()
    return topic if topic in (TOPIC_MATH, TOPIC_SITE, TOPIC_OFF) else None


def classify_topic(user_text: str) -> Optional[str]:
    """Тема сообщения: math / site / off. None — классификация не удалась."""
    try:
        raw = _call_deepseek(
            [{'role': 'system', 'content': TOPIC_CLASSIFIER_PROMPT},
             {'role': 'user', 'content': user_text}],
            max_tokens=60)
        return _parse_topic(raw)
    except Exception as e:  # noqa: BLE001
        # Повторный запрос с тем же ключом не исправит отказ авторизации.
        if getattr(e, 'status_code', None) in (401, 402, 403):
            logger.warning('[curator_chat] provider unavailable (HTTP %s)', e.status_code)
            return _PROVIDER_UNAVAILABLE
        logger.warning('[curator_chat] topic classification failed: %s', e)
        return None


def _call_deepseek(messages: List[Dict[str, str]], thinking: bool = False,
                   max_tokens: int = 1200) -> str:
    """Синхронная обёртка: async-вызов с таймаутом. Бросает при ошибке.

    thinking=True — режим с рассуждением (анализ недели; берём больше
    max_tokens, чтобы рассуждение не съело весь ответ),
    thinking=False — явно БЕЗ рассуждения (быстрые ответы в чате).
    Модель форсируем на v4-pro независимо от DEEPSEEK_MODEL
    (как method_week) — прод-логи подтверждают v4-pro и так.
    """
    from daily_tasks.pipeline.deepseek_client import DeepSeekClient

    async def _run() -> str:
        async with DeepSeekClient() as client:
            client._model = MODEL
            text, _usage = await client.chat(
                MODEL,
                messages,
                temperature=0.5,
                max_tokens=max_tokens,
                thinking=thinking,
            )
            return text

    return asyncio.run(asyncio.wait_for(_run(), timeout=GENERATION_TIMEOUT_SEC))


def _strip_actions(text: Optional[str]) -> str:
    """Системные сообщения (приветствие, оценка недели) ничего не меняют:
    служебные строки действий только вырезаем."""
    try:
        from services.curator_actions import extract_actions
        return extract_actions(text or '')[0]
    except Exception:  # noqa: BLE001
        return (text or '').strip()


def _admin_hint(text: str, ctx: Dict[str, Any]) -> str:
    """Админам — в конце сообщения подсказка, что куратор умеет сам."""
    if not ctx.get('admin_features'):
        return text
    try:
        from services.curator_actions import with_capabilities_hint
        return with_capabilities_hint(text)
    except Exception:  # noqa: BLE001
        return text


def _enforce_plan(messages: List[Dict[str, str]], text: str,
                  ctx: Dict[str, Any], thinking: bool = False,
                  max_tokens: int = 1200) -> str:
    """CURATOR_PLAN_GUARD_V1: ответ не должен выдумывать число задач.

    Нашли «43 задачи в день» сверх нормы плана → один раз просим модель
    переписать строго по плану; не помогло — вырезаем такие предложения.
    """
    try:
        from services.curator_actions import off_plan_numbers, drop_off_plan_sentences
    except Exception:  # noqa: BLE001
        return text
    n = ctx.get('daily_remaining', ctx.get('daily_count'))
    bad = off_plan_numbers(text, n)
    if not bad:
        return text
    logger.info('[curator_chat] off-plan numbers %s (plan %s) — rewrite', bad, n)
    retry = list(messages) + [
        {'role': 'assistant', 'content': text},
        {'role': 'system', 'content': (
            f'Ты написал число задач {", ".join(map(str, bad))} — этого НЕТ в плане. '
            f'Осталось по плану — {n if n is not None else "столько, сколько указано в «Задачах дня»"}. '
            'Перепиши ответ ученику строго по строкам «ПЛАН:», без своих цифр, '
            'разделов и расписания. Дай только новый ответ.')},
    ]
    try:
        again = (_call_deepseek(retry, thinking=thinking, max_tokens=max_tokens) or '').strip()
        if again and not off_plan_numbers(again, n):
            return again
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] plan rewrite failed: %r', e)
    return drop_off_plan_sentences(text, n)


def _offline_reply(user_id: int) -> Dict[str, Any]:
    """Доступный без модели следующий шаг по текущей цели, без мутаций плана."""
    message = FALLBACK_MESSAGE
    try:
        from services.daily_olympiad import daily_context
        goal = daily_context(user_id)
        if goal.get('status') in ('applied', 'pending', 'stale_set'):
            message = (f'Сейчас не удалось получить ответ куратора. '
                       f'Твоя цель — {goal["name"]}, {goal["grade"]} класс. ')
            from services.curator_day import student_day
            day = student_day(user_id, {}, goal, read_only=True)
            message += day.description
            if goal['status'] == 'stale_set' and day.has_set:
                message += ' Новая цель действует со следующей выдачи.'
            message += ' Сменить цель можно над чатом.'
    except Exception:
        logger.warning('[curator_chat] daily focus unavailable for fallback')
    return {'content': message, 'fallback': True, 'off_topic': False}


def generate_reply(user_id: int, user_text: str,
                   ctx: Optional[Dict[str, Any]] = None, *,
                   current_message_id: Optional[int] = None) -> Dict[str, Any]:
    """Ответ куратора на сообщение ученика. Никогда не бросает.

    Возвращает {'content': str, 'fallback': bool, 'off_topic': bool}.
    Посторонняя тема (не математика и не сайт FORMYLA) — вежливый отказ
    без генерации развёрнутого ответа.
    """
    from services.curator_actions import explicit_goal_request, set_olympiad
    goal = explicit_goal_request(user_text)
    if goal:
        slug, requested_grade = goal
        result = set_olympiad(user_id, slug, requested_grade=requested_grade)
        return {'content': result['message'], 'fallback': False, 'off_topic': False,
                'actions': [dict(result, type='set_olympiad')]}

    # CURATOR_TOPICS_V1: сначала дешёвая классификация темы сообщения.
    topic = classify_topic(user_text)
    if topic == _PROVIDER_UNAVAILABLE:
        return _offline_reply(user_id)
    if topic == TOPIC_OFF:
        return {'content': OFF_TOPIC_MESSAGE, 'fallback': False, 'off_topic': True}

    ctx = ctx or build_context(user_id)
    if any(word in user_text.casefold() for word in ('прогресс', 'результат', 'улучш', 'сравни', 'успех', 'динамик')):
        try:
            from services.daily_activity import progress_context, topic_progress
            detail = progress_context(topic_progress(user_id, ctx.get('grade')))
            ctx = dict(ctx, progress_detail=detail or '- Нет двух сопоставимых дней для оценки прогресса.')
        except Exception:
            logger.warning('curator_chat: topic comparison unavailable', exc_info=True)
    try:
        history = get_history(user_id, limit=12)
    except Exception as e:  # noqa: BLE001
        # чат должен работать даже если история недоступна — продолжаем без неё
        logger.warning('[curator_chat] history unavailable: %s', e)
        history = []
    messages: List[Dict[str, str]] = _system_messages(ctx)
    for m in history:
        if current_message_id is not None and m['id'] == current_message_id:
            continue
        if m['role'] == 'user':
            messages.append({'role': 'user', 'content': m['content']})
        elif m['role'] == 'curator':
            messages.append({'role': 'assistant', 'content': m['content']})
    messages.append({'role': 'user', 'content': user_text})

    try:
        text = _call_deepseek(messages)
        text = (text or '').strip()
        if text and ctx.get('admin_features'):
            text = _enforce_plan(messages, text, ctx)
        if text:
            # действия куратора: [[ACTION {...}]] → выполнить, вырезать, дописать итог
            results = []
            if ctx.get('admin_features'):
                try:
                    from services.curator_actions import apply_reply, with_capabilities_hint
                    text, results = apply_reply(user_id, text)
                    text = with_capabilities_hint(text)
                except Exception as e:  # noqa: BLE001
                    logger.warning('[curator_chat] actions failed: %r', e)
                    return {'content': FALLBACK_MESSAGE, 'fallback': True, 'off_topic': False}
            else:
                text = _strip_actions(text)
            if text:
                return {'content': text, 'fallback': False, 'off_topic': False, 'actions': results}
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] generation failed: %s', e)
    return _offline_reply(user_id)


# ── Приветствие на старте (сразу, не через неделю) ─────────────────────────

WELCOME_PROMPT_INSTRUCTION = (
    "Напиши ученику ПЕРВОЕ приветственное сообщение от куратора. Представься "
    "в одной фразе (куратор FORMYLA, веду тебя к олимпиадам). Поздоровься тепло. "
    "Если в данных есть план на сегодня, опиши его. Не придумывай длительность занятия. "
    "Если цель не выбрана, предложи до двух вариантов из доступного списка "
    "и подскажи, как выбрать олимпиаду над чатом. Если список пуст, предложи общую подготовку. "
    "В выходной или после завершения занятия никаких новых заданий. До 100 слов."
)

WELCOME_FALLBACK = (
    "Привет! Я твой куратор на FORMYLA. Расписание можно посмотреть в разделе "
    "«Задачи дня». Если нужна помощь с выбором олимпиады, напиши мне здесь."
)


def daily_plan_block(user_id: int) -> str:
    """Описание того же занятия, которое открывается на странице задач."""
    try:
        from curator.session_plan import session_info
        from services.curator_day import student_day
        from services.daily_olympiad import daily_context
        day = student_day(user_id, session_info(user_id), daily_context(user_id))
        return f"- план на сегодня — {day.description}"
    except Exception as e:
        logger.warning('[curator_chat] daily plan failed: %r', e)
        return ''


def send_welcome_message(user_id: int) -> bool:
    """Приветствие куратора при первом открытии чата (сразу на старте).

    Отправляется один раз: если в чате ещё нет ни одного сообщения от
    куратора/системы. Генерируется DeepSeek (приветствие + план на день),
    при сбое — шаблон. Никогда не бросает.
    """
    try:
        existing = (CuratorChatMessage.query
                    .filter(CuratorChatMessage.user_id == user_id,
                            CuratorChatMessage.role.in_(['curator', 'system']))
                    .count())
        if existing:
            return False  # куратор уже писал — не дублируем

        ctx = build_context(user_id)
        plan_line = ctx.get('day_description', '')

        text = None
        try:
            messages: List[Dict[str, str]] = _system_messages(ctx, plan_line)
            messages.append({'role': 'user', 'content': WELCOME_PROMPT_INSTRUCTION})
            text = _strip_actions(_call_deepseek(messages))
            if text and ctx.get('admin_features'):
                text = _enforce_plan(messages, text, ctx)
        except Exception as e:  # noqa: BLE001
            logger.warning('[curator_chat] welcome generation failed: %s', e)

        if not text:
            text = ('Привет! Я твой куратор на FORMYLA. ' + plan_line
                    if plan_line else WELCOME_FALLBACK)
        text = _admin_hint(text, ctx)

        add_message(user_id, 'system', text, meta={'kind': 'welcome'})
        db.session.commit()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] welcome failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


# ── Недельное сообщение (системный триггер) ────────────────────────────────

def _subscription_started_at(user_id: int) -> Optional[datetime]:
    """Дата начала активной подписки (для отсчёта недели).

    Берём самую раннюю уже начавшуюся подписку среди active/superseded,
    игнорируя будущие отложенные продления/бонусы.
    """
    try:
        rows = db.session.execute(
            __import__('sqlalchemy').text(
                "SELECT started_at FROM subscriptions "
                "WHERE user_id = :u AND status IN ('active', 'superseded')"),
            {'u': user_id},
        ).fetchall()
        grace_now = datetime.utcnow() + timedelta(seconds=5)
        candidates = []
        for r in rows:
            v = r[0] if r else None
            if not v:
                continue
            if isinstance(v, datetime):
                dt = v.replace(tzinfo=None) if v.tzinfo else v
            else:
                try:
                    dt = datetime.fromisoformat(str(v).replace('Z', '').replace(' ', 'T')[:19])
                except (ValueError, TypeError):
                    continue
            if dt <= grace_now:
                candidates.append(dt)
        if candidates:
            return min(candidates)
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] sub lookup failed: %s', e)
    return None


def _has_weekly_message(user_id: int, week_n: int) -> bool:
    """Уже отправлена оценка недели week_n? (kind='weekly' или старый week1)."""
    rows = CuratorChatMessage.query.filter_by(
        user_id=user_id, role='system').all()
    for r in rows:
        try:
            meta = json.loads(r.meta_json or '{}')
        except Exception:  # noqa: BLE001
            meta = {}
        kind = (meta or {}).get('kind')
        if kind == 'weekly' and int((meta or {}).get('week', 0) or 0) == week_n:
            return True
        if kind == 'week1' and week_n == 1:
            return True
    return False


WEEKLY_PROMPT_INSTRUCTION = (
    "Напиши ученику сообщение куратора — оценку недели обучения. "
    "Используй ТОЛЬКО данные из блока «Данные ученика». Структура: "
    "(1) короткая оценка — что на этой неделе получилось хорошо "
    "(конкретно: сколько решено верно, прогресс ротации занятий), "
    "(2) что просело или отстаёт — мягко, без обвинений, "
    "(3) один следующий шаг по текущему плану. Не предсказывай расписание на завтра. "
    "Если в данных указан назначенный или ближайший пробник — ровно одним "
    "предложением скажи, какой реальный вариант олимпиады его ждёт "
    "(олимпиада, год, этап) и почему полезно сдать его целиком. "
    "Если сегодня выходной или занятие завершено, новых заданий не предлагай. "
    "Если данных нет — напиши, что статистика пока не видна. "
    "В конце — короткий вопрос. До 100 слов. На «ты», живо, без списков "
    "и заголовков — как сообщение в чате."
)


def send_week1_message(user_id: int) -> bool:
    """Совместимость: оценка первой недели = недельная оценка (week=1)."""
    return send_weekly_message(user_id)


def send_weekly_message(user_id: int) -> bool:
    """Системная недельная оценка куратора (пишет первым, без вопроса ученика).

    Одна оценка на каждую неделю подписки (неделя 1, 2, 3, ...); окно
    статистики — именно та неделя. Вызывается фоновым планировщиком
    (раз в час) и лениво при открытии чата. Генерируется DeepSeek по
    контексту недели; при любом сбое — шаблонное сообщение (пользователь
    никогда не встречает тишину). Идемпотентно: замок защищает от гонки
    «планировщик + открытие чата». Никогда не бросает.

    ТОЛЬКО для пилотов-админов (victor + lavrik) — по требованию владельца:
    обычным пользователям недельные оценки не отправляются (до запуска).
    """
    try:
        from services.pilot import is_pilot_id
        if not is_pilot_id(user_id):
            return False
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] pilot check failed: %s', e)
        return False

    with _week1_lock:
        return _send_weekly_message_locked(user_id)


def _send_weekly_message_locked(user_id: int) -> bool:
    try:
        started = _earliest_subscription_started(user_id)
        if started is None:
            return False
        now = datetime.utcnow()
        # оцениваем ПОСЛЕДНЮЮ ЗАВЕРШЁННУЮ неделю: возраст 7-13 дней = неделя 1
        week_n = int((now - started).total_seconds() // (7 * 86400))
        if week_n < 1:
            return False  # первая неделя ещё идёт — оценивать нечего
        if _has_weekly_message(user_id, week_n):
            return False

        # окно оцениваемой (завершённой) недели подписки
        since = started + timedelta(days=7 * (week_n - 1))
        until = min(started + timedelta(days=7 * week_n), now)
        ctx = build_context(user_id, since=since, until=until)

        text = None
        try:
            messages: List[Dict[str, str]] = _system_messages(ctx)
            messages.append({'role': 'user', 'content': WEEKLY_PROMPT_INSTRUCTION})
            text = _strip_actions(_call_deepseek(messages, thinking=True, max_tokens=3000))
            if text and ctx.get('admin_features'):
                text = _enforce_plan(messages, text, ctx, thinking=True, max_tokens=3000)
        except Exception as e:  # noqa: BLE001
            logger.warning('[curator_chat] weekly generation failed: %s', e)

        if not text:
            text = _weekly_summary(ctx, week_n)
        text = _admin_hint(text, ctx)

        add_message(user_id, 'system', text,
                    meta={'kind': 'weekly', 'week': week_n})
        db.session.commit()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] weekly trigger failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


def maybe_send_week1_message(user_id: int) -> bool:
    """Ленивый триггер при открытии чата (дублирует фоновый запуск)."""
    return send_week1_message(user_id)


def sweep_pilot_week1() -> int:
    """Фоновый обход пилотных аккаунтов (вызывается планировщиком раз в час).

    Отправляет: приветствие (если куратор ещё не писал) и недельную
    оценку (по одной на каждую неделю пилотной подписки). Возвращает
    число отправленных сообщений. Никогда не бросает.
    """
    sent = 0
    try:
        from services.pilot import PILOT_USER_IDS
        for user_id in PILOT_USER_IDS:
            try:
                if send_welcome_message(user_id):
                    sent += 1
                if send_weekly_message(user_id):
                    sent += 1
            except Exception as e:  # noqa: BLE001
                logger.warning('[curator_chat] sweep user %s failed: %s', user_id, e)
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] sweep failed: %s', e)
    return sent
