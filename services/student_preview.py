"""Support reads saved assignments only. No account switching or writes."""
from datetime import date, timedelta

from flask import abort
from sqlalchemy import func, or_

from models import User, db
from services.daily_calendar import assignments
from services.daily_debt import _today, get_debt_items


def preview_context(user_id, query):
    student = None
    if user_id is not None:
        student = db.session.get(User, user_id)
        if student is None:
            abort(404)
    elif query:
        if query.isascii() and query.isdigit() and int(query) <= 2147483647:
            student = db.session.get(User, int(query))
        else:
            key = query.casefold()
            matches = User.query.filter(or_(
                func.lower(User.email) == key,
                func.lower(User.nickname) == key,
                User.nickname == query,
            )).limit(10).all()
            if len(matches) > 1:
                return dict(query=query, matches=matches)
            student = matches[0] if matches else None
    if student is None:
        return dict(query=query, matches=[])

    today = _today()
    history = assignments(student.id, today - timedelta(days=6), today, previews=True)
    days = []
    for offset in range(7):
        when = today - timedelta(days=offset)
        saved = history.get(when, {})
        days.append(dict(date=when, tasks=saved.get('items', []),
                         solved=saved.get('solved', 0), total=saved.get('total', 0)))

    debts = []
    for row in get_debt_items(student.id, preview=True):
        due = date.fromisoformat(row['debt_until']) if row['debt_until'] else None
        before = row['original_due']
        debts.append(dict(topic=row['topic'], statement=row['task_text'],
                          issued=date.fromisoformat(row['issued_date']),
                          due=due, before=before, left=row['days_left'],
                          bonus=(due - before).days if due and before else 0))
    debts.sort(key=lambda item: item['due'] or date.max)
    return dict(student=student, days=days, debts=debts, today=today,
                extended=sum(d['bonus'] > 0 for d in debts),
                submitted=sum(t['is_answered'] for t in days[0]['tasks']))
