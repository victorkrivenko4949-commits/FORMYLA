"""Seven complete Moscow days of the student's saved daily-task results."""
from datetime import timedelta

from services.solved_stats import MSK_UTC_OFFSET, msk_day_start_utc


def recent_daily_activity(user_id: int, now=None):
    """Count tasks by last recorded grading time, including late answers."""
    from models import BankIssue, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet

    end = msk_day_start_utc(now)
    start = end - timedelta(days=7)
    days = [
        dict(date=(start + MSK_UTC_OFFSET + timedelta(days=i)).date(), answered=0, correct=0)
        for i in range(7)
    ]
    daily = (
        db.session.query(DailyTaskItem.answered_at, DailyTaskItem.is_correct)
        .join(DailyTaskSet, DailyTaskSet.id == DailyTaskItem.daily_set_id)
        .filter(DailyTaskSet.user_id == user_id, DailyTaskItem.is_correct.isnot(None),
                DailyTaskItem.answered_at >= start, DailyTaskItem.answered_at < end)
    )
    direct = (
        db.session.query(BankIssue.answered_at, BankIssue.is_correct)
        .filter(BankIssue.user_id == user_id, BankIssue.is_correct.isnot(None),
                BankIssue.answered_at >= start, BankIssue.answered_at < end)
    )
    for recorded, correct in daily.union_all(direct):
        day = days[(recorded - start).days]
        day['answered'] += 1
        day['correct'] += int(correct)
    answered = sum(day['answered'] for day in days)
    if not answered:
        return None
    return dict(days=days, answered=answered, correct=sum(day['correct'] for day in days),
                active=sum(day['answered'] > 0 for day in days))
