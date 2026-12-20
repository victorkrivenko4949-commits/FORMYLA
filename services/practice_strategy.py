"""Student preferences for the *next* practice. No task, plan or payment writes."""
from __future__ import annotations

from datetime import date
import re

from services.curator_goals import goal_from_state


def stage_for(label):
    """Use explicit stage names only. A season or a format is not a stage."""
    name = str(label or '').casefold()
    qualifying = re.search(r'\b(?:отбор\w*|квалификац\w*|qualifying|qualifier|qual)\b', name)
    final = re.search(r'\b(?:финал\w*|заключительн\w*|final)\b', name)
    if bool(qualifying) == bool(final):
        return None
    return 'qualifying' if qualifying else 'final'


def prefer_stage(variants, stage):
    """Return all eligible papers, preserving the existing order within a stage."""
    if stage not in ('qualifying', 'final'):
        return list(variants)
    return sorted(variants, key=lambda v: stage_for(v.get('round') or v.get('label')) != stage)


class InvalidDeadline(ValueError):
    """Invalid calendar date or a form that belongs to a different plan."""


def deadline_context(user_id):
    """Only offer a plan end date for explicit confirmation in the same profile.

    PrepPlan.target_date can be a clamped program end, even when the student
    supplied an actual competition date. Never assume that it is the event.
    """
    from services.daily_olympiad import _active_plan, catalog_slug, profile_for, user_olympiad

    focus = user_olympiad(user_id)
    if not focus or not profile_for(focus['slug'], focus['grade'], user_id=user_id):
        return {}
    slug, grade = catalog_slug(focus['slug']), focus['grade']
    plan_id = focus.get('plan_id')
    scope = f'{slug}/{grade}/{plan_id or 0}'
    plan = _active_plan(user_id) if plan_id else None
    plan_date = None
    if (plan and plan.id == plan_id and plan.target_date and plan.olympiad
            and catalog_slug(plan.olympiad.slug) == slug
            and (not plan.target_grade or plan.target_grade == grade)):
        plan_date = plan.target_date.isoformat()
    return dict(slug=slug, name=focus['name'], grade=grade, scope=scope, plan_date=plan_date)


def _read_date(value):
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
            if day.isoformat() == value:
                return day
        except ValueError:
            pass
    return None


def confirmed_deadline(user_id, value, scope, source):
    """Validate the deadline before writing any part of the student's selection."""
    from daily_tasks.services import today_in_user_tz

    day = _read_date(value)
    if not day or day < today_in_user_tz():
        raise InvalidDeadline('Укажи сегодняшнюю или будущую дату по Москве.')
    context = deadline_context(user_id)
    if not context or context['scope'] != scope:
        raise InvalidDeadline('Олимпиада или класс изменились. Обнови страницу и проверь дату.')
    if source not in ('personal', 'plan') or (source == 'plan' and value != context['plan_date']):
        raise InvalidDeadline('Проверь дату окончания плана и сохрани цель ещё раз.')
    return dict(date=value, source=source, scope=scope)


def _current_deadline(state, context):
    record = state.get('learning_deadline')
    if not context or not isinstance(record, dict) or record.get('scope') != context['scope']:
        return None, None
    source = record.get('source')
    if source not in ('personal', 'plan'):
        return None, None
    if source == 'plan' and record.get('date') != context['plan_date']:
        return None, None
    day = _read_date(record.get('date'))
    return (day, source) if day else (None, None)


def _strategy(goal, remaining):
    """Counts are substitutions, never extra work. Keep a full fallback bank."""
    stage = {'final': 'qualifying', 'diploma': 'final', 'win': 'final',
             'admission': 'final'}.get(goal)
    challenge = {'diploma': 1, 'win': 2}.get(goal, 0)
    review = {'score': 1, 'admission': 1}.get(goal, 0)
    phase = 'regular'
    advice = ''
    if remaining is not None:
        if remaining < 0:
            phase = 'expired'
            advice = 'Срок подготовки прошёл. Если готовишься дальше, выбери новую дату.'
        elif remaining <= 3:
            phase = 'review'
            challenge, review = 0, 2
            advice = 'Сосредоточься на повторении знакомых приёмов и разборе ошибок.'
        elif remaining <= 14:
            phase = 'rehearsal'
            challenge = min(challenge, 1)
            advice = 'Если есть время, реши пробник целиком и разбери ошибки.'
        else:
            phase = 'build'
            advice = 'Отработай приём по теме дня и попробуй применить его самостоятельно.'
    return dict(stage=stage, phase=phase, challenge_count=challenge, review_count=review,
                recommend_mock=phase == 'rehearsal', advice=advice)


def practice_strategy(user_id, on_date=None, *, context=None):
    """Recalculate from current settings. Do not copy stale choices into saved sets."""
    from daily_tasks.services import today_in_user_tz
    from models_curator import CuratorState
    from services.intake_service import _prep_state_dict

    cs = CuratorState.query.filter_by(user_id=user_id).first()
    state = _prep_state_dict(cs)
    goal = goal_from_state(state) or {}
    if context is None:
        context = deadline_context(user_id) if goal else {}
    deadline, source = _current_deadline(state, context) if goal else (None, None)
    remaining = (deadline - (on_date or today_in_user_tz())).days if deadline else None
    result = _strategy(goal.get('key'), remaining)
    active = remaining is not None and remaining >= 0
    result.update(goal=goal.get('key'), title=goal.get('title', ''),
                  grade=context.get('grade'), slug=context.get('slug'),
                  date_source=source if active else None,
                  deadline=deadline.isoformat() if active else None,
                  days_left=remaining if active else None)
    return result
