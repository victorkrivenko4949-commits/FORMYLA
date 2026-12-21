"""Bank tasks leave active debt after seven days but remain in the calendar."""
from datetime import date, timedelta


def test_bank_debt_cutoff_preserves_issue_history(test_user, monkeypatch):
    from models import BankIssue, db
    from services import daily_calendar, daily_debt
    from tests.test_daily_debt_bank_path import _make_bank_tasks

    today = date(2026, 3, 5)
    monkeypatch.setattr(daily_debt, '_today', lambda: today)
    current, yesterday, last_day, expired, answered = _make_bank_tasks(count=5)
    for task_id, age in [(current, 0), (yesterday, 1), (last_day, 7), (expired, 8), (answered, 2)]:
        db.session.add(BankIssue(
            user_id=test_user.id, task_id=task_id, subtopic='s1', level=3,
            issued_date=today - timedelta(days=age),
            user_answer='wrong' if task_id == answered else None,
            is_correct=False if task_id == answered else None,
        ))
    db.session.commit()

    rows = daily_debt.get_debt_items(test_user.id)
    assert {row['id']: row['days_left'] for row in rows} == {yesterday: 6, last_day: 0}
    old_date = today - timedelta(days=8)
    history = daily_calendar.assignments(test_user.id, old_date, old_date)
    assert history[old_date]['total'] == 1
    assert history[old_date]['solved'] == 0
