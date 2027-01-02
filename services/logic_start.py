"""Short first lessons. The regular bank, skill measurements and tests stay intact."""
import hashlib
import json
from datetime import datetime, timedelta

from daily_tasks.models import DailyTaskItem as Item, DailyTaskSet as Daily, LogicStart, LogicRetry
from models import BankIssue, db
from services.daily_bank_link import lock_daily_issuance, claim_set_answer, credit_answer
from services.free_access import free_access_enabled
from services.logic_bank import BANK
from services import logic_practice

SOURCE = 'logic_start'
CORE = 'logic_core'
EXTRA = 'logic_extra'
_PUZZLES = {p.key: p for p in BANK}

# A different story with the same idea. The order is intentional: stairs
# leads to streetlights, then clock strikes or book gaps if already seen.
_IDEAS = (
    ('stairs', 'lantern', 'clock', 'shelf'),  # intervals
    ('cuts', 'chocolate'),                   # one cut adds one piece
    ('queue', 'train'),                      # ranks from opposite ends
    ('hands', 'net'),                        # each pair counted twice
    ('pair', 'marble'),                      # worst case before a guarantee
    ('paper', 'garden'),                     # repeated doubling
)
_PEERS = {key: group for group in _IDEAS for key in group}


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


def _seed(uid, key):
    return hashlib.sha256(f'{uid}:{key}'.encode()).digest()


def choose(uid, grade, used, level, *, first=False):
    # Never increase difficulty to meet a quota. On exhaustion offer the regular plan.
    pool = [p for p in BANK if p.key not in used and p.grade <= max(5, grade)
            and p.level <= level]
    if first:
        short = {'race', 'birds', 'cuts', 'stairs', 'queue', 'boxes', 'twins', 'elevator', 'lights'}
        pool = [p for p in pool if p.key in short]

    def rank(p):
        stable = _seed(uid, p.key)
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


def _outcomes(rows, grade, day):
    """History is already scoped to this student by history(uid)."""
    if not grade:
        return []
    entries = [r for r in rows if r.daily_set.class_level == grade
               and day - logic_practice.WINDOW <= r.daily_set.target_date <= day
               and r.slot_kind in (CORE, EXTRA) and r.reason in logic_practice.AREA
               and r.answered_at is not None and r.is_correct is not None
               and r.user_answer is not None and r.difficulty_level in (1, 2, 3)
               and not r.is_flagged and not r.is_calibration and r.status == 'answered']
    if not entries:
        return []
    ids = [r.id for r in entries]
    retries = {k for k, in db.session.query(LogicRetry.item_id).filter(LogicRetry.item_id.in_(ids))}
    ordered = sorted(entries, key=lambda r: (r.daily_set.target_date, r.answered_at, r.id))
    return [logic_practice.Outcome(
        r.daily_set.target_date, r.position, r.reason, r.difficulty_level,
        r.is_correct, r.id in retries, r.slot_kind == EXTRA) for r in ordered]


def _focus(uid, grade):
    from services.daily_task_rotation import _get_onboarding
    try:
        form = _get_onboarding(uid)
    except (AttributeError, TypeError, ValueError):
        # Older prep_state values may contain serialized non-object JSON.
        # Missing preferences should never stop the next assignment.
        return ()
    if (not isinstance(form, dict) or not form.get('completed') or not form.get('weak_priority')
            or str(form.get('class_level')) != str(grade)):
        return ()
    areas = form.get('weak_sections')
    if not isinstance(areas, list) or 'dont_know' in areas:
        return ()
    return tuple(x for x in areas if isinstance(x, str) and x in logic_practice.AREA.values())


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
    # The guest round already used this exact idea. Keep assigned sets intact.
    if lesson == 1 and getattr(user, 'curator_state', None) is not None:
        from services.intake_service import _prep_state_dict
        if 'guest_start_v1' in _prep_state_dict(user.curator_state):
            used.add('race')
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
    if rows:
        outcomes = _outcomes(rows, grade, day)
        if outcomes:
            # Preserve the exact difficulty of each existing slot, even near exhaustion.
            bank = sorted(BANK, key=lambda p: _seed(uid, p.key))
            picks = logic_practice.recommend(
                picks, bank, {r.reason for r in rows}, grade, outcomes, day, _focus(uid, grade))
    daily = Daily(user_id=uid, target_date=day, class_level=grade, status='ready',
                  generated_at=datetime.utcnow(), triggered_by=SOURCE, reason_summary='Задачи на логику')
    db.session.add(daily)
    db.session.flush()
    for i, puzzle in enumerate(picks, 1):
        add_puzzle(daily, puzzle, i, CORE)
    db.session.commit()
    return daily


def _bonus_levels(grade, used, tasks):
    """Share the same choices between the page and the locked POST."""
    # An older saved assignment can lack level metadata. Keep its exercises
    # answerable, but do not guess a grade or a difficulty for a new bonus.
    if not grade or any(t.difficulty_level not in (1, 2, 3) for t in tasks):
        return None, None
    core = max((t.difficulty_level for t in tasks if t.slot_kind == CORE), default=None)
    if core is None:
        return None, None
    levels = {p.level for p in BANK if p.grade <= max(5, grade) and p.key not in used}
    hardest = max(t.difficulty_level for t in tasks)
    # A regular bonus stays within the core difficulty. A harder one must
    # also beat today's previous bonuses, even on a repeated request.
    regular = max((n for n in levels if n <= core), default=None)
    harder = min((n for n in levels if n > hardest), default=None)
    return regular, harder


def _related_bonus(grade, tasks, used, retried):
    """Prefer an unsolved problem, then one corrected on the second try."""
    available = {p.key: p for p in BANK if p.key not in used and p.grade <= max(5, grade)}
    for task in sorted(tasks, key=lambda t: (bool(t.is_correct), -t.position)):
        if task.is_correct and task.id not in retried:
            continue
        for key in _PEERS.get(task.reason, ()):
            p = available.get(key)
            if p and p.level == task.difficulty_level:
                return p
    return None


def _first_hint(item):
    if not item or not item.hints:
        return None
    try:
        hints = json.loads(item.hints)
    except (TypeError, ValueError):
        return None
    if isinstance(hints, list) and hints and isinstance(hints[0], str):
        return hints[0].strip()
    return None


def _matching_puzzle(item):
    """A stable key can refresh wording, never the grading target or past work."""
    if not item or item.slot_kind not in (CORE, EXTRA) or item.is_flagged or item.is_calibration:
        return None
    p = _PUZZLES.get(item.reason)
    if not p or item.correct_answer != str(p.answer) or item.difficulty_level != p.level:
        return None
    if item.user_answer is not None and item.task_text != p.text:
        return None
    return p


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
    puzzle = _matching_puzzle(active)
    hint = puzzle.hint if puzzle and active.task_text != puzzle.text else _first_hint(active)
    done = sum(t.is_correct is not None for t in core)
    used = {r.reason for r in rows}
    pending = next((t for t in tasks if t.slot_kind == EXTRA and t.is_correct is None), None)
    regular = harder = None
    if core and not start.finished and not pending and len(tasks) - len(core) < 5:
        regular, harder = _bonus_levels(daily.class_level, used, tasks)
    note = None
    if core and done == len(core):
        note = logic_practice.recap(_outcomes(rows, daily.class_level, day), day)
    return dict(stats=stats, offer=offer, tasks=tasks, active=active, practice_note=note,
                puzzle=puzzle, hint=hint,
                goal=len(core), done=done, solved=sum(bool(t.is_correct) for t in core),
                finished=start.finished, can_leave=stats['day'] > 7 and not start.finished,
                pending_bonus=pending,
                can_add=regular is not None, can_harden=harder is not None)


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
    used = {t.reason for t in rows}
    regular, higher = _bonus_levels(daily.class_level, used, tasks)
    level = higher if harder else regular
    if level is None:
        return None
    p = None
    # No extra work on page load, on a compulsory problem or on “Посложнее”.
    if not harder and not extras and all(t.is_correct is not None for t in tasks):
        ids = [t.id for t in tasks if t.reason in _PEERS]
        if ids:
            retried = {r.item_id for r in LogicRetry.query.filter(LogicRetry.item_id.in_(ids))}
            p = _related_bonus(daily.class_level, tasks, used, retried)
    if p is None:
        p = choose(uid, daily.class_level, used, level)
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
    puzzle = _matching_puzzle(item)
    if not claim_set_answer(item, raw):
        return False
    # claim_set_answer matches the original stored text. Only after the claim
    # save the wording shown to the learner for both review and "Объяснить проще".
    if puzzle and item.task_text != puzzle.text:
        item.task_text = puzzle.text
        item.hints = json.dumps([puzzle.hint], ensure_ascii=False)
        item.solution = puzzle.solution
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
        # /logic redirects instead of returning the JSON used by the usual
        # submission hook. Only the server can record a solve, once per user.
        from services import funnel
        funnel.track('first_task_solved', {'ai': False, 'source': SOURCE}, user_id=uid)
    return True
