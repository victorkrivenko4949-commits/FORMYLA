"""Short first lessons. The regular bank, skill measurements and tests stay intact."""
import hashlib
import json
from datetime import datetime, timedelta

from daily_tasks.models import DailyTaskItem as Item, DailyTaskSet as Daily, LogicStart, LogicRetry
from models import BankIssue, db
from services.daily_bank_link import lock_daily_issuance, claim_set_answer, credit_answer
from services.free_access import free_access_enabled
from services.logic_bank import BANK

SOURCE = 'logic_start'
CORE = 'logic_core'
EXTRA = 'logic_extra'


def eligible(user):
    return (free_access_enabled() and user and user.role == 'student'
            and not user.is_guest)


def enrollment(user_id):
    return db.session.get(LogicStart, user_id) if free_access_enabled() else None


def plan_bounds(user_id, today):
    """The schedule renders seven days per request. Cache dates, including no enrollment."""
    from flask import has_request_context, request
    cache = request.environ.setdefault('formyla.logic_dates', {}) if has_request_context() else {}
    if user_id not in cache:
        start = enrollment(user_id)
        bounds = (None, None)
        if start:
            # Keep methods out of the plan until the student completes the introduction.
            end = (start.finished + timedelta(days=1) if start.finished else
                   max(start.started + timedelta(days=7), today + timedelta(days=1)))
            bounds = (start.started, end)
        cache[user_id] = bounds
    return cache[user_id]


def new_student(uid):
    from services.level_engine import get_level_by_theme
    from services.theme_probe import has_active_probe
    return not (Daily.query.filter_by(user_id=uid).first()
                or BankIssue.query.filter_by(user_id=uid).first()
                or get_level_by_theme(uid) or has_active_probe(uid))


def history(uid):
    from sqlalchemy.orm import contains_eager
    return (Item.query.join(Daily).options(contains_eager(Item.daily_set)).filter(Daily.user_id == uid, Daily.triggered_by == SOURCE)
            .order_by(Daily.target_date, Item.position).all())


def progress(rows, start, day):
    core = [r for r in rows if r.slot_kind == CORE and r.is_correct is not None]
    recent = core[-10:]
    age = (day - start.started).days
    # A later login alone must not erase the result of the first week.
    extended = any(r.daily_set.target_date >= start.started + timedelta(days=7) for r in core)
    sample = recent if extended else core
    right = sum(r.is_correct for r in sample)
    ready = age >= 7 and len(sample) >= 6 and right * 5 >= len(sample) * 4
    return dict(ready=ready, count=len(sample), right=right, recent=extended,
                day=age + 1, correct=sum(r.is_correct for r in core),
                ratio=sum(r.is_correct for r in recent) / len(recent) if recent else None)


def level_for(prior, lesson, ratio, position):
    if lesson == 1 and position == 1:
        return 1
    if ratio is not None and ratio < .6:
        return 1
    if lesson == 1:
        return 2 if prior >= 4 and position == 3 else 1
    if ratio is None:
        return 1
    if ratio < .8:
        return 2 if position == 3 and lesson >= 3 else 1
    if prior >= 4:
        return 3 if lesson >= 4 and position % 2 == 0 else 2
    if prior >= 3 and lesson >= 4:
        return 2
    return 2 if (prior >= 3 or lesson >= 4) and position % 2 == 0 else 1


def choose(uid, grade, used, level, *, first=False):
    # Never increase difficulty to meet a quota. On exhaustion offer the regular plan.
    pool = [p for p in BANK if p.key not in used and p.grade <= max(5, grade)
            and p.level <= level]
    if first:
        short = {'race', 'birds', 'cuts', 'stairs', 'queue', 'boxes', 'twins', 'elevator', 'lights'}
        pool = [p for p in pool if p.key in short]

    def rank(p):
        stable = hashlib.sha256(f'{uid}:{p.key}'.encode()).digest()
        return (-p.level, stable)
    return min(pool, key=rank, default=None)


def add_puzzle(daily, p, position, kind):
    db.session.add(Item(daily_set_id=daily.id, position=position, slot_kind=kind,
                        subject='math', topic='Логика', difficulty_level=p.level,
                        reason=p.key, task_text=p.text, correct_answer=str(p.answer),
                        solution=p.solution, hints=json.dumps([p.hint], ensure_ascii=False),
                        debt_status='optional' if kind == EXTRA else 'intro'))


def today_set(uid, day):
    return Daily.query.filter_by(user_id=uid, target_date=day).first()


def prepare(user, day, session):
    """Called after paper and rest-day checks, before the usual test gate."""
    if not eligible(user):
        return None
    uid = user.id
    current = today_set(uid, day)
    if current:
        return current if current.triggered_by == SOURCE else None
    start = enrollment(uid)
    if (start and start.finished) or session.get('today_done'):
        return None
    if not start and (not session.get('week_one') or not new_student(uid)):
        return None

    from services.daily_olympiad import user_cycle_grade
    from services.level_engine import get_state
    grade = int(user_cycle_grade(uid) or user.preferred_grade or 5)
    prior = get_state(uid)['level']
    lock_daily_issuance(uid)
    current = today_set(uid, day)
    if current:
        return current if current.triggered_by == SOURCE else None
    start = db.session.get(LogicStart, uid, populate_existing=True)
    if (start and start.finished) or BankIssue.query.filter_by(user_id=uid, issued_date=day).first():
        return None
    if not start:
        if not new_student(uid):
            return None
        start = LogicStart(user_id=uid, started=day)
        db.session.add(start)
    rows = history(uid)
    stats = progress(rows, start, day)
    if stats['ready'] and start.deferred != day:
        db.session.commit()  # release the issuance lock before rendering
        return 'offer'
    lesson = 1 + len({r.daily_set_id for r in rows})
    goal = (3, 3, 4, 5)[min(lesson, 4) - 1]
    used = {r.reason for r in rows}
    picks = []
    for pos in range(1, goal + 1):
        level = level_for(prior, lesson, stats['ratio'], pos)
        puzzle = choose(uid, grade, used, level, first=(lesson == 1 and pos == 1))
        if not puzzle:
            break
        picks.append(puzzle)
        used.add(puzzle.key)
    if not picks:
        start.finished = day
        db.session.commit()
        return None
    daily = Daily(user_id=uid, target_date=day, class_level=grade, status='ready',
                  generated_at=datetime.utcnow(), triggered_by=SOURCE, reason_summary='Задачи на логику')
    db.session.add(daily)
    db.session.flush()
    for i, puzzle in enumerate(picks, 1):
        add_puzzle(daily, puzzle, i, CORE)
    db.session.commit()
    return daily


def view(uid, day, daily, selected):
    start = enrollment(uid)
    rows = history(uid)
    stats = progress(rows, start, day)
    offer = daily == 'offer'
    tasks = [] if offer else [r for r in rows if r.daily_set_id == daily.id]
    core = [t for t in tasks if t.slot_kind == CORE]
    active = next((t for t in tasks if t.id == selected), None)
    if not active:
        active = next((t for t in tasks if t.user_answer is None), None)
    done = sum(t.is_correct is not None for t in core)
    used = {r.reason for r in rows}
    can_add = (not offer and not start.finished and len(tasks) - len(core) < 5
               and not any(t.slot_kind == EXTRA and t.is_correct is None for t in tasks))
    return dict(stats=stats, offer=offer, tasks=tasks, active=active,
                hint=json.loads(active.hints)[0] if active else None,
                goal=len(core), done=done, solved=sum(bool(t.is_correct) for t in core),
                finished=start.finished, can_leave=stats['day'] > 7 and not start.finished,
                can_add=can_add and bool(choose(uid, daily.class_level, used, 3)),
                can_harden=can_add and any(p.level >= 2 and p.grade <= max(5, daily.class_level)
                                           and p.key not in used for p in BANK))


def decide(uid, day, action):
    lock_daily_issuance(uid)
    start = db.session.get(LogicStart, uid, populate_existing=True)
    if not start or start.finished or (day - start.started).days < 7:
        return False
    ready = progress(history(uid), start, day)['ready']
    if action == 'later':
        if not ready or today_set(uid, day):
            return False
        start.deferred = day
    else:
        if action == 'promote' and (not ready or today_set(uid, day)):
            return False
        start.finished = day
        start.promoted = action == 'promote'
    db.session.commit()
    return True


def extra(uid, day, sid, harder, expected):
    lock_daily_issuance(uid)
    daily = today_set(uid, day)
    start = enrollment(uid)
    if not daily or daily.id != sid or daily.triggered_by != SOURCE or not start or start.finished:
        return None
    rows = history(uid)
    tasks = [t for t in rows if t.daily_set_id == sid]
    extras = [t for t in tasks if t.slot_kind == EXTRA]
    if not tasks or len(extras) >= 5 or expected != len(tasks):
        return None
    pending = next((t for t in extras if t.is_correct is None), None)
    if pending:
        return pending.id
    level = max(t.difficulty_level for t in tasks if t.slot_kind == CORE)
    used = {t.reason for t in rows}
    p = choose(uid, daily.class_level, used, min(3, level + int(harder)))
    if harder and (not p or p.level < 2):
        p = choose(uid, daily.class_level, used, 3)
    if not p:
        p = choose(uid, daily.class_level, used, 3)
    if not p:
        return None
    add_puzzle(daily, p, len(tasks) + 1, EXTRA)
    db.session.commit()
    return daily.items.filter_by(position=len(tasks) + 1).one().id


def answer(uid, day, item_id, raw, retry):
    lock_daily_issuance(uid)
    daily = today_set(uid, day)
    if not daily or daily.triggered_by != SOURCE:
        return False
    item = Item.query.filter_by(id=item_id, daily_set_id=daily.id).first()
    if not item or item.user_answer is not None or (item.status == 'retry') != retry:
        return False
    correct = int(raw) == int(item.correct_answer)
    if not correct and not retry:
        db.session.add(LogicRetry(item_id=item.id, attempted_at=datetime.utcnow()))
        item.status = 'retry'
        db.session.commit()
        return True
    if not claim_set_answer(item, raw):
        return False
    item.user_answer = raw
    item.is_correct = correct
    item.answered_at = datetime.utcnow()
    item.status = 'answered'
    if correct:
        credit_answer(item, uid)
    db.session.commit()
    if item.slot_kind == CORE:
        from curator.session_plan import maybe_complete_practice
        maybe_complete_practice(uid, daily.id)
    if correct:
        from services.streak_service import credit_streak_day
        credit_streak_day(uid, day)
        db.session.commit()
    return True
