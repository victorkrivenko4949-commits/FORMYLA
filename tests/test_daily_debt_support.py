"""Regression coverage for the time-limited daily debt adjustment."""
from datetime import date, timedelta
import hmac


def test_support_week(test_user, monkeypatch):
    from flask import current_app
    from models import BankIssue, User, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services import daily_debt as debt
    from tests.test_daily_debt_bank_path import _make_bank_tasks

    start = date(2026, 12, 24)
    day = timedelta(days=1)
    monkeypatch.setattr(debt, '_today', lambda: start)
    monkeypatch.setattr(current_app._get_current_object(), 'secret_key', 'test-key')
    msg = f'daily-debt:{start}:{test_user.email.upper().casefold()}'
    monkeypatch.setattr(debt, '_SUPPORT_TAG', hmac.digest(b'test-key', msg.encode(), 'sha256').hex())
    other = User(email='unrelated@example.invalid')
    db.session.add(other)
    db.session.flush()
    ids = _make_bank_tasks(count=6)
    for user in (test_user, other):
        for task_id, age in zip(ids, [15, 14, 8, 1, 0, 2]):
            issued = start - age * day
            answer = 'submitted' if age == 2 else None
            db.session.add(BankIssue(user_id=user.id, task_id=task_id, issued_date=issued,
                                     subtopic='s1', level=3, user_answer=answer))
            parent = DailyTaskSet(user_id=user.id, target_date=issued)
            db.session.add(DailyTaskItem(daily_set=parent, position=1, task_text='test',
                                        user_answer=answer))
    db.session.commit()

    def check(user, expected):
        debt.refresh_debt_for_user(user.id)
        rows = debt.get_debt_items(user.id)
        assert len(rows) == 2 * len(expected)
        assert debt.get_debt_count(user.id) == len(expected)
        for source in ('bank', 'set'):
            actual = {r['issued_date']: (r['days_left'], r['debt_until'])
                      for r in rows if r['task_source'] == source}
            assert actual == {(start - age * day).isoformat():
                              (left, (debt._today() + left * day).isoformat())
                              for age, left in expected.items()}

    check(test_user, {14: 0, 8: 6, 1: 13})
    check(test_user, {14: 0, 8: 6, 1: 13})
    check(other, {1: 6})
    monkeypatch.setattr(debt, '_today', lambda: start + day)
    check(test_user, {8: 5, 1: 12, 0: 6})
    monkeypatch.setattr(debt, '_today', lambda: start + 13 * day)
    check(test_user, {1: 0})
    monkeypatch.setattr(debt, '_today', lambda: start + 14 * day)
    check(test_user, {})
