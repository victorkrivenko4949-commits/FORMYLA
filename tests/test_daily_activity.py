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


def test_topic_recap_across_sources_excludes_repeated_patterns_and_calibration(app):
    from models import User, db, DailyTaskBank, BankIssue
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services.daily_bank_keys import title_of_theme
    from flask import render_template

    student = User(email='week-comparison@test.invalid', nickname='recap', role='student')
    db.session.add(student)
    db.session.flush()
    uid = student.id
    end = datetime(2026, 12, 17, 21, 0)
    start = end - timedelta(days=7)
    daily = DailyTaskSet(user_id=uid, class_level=9, target_date=start.date(), status="ready")
    db.session.add(daily)
    db.session.flush()
    for pos, (dt, text, level, slot, calibration, correct) in enumerate([
        (start, "Укажите минимум 11 чисел", 2, "formyla_bank", False, False),
        (start, "Укажите минимум 12 чисел", 2, "formyla_bank", False, False),
        (start, "Второе условие", 2, "formyla_bank", False, True),
        (start + timedelta(days=1), "Укажите минимум 7 чисел", 2, "formyla_bank", False, True),
        (start + timedelta(days=2), "С новым уровнем", 3, "formyla_bank", False, True),
        (start + timedelta(days=3), "Калибровка", 2, "formyla_bank", True, False),
        (start + timedelta(days=4), "Другая шкала", 2, "mixed", False, True),
    ], 1):
        db.session.add(DailyTaskItem(daily_set_id=daily.id, position=pos, task_text=text,
                                     topic=title_of_theme("G9_T07"), difficulty_level=level,
                                     slot_kind=slot, is_calibration=calibration, user_answer="4",
                                     answered_at=dt, is_correct=correct, status="approved"))
    db.session.commit()
    assert recent_daily_activity(uid, end)["comparison"] is None
    task = DailyTaskBank(subtopic="G9_T07", section="algebra", level=2,
                         statement="Разбейте фигуру на части", answer="1", solution="x",
                         position=1, source_model="test")
    db.session.add(task)
    db.session.flush()
    db.session.add(BankIssue(user_id=uid, task_id=task.id, subtopic="G9_T07", level=2,
                             issued_date=start.date(), answered_at=end-timedelta(seconds=1),
                             user_answer="1", is_correct=True))
    db.session.commit()
    report = recent_daily_activity(uid, end)
    assert report["answered"] == 8 and report["correct"] == 5
    pair = report["comparison"]
    assert pair["grade"] == 9 and pair["level"] == 2 and pair["title"] == title_of_theme("G9_T07")
    assert pair["earlier"] == dict(date=datetime(2026, 12, 11).date(), answered=2, correct=1)
    assert pair["later"] == dict(date=datetime(2026, 12, 17).date(), answered=1, correct=1)
    with app.test_request_context("/daily_tasks/"):
        html = render_template("daily_tasks/week.html", daily_activity=report)
        assert "сложность 2" in html and "верно 1 из 2" in html and "верно 1 из 1" in html
        assert "подсказок" in html and "Разбейте" not in html


def test_topic_recap_also_reports_declines_and_never_crosses_grades():
    from services.daily_activity import _comparison

    d = datetime(2026, 12, 14)
    samples = [(d, 1, True, 9, "G9_T07", 2, "A"),
               (d+timedelta(days=1), 2, True, 9, "G9_T07", 2, "B"),
               (d+timedelta(days=2), 3, False, 9, "G9_T07", 2, "C"),
               (d+timedelta(days=3), 4, True, 10, "G9_T07", 2, "D")]
    result = _comparison(reversed(samples))
    assert result["earlier"]["date"].day == 15
    assert result["later"]["date"].day == 16 and result["later"]["correct"] == 0
    assert _comparison(samples[2:]) is None
