# -*- coding: utf-8 -*-
"""services/curator_actions.py — действия, которые ИИ-куратор делает сам.

Владелец (06.11.2026): куратор не только отвечает, но и может по
просьбе ученика:
  * поднять (или снизить) уровень сложности задач дня;
  * поменять дни занятий (столько же дней, сколько даёт тариф);
  * перестроить задачи дня под другую олимпиаду — темы идут в порядке
    профиля для класса ученика с учётом его слабых тем.

Олимпиаду ученик задаёт явной командой или через форму. Для уровня и
дней занятий модель в конце ответа пишет служебную строку
    [[ACTION {"type": "set_days", "days": [0, 2, 4]}]]
сервер её вырезает, проверяет и выполняет. Ученик видит обычный ответ
и строку с итогом («✅ Готово: …» или «⚠️ Не получилось…» с подсказкой
написать в поддержку). Никогда не бросает.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from services.olympiad_scope import is_retired_olympiad

logger = logging.getLogger('formyla.curator_actions')

SUPPORT_HINT = 'Открой вкладку «Поддержка» рядом с чатом и опиши проблему.'

_ACTION_RE = re.compile(r'\[\[\s*ACTION\s*(\{.*?\})\s*\]\]', re.S)

WEEKDAYS_RU = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница',
               'суббота', 'воскресенье']
WEEKDAYS_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

MAX_ACTIONS_PER_REPLY = 3


def is_admin_id(user_id: Optional[int]) -> bool:
    """Был гейтом CURATOR_ADMIN_V1; с CURATOR_ACTIONS_ALL_V1 действия
    доступны всем — функция остаётся для служебных проверок."""
    if not user_id:
        return False
    try:
        from models import User
        u = User.query.get(int(user_id))
        return bool(u is not None and u.is_admin)
    except Exception:  # noqa: BLE001
        return False


# ── Разбор ответа модели ────────────────────────────────────────────────

def extract_actions(text: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Вырезать служебные строки действий. → (чистый текст, действия)."""
    actions: List[Dict[str, Any]] = []
    for m in _ACTION_RE.finditer(text or ''):
        try:
            a = json.loads(m.group(1))
            if isinstance(a, dict) and a.get('type'):
                actions.append(a)
        except (ValueError, TypeError):
            logger.warning('[curator_actions] bad action json: %r', m.group(1)[:200])
    clean = _ACTION_RE.sub('', text or '').strip()
    return clean, actions[:MAX_ACTIONS_PER_REPLY]


# ── Отдельные действия ──────────────────────────────────────────────────

def _fail(msg: str) -> Dict[str, Any]:
    return {'ok': False, 'message': f'⚠️ {msg} {SUPPORT_HINT}'}


def change_level(user_id: int, delta: int) -> Dict[str, Any]:
    """Уровень задач дня ±1 (шкала 1–4). Действует со следующей выдачи."""
    try:
        from datetime import datetime
        from models import db
        from models_curator import CuratorState
        from services.level_engine import get_state, MIN_SIGMA
        delta = 1 if int(delta) > 0 else -1
        old = get_state(user_id)['level']
        new = max(1, min(4, old + delta))
        if new == old:
            edge = 'максимальный (4)' if delta > 0 else 'минимальный (1)'
            return {'ok': False,
                    'message': f'ℹ️ Уровень уже {edge} — менять некуда.'}
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs is None:
            cs = CuratorState(user_id=user_id)
            db.session.add(cs)
        cs.level_mu = float(new)
        cs.level_sigma = max(MIN_SIGMA, float(cs.level_sigma or MIN_SIGMA))
        cs.level_updated_at = datetime.utcnow().isoformat()
        db.session.commit()
        logger.info('[curator_actions] level user=%s %s -> %s', user_id, old, new)
        word = 'поднял' if delta > 0 else 'снизил'
        return {'ok': True,
                'message': f'✅ Готово: {word} уровень задач дня с {old} до {new}. '
                           f'Новые задачи будут уже такого уровня со следующей выдачи.'}
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_actions] level failed: %r', e)
        _rollback()
        return _fail('Не получилось поменять уровень.')


def set_days(user_id: int, days: Any) -> Dict[str, Any]:
    """Новые дни занятий: ровно столько, сколько даёт тариф."""
    try:
        from curator.session_plan import _pilot_variant
        from services.schedule_days import required_days_count, save_user_days
        plan = _pilot_variant(user_id)
        need = required_days_count(plan) if plan else None
        if plan != 'free' and need is None:
            return _fail('Дни занятий выбираются только на тарифах «Работяга», «Спокойный» и «Лёгкий».')
        try:
            vals = sorted({int(d) for d in (days or [])})
        except (TypeError, ValueError):
            vals = []
        if plan == 'free' and (not vals or any(d < 0 or d > 6 for d in vals)):
            return _fail('Назови дни недели, в которые хочешь заниматься.')
        if (plan != 'free' and len(vals) != need) or any(d < 0 or d > 6 for d in vals):
            return {'ok': False,
                    'message': f'ℹ️ На твоём тарифе нужно выбрать ровно {need} '
                               f'дн. занятий — назови их, и я поменяю.'}
        if not save_user_days(user_id, vals, plan):
            return _fail('Не получилось сохранить новые дни.')
        label = ', '.join(WEEKDAYS_SHORT[d] for d in vals)
        return {'ok': True,
                'message': f'✅ Готово: теперь занятия по дням {label}. '
                           f'Остальные дни — выходные.'}
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_actions] days failed: %r', e)
        _rollback()
        return _fail('Не получилось поменять дни занятий.')


# Поддерживаем названия из каталога и наиболее употребительные падежи.
# Применяем команду только целиком. Вопрос, цитата, отрицание и сравнение
# остаются сообщениями для обсуждения. Отсутствие модели не мешает выбору.
_GOAL_COMMAND = re.compile(
    r'(?:пожалуйста,? )?(?:я )?'
    r'(?:выбираю|хочу готовиться к|давай готовиться к|начни подготовку к|'
    r'(?:переключи|поменяй|смени|настрой|поставь|выбери)'
    r'(?: мне)?(?: цель| задачи дня| подготовку)?(?: на| под)?) '
    r'(?:олимпиад[уае] )?(?P<name>«[^»]+»|"[^"]+"|“[^”]+”|[^?!,]+?)'
    r'(?:,? (?:(?:за|для|в) )?(?P<grade>1[01]|[5-9])(?:-?(?:й|го|м))? класс[ае]?)?'
    r'(?:,? (?:переключи задачи дня|пожалуйста))?[!.]*'
)
_GOAL_NAMES = {
    'kurchatov': ('курчатов', 'курчатова', 'курчатову'),
    'rosatom': ('росатом', 'росатома', 'росатому'),
    'lomonosov': ('ломоносов', 'ломоносова', 'ломоносову'),
    'euler': ('эйлер', 'эйлера', 'эйлеру'),
    'vsosh': ('всош', 'всероссийская олимпиада школьников'),
    'phystech': ('физтех', 'физтеху'),
    'vysshaya-proba': ('высшая проба', 'высшую пробу', 'высшей пробе'),
    'spbgu': ('спбгу',),
    'mmo': ('ммо', 'московская математическая олимпиада'),
    'matprazdnik': ('матпраздник', 'математический праздник'),
    'formula-unity': ('формула единства', 'третье тысячелетие'),
    'turnir-gorodov': ('турнир городов', 'турниру городов', 'турнира городов',
                      'тургор', 'тургору', 'тургора', 'turgor'),
    'pokori-vorobievy-gory': ('покори воробьевы горы', 'пвг', 'pvg'),
}


def explicit_goal_request(user_text: str) -> Optional[Tuple[str, Optional[int]]]:
    """Only parse an explicit request. A stated grade constrains the plan, never changes it."""
    value = ' '.join(user_text.casefold().replace('ё', 'е').split())
    match = _GOAL_COMMAND.fullmatch(value)
    if not match:
        return None
    name = match['name'].strip('«»"“” ').rstrip('!')
    for slug, names in _GOAL_NAMES.items():
        if name == slug or name in names:
            return slug, int(match['grade']) if match['grade'] else None
    return None


def explicit_goal_slug(user_text: str) -> Optional[str]:
    goal = explicit_goal_request(user_text)
    return goal[0] if goal else None


def set_olympiad(user_id: int, slug: str, *, requested_grade: Optional[int] = None) -> Dict[str, Any]:
    """Настроить только задачи дня, как при выборе в анкете."""
    from services.daily_olympiad import (
        catalog_slug, configure_daily_focus, daily_context, focus_choices, user_cycle_grade,
    )

    try:
        if not isinstance(slug, str) or not slug.strip():
            return _fail('Не понял, какую олимпиаду выбрать.')
        if is_retired_olympiad(slug):
            return {'ok': False, 'message': (
                'Эта олимпиада больше недоступна для новых тренировок. '
                'Выбери другую цель в списке над чатом.'
            )}
        from models import User, db
        student = db.session.get(User, user_id)
        if not student or student.role != 'student':
            return {'ok': False, 'message': 'Выбор олимпиады доступен в профиле ученика.'}
        grade = user_cycle_grade(user_id)
        if not grade:
            return {'ok': False, 'message': 'Сначала укажи класс в анкете. Затем выберем олимпиаду.'}
        if requested_grade is not None and requested_grade != grade:
            return {'ok': False, 'message': (
                f'В запросе указан {requested_grade} класс, а в плане подготовки — {grade} класс. '
                'Я сохранил прежнюю цель. Сначала проверь класс в плане подготовки.'
            )}
        key = catalog_slug(slug.strip().lower())
        goal = next((o for o in focus_choices(grade, user_id)
                     if catalog_slug(o['slug']) == key), None)
        if not goal:
            return {'ok': False, 'message': f'Для {grade} класса такой цели пока нет. '
                    'Выбери другую олимпиаду в списке над чатом.'}

        result = configure_daily_focus(user_id, goal['slug'])
        if result is None:
            return _fail('Не получилось сохранить выбор олимпиады.')
        ctx = daily_context(user_id)
        if ctx.get('slug') != goal['slug'] or ctx.get('grade') != grade:
            return _fail('Цель изменилась. Проверь выбор в «Задачах дня».')
        deferred = result.get('reason') == 'next_issue' and ctx['status'] == 'stale_set'
        if not deferred and (not result.get('applied') or ctx['status'] not in ('applied', 'stale_set')):
            return {'ok': False, 'message': 'Цель сохранена. Пока не удалось обновить темы. '
                    'Открой «Задачи дня» для повторной попытки.'}

        message = f'Цель для задач дня — {goal["name"]}, {grade} класс.'
        if ctx['status'] == 'stale_set':
            message += ' Сегодняшние задачи и ответы сохранены. Новая цель действует со следующей выдачи.'
        else:
            from curator.monthly_cycle import get_cycle_info, _measured_themes_for_user
            from services.theme_registry import theme_title
            cycle = get_cycle_info(user_id)
            topic = cycle.get('current_theme')
            if topic:
                title = theme_title(topic)
                message += f' Тема по плану — «{title}».'
                if _measured_themes_for_user(user_id).get(topic, 3) < 3:
                    message += ' По твоим результатам эту тему стоит закрепить.'
                elif title in (ctx.get('top_themes') or []):
                    message += ' Она часто встречается в заданиях прошлых лет для твоего класса.'
                from services.pilot import can_take_theme_test
                if cycle.get('blocked') and can_take_theme_test(student):
                    message += ' В день тренировки начни с короткого теста в «Задачах дня».'
                else:
                    message += ' Открой «Задачи дня», чтобы продолжить.'
        return {'ok': True, 'message': message}
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_actions] olympiad failed: %r', e)
        _rollback()
        return _fail('Не получилось перестроить задачи под олимпиаду.')


def _rollback() -> None:
    try:
        from models import db
        db.session.rollback()
    except Exception:
        pass


# ── Справка для промпта ─────────────────────────────────────────────────

def top_themes_line(slug: str, grade: Optional[int], k: int = 5) -> str:
    try:
        from services.daily_olympiad import topic_stats
        st = topic_stats(slug, int(grade)) if grade else None
        if not st:
            return ''
        total = int(st.get('n_classified') or 0) or 1
        return '; '.join(f"{t['title']} ({round(100 * t['count'] / total)}%)"
                         for t in (st.get('themes') or [])[:k])
    except Exception:
        return ''


def daily_task_count(user_id: int) -> Optional[int]:
    """Сколько задач дня выдаётся ученику сегодня (единый источник правды).

    CURATOR_ACTIONS_ALL_V1 (20.11.2026, владелец): для бесплатника с
    активными лимитами Free куратор говорит ровно про его дневной кап
    (1 задача), а не про общую норму (10) — иначе куратор советовал
    «реши 10 задач», а в «Задачах дня» у бесплатника одна.
    """
    try:
        from services.daily_task_rotation import get_daily_task_count
        n = int(get_daily_task_count(user_id))
        try:
            from models import User
            from services import limits as _limits_svc
            u = User.query.get(int(user_id))
            if u is not None and _limits_svc.limits_active(u):
                n = min(n, _limits_svc.free_tasks_per_day())
        except Exception:  # noqa: BLE001
            pass
        return n
    except Exception:  # noqa: BLE001
        return None


def plan_lines(user_id: int, *, focus_status: str = "", day=None) -> List[str]:
    """CURATOR_PLAN_GUARD_V1: реальный план ученика для «Данных ученика».

    Куратор советует ТОЛЬКО по этим строкам: занятие сегодня, сколько
    задач дня, тема дня и темы месяца. Своих цифр и разделов не придумывает.
    """
    if day is None:
        from services.curator_day import student_day
        from curator.session_plan import session_info
        from services.daily_olympiad import daily_context
        context = daily_context(user_id)
        focus_status = focus_status or context.get('status')
        day = student_day(user_id, session_info(user_id), context)
    lines = ['- ПЛАН: ' + day.description]
    if day.quota:
        lines.append(f'- ПЛАН: задач дня сегодня — {day.quota} всего, включая уже отвеченные.')
    if focus_status == 'stale_set':
        lines.append('- ПЛАН: новая цель действует со следующей выдачи. Текущий набор сохранён.')
        return lines
    if day.kind not in ('practice', 'probe') or focus_status == 'pending':
        return lines
    try:
        from curator.monthly_cycle import get_cycle_info
        from services.theme_registry import theme_title
        cyc = get_cycle_info(user_id) or {}
        if cyc.get('active'):
            themes = [theme_title(t) for t in (cyc.get('themes') or [])]
            if themes:
                lines.append('- ПЛАН: темы задач дня в этом месяце (по очереди): '
                             + '; '.join(f'«{t}»' for t in themes))
    except Exception:
        pass
    if day.theme:
        from services.theme_registry import theme_title
        lines.append(f'- ПЛАН: тема задач дня сегодня — «{theme_title(day.theme)}»')
    return lines


# Подсказка, что куратор умеет сам — дописывается к каждому ответу
# (CURATOR_ACTIONS_ALL_V1: доступно всем, не только админам)
CAPABILITIES_HINT = ('💡 Могу сам: поднять или снизить уровень задач, поменять дни '
                     'занятий, настроить задачи дня под олимпиаду — просто попроси.')

# Предписания «сколько решать»: «по 20 задач», «43 задачи в день»,
# «реши 30 задач», «15 задач сегодня». Статистику прошлого («за неделю
# 43 попытки», «решил 25 задач») не трогаем.
_N = r'(\d+)(?:\s*[-–]\s*(\d+))?\s*задач\w*'
_TASK_NUM_RES = [
    re.compile(r'\bпо\s+' + _N, re.I),
    re.compile(_N + r'(?:\s+\S+){0,3}?\s+(?:в|за)\s+(?:день|сутки)', re.I),
    re.compile(_N + r'\s+(?:ежедневно|каждый\s+день|сегодня|завтра)', re.I),
    re.compile(r'\b(?:реши|решай|решайте|решите|решить|сделай|сделайте|сделать|возьми)\s+'
               r'(?:ещё\s+|еще\s+)?' + _N, re.I),
]


def off_plan_numbers(text: str, daily_count: Optional[int]) -> List[int]:
    """Числа задач «на день» в ответе сверх нормы плана задач дня."""
    limit = 10 if daily_count is None else max(0, int(daily_count))
    bad: List[int] = []
    for rx in _TASK_NUM_RES:
        for m in rx.finditer(text or ''):
            try:
                n = int(m.group(1))
                if n <= limit and m.group(2):
                    n = int(m.group(2))
            except ValueError:
                continue
            if n > limit and n not in bad:
                bad.append(n)
    return bad


def drop_off_plan_sentences(text: str, daily_count: Optional[int]) -> str:
    """Последний рубеж: вырезать предложения с выдуманным числом задач."""
    parts = re.split(r'(?<=[.!?\n])\s+', text or '')
    keep = [p for p in parts if not off_plan_numbers(p, daily_count)]
    return ' '.join(keep).strip()


def state_lines(user_id: int, grade: Optional[int], *, day=None, context=None) -> List[str]:
    """Строки «Данных ученика»: реальный план, уровень, дни и олимпиада."""
    from services.daily_olympiad import daily_context, focus_choices, user_cycle_grade

    grade = user_cycle_grade(user_id) or grade
    context = context or daily_context(user_id)
    status = context['status']
    if day is None:
        from services.curator_day import student_day
        from curator.session_plan import session_info
        day = student_day(user_id, session_info(user_id), context)
    lines = plan_lines(user_id, focus_status=status, day=day)
    try:
        from services.level_engine import get_state
        if day.base_level:
            lines.append(f"- базовый уровень открытой тренировки — {day.base_level} из 4")
        else:
            lines.append(f"- общий уровень задач дня: {get_state(user_id)['level']} из 4")
    except Exception:
        pass
    try:
        from curator.session_plan import _pilot_variant, _chosen_days
        from services.schedule_days import required_days_count
        plan = _pilot_variant(user_id)
        days = _chosen_days(user_id, plan) if plan else None
        if days:
            lines.append('- дни занятий: ' + ', '.join(WEEKDAYS_SHORT[d] for d in days)
                         + ('' if plan == 'free' else f' (на тарифе нужно ровно {required_days_count(plan)})'))
    except Exception:
        pass
    if status in ('applied', 'stale_set', 'pending'):
        lines.append(f"- выбранная олимпиада для задач дня — {context['name']} (slug {context['slug']})")
        if status == 'pending':
            lines.append('- Настройка тем ожидает обновления. Попроси открыть «Задачи дня».')
        elif status == 'applied' and context.get('source') == 'catalog_frequency':
            top = top_themes_line(context['slug'], grade)
            if top:
                lines.append(f'- частые темы по архиву за {grade} класс (порядок занятий индивидуален) — {top}')
    elif status == 'no_profile':
        lines.append('- Для этой олимпиады в текущем классе нет профиля, действует общая подготовка.')
    else:
        lines.append('- олимпиада для задач дня не выбрана')
    if grade and day.kind in ('practice', 'probe'):
        from curator.monthly_cycle import _measured_themes_for_user
        from services.theme_registry import theme_title, themes_of_grade
        levels = _measured_themes_for_user(user_id)
        practice = [t for t in themes_of_grade(grade) if levels.get(t, 3) < 3]
        if practice:
            topics = sorted(practice, key=levels.get)[:3]
            lines.append('- По результатам стоит потренировать: '
                         + ', '.join(theme_title(t) for t in topics)
                         + '. Это рекомендации, конкретные задания бери из плана.')
    avail = focus_choices(grade, user_id)
    if avail:
        lines.append('- доступные олимпиады для задач дня (slug — название): '
                     + '; '.join(f"{o['slug']} — {o['name']}" for o in avail))
    else:
        lines.append('- Список олимпиад пуст. Предложи общую подготовку без смены цели.')
    return lines


# ── Выполнение ──────────────────────────────────────────────────────────

def run_actions(user_id: int, actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # Служебная строка модели не является согласием ученика.
    if any(a.get('type') == 'set_olympiad' for a in actions):
        return [{'type': 'set_olympiad', 'ok': False,
                 'message': 'Цель осталась прежней. Чтобы изменить её, выбери олимпиаду над чатом '
                            'или напиши «Выбираю» и название одной олимпиады.'}]
    results = []
    for a in actions:
        t = str(a.get('type') or '')
        if t == 'raise_level':
            results.append(change_level(user_id, +1))
        elif t == 'lower_level':
            results.append(change_level(user_id, -1))
        elif t == 'set_days':
            results.append(set_days(user_id, a.get('days')))
        else:
            results.append(_fail('Это я пока сделать не могу.'))
        results[-1]['type'] = t
    return results


def _requested_change(text: str, action: dict) -> bool:
    """Only direct requests in this turn can change a setting. Never trust a model tag alone."""
    value = ' '.join(text.lower().replace('ё', 'е').split()).strip(' .!')
    value = re.sub(r'^пожалуйста[, ]+|[, ]+пожалуйста$', '', value)
    change = action.get('type')
    if change in ('raise_level', 'lower_level'):
        verb = 'подними|повысь|увеличь' if change == 'raise_level' else 'снизь|понизь|уменьши'
        direction = 'посложнее|сложнее' if change == 'raise_level' else 'попроще|проще|легче'
        return bool(re.fullmatch(
            rf'(?:(?:{verb}) (?:мне )?(?:уровень|сложность)(?: задач(?: дня)?)?(?: на (?:один|1))?'
            rf'|(?:сделай|дай|хочу) (?:мне )?(?:задачи(?: дня)? )?(?:{direction}))', value))
    if change == 'set_days':
        match = re.fullmatch(r'(?:поменяй|измени|поставь|установи|перенеси|настрой) '
                             r'(?:мне )?(?:дни занятий|занятия|расписание)(?: на)?[ :]+(.+)', value)
        if not match:
            return False
        days = {name: i for i, name in enumerate(WEEKDAYS_RU)}
        days.update({name.lower(): i for i, name in enumerate(WEEKDAYS_SHORT)})
        days.update({'среду': 2, 'пятницу': 4, 'субботу': 5})
        requested = re.split(r'(?:,? и |, *| +)', match[1])
        target = action.get('days')
        return (all(d in days for d in requested) and isinstance(target, list)
                and all(type(day) is int for day in target)
                and set(target) == {days[d] for d in requested})
    return False


def apply_reply(user_id: int, text: str, *, request_text: Optional[str] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """Ответ модели → (текст для ученика с итогами действий, результаты).

    CURATOR_ACTIONS_ALL_V1 (20.11.2026): действия выполняются для всех
    пользователей (раньше — только админам)."""
    clean, actions = extract_actions(text)
    if not actions:
        return clean, []
    if request_text is not None and not any(a.get('type') == 'set_olympiad' for a in actions):
        if len(actions) != 1 or not _requested_change(request_text, actions[0]):
            return 'Настройки не менялись. Для смены сложности или расписания напиши отдельную просьбу.', []
    results = run_actions(user_id, actions)
    # Текст модели составлен до смены цели и может обещать другую тему или успех при отказе.
    if any(r['type'] == 'set_olympiad' for r in results):
        clean = ''
    notes = '\n'.join(r['message'] for r in results)
    return (clean + '\n\n' + notes).strip(), results
