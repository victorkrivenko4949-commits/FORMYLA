"""Daily assignment history, by issue date. Grading time belongs to the activity view."""
from collections import defaultdict

from services.daily_bank_keys import title_of_theme
from services.daily_bank_link import linked_task_id
from utils.math_text_fixer import wrap_bare_math


def _preview(text):
    text = wrap_bare_math((text or "").strip())
    return text if len(text) <= 220 else text[:220].rstrip() + "…"


def assignments(user_id, start, end, *, previews=False):
    """Fetch one month in three bounded queries. Never load answers or solutions."""
    from models import BankIssue, DailyTaskBank, db
    from daily_tasks.models import DailyTaskItem as Item, DailyTaskSet as DailySet
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    periods = (db.session.query(DailySet.id, DailySet.target_date, DailySet.status)
               .filter(DailySet.user_id == user_id,
                       DailySet.target_date.between(start, end)).order_by(DailySet.id).all())
    dates = {row.id: row.target_date for row in periods}
    grouped = defaultdict(dict)
    states = {}
    for row in periods:
        states[row.target_date] = (row.id, row.status)
    if dates:
        items = db.session.query(Item.daily_set_id, Item.id, Item.position, Item.is_correct,
                                 Item.gemini_spec_json)
        if previews:
            items = items.add_columns(Item.task_text, Item.subject, Item.topic, Item.difficulty_level,
                                      Item.answered_at, Item.user_answer.isnot(None).label("submitted"))
        for item in items.filter(Item.daily_set_id.in_(dates)).order_by(Item.position, Item.id):
            date = dates[item.daily_set_id]
            linked = linked_task_id(item.gemini_spec_json)
            key = ("bank", linked) if linked else ("set", item.id)
            entry = dict(is_correct=item.is_correct)
            if previews:
                entry.update(id=item.id, position=item.position, source="set", topic=item.topic,
                             subject=item.subject, difficulty_level=item.difficulty_level,
                             preview=_preview(item.task_text), answered_at=item.answered_at,
                             is_answered=item.submitted or item.is_correct is not None)
            grouped[date][key] = entry
    issues = (db.session.query(BankIssue.issued_date, BankIssue.id, BankIssue.task_id, BankIssue.is_correct)
              .filter(BankIssue.user_id == user_id, BankIssue.issued_date.between(start, end)))
    if previews:
        issues = (issues.outerjoin(DailyTaskBank, DailyTaskBank.id == BankIssue.task_id)
                  .add_columns(DailyTaskBank.statement, BankIssue.level, BankIssue.subtopic,
                               BankIssue.answered_at, BankIssue.user_answer.isnot(None).label("submitted")))
    for issue in issues.order_by(BankIssue.id):
        date = issue.issued_date
        key = ("bank", issue.task_id)
        previous = grouped[date].get(key)
        # Match only an explicit cross-store link. Never merge by equal IDs of unrelated tables.
        if previous is not None and (previous["is_correct"] is not None or issue.is_correct is None):
            continue
        entry = dict(is_correct=issue.is_correct)
        if previews:
            topic = title_of_theme(issue.subtopic)
            if not topic and issue.subtopic.startswith(PROBNIK_BANK_PREFIX):
                topic = "Пробник"
            entry.update(id=issue.id, position=previous["position"] if previous else len(grouped[date])+1,
                         source="bank", topic=topic or "Математика", subject="math",
                         difficulty_level=issue.level, preview=_preview(issue.statement),
                         answered_at=issue.answered_at, is_answered=issue.submitted or issue.is_correct is not None)
        grouped[date][key] = entry
        states.setdefault(date, (None, "ready"))
    result = {}
    for date, (set_id, status) in states.items():
        rows = list(grouped[date].values())
        report = dict(daily_set_id=set_id, status=status, total=len(rows),
                      solved=sum(r["is_correct"] is True for r in rows))
        if previews:
            for row in rows:
                if row["answered_at"]:
                    row["answered_at"] = row["answered_at"].isoformat() + "Z"
            report["items"] = rows
        result[date] = report
    return result
