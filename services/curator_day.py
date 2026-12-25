"""Describe today's real student workload without creating a set or starting a mock."""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class StudentDay:
    kind: str
    description: str
    quota: Optional[int] = None
    answered: int = 0
    theme: Optional[str] = None
    base_level: Optional[int] = None
    has_set: bool = False


def _saved_practice(user_id, today, context, *, read_only=False):
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import BankIssue, DailyTaskBank, db
    from services.daily_bank_source import theme_id_for
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    daily = DailyTaskSet.query.filter_by(user_id=user_id, target_date=today).first()
    if daily is not None:
        # Never pass statements, responses, answers or proofs to the coach.
        from daily_tasks.services import _get_daily_count_for_user, _select_best_task_indices
        items = (db.session.query(DailyTaskItem.subtopic, DailyTaskItem.topic,
                                  DailyTaskItem.user_answer.isnot(None),
                                  DailyTaskItem.task_text, DailyTaskItem.is_flagged)
                 .filter(DailyTaskItem.daily_set_id == daily.id)
                 .order_by(DailyTaskItem.position).all())
        if daily.triggered_by == 'logic_start':
            core = daily.items.filter_by(slot_kind='logic_core').all()
            done = sum(it.is_correct is not None for it in core)
            return StudentDay('done' if done == len(core) else 'practice',
                              f'Разминка на логику. Отвечено {done} из {len(core)}. '
                              'Дополнительные задачи по желанию.',
                              len(core) if done < len(core) else 0, done, has_set=True)
        if read_only:
            # Do not recompute the cycle during an outage. A legacy set can
            # have more rows than the page shows, so avoid guessing its quota.
            if len(items) > 5 and not all(t[2] for t in items):
                return StudentDay('practice', 'Открой сохранённый набор в разделе «Задачи дня».',
                                  has_set=True)
            rows = [item[:3] for item in items]
        else:
            choices = [dict(task_text=t.task_text, is_flagged=t.is_flagged) for t in items]
            indices = _select_best_task_indices(choices, _get_daily_count_for_user(user_id))
            rows = [items[i][:3] for i in indices]
        grade = daily.class_level or context.get('grade')
    else:
        rows = (db.session.query(BankIssue.subtopic, DailyTaskBank.subtopic,
                                 BankIssue.user_answer.isnot(None))
                .join(DailyTaskBank, BankIssue.task_id == DailyTaskBank.id)
                .filter(BankIssue.user_id == user_id, BankIssue.issued_date == today).all())
        rows = [r for r in rows if not any((value or '').startswith(PROBNIK_BANK_PREFIX)
                                           for value in r[:2])]
        grade = context.get('grade')
    if not rows:
        return None
    total, answered = len(rows), sum(bool(row[2]) for row in rows)
    theme = level = None
    if grade and context.get('status') == 'applied':
        topics = {theme_id_for(grade, sub) or theme_id_for(grade, title)
                  for sub, title, _ in rows}
        if len(topics) == 1:
            theme = topics.pop()
        if theme and theme == context.get('theme_id'):
            level = context.get('base_level')
    if answered == total:
        return StudentDay('done', 'Сегодняшняя практика завершена. Можно разобрать ошибки.',
                          quota=0, answered=answered, theme=theme, base_level=level, has_set=True)
    return StudentDay('practice', f'Открыт набор. Ответов уже дано — {answered} из {total}. '
                      f'Осталось — {total - answered}. Продолжай с места остановки.',
                      total, answered, theme, level, has_set=True)


def student_day(user_id, session, context, *, read_only=False):
    """Same priority as the dashboard. Session previews are not today's assignment."""
    from daily_tasks.services import today_in_user_tz
    from services.probnik_assign import for_date
    from services.probnik_daily import _current_probnik_lesson

    today = today_in_user_tz()
    assigned = for_date(user_id, today)
    if assigned is not None:
        status = getattr(assigned, 'status', None)
        if status == 'grading':
            return StudentDay('done', 'Пробник отправлен на проверку. Дождись результата.', 0)
        if status == 'reviewed':
            return StudentDay('done', 'Сегодняшний пробник уже сдан. Можно посмотреть результат.', 0)
        return StudentDay('mock', 'Сегодня назначен пробник. Открой его в разделе «Задачи дня».')
    if _current_probnik_lesson(user_id):
        if session.get('today_done'):
            return StudentDay('done', 'Сегодняшний пробник завершён.', 0)
        return StudentDay('mock', 'Сегодня занятие с пробником. Открой «Задачи дня».')
    saved = _saved_practice(user_id, today, context, read_only=read_only)
    if saved:
        return saved
    if read_only:
        from curator.session_plan import scheduled_alternative
        alternative = scheduled_alternative(user_id, create_lesson=False)
        if alternative == 'method_day':
            return StudentDay('method', 'Сегодня день метода. Открой его в разделе «Задачи дня».')
        if alternative != 'rest_day':
            return StudentDay('pending', 'Открой «Задачи дня», чтобы посмотреть план на сегодня.')
        session = {'today_rest': True}
    if session.get('today_done'):
        return StudentDay('done', 'Сегодняшнее занятие завершено. Новых задач нет.', 0)
    if session.get('today_rest'):
        return StudentDay('rest', 'Сегодня выходной по расписанию. Новых задач нет.', 0)
    if session.get('lesson_type') == 'method':
        title = f" «{session['method_name']}»" if session.get('method_name') else ''
        return StudentDay('method', f'Сегодня изучение метода{title} и упражнения на закрепление.')
    from services.curator_actions import daily_task_count
    from curator.monthly_cycle import get_cycle_info
    from services.pilot import can_take_theme_test
    from models import User, db

    cycle = get_cycle_info(user_id)
    theme = cycle.get('current_theme') if cycle.get('active') else None
    count = daily_task_count(user_id)
    if context.get('status') in ('pending', 'stale_set'):
        return StudentDay('pending', 'Открой «Задачи дня», чтобы уточнить план после смены цели.')
    if cycle.get('blocked') and can_take_theme_test(db.session.get(User, user_id)):
        return StudentDay('probe', 'Сначала тест из 5 вопросов по теме, затем практика.',
                          count, theme=theme)
    return StudentDay('practice', 'Сегодня практика по плану.', count, theme=theme)
