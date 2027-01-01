"""Unique learners by observed intake step. All timestamps in storage are UTC."""
from collections import Counter
from datetime import timedelta
from itertools import groupby
import json
import logging

from sqlalchemy import bindparam, inspect, text

from scripts.daily_funnel import _utc
from services.admin_first_lesson import _snapshot
from services.admin_intake_entry import entry_report

QUESTIONS = {
    'class': 'Класс',
    'goal': 'Цель подготовки',
    'experience': 'Опыт участия в олимпиадах',
    'time': 'Время на занятия',
    'weak_sections': 'Сложные разделы',
    'commitment': 'Готовность заниматься каждый день',
}
RETIRED = {'time', 'commitment'}
PREFERENCES = ('goal', 'experience', 'weak_sections')
TASKS = {f'anchor_{i}': f'Задача {i}' for i in range(1, 6)}
EVENTS = (
    'intake_step_v1', 'intake_answer', 'intake_anchor_answer_v1',
    'intake_anchor_skip_v1', 'intake_skip', 'intake_done',
    'intake_finish_v1', 'intake_preference_v1',
)
INACTIVITY = timedelta(hours=24)


def _props(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _aggregate(events, cutoff):
    """Rows ordered by user, then time and event ID. Retain no account data.

    One status for the last observed run per student. Answers are independent
    unique counts, even for a student who goes back, restarts, or resumes a
    run that began last week. Do not infer a question from a gap in counts.
    """
    issued, answered, skipped, optional = (Counter() for _ in range(4))
    before, after, totals = Counter(), Counter(), Counter()
    for _, rows in groupby(events, lambda r: r[0]):
        seen, sent, passed, settings = set(), set(), set(), set()
        last = None
        historical = adult = False
        for _, role, event, timestamp, raw in rows:
            props = _props(raw)
            qid = props.get('step' if event == 'intake_step_v1' else 'qid')
            if not isinstance(qid, str):
                qid = None
            if role != 'student' or (event == 'intake_finish_v1' and props.get('track') == 'role'):
                adult = True
                continue
            if event == 'intake_preference_v1':
                if qid in PREFERENCES:
                    settings.add(qid)
                continue  # A profile edit is not an intake or a restart.
            if event in ('intake_done', 'intake_finish_v1'):
                state = 'finished'
            elif event == 'intake_skip':
                state = 'deferred'
            elif event == 'intake_step_v1' and (qid in QUESTIONS or qid in TASKS):
                seen.add(qid)
                state = 'before'
            elif event == 'intake_answer' and qid in QUESTIONS:
                sent.add(qid)
                historical |= props.get('track') not in ('quick', 'full')
                state = 'after'
            elif event == 'intake_anchor_answer_v1' and qid in TASKS:
                sent.add(qid)
                state = 'after'
            elif event == 'intake_anchor_skip_v1' and qid in TASKS:
                passed.add(qid)
                state = 'deferred'
            else:
                # Invalid and old unlabelled answers cannot identify a step.
                if event != 'intake_answer':
                    continue
                state = 'unidentified'
            last = state, qid, timestamp
        if adult:
            totals['other_roles'] += 1
            continue
        optional.update(settings)
        if not last:
            continue
        totals['people'] += 1
        totals['responded'] += bool(sent)
        totals['legacy'] += historical
        issued.update(seen)
        answered.update(sent)
        skipped.update(passed)
        state, qid, timestamp = last
        if state in ('finished', 'deferred'):
            totals[state] += 1
        elif cutoff - _utc(timestamp) < INACTIVITY:
            totals['recent'] += 1
        else:
            totals['stopped'] += 1
            if state == 'unidentified':
                totals['unidentified'] += 1
            else:
                (before if state == 'before' else after)[qid] += 1

    def row(key, label):
        return dict(key=key, label=label, retired=key in RETIRED,
                    issued=issued[key] or None, answered=answered[key],
                    before=before[key] if issued[key] else None,
                    after=after[key], skipped=skipped[key])

    return dict(
        **{key: totals[key] for key in ('people', 'responded', 'finished', 'recent', 'deferred',
                                       'stopped', 'unidentified', 'other_roles', 'legacy')},
        questions=[row(k, v) for k, v in QUESTIONS.items()
                   if k not in RETIRED or issued[k] or answered[k]],
        tasks=[row(k, v) for k, v in TASKS.items()] if any(
            issued[k] or answered[k] or skipped[k] for k in TASKS) else [],
        preferences=[dict(label=QUESTIONS[k], count=optional[k]) for k in PREFERENCES]
                    if optional else [],
    )


def intake_report(engine, start, stop, now):
    """Half-open date range, frozen at the report time or the end of a past period."""
    cutoff = min(stop, now)
    if cutoff <= start:
        return None
    with _snapshot(engine) as conn:
        schema = inspect(conn)
        if not {'users', 'funnel_events'} <= set(schema.get_table_names()):
            return None
        for name, required in (('users', {'id', 'role', 'is_guest'}),
                               ('funnel_events', {'id', 'user_id', 'event', 'created_at', 'props'})):
            if not required <= {c['name'] for c in schema.get_columns(name)}:
                return None
        query = text("""
            SELECT f.user_id, u.role, f.event, f.created_at, f.props
              FROM funnel_events f JOIN users u ON u.id = f.user_id
             WHERE f.created_at >= :start AND f.created_at < :stop
               AND f.event IN :events AND u.id <> 1 AND NOT u.is_guest
               AND u.role IN ('student', 'parent', 'teacher')
             ORDER BY f.user_id, f.created_at, f.id
        """).bindparams(bindparam('events', expanding=True))
        params = dict(start=start, stop=cutoff, events=EVENTS)
        if conn.dialect.name == 'postgresql':
            # This consumer reads the complete cursor even when the report is large.
            conn.exec_driver_sql('SET LOCAL cursor_tuple_fraction = 1.0')
        with conn.execute(query.execution_options(yield_per=1000), params) as rows:
            result = _aggregate(rows, cutoff)
        try:
            result['entry'] = entry_report(conn, schema, start, cutoff)
        except Exception as exc:
            # The question counts are still useful if a separate ledger is unavailable.
            logging.getLogger(__name__).warning('Intake entry report unavailable (%s)', type(exc).__name__)
            result['entry'] = None
        return result
