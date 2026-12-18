"""Seven complete Moscow days of the student's saved daily-task results."""
from collections import Counter, defaultdict
from datetime import timedelta

from services.daily_bank_keys import _number_pattern, grade_of_theme, title_of_theme
from services.daily_bank_source import theme_id_for
from services.solved_stats import MSK_UTC_OFFSET, msk_day_start_utc


def _comparison(samples):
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
        theme = theme_id_for(grade, topic)
        if not theme or not title_of_theme(theme):
            continue
        pattern = _number_pattern(text)
        if not pattern or (theme, pattern) in seen:
            continue
        seen.add((theme, pattern))
        day = (recorded + MSK_UTC_OFFSET).date()
        group = series[theme, level]
        group.setdefault(day, Counter()).update(answered=1, correct=int(correct))
    pairs = []
    for (theme, level), by_day in series.items():
        dates = sorted(by_day)[-2:]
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
    from models import BankIssue, DailyTaskBank, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet

    end = msk_day_start_utc(now)
    start = end - timedelta(days=7)
    days = [
        dict(date=(start + MSK_UTC_OFFSET + timedelta(days=i)).date(), answered=0, correct=0)
        for i in range(7)
    ]
    daily = (
        db.session.query(DailyTaskItem.answered_at, DailyTaskItem.is_correct,
                         DailyTaskSet.class_level, DailyTaskItem.topic, DailyTaskItem.difficulty_level,
                         DailyTaskItem.task_text, DailyTaskItem.slot_kind, DailyTaskItem.is_calibration,
                         DailyTaskItem.id)
        .join(DailyTaskSet, DailyTaskSet.id == DailyTaskItem.daily_set_id)
        .filter(DailyTaskSet.user_id == user_id, DailyTaskItem.is_correct.isnot(None),
                DailyTaskItem.answered_at >= start, DailyTaskItem.answered_at < end)
    )
    direct = (
        db.session.query(BankIssue.answered_at, BankIssue.is_correct, BankIssue.subtopic,
                         BankIssue.level, DailyTaskBank.statement, BankIssue.id)
        .outerjoin(DailyTaskBank, DailyTaskBank.id == BankIssue.task_id)
        .filter(BankIssue.user_id == user_id, BankIssue.is_correct.isnot(None),
                BankIssue.answered_at >= start, BankIssue.answered_at < end)
    )
    samples = []

    def record(recorded, correct):
        day = days[(recorded - start).days]
        day['answered'] += 1
        day['correct'] += int(correct)

    for recorded, correct, grade, topic, level, text, slot, calibration, item_id in daily:
        record(recorded, correct)
        if slot == "formyla_bank" and not calibration:
            samples.append((recorded, (0, item_id), correct, grade, topic, level, text))
    for recorded, correct, theme, level, text, issue_id in direct:
        record(recorded, correct)
        samples.append((recorded, (1, issue_id), correct, grade_of_theme(theme), theme, level, text))
    answered = sum(day['answered'] for day in days)
    if not answered:
        return None
    return dict(days=days, answered=answered, correct=sum(day['correct'] for day in days),
                active=sum(day['answered'] > 0 for day in days), comparison=_comparison(samples))
