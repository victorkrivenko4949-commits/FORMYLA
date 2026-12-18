from datetime import datetime, timedelta

from services.daily_activity import recent_daily_activity


def test_seven_complete_days_are_scoped_and_exclude_today(app):
    from models import User, db, DailyTaskBank, BankIssue
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from flask import render_template

    student = User(email='week@test.invalid', nickname='week', role='student')
    other = User(email='other-week@test.invalid', nickname='other-week', role='student')
    db.session.add_all([student, other])
    db.session.flush()
    uid = student.id
    now = datetime(2026, 12, 17, 21, 0)
    start = now - timedelta(days=7)
    assert recent_daily_activity(uid, now) is None
    daily = DailyTaskSet(user_id=uid, target_date=start.date(), status='ready')
    db.session.add(daily)
    db.session.flush()
    for pos, (dt, ok) in enumerate([
        (start - timedelta(seconds=1), True),
        (start, True),
        (start, False),
        (start + timedelta(days=3), None),
        (now, True),
    ], 1):
        db.session.add(DailyTaskItem(daily_set_id=daily.id, position=pos, task_text='Daily',
                                     user_answer='1', answered_at=dt, is_correct=ok, status='approved'))
    for i, owner in enumerate([uid, other.id], 1):
        task = DailyTaskBank(subtopic='G9_T07', section='algebra', level=2,
                             statement=f'Task {i}', answer='4', solution='x', position=i, source_model='test')
        db.session.add(task)
        db.session.flush()
        db.session.add(BankIssue(user_id=owner, task_id=task.id, subtopic='G9_T07', level=2,
                                 issued_date=start.date(), answered_at=now - timedelta(seconds=1),
                                 user_answer='4', is_correct=True))
    db.session.commit()

    report = recent_daily_activity(uid, now)
    assert (report['active'], report['correct'], report['answered']) == (2, 2, 3)
    assert [d['answered'] for d in report['days']] == [2, 0, 0, 0, 0, 0, 1]
    assert [d['correct'] for d in report['days']] == [1, 0, 0, 0, 0, 0, 1]
    assert recent_daily_activity(other.id, now)['answered'] == 1
    with app.test_request_context('/daily_tasks/'):
        html = render_template('daily_tasks/week.html', daily_activity=report)
        assert '11.12' in html and '17.12' in html and '18.12' not in html
        assert 'верно 2 из 3' in html and html.count('<time ') == 7
        assert not render_template('daily_tasks/week.html', daily_activity=None).strip()
