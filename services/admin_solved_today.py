"""Today's solved tasks in the admin overview. Read-only, no ranking or XP changes."""
from collections import defaultdict

from sqlalchemy import func, text

from services.solved_stats import _task_counts_by_source


SECTIONS = {
    "daily": "Задачи дня",
    "probe": "Тест по теме",
    "adaptive": "Адаптивный тест",
    "mock": "Пробники",
    "olympiad": "Олимпиадные задачи",
    "insights": "Отработка ошибок",
    "practice": "Тренажёры",
    "regular": "Обычные задачи",
}
PAGE_SIZE = 25


def solved_today(start, end, page=1):
    """Count recorded correct tasks per account within [start, end), in UTC."""
    from models import User, db
    from models_probnik_assign import ProbnikAssignment as Paper, ProbnikAssignmentAnswer as Answer
    from services import funnel

    sources = _task_counts_by_source(since=start, until=end, split_papers=True)

    # Count full marks for the submitted variant only. Swapped drafts, partial
    # credit and incomplete grading must not inflate the number of solves.
    papers = (db.session.query(Paper.user_id, Paper.id, func.count(func.distinct(Answer.task_idx)))
              .join(Answer, Answer.assignment_id == Paper.id)
              .filter(Paper.graded_at >= start, Paper.graded_at < end,
                      Paper.variant_key == Answer.variant_key, Answer.verdict == "full")
              .group_by(Paper.user_id, Paper.id))
    for uid, _, count in papers:
        sources["mock"][uid] = sources["mock"].get(uid, 0) + count

    if funnel.ENABLED:
        # Only the server records these events. Their payload is just a task id.
        # Cast JSONB to text so SQLite and PostgreSQL use the same grouping.
        rows = db.session.execute(text("""
            SELECT event, user_id, COUNT(DISTINCT CAST(props AS TEXT))
              FROM funnel_events
             WHERE created_at >= :start AND created_at < :end AND user_id IS NOT NULL
               AND event IN ('daily_probe_solved_v1', 'adaptive_solved_v1')
             GROUP BY event, user_id
        """), {"start": start, "end": end})
        for event, uid, count in rows:
            key = "probe" if event == "daily_probe_solved_v1" else "adaptive"
            if count:
                sources.setdefault(key, {})[uid] = count

    people = defaultdict(dict)
    sections = []
    for key, title in SECTIONS.items():
        bucket = sources.get(key, {})
        if not bucket:
            continue
        sections.append(dict(title=title, people=len(bucket), tasks=sum(bucket.values())))
        for uid, count in bucket.items():
            people[uid][title] = count
    sections.sort(key=lambda row: -row["tasks"])
    totals = {uid: sum(counts.values()) for uid, counts in people.items()}
    ranked = sorted(totals, key=lambda uid: (-totals[uid], uid))
    pages = max(1, (len(ranked) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(pages, page))
    ids = ranked[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    names = dict(db.session.query(User.id, User.nickname).filter(User.id.in_(ids)).all()) if ids else {}
    students = [dict(uid=uid, name=names.get(uid) or f"№ {uid}", tasks=totals[uid],
                     sections=list(people[uid].items())) for uid in ids]
    return dict(people=len(totals), tasks=sum(totals.values()), sections=sections,
                students=students, page=page, pages=pages, tests_enabled=funnel.ENABLED)
