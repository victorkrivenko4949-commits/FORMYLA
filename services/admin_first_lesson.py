"""Fixed, fully observed signup windows for the admin first-lesson page."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
from threading import Lock
from time import monotonic

from flask import current_app
from sqlalchemy import inspect

from scripts import daily_funnel

MSK = timezone(daily_funnel.MSK)
DAY = daily_funnel.DAY
CACHE_SECONDS = 300


@contextmanager
def _snapshot(engine):
    """Use a separate transaction, leaving the login session and its pool settings alone."""
    if engine.dialect.name == 'sqlite' and engine.url.database not in (None, '', ':memory:'):
        # The CLI opens this file using mode=ro and never pools it with application writers.
        with daily_funnel.read_only(engine.url.database) as conn:
            yield conn
        return

    with engine.connect() as conn:
        if conn.dialect.name == 'postgresql':
            conn.exec_driver_sql('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            conn.exec_driver_sql("SET LOCAL statement_timeout = '5s'")
            yield conn
        elif conn.dialect.name == 'sqlite':
            # In-memory SQLite has no file to reopen. Preserve query_only on the shared handle.
            previous = conn.exec_driver_sql('PRAGMA query_only').scalar_one()
            try:
                conn.exec_driver_sql('PRAGMA query_only=ON')
                conn.exec_driver_sql('BEGIN')
                yield conn
            finally:
                conn.rollback()
                if not previous:
                    conn.exec_driver_sql('PRAGMA query_only=OFF')
        else:
            raise ValueError('Unsupported first-lesson database')


def _counts(rate):
    # Do not keep full report payloads. Unknown, 0/0 and 0/N have different meanings.
    if rate is not None:
        return int(rate['n']), int(rate['eligible'])
    return None


def _week(conn, now, end, *, returns):
    start = end - 6 * DAY
    data = daily_funnel.report(conn, start, end, as_of=now)
    activation = data['activation_24h']
    first = activation['first_answer_v1']
    path = activation['cta_path_24h_v1'] or {}
    result = {
        'dates': f'{start:%d.%m.%Y} – {end:%d.%m.%Y}',
        'login': (int(data['with_recorded_login']), int(data['created_student_accounts'])),
        'attempt': _counts(activation['answered']),
        'solved': _counts(activation['solved']),
        'first_correct': _counts(first['correct_among_known']),
        'unknown': _counts(first['unknown_among_answerers']),
        'recovered': _counts(first['solved_after_incorrect']),
        'shown': _counts(activation['cta_shown']),
        'clicked': _counts(activation['cta_yes_among_shown']),
        'issued': _counts(path.get('issued_among_yes')),
        'attempt_after_click': _counts(path.get('first_answer_after_yes_among_issued')),
        'path_solved': _counts(path.get('solved_among_path_answerers')),
    }
    if returns:
        for day in ('d1', 'd7'):
            result['answer_' + day] = _counts(data['answer_returns_among_d0_answerers_msk'][day])
            result['activity_' + day] = _counts(data['returns_among_d0_active_msk'][day])
    else:
        guests = data.get('guest_sessions_v1')
        result['guests'] = {key: int(guests[key]) for key in (
            'shown', 'attempt', 'done', 'save', 'saved')} if guests else None
        quick = activation.get('quick_start_24h_v1')
        result['quick'] = {key: _counts(quick[key]) for key in (
            'selected_class', 'issued', 'answered', 'solved')} if quick else None
        mail = activation.get('email_code_24h_v1')
        result['email'] = {key: _counts(mail[key]) for key in (
            'requested', 'provider_accepted', 'had_send_failure', 'viewed_in_sending_session',
            'signed_in_after_view', 'signed_in_among_requesters')} if mail else None
        if mail:
            result['missing_marker'] = int(mail['missing_session_marker'])
            if mail['provider_accepted']['n'] and not mail['viewed_in_sending_session']['eligible']:
                result['email']['viewed_in_sending_session'] = None
                result['email']['signed_in_after_view'] = None
    return result


def first_lesson(engine):
    """At most one aggregate snapshot per app worker. Never use query-string dates."""
    cache = current_app.extensions.setdefault('admin_first_lesson', {'lock': Lock()})
    with cache['lock']:
        now = datetime.now(timezone.utc)
        local = now.astimezone(MSK)
        today = local.date()
        if cache.get('day') == today and monotonic() < cache['until']:
            return cache['snapshot']

        # Yesterday's last signup may not have had 24 hours yet. D7 must end before today.
        with _snapshot(engine) as conn:
            # Admin statistics remains navigable before the daily-task schema is installed.
            schema = inspect(conn)
            required = {'users', 'daily_task_sets', 'daily_task_items', 'bank_issues'}
            if not required.issubset(schema.get_table_names()):
                return None
            if 'last_login' not in {col['name'] for col in schema.get_columns('users')}:
                return None
            snapshot = {
                'as_of': local,
                'recent': _week(conn, now, today - 2 * DAY, returns=False),
                'latest': _week(conn, now, today - 8 * DAY, returns=True),
                'previous': _week(conn, now, today - 15 * DAY, returns=True),
            }
            if 'logic_starts' in schema.get_table_names():
                raw = conn.exec_driver_sql('SELECT MIN(started) FROM logic_starts').scalar()
                if raw:
                    launch = date.fromisoformat(str(raw))
                    snapshot['launch'] = launch
                    # Exclude launch day and wait until D7 ends for the entire post-launch week.
                    if today >= launch + 15 * DAY:
                        snapshot['change'] = (
                            _week(conn, now, launch - DAY, returns=True),
                            _week(conn, now, launch + 7 * DAY, returns=True),
                        )
        cache.update(day=today, until=monotonic() + CACHE_SECONDS, snapshot=snapshot)
        return snapshot
