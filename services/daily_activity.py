"""Daily-task results grouped by Moscow date, with comparable practice days."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from services.daily_bank_keys import _number_pattern, grade_of_theme, title_of_theme
from services.daily_bank_source import theme_id_for
from services.solved_stats import MSK_UTC_OFFSET, msk_day_start_utc


def _comparison(samples, *, help_opened=None, target_grade=None, min_answers=1):
    """Last two comparable days, chosen independently of correct/incorrect outcomes.

    Only training bank levels share a scale between the two paths. Ignore a
    repeated exercise (including changed numbers) in the comparison. Keep all
    recorded outcomes in the weekly totals. A day is the unit of comparison.
    """
    series = defaultdict(dict)
    seen = set()
    for recorded, order, correct, grade, topic, level, text in sorted(samples, key=lambda x: x[:2]):
        if not grade or level not in (1, 2, 3, 4):
            continue
        if target_grade and grade != target_grade:
            continue
        theme = theme_id_for(grade, topic)
        if not theme or not title_of_theme(theme):
            continue
        pattern = _number_pattern(text)
        if not pattern or (theme, pattern) in seen:
            continue
        seen.add((theme, pattern))
        day = (recorded + MSK_UTC_OFFSET).date()
        group = series[theme, level]
        row = group.setdefault(day, Counter())
        row.update(answered=1, correct=int(correct))
        if help_opened is not None:
            opened = help_opened.get(order)
            used = opened is not None and opened <= recorded
            row.update(helped=int(used), helped_correct=int(used and correct))
    pairs = []
    for (theme, level), by_day in series.items():
        dates = sorted(day for day, row in by_day.items() if row['answered'] >= min_answers)[-2:]
        if len(dates) < 2:
            continue
        pairs.append(dict(
            title=title_of_theme(theme), grade=grade_of_theme(theme), level=level,
            earlier=dict(date=dates[0], **by_day[dates[0]]),
            later=dict(date=dates[1], **by_day[dates[1]]),
        ))
    return max(pairs, key=lambda x: (x['later']['date'], x['earlier']['date'],
                                     x['title'], x['level']), default=None)


def recent_daily_activity(user_id: int, now=None):
    """Count graded outcomes by date of the answer, including late work."""
    end = msk_day_start_utc(now)
    return _activity(user_id, end - timedelta(days=7), end, 7)


def topic_progress(user_id: int, grade: int | None, now=None):
    """The latest comparable pair in 28 Moscow dates, including today.

    A theme often repeats after a week, so a seven-day snapshot alone cannot
    show the student's return to it. Missing help records never prove autonomy.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    start = msk_day_start_utc(now) - timedelta(days=27)
    result = _activity(user_id, start, now, 28, compare_help=True, target_grade=grade)
    if not result or not result['comparison']:
        return None
    pair = result['comparison']
    a, b = pair['earlier'], pair['later']
    # Compare proportions without rounding and keep denominators visible.
    delta = b['correct'] * a['answered'] - a['correct'] * b['answered']
    pair['trend'] = 'выше' if delta > 0 else 'ниже' if delta < 0 else 'такая же'
    return pair


def progress_context(pair):
    """Report observed outcomes only. Do not treat missing events as independence."""
    if not pair:
        return ''
    rows = []
    for day in (pair['earlier'], pair['later']):
        result = f"{day['date']:%d.%m} верно {day['correct']} из {day['answered']}"
        if day.get('helped'):
            result += (f", из них после открытия помощи верно {day['helped_correct']} "
                       f"из {day['helped']}")
        rows.append(result)
    return (f"- Два дня за последние 28 дней, разные задачи по теме «{pair['title']}», "
            f"{pair['grade']} класс, сложность {pair['level']}. "
            + '. '.join(rows) + '. Помощь — подсказка или разбор до ответа. '
            'Данные о помощи неполные. Не делай выводов о самостоятельности и освоении темы.')


def lesson_progress(user_id, grade, *, now=None):
    """Compare two actual lesson days. Do not reuse a stale week or a single lucky guess."""
    if not grade:
        return None
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    today = (now + MSK_UTC_OFFSET).date()
    start = msk_day_start_utc(now) - timedelta(days=27)
    result = _activity(user_id, start, now, 28, target_grade=grade, on_assignment_day=True)
    pair = result and result['comparison']
    if not pair or pair['later']['date'] != today:
        return None
    a, b = pair['earlier'], pair['later']
    return {
        'date': today.isoformat(),
        'text': (f"«{pair['title']}», сложность {pair['level']}. "
                 f"{a['date']:%d.%m} верно {a['correct']} из {a['answered']}, "
                 f"сегодня на других задачах — {b['correct']} из {b['answered']}."),
    }


def _activity(user_id, start, end, size, *, compare_help=False, target_grade=None,
              on_assignment_day=False):
    from models import BankIssue, DailyTaskBank, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet

    days = [
        dict(date=(start + MSK_UTC_OFFSET + timedelta(days=i)).date(), answered=0, correct=0)
        for i in range(size)
    ]
    daily = (
        db.session.query(DailyTaskItem.answered_at, DailyTaskItem.is_correct,
                         DailyTaskSet.class_level, DailyTaskItem.topic, DailyTaskItem.difficulty_level,
                         DailyTaskItem.task_text, DailyTaskItem.slot_kind, DailyTaskItem.is_calibration,
                         DailyTaskItem.id, DailyTaskSet.target_date)
        .join(DailyTaskSet, DailyTaskSet.id == DailyTaskItem.daily_set_id)
        .filter(DailyTaskSet.user_id == user_id, DailyTaskItem.is_correct.isnot(None),
                DailyTaskItem.answered_at >= start, DailyTaskItem.answered_at < end)
    )
    direct = (
        db.session.query(BankIssue.answered_at, BankIssue.is_correct, BankIssue.subtopic,
                         BankIssue.level, DailyTaskBank.statement, BankIssue.id, BankIssue.task_id,
                         BankIssue.issued_date)
        .outerjoin(DailyTaskBank, DailyTaskBank.id == BankIssue.task_id)
        .filter(BankIssue.user_id == user_id, BankIssue.is_correct.isnot(None),
                BankIssue.answered_at >= start, BankIssue.answered_at < end)
    )
    if on_assignment_day:
        daily = daily.filter(
            DailyTaskItem.user_answer.isnot(None), DailyTaskItem.is_flagged.isnot(True),
            DailyTaskItem.status.notin_(('flagged', 'skipped')),
            DailyTaskItem.slot_kind == 'formyla_bank', DailyTaskItem.is_calibration.isnot(True))
        direct = direct.filter(BankIssue.user_answer.isnot(None))
    samples = []
    opened = None
    if compare_help:
        from services.daily_help import help_history
        opened = help_history(user_id, start, end)
    help_opened = {} if opened is not None else None

    def record(recorded, correct):
        day = days[(recorded - start).days]
        day['answered'] += 1
        day['correct'] += int(correct)

    for recorded, correct, grade, topic, level, text, slot, calibration, item_id, assigned in daily:
        if on_assignment_day and (recorded + MSK_UTC_OFFSET).date() != assigned:
            continue
        record(recorded, correct)
        if slot == "formyla_bank" and not calibration:
            samples.append((recorded, (0, item_id), correct, grade, topic, level, text))
            if opened is not None:
                help_opened[0, item_id] = opened.get(('set', item_id))
    for recorded, correct, theme, level, text, issue_id, task_id, assigned in direct:
        if on_assignment_day and (recorded + MSK_UTC_OFFSET).date() != assigned:
            continue
        record(recorded, correct)
        samples.append((recorded, (1, issue_id), correct, grade_of_theme(theme), theme, level, text))
        if opened is not None:
            help_opened[1, issue_id] = opened.get(('bank', task_id))
    answered = sum(day['answered'] for day in days)
    if not answered:
        return None
    return dict(days=days, answered=answered, correct=sum(day['correct'] for day in days),
                active=sum(day['answered'] > 0 for day in days),
                comparison=_comparison(samples, help_opened=help_opened, target_grade=target_grade,
                                       min_answers=2 if on_assignment_day else 1))
