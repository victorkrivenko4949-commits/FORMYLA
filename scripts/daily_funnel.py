"""Агрегаты по новым ученикам без импорта Flask, миграций и записи в базу.

python scripts/daily_funnel.py --sqlite instance/formyla.db --start 2026-12-01 --end 2026-12-15
python scripts/daily_funnel.py --postgres --start 2026-12-01 --end 2026-12-15

--postgres берёт DATABASE_URL из окружения. Даты создания аккаунтов включительно, МСК.
Из student исключаем гостей и ID 1. Строка users может появиться до ввода
кода. Активацию считаем у тех, для кого на момент снимка заполнен last_login.
Окно 24 ч отсчитываем от создания аккаунта, время первого входа неизвестно.
guest_sessions_v1 считает отдельно сеансы с каждым гостевым событием за даты
отчёта по Москве, без привязки к регистрации или идентификатору ученика.
quick_start_24h_v1 отслеживает учеников от быстрого выбора класса до решения.
Для долей указываем n учеников из eligible, pct = null при пустом знаменателе.
Первая попытка здесь означает наличие сохранённого ответа, даже неверного.
first_answer_v1 отделяет первый результат от последующего успеха за 24 часа.
При отсутствии оценки или конфликте одновременных результатов он неизвестен.
cta_path_24h_v1 отслеживает тех же учеников от нажатия кнопки открытия задач до решения.
Набор может быть выдан ещё до нажатия. Учитываем первую попытку после
нажатия, только если она была первой за сутки и задание уже было выдано.
Открытие — успешная загрузка HTML /daily_tasks, включая экраны без задач.
Готовый набор может появиться в фоне. Выдача не доказывает посещения.
CTR считается по ученикам с показом кнопки, затем кликом в первые 24 ч.
Новые клиенты отмечают совершённое после показа действие в самом клике.
Для старых клиентов учитывается только подтверждённый порядок на сервере.
answered_after_open учитывает любой строго последующий ответ ученика в этом окне.
При совпадении времени порядок не установлен. Для старых событий SQLite
без долей секунды ответ должен быть как минимум в следующую секунду.
optional_steps_24h_v1 — добровольный выбор конкретной олимпиады и завершение
теста по теме. Сохраняем первый момент каждого события и первый ответ за сутки.
Доли first_answer_after считаются среди совершивших соответствующее действие.
Группы first_answers_by_steps делят ответивших по событиям до первого ответа.
neither_recorded включает прямой путь и возможные пропуски наблюдений.
D1/D7 — среди активных в день создания доля тех, у кого снова было активное
время на сайте ровно на 1-й/7-й календарный день. Учитываем только полные дни.
Отдельный ряд answer_returns_among_d0_answerers_msk учитывает только
дни с отправкой ответа, среди ответивших в день создания. Время ответа
берём из сохранённой записи, при перезаписи раннюю попытку можно потерять.
Пустые или отсутствующие журналы наблюдений дают null. На интервалах с
отключённым сбором или пропусками в журналах метрики могут быть занижены.
"""
import argparse
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

DAY = timedelta(days=1)
MSK = timedelta(hours=3)


@contextmanager
def read_only(sqlite_path=None):
    if sqlite_path is not None:
        uri = Path(sqlite_path).resolve(strict=True).as_uri() + '?mode=ro'
        engine = create_engine('sqlite://', creator=lambda: sqlite3.connect(uri, uri=True))
    else:
        url = make_url(os.environ['DATABASE_URL'])
        if url.get_backend_name() not in ('postgres', 'postgresql'):
            raise ValueError('Ожидался PostgreSQL в DATABASE_URL')
        engine = create_engine(url.set(drivername='postgresql+psycopg'))
    try:
        with engine.connect() as conn:
            if sqlite_path is not None:
                conn.exec_driver_sql('PRAGMA query_only=ON')
                conn.exec_driver_sql('BEGIN')
            else:
                conn.exec_driver_sql('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            yield conn
    finally:
        engine.dispose()


def _utc(value):
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _record_first(events, uid, value):
    """Use the latest possible instant when an old SQLite event lacks fractions."""
    when = _utc(value)
    if isinstance(value, str) and len(value) == 19:
        when = when.replace(microsecond=999999)
    events[uid] = min(events.get(uid, when), when)


def _rate(n, eligible):
    return {'n': n, 'eligible': eligible, 'pct': round(100 * n / eligible, 2) if eligible else None}


def _flag(props, key):
    """JSONB may already be decoded. Only an explicit boolean is a marker."""
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except ValueError:
            return False
    return isinstance(props, dict) and props.get(key) is True


def _after_view(props):
    return _flag(props, 'after_view')


def _guest_sessions(conn, params):
    # Count each observed step independently. Browser requests can arrive out of
    # order or straddle the date boundary. Do not infer a missing client event.
    counts = dict(conn.execute(text("""
        SELECT event, COUNT(DISTINCT anon_id) FROM funnel_events
         WHERE created_at >= :lo AND created_at < :hi
           AND anon_id IS NOT NULL AND anon_id <> '' AND user_id IS NULL
           AND event IN ('guest_start_shown_v1', 'guest_start_attempt_v1',
                         'guest_start_done_v1', 'guest_start_save_v1', 'guest_start_saved_v1')
         GROUP BY event
    """), params).all())
    if not counts:
        return None
    return {step: counts.get(f'guest_start_{step}_v1', 0)
            for step in ('shown', 'attempt', 'done', 'save', 'saved')}


def _first_results(verdicts, solved):
    """The first recorded response may be ungraded or have conflicting ties."""
    right = {uid for uid, ok in verdicts.items() if ok is True}
    wrong = {uid for uid, ok in verdicts.items() if ok is False}
    known = len(right) + len(wrong)
    return {
        'unknown_among_answerers': _rate(len(verdicts) - known, len(verdicts)),
        'correct_among_known': _rate(len(right), known),
        'solved_after_incorrect': _rate(len(wrong & solved), len(wrong)),
    }


def _path_steps(started, issued, first_answer):
    """Student-level sequence. A task may already have been generated in the background."""
    assigned = started.keys() & issued.keys()
    attempts = {uid for uid in assigned if uid in first_answer
                and first_answer[uid] > started[uid] and first_answer[uid] >= issued[uid]}
    return assigned, attempts


def _cta_path(yes, already_issued, issued, first_answer, solved):
    assigned, attempts = _path_steps(yes, issued, first_answer)
    return {
        'issued_among_yes': _rate(len(assigned), len(yes)),
        'already_issued_among_issued': _rate(len(already_issued), len(assigned)),
        'first_answer_after_yes_among_issued': _rate(len(attempts), len(assigned)),
        'solved_among_path_answerers': _rate(len(attempts & solved), len(attempts)),
    }


def _optional_steps(first_answer, saved, completed, eligible):
    if not saved and not completed:
        return None

    def before(events):
        return {uid for uid, ts in events.items() if uid in first_answer and ts < first_answer[uid]}

    focus, probe = before(saved), before(completed)
    n = len(first_answer)
    return {
        'olympiad_saved': {'observed': _rate(len(saved), eligible),
                           'first_answer_after': _rate(len(focus), len(saved))},
        'probe_completed': {'observed': _rate(len(completed), eligible),
                            'first_answer_after': _rate(len(probe), len(completed))},
        'first_answers_by_steps': {
            'both': _rate(len(focus & probe), n),
            'olympiad_only': _rate(len(focus - probe), n),
            'probe_only': _rate(len(probe - focus), n),
            'neither_recorded': _rate(n - len(focus | probe), n),
        },
    }


def _observed_paths(events, accounts, now):
    """Deduplicate by account, and require ordered steps in one session or one paper."""
    eligible = {uid: _utc(ts) for uid, ts, _ in accounts if _utc(ts) + DAY <= now}
    logged_in = {uid for uid, _, login in accounts if login}
    requests, accepted, errors, cooldown = set(), set(), set(), set()
    viewed, entered, after_view = set(), set(), set()
    measurable = set()
    # Cumulative account totals and the current delivery are different.
    # A failed resend can lead to a GET of the error page in the same session.
    pending, active = set(), {}
    no_session = set()
    help_users = {'daily_hint_open_v1': set(), 'daily_solution_open_v1': set()}
    shown, opened, reviewed = set(), set(), set()
    for uid, name, stamp, props, session_id in events:
        if uid not in eligible or not eligible[uid] <= _utc(stamp) < eligible[uid] + DAY:
            continue
        if name.startswith('login_code_'):
            key = (uid, session_id or None)
            if name == 'login_code_request_v1':
                requests.add(uid)
                pending.add(key)
                if not session_id:
                    no_session.add(uid)
            elif name == 'login_code_accepted_v1':
                active.pop(key, None)
                if key not in pending:
                    continue
                pending.remove(key)
                accepted.add(uid)
                if not session_id:
                    no_session.add(uid)
                    continue
                measurable.add(uid)
                active[key] = 'accepted'
            elif name in ('login_code_unavailable_v1', 'login_code_failed_v1'):
                active.pop(key, None)
                if key in pending:
                    pending.remove(key)
                    errors.add(uid)
            elif name == 'login_code_cooldown_v1':
                # No new letter was sent. The previously accepted code still works.
                if key in pending:
                    pending.remove(key)
                    cooldown.add(uid)
            elif name == 'login_code_view_v1' and key in active and key not in pending:
                viewed.add(uid)
                active[key] = 'viewed'
            elif name == 'login_code_success_v1' and uid in logged_in and uid in requests:
                entered.add(uid)
                if active.pop(key, None) == 'viewed' and key not in pending:
                    after_view.add(uid)
                pending.discard(key)
            continue
        if uid not in logged_in:
            continue
        if isinstance(props, str):
            try:
                props = json.loads(props)
            except ValueError:
                continue
        if not isinstance(props, dict):
            continue
        if name in help_users:
            if props.get('source') in ('bank', 'set') and type(props.get('task_id')) is int:
                help_users[name].add(uid)
            continue
        # A click on a second problem must not confirm a view of the first one.
        identifiers = [props.get(k) for k in ('issued_date', 'source', 'slug', 'grade', 'code', 'number')]
        if any(type(x) not in (int, str) or not x for x in identifiers):
            continue
        exercise = (uid, *identifiers)
        if name == 'daily_example_shown_v1':
            shown.add(exercise)
        elif name == 'daily_example_open_v1' and exercise in shown:
            opened.add(exercise)
        elif name == 'daily_example_review_v1' and exercise in opened:
            reviewed.add(exercise)
    result = {}
    if requests:
        result['email_code_24h_v1'] = {
            'requested': _rate(len(requests), len(eligible)),
            'provider_accepted': _rate(len(accepted), len(requests)),
            'had_send_failure': _rate(len(errors), len(requests)),
            'had_cooldown': _rate(len(cooldown), len(requests)),
            'missing_session_marker': len(no_session),
            'viewed_in_sending_session': _rate(len(viewed), len(measurable)),
            'signed_in_after_view': _rate(len(after_view), len(viewed)),
            'signed_in_among_requesters': _rate(len(entered), len(requests)),
        }
    if shown or any(help_users.values()):
        count = lambda records: len({row[0] for row in records})
        result['learning_support_24h_v1'] = {
            'hint_opened': _rate(len(help_users['daily_hint_open_v1']), len(logged_in & eligible.keys())),
            'solution_opened': _rate(len(help_users['daily_solution_open_v1']), len(logged_in & eligible.keys())),
            'archive_opened_among_shown': _rate(count(opened), count(shown)),
            'archive_reviewed_among_opened': _rate(count(reviewed), count(opened)),
        }
    return result


def report(conn, start, end, *, as_of=None, exclude_ids=()):
    now = _utc(as_of or datetime.now(timezone.utc))
    today = (now + MSK).date()
    if not start <= end <= today:
        raise ValueError('Ожидается start <= end <= сегодня (МСК)')
    params = {
        'lo': datetime.combine(start, datetime.min.time()) - MSK,
        'return_stop': min(now, datetime.combine(end + 8 * DAY, datetime.min.time()) - MSK),
        'hi': min(now, datetime.combine(end + DAY, datetime.min.time()) - MSK),
        'stop': min(now, datetime.combine(end + 2 * DAY, datetime.min.time()) - MSK),
    }
    if conn.dialect.name == 'sqlite':
        # SQLAlchemy text() не типизирует параметры. Не полагаемся на
        # устаревшие адаптеры datetime в sqlite3, сохраняем границы суток.
        params = {name: ts.isoformat(' ') for name, ts in params.items()}

    # Section activity is stored as a Moscow calendar date, not a UTC timestamp.
    params['first_day'] = start
    params['after_last_day'] = min(today, end + 8 * DAY)
    if conn.dialect.name == 'sqlite':
        for key in ('first_day', 'after_last_day'):
            params[key] = params[key].isoformat()

    cohort = """WITH students AS (
        SELECT id, created_at, last_login IS NOT NULL AS has_login FROM users
        WHERE role = 'student' AND NOT is_guest AND id <> 1
          AND created_at >= :lo AND created_at < :hi
    ) """
    def rows(query):
        return conn.execute(text(cohort + query), params)

    excluded = set(exclude_ids)
    accounts = [(uid, ts, logged_in) for uid, ts, logged_in in rows(
        'SELECT id, created_at, has_login FROM students'
    ) if uid not in excluded]
    signup = {uid: _utc(ts) for uid, ts, logged_in in accounts if logged_in}
    mature = {uid for uid, ts in signup.items() if ts + DAY <= now}

    def in_window(uid, ts):
        return uid in mature and ts is not None and signup[uid] <= _utc(ts) < signup[uid] + DAY

    # Оба источника хранят итог проверки на самой задаче. Не считаем
    # неудачную генерацию без задач или повторный ответ отдельным учеником.
    bank, sets, answered, correct = set(), set(), set(), set()
    answer_days = set()
    first_issue, first_verdict = {}, {}
    first_answer, last_answer = {}, {}
    saved, completed = {}, {}
    tables = set(inspect(conn).get_table_names())
    # The first error precedes the final verdict. Include both in time order
    # when deciding whether the student recovered after a first mistake.
    retries = """
        UNION ALL
        SELECT s.id, 'set', d.generated_at, r.attempted_at, FALSE
        FROM students s JOIN daily_task_sets d ON d.user_id = s.id
        JOIN daily_task_items i ON i.daily_set_id = d.id
        JOIN logic_retries r ON r.item_id = i.id
        WHERE r.attempted_at >= :lo AND r.attempted_at < :return_stop
    """ if 'logic_retries' in tables else ''
    for uid, source, issued, answer, ok in rows("""
        SELECT s.id, 'bank', b.created_at, b.answered_at, b.is_correct
        FROM students s JOIN bank_issues b ON b.user_id = s.id
        WHERE (b.created_at >= :lo AND b.created_at < :stop)
           OR (b.answered_at >= :lo AND b.answered_at < :return_stop)
        UNION ALL
        SELECT s.id, 'set', d.generated_at, i.answered_at, i.is_correct
        FROM students s JOIN daily_task_sets d ON d.user_id = s.id
        JOIN daily_task_items i ON i.daily_set_id = d.id
        WHERE (d.generated_at >= :lo AND d.generated_at < :stop)
           OR (i.answered_at >= :lo AND i.answered_at < :return_stop)
    """ + retries):
        if in_window(uid, issued):
            (bank if source == 'bank' else sets).add(uid)
            issued_at = _utc(issued)
            first_issue[uid] = min(first_issue.get(uid, issued_at), issued_at)
        if uid in signup and answer is not None:
            timestamp = _utc(answer)
            if signup[uid] <= timestamp < now:
                answer_days.add((uid, (timestamp + MSK).date()))
        if in_window(uid, answer):
            answered.add(uid)
            verdict = bool(ok) if ok is not None else None
            if uid not in first_answer or timestamp < first_answer[uid]:
                first_answer[uid], first_verdict[uid] = timestamp, verdict
            elif timestamp == first_answer[uid] and first_verdict[uid] != verdict:
                first_verdict[uid] = None
            last_answer[uid] = max(last_answer.get(uid, timestamp), timestamp)
            if ok:
                correct.add(uid)

    def among_mature(group):
        return _rate(len(group), len(mature))

    metrics = {
        'eligible': len(mature),
        'bank_issued': among_mature(bank),
        'set_generated_with_items': among_mature(sets),
        'either_source': among_mature(bank | sets),
        'answered': among_mature(answered),
        'solved': among_mature(correct),
        'solved_among_answerers': _rate(len(correct), len(answered)),
        'first_answer_v1': _first_results(first_verdict, correct),
        'cta_path_24h_v1': None,
        'daily_page_opened': None,
        'intake_done': None,
        'cta_shown': None,
        'cta_yes_among_shown': None,
        'cta_later_among_shown': None,
        'daily_controls_v1': None,
    }
    # services/page_views.py удаляет историю старше 90 дней.
    if 'page_views' in tables and conn.execute(text('SELECT 1 FROM page_views LIMIT 1')).first():
        covered = {uid for uid in mature if signup[uid] >= now - 90 * DAY}
        opened = {uid for uid, ts in rows("""
            SELECT s.id, p.created_at FROM students s JOIN page_views p ON p.user_id = s.id
            WHERE p.path IN ('/daily_tasks', '/daily_tasks/')
              AND p.created_at >= :lo AND p.created_at < :stop
        """) if uid in covered and in_window(uid, ts)}
        metrics['daily_page_opened'] = _rate(len(opened), len(covered))

    guest_sessions = None
    if 'funnel_events' in tables and conn.execute(text('SELECT 1 FROM funnel_events LIMIT 1')).first():
        done, shown, later = set(), set(), set()
        yes, already_issued = {}, set()
        quick = {}
        controls = {key: (set(), {}) for key in ('next', 'review', 'week', 'archive', 'card')}
        # Legacy offline snapshots can omit the props column.
        columns = {col["name"] for col in inspect(conn).get_columns("funnel_events")}
        if 'anon_id' in columns:
            guest_sessions = _guest_sessions(conn, params)
        payload = "f.props" if "props" in columns else "NULL"
        marker = "f.anon_id" if "anon_id" in columns else "NULL"
        observations = rows(f"""
            SELECT s.id, f.event, f.created_at, {payload}, {marker}
            FROM students s JOIN funnel_events f ON f.user_id = s.id
            WHERE f.event IN ('login_code_request_v1', 'login_code_accepted_v1',
                'login_code_unavailable_v1', 'login_code_failed_v1', 'login_code_cooldown_v1',
                'login_code_view_v1', 'login_code_success_v1', 'daily_hint_open_v1',
                'daily_solution_open_v1', 'daily_example_shown_v1', 'daily_example_open_v1',
                'daily_example_review_v1')
              AND f.created_at >= :lo AND f.created_at < :stop ORDER BY f.created_at, f.id
        """)
        metrics.update(_observed_paths(observations, accounts, now))
        for uid, event, ts, props in rows(f"""
            SELECT s.id, f.event, f.created_at, {payload}
            FROM students s JOIN funnel_events f ON f.user_id = s.id
            WHERE f.event IN ('daily_olympiad_saved_v1', 'daily_probe_completed_v1',
                              'intake_done', 'daily_tasks_start_shown',
                              'daily_tasks_start_yes', 'daily_tasks_start_later',
                              'daily_next_v1_shown', 'daily_next_v1_open',
                              'daily_review_v1_shown', 'daily_review_v1_open',
                              'daily_archive_v1_shown', 'daily_archive_v1_open',
                              'daily_card_v1_shown', 'daily_card_v1_open',
                              'daily_week_v1_shown', 'daily_week_v1_open')
              AND f.created_at >= :lo AND f.created_at < :stop ORDER BY f.created_at, f.id
        """):
            if not in_window(uid, ts):
                continue
            if event == 'daily_olympiad_saved_v1':
                _record_first(saved, uid, ts)
                continue
            if event == 'daily_probe_completed_v1':
                _record_first(completed, uid, ts)
                continue
            if '_v1_' in event:
                name, stage = event.removeprefix('daily_').split('_v1_')
                impressions, opens = controls[name]
                if stage == 'shown' or _after_view(props):
                    impressions.add(uid)
                if stage == 'open' and uid in impressions:
                    _record_first(opens, uid, ts)
                continue
            if event == 'intake_done':
                done.add(uid)
                if _flag(props, 'quick_start'):
                    _record_first(quick, uid, ts)
            elif event == 'daily_tasks_start_shown':
                shown.add(uid)
            else:
                if _after_view(props):
                    shown.add(uid)
                if uid not in shown:
                    continue
                if event == 'daily_tasks_start_yes':
                    if uid not in yes and uid in first_issue and first_issue[uid] < _utc(ts):
                        already_issued.add(uid)
                    _record_first(yes, uid, ts)
                else:
                    later.add(uid)
        # The presence of unrelated funnel events does not imply CTA tracking.
        if done:
            metrics['intake_done'] = among_mature(done)
        if quick:
            assigned, attempts = _path_steps(quick, first_issue, first_answer)
            metrics['quick_start_24h_v1'] = {
                'selected_class': among_mature(quick),
                'issued': _rate(len(assigned), len(quick)),
                'answered': _rate(len(attempts), len(assigned)),
                'solved': _rate(len(attempts & correct), len(attempts)),
            }
        if shown:
            metrics['cta_path_24h_v1'] = _cta_path(yes, already_issued, first_issue, first_answer, correct)
            metrics.update(cta_shown=among_mature(shown),
                           cta_yes_among_shown=_rate(len(yes), len(shown)),
                           cta_later_among_shown=_rate(len(later), len(shown)))

        if any(impressions for impressions, _ in controls.values()):
            observed = {}
            for name, (impressions, opens) in controls.items():
                if not impressions:
                    observed[name] = None
                    continue
                measurement = {'opened_among_shown': _rate(len(opens), len(impressions))}
                if name == 'next':
                    followed = sum(uid in last_answer and last_answer[uid] > ts
                                   for uid, ts in opens.items())
                    measurement['answered_after_open'] = _rate(followed, len(opens))
                observed[name] = measurement
            metrics['daily_controls_v1'] = observed

    def return_rates(days):
        starters = {(uid, (ts + MSK).date()) for uid, ts in signup.items()
                    if (uid, (ts + MSK).date()) in days}
        result = {}
        for offset in (1, 7):
            complete = {(uid, day + offset * DAY) for uid, day in starters
                        if day + offset * DAY < today}
            result[f'd{offset}'] = _rate(len(days & complete), len(complete))
        return result

    retention = {'d1': None, 'd7': None}
    if 'site_time_sections' in tables:
        active = {(uid, date.fromisoformat(str(day))) for uid, day in rows("""
            SELECT s.id, a.day FROM students s JOIN site_time_sections a ON a.user_id = s.id
            WHERE a.section = 'general' AND a.seconds > 0
              AND a.day >= :first_day AND a.day < :after_last_day
        """)}
        if active:
            retention = return_rates(active)

    return {'start_msk': str(start), 'end_msk': str(end), 'as_of_utc': now.isoformat() + 'Z',
            'guest_sessions_v1': guest_sessions,
            'created_student_accounts': len(accounts), 'with_recorded_login': len(signup),
            'activation_24h': metrics, 'returns_among_d0_active_msk': retention,
            'optional_steps_24h_v1': _optional_steps(first_answer, saved, completed, len(mature)),
            'answer_returns_among_d0_answerers_msk': return_rates(answer_days)}


def weekly_summary(conn, start, end, *, exclude_ids=(), as_of=None):
    """Fixed-width aggregate lines for consoles. Preserve denominators and missing signals."""
    now = as_of or datetime.now(timezone.utc)
    if start > end:
        raise ValueError('Ожидается start <= end')

    def fraction(metric):
        return '-' if metric is None else f"{metric['n']}/{metric['eligible']}"

    yield 'MSK signup dates | created/login | measured 24h and returns'
    while start <= end:
        stop = min(start + 6 * DAY, end)
        data = report(conn, start, stop, as_of=now, exclude_ids=exclude_ids)
        a = data['activation_24h']
        r = data['answer_returns_among_d0_answerers_msk']
        s = data['optional_steps_24h_v1'] or {}
        yield (f"{start}..{stop} | {data['created_student_accounts']}/"
               f"{data['with_recorded_login']} | 24h eligible {a['eligible']}")
        yield (f"  intake {fraction(a['intake_done'])}  CTA {fraction(a['cta_yes_among_shown'])}"
               f"  opened {fraction(a['daily_page_opened'])}")
        yield (f"  goal {fraction(s.get('olympiad_saved', {}).get('observed'))}"
               f"  test {fraction(s.get('probe_completed', {}).get('observed'))}"
               f"  issued {fraction(a['either_source'])}")
        yield (f"  answered {fraction(a['answered'])}  solved {fraction(a['solved'])}"
               f"  first correct {fraction(a['first_answer_v1']['correct_among_known'])}")
        yield f"  answered again D1 {fraction(r['d1'])}  D7 {fraction(r['d7'])}"
        guests = data['guest_sessions_v1']
        if guests:
            yield (f"  guest sessions by event date | shown {guests['shown']}  tried {guests['attempt']}"
                   f"  done {guests['done']}")
            yield f"  guest save requests {guests['save']}  saved {guests['saved']}"
        quick = a.get('quick_start_24h_v1')
        if quick:
            yield (f"  quick start {fraction(quick['selected_class'])}  issued {fraction(quick['issued'])}"
                   f"  answered {fraction(quick['answered'])}  solved {fraction(quick['solved'])}")
        login = a.get('email_code_24h_v1')
        if login:
            yield (f"  mail requested {fraction(login['requested'])}"
                   f"  accepted {fraction(login['provider_accepted'])}"
                   f"  send error {fraction(login['had_send_failure'])}")
            yield (f"  viewed {fraction(login['viewed_in_sending_session'])}"
                   f"  signed in after view {fraction(login['signed_in_after_view'])}"
                   f"  missing marker {login['missing_session_marker']}")
        learning = a.get('learning_support_24h_v1')
        if learning:
            yield (f"  hint {fraction(learning['hint_opened'])}"
                   f"  solution {fraction(learning['solution_opened'])}"
                   f"  archive {fraction(learning['archive_opened_among_shown'])}"
                   f"  review {fraction(learning['archive_reviewed_among_opened'])}")
        start = stop + DAY


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--sqlite', type=Path, metavar='PATH')
    source.add_argument('--postgres', action='store_true')
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--exclude-id', type=int, action='append', default=[],
                        help='Дополнительный служебный аккаунт. Можно повторять. ID 1 исключён всегда.')
    parser.add_argument('--weekly-summary', action='store_true',
                        help='Краткий текст по 7 дней от даты start, последняя группа может быть короче.')
    args = parser.parse_args()
    with read_only(args.sqlite) as conn:
        if args.weekly_summary:
            for line in weekly_summary(conn, args.start, args.end, exclude_ids=args.exclude_id):
                print(line)
            return
        result = report(conn, args.start, args.end, exclude_ids=args.exclude_id)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
