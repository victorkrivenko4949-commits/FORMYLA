# -*- coding: utf-8 -*-
"""FUNNEL_V1 (18.10.2026) — своя воронка вместо Яндекс Метрики/Директа.

Что делает:
  * таблица funnel_events — события воронки и монетизации;
  * before_request: anon_id в session, первый визит в сессии → событие `visit`
    с referrer и ?ref=/utm_* и классификацией источника;
  * сигнал flask_login.user_logged_in → `signup` для подтверждённой регистрации;
    для остальных способов входа — действующая проверка возраста аккаунта.
    Источник первого визита копируется в users.acq_source/acq_ref;
  * серверные обёртки существующих view-функций (без правки шаблонов):
      шаги анкеты из ответа сервера, подтверждения записей из intake_service,
      /daily_tasks/<id>/submit и /submit_ai → `first_task_solved`;
  * POST /api/ev — клиентские события из белого списка;
  * window.track(name, props) — вставляется в HTML after_request'ом (как
    трекер в services/site_stats.py), base.html не правим;
  * новые цели Метрики доступны ученику после регистрации или в JSON ответа;
  * payment_success(...) — для вызова из webhook ЮKassa (задача 19.10).

Откат: FUNNEL_ENABLED=0 — ни таблиц, ни хуков, ни маршрутов.
Любая ошибка БД — fail-open (сайт не падает, событие теряется).
Не трогает серии, XP, лидерборд, друзей, чат.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import Blueprint, current_app, g, jsonify, make_response, request, session
from flask_login import current_user, user_logged_in
from itsdangerous import Signer
from sqlalchemy import text

logger = logging.getLogger(__name__)

bp = Blueprint('funnel', __name__)

ENABLED = os.environ.get('FUNNEL_ENABLED', '1') != '0'
SIGNUP_WINDOW = timedelta(minutes=2)
SIGNUP_GOAL_TTL = timedelta(days=1)

UTM_KEYS = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'yclid')
# события, которые считаются «первыми» и дедуплицируются по (user_id, event)
ONCE_EVENTS = ('signup', 'intake_done', 'first_task_solved')
# Только успешные ответы сервера. Повторы сводятся по ученику в отчёте.
DAILY_SERVER_EVENTS = ('daily_olympiad_saved_v1', 'daily_probe_completed_v1')
# Anonymous browser events. Only the server can confirm a save or a transfer.
GUEST_CLIENT_EVENTS = ('guest_start_shown_v1', 'guest_start_attempt_v1', 'guest_start_done_v1')
# События зарегистрированных пользователей, доступные через /api/ev
DAILY_CONTROL_EVENTS = tuple(
    f'daily_{action}_v1_{stage}'
    for action in ('next', 'review', 'week', 'archive', 'card')
    for stage in ('shown', 'open')
)
CLIENT_EVENTS = DAILY_CONTROL_EVENTS + ('limit_hit', 'paywall_view',
                 'subscribe_view', 'founder_offer_click', 'mock_start', 'mock_complete',
                 'daily_tasks_start_shown', 'daily_tasks_start_yes', 'daily_tasks_start_later')
SOURCES = ('tg', 'teacher', 'parent', 'referral', 'organic', 'social', 'direct_visit', 'internal',
           'yandex_direct')

_SEARCH_HOSTS = ('yandex.', 'ya.ru', 'google.', 'bing.com', 'duckduckgo.', 'mail.ru/search', 'go.mail.ru')
_SOCIAL_HOSTS = ('vk.com', 'vk.ru', 't.me', 'telegram.', 'ok.ru', 'dzen.ru', 'youtube.', 'youtu.be', 'rutube.')

INJECT_TAG = ('<script>window.track=function(n,p){try{fetch("/api/ev",{method:"POST",'
              'credentials:"same-origin",headers:{"Content-Type":"application/json"},'
              'body:JSON.stringify({event:n,props:p||{}}),keepalive:true});}catch(e){}};</script>')


# ──────────────────────────── helpers ────────────────────────────
def _db():
    from models import db
    return db


def _is_pg() -> bool:
    try:
        return _db().engine.dialect.name == 'postgresql'
    except Exception:
        return False


def msk_now() -> datetime:
    return datetime.utcnow() + timedelta(hours=3)


_tables_ready = False


def ensure_tables() -> None:
    """Создаёт таблицу/индексы и поля users (идемпотентно, PG и SQLite)."""
    global _tables_ready
    if _tables_ready or not ENABLED:
        return
    db = _db()
    pg = _is_pg()
    serial = 'SERIAL PRIMARY KEY' if pg else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    ts_default = 'TIMESTAMP NOT NULL DEFAULT NOW()' if pg else 'DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP'
    props_type = 'JSONB' if pg else 'TEXT'
    stmts = [
        f"""CREATE TABLE IF NOT EXISTS funnel_events (
                id {serial},
                user_id INTEGER,
                anon_id VARCHAR(36),
                event VARCHAR(40) NOT NULL,
                props {props_type},
                source VARCHAR(40),
                ref VARCHAR(80),
                path VARCHAR(200),
                referrer VARCHAR(300),
                created_at {ts_default}
            )""",
        "CREATE INDEX IF NOT EXISTS ix_fe_event_created ON funnel_events (event, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_fe_user ON funnel_events (user_id)",
        "CREATE INDEX IF NOT EXISTS ix_fe_anon ON funnel_events (anon_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_fe_user_once ON funnel_events (user_id, event) "
        "WHERE event IN ('signup','intake_done','first_task_solved') AND user_id IS NOT NULL",
        """CREATE TABLE IF NOT EXISTS funnel_email_registrations (
               user_id INTEGER PRIMARY KEY,
               user_created_at TIMESTAMP NOT NULL
           )""",
        """CREATE TABLE IF NOT EXISTS metrika_signup_pending (
               user_id INTEGER PRIMARY KEY,
               ticket VARCHAR(36) NOT NULL,
               expires_at TIMESTAMP NOT NULL
           )""",
    ]
    user_cols = [
        ('acq_source', 'VARCHAR(40)'),
        ('acq_ref', 'VARCHAR(80)'),
        ('invited_by', 'INTEGER'),
    ]
    try:
        for s in stmts:
            db.session.execute(text(s))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning('funnel.ensure_tables: %r', e)
        return
    for col, typ in user_cols:
        try:
            if pg:
                db.session.execute(text(f'ALTER TABLE users ADD COLUMN IF NOT EXISTS {col} {typ}'))
            else:
                cols = [r[1] for r in db.session.execute(text('PRAGMA table_info(users)')).fetchall()]
                if col not in cols:
                    db.session.execute(text(f'ALTER TABLE users ADD COLUMN {col} {typ}'))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning('funnel.ensure_tables users.%s: %r', col, e)
    _tables_ready = True


def classify_source(ref: str | None, utm: dict | None, referrer: str | None) -> str:
    """Classify a visit using explicit acquisition markers and then its referrer."""
    ref = (ref or '').strip().lower()
    utm = utm or {}
    src = (utm.get('utm_source') or '').strip().lower()
    medium = (utm.get('utm_medium') or '').strip().lower()
    if (re.fullmatch(r'[1-9][0-9]{0,19}', utm.get('yclid') or '')
            or (src == 'yandex' and medium == 'cpc')):
        return 'yandex_direct'
    if ref:
        if ref.startswith(('tg', 'telegram')):
            return 'tg'
        if ref.startswith('teacher'):
            return 'teacher'
        if ref.startswith('parent'):
            return 'parent'
        if ref.startswith(('u_', 'ref_', 'friend')):
            return 'referral'
    if src:
        if 'telegram' in src or src in ('tg', 't.me'):
            return 'tg'
        if 'vk' in src or 'ok.ru' in src or 'youtube' in src or 'dzen' in src:
            return 'social'
        return 'referral' if 'ref' in src else 'social'
    host = ''
    try:
        host = (urlparse(referrer or '').netloc or '').lower()
    except Exception:
        host = ''
    if not host:
        return 'direct_visit'
    own = (request.host or '').lower() if request else ''
    if own and (host == own or host.endswith('formyla.net') or host.endswith('onrender.com')):
        return 'internal'
    if any(h in host for h in _SEARCH_HOSTS):
        return 'organic'
    if any(h in host for h in _SOCIAL_HOSTS):
        return 'tg' if ('t.me' in host or 'telegram' in host) else 'social'
    return 'referral'


def _user_id_or_none():
    try:
        if current_user.is_authenticated and not getattr(current_user, 'is_guest', False):
            return int(current_user.id)
    except Exception:
        pass
    return None


def track(event: str, props: dict | None = None, user_id: int | None = None,
          source: str | None = None, ref: str | None = None, *,
          signup_ticket: str | None = None) -> bool:
    """Записать событие. Возвращает True, если строка вставлена. Fail-open."""
    if not ENABLED or not event:
        return False
    db = _db()
    try:
        ensure_tables()
        uid = user_id if user_id is not None else _user_id_or_none()
        acq = session.get('acq') or {} if session else {}
        src = source or acq.get('source')
        rf = (ref or acq.get('ref') or '')[:80]
        path = (request.path if request else '')[:200]
        referrer = ((request.referrer if request else '') or '')[:300]
        if event.startswith('intake_'):
            # The referring URL and campaign tag can contain arbitrary input.
            referrer = rf = None
        # Auth events may arrive with sensitive input or referral links.
        if event.startswith("login_code_"):
            props, referrer, rf = {}, None, None
            # Autofill or a cached login form may submit before the first
            # tracked GET. Give that request and its redirect one marker.
            if event in ("login_code_request_v1", "login_code_browser_v1") and request and not session.get("anon_id"):
                session["anon_id"] = str(uuid.uuid4())
        anon_id = session.get('anon_id') if session else None
        if event.startswith('guest_start_'):
            # A guest-specific marker groups the steps, including the final
            # transfer, without reusing the login or signup key in the table.
            if not anon_id:
                return False
            signer = Signer(current_app.secret_key, salt='guest-start-v1')
            anon_id = signer.get_signature(anon_id).decode('ascii')[:36]
            uid = src = rf = path = referrer = None
            props = {}
        payload = json.dumps(props or {}, ensure_ascii=False)
        # Ответы сохраняются в UTC с микросекундами. SQLite обрезает
        # CURRENT_TIMESTAMP до секунды, а PostgreSQL NOW() берёт начало
        # транзакции. Для этапов занятия используем одни часы с ответами.
        stamp = None
        if event.startswith(("daily_", "login_code_", "guest_start_", "intake_")) or event == "first_task_solved":
            stamp = datetime.utcnow().isoformat(" ", timespec="microseconds")
        if _is_pg():
            stamp_sql = 'CAST(:stamp AS TIMESTAMP)' if stamp else 'DEFAULT'
            sql = ('INSERT INTO funnel_events (user_id, anon_id, event, props, source, ref, path, referrer, created_at) '
                   f'VALUES (:u, :a, :e, CAST(:p AS JSONB), :s, :r, :path, :rr, {stamp_sql}) ON CONFLICT DO NOTHING')
        else:
            sql = ('INSERT OR IGNORE INTO funnel_events (user_id, anon_id, event, props, source, ref, path, referrer, created_at) '
                   'VALUES (:u, :a, :e, :p, :s, :r, :path, :rr, COALESCE(:stamp, CURRENT_TIMESTAMP))')
        res = db.session.execute(text(sql), {
            'u': uid, 'a': anon_id,
            'e': str(event)[:40], 'p': payload, 's': (src or None),
            'r': (rf or None), 'path': path, 'rr': referrer or None,
            'stamp': stamp,
        })
        inserted = res.rowcount == 1
        if inserted and event == 'signup' and signup_ticket:
            now = datetime.utcnow()
            db.session.execute(text(
                'DELETE FROM metrika_signup_pending WHERE expires_at <= :now'
            ), {'now': now})
            db.session.execute(text(
                'INSERT INTO metrika_signup_pending (user_id, ticket, expires_at) VALUES (:u, :t, :exp)'
            ), {'u': uid, 't': signup_ticket, 'exp': now + SIGNUP_GOAL_TTL})
        db.session.commit()
        return inserted
    except Exception as e:
        db.session.rollback()
        logger.warning('funnel.track(%s): %r', event, e)
        return False


def payment_success(user_id: int, plan_code: str, amount, payment_id: str | None = None,
                    props: dict | None = None) -> bool:
    """Вызывать из webhook ЮKassa после подтверждения платежа (идемпотентно по payment_id)."""
    p = dict(props or {})
    p.update({'plan': plan_code, 'amount': float(amount or 0), 'payment_id': payment_id})
    if payment_id:
        try:
            ensure_tables()
            like = f'%"payment_id": "{payment_id}"%'
            r = _db().session.execute(text(
                "SELECT 1 FROM funnel_events WHERE event = 'payment_success' AND CAST(props AS TEXT) LIKE :l LIMIT 1"
            ), {'l': like}).first()
            if r:
                return False
        except Exception:
            _db().session.rollback()
    return track('payment_success', p, user_id=user_id)


# ──────────────────────────── hooks ────────────────────────────
def _capture_visit():
    """Первый запрос в сессии: anon_id, источник, событие visit."""
    try:
        if request.method != 'GET':
            return
        p = request.path or ''
        if p.startswith(('/static/', '/api/', '/sw.js', '/site.webmanifest', '/favicon', '/admin/')):
            return
        if 'anon_id' not in session:
            session['anon_id'] = str(uuid.uuid4())
            session.permanent = True
        ref = (request.args.get('ref') or '')[:80] or None
        utm = {k: request.args.get(k)[:120] for k in UTM_KEYS if request.args.get(k)}
        if ref or utm:
            if 'acq' not in session:
                session['acq'] = {'source': classify_source(ref, utm, request.referrer),
                                  'ref': (ref or utm.get('utm_campaign') or utm.get('utm_source') or '')[:80] or None}
        if session.get('visit_logged'):
            return
        session['visit_logged'] = True
        acq = session.get('acq') or {}
        src = acq.get('source') or classify_source(None, None, request.referrer)
        if 'acq' not in session:
            session['acq'] = {'source': src, 'ref': None}
        track('visit', {'utm': utm} if utm else None, source=src, ref=acq.get('ref'))
    except Exception as e:
        logger.debug('funnel._capture_visit skipped: %r', e)


def mark_signup(user) -> None:
    """Provide an authoritative registration result for the upcoming login."""
    g.funnel_signup_user_id = user.id if user is not None else None


def record_email_registration(user) -> None:
    """Keep creation proof with the unverified user, in the account transaction."""
    if not ENABLED:
        return
    try:
        with _db().session.begin_nested():
            _db().session.execute(text(
                'INSERT INTO funnel_email_registrations (user_id, user_created_at) VALUES (:u, :created) '
                'ON CONFLICT (user_id) DO UPDATE SET user_created_at = excluded.user_created_at'
            ), {'u': user.id, 'created': user.created_at})
    except Exception as exc:
        logger.warning('funnel: could not record email registration: %r', exc)


def confirm_email_registration(user) -> None:
    """Claim the first verified email sign-in, regardless of which browser issued the code."""
    if not ENABLED:
        return
    try:
        with _db().session.begin_nested():
            result = _db().session.execute(text(
                'DELETE FROM funnel_email_registrations WHERE user_id = :u AND user_created_at = :created'
            ), {'u': user.id, 'created': user.created_at})
        if result.rowcount == 1:
            mark_signup(user)
    except Exception as exc:
        logger.warning('funnel: could not confirm email registration: %r', exc)


def _is_student(user) -> bool:
    return (user.is_authenticated and not getattr(user, 'is_guest', False)
            and getattr(user, 'role', None) == 'student'
            and not getattr(user, 'is_admin', False))


def _take_metrika_goals():
    pending = session.get('_metrika_signup')
    if not pending or request.method == 'HEAD':
        return []
    user_id, ticket, expires_at = pending
    if not _is_student(current_user) or user_id != current_user.id or expires_at <= time.time():
        session.pop('_metrika_signup', None)
        return []
    try:
        # Claim in a short transaction independent of the page's ORM session.
        with _db().engine.begin() as conn:
            result = conn.execute(text(
                'DELETE FROM metrika_signup_pending WHERE user_id = :u AND ticket = :t AND expires_at > :now'
            ), {'u': user_id, 't': ticket, 'now': datetime.utcnow()})
        session.pop('_metrika_signup', None)
        if result.rowcount == 1:
            g.metrika_signup_delivered = True
            return ['signup']
    except Exception as exc:
        logger.warning('funnel: could not deliver signup goal: %r', exc)
    return []


def _on_login(sender, user, **extra):
    """Use explicit registrations and retain the historical heuristic for internal attribution."""
    try:
        signup_determined = 'funnel_signup_user_id' in g
        new_signup = g.pop('funnel_signup_user_id', None) == user.id
        if signup_determined and not new_signup:
            return
        created = getattr(user, 'created_at', None)
        if not new_signup and (not created or datetime.utcnow() - created > SIGNUP_WINDOW):
            return
        via = 'telegram' if getattr(user, 'telegram_id', None) else 'email'
        ticket = str(uuid.uuid4()) if new_signup and _is_student(user) else None
        inserted = track('signup', {'via': via, 'role': getattr(user, 'role', None)},
                         user_id=user.id, signup_ticket=ticket)
        if inserted:
            if ticket:
                session['_metrika_signup'] = (user.id, ticket, time.time() + SIGNUP_GOAL_TTL.total_seconds())
            acq = session.get('acq') or {}
            _db().session.execute(text(
                'UPDATE users SET acq_source = :s, acq_ref = :r WHERE id = :u AND acq_source IS NULL'
            ), {'s': acq.get('source') or 'direct_visit', 'r': (acq.get('ref') or '')[:80] or None, 'u': user.id})
            _db().session.commit()
            try:  # PAGE_VIEWS_V1: путь гостя до регистрации → к аккаунту
                from services.page_views import link_anon_to_user
                link_anon_to_user(session.get('anon_id'), user.id)
            except Exception as e:  # noqa: BLE001
                logger.debug('funnel: link_anon_to_user: %r', e)
    except Exception as e:
        _db().session.rollback()
        logger.warning('funnel._on_login: %r', e)


def _json_of(resp):
    try:
        r = resp[0] if isinstance(resp, tuple) else resp
        return r.get_json(silent=True) if hasattr(r, 'get_json') else None
    except Exception:
        return None


def _issued_intake_step(data):
    """Only a server-issued question or diagnostic position, never a request field."""
    if data.get('done') is not False or data.get('error'):
        return None
    qid = (data.get('question') or {}).get('id')
    if qid in ('class', 'goal', 'experience', 'weak_sections'):
        quick = qid == 'class' and data.get('total_questions') == 1
        return {'step': qid, 'track': 'quick' if quick else 'full'}
    index = (data.get('anchor') or {}).get('anchor_idx')
    if type(index) is int and 1 <= index <= 5:
        return {'step': f'anchor_{index}', 'track': 'full'}
    return None


def _wrap_intake(app):
    for ep in ('intake.start_intake', 'intake.intake_back', 'intake.answer_intake',
               'intake.submit_intake_anchor', 'intake.skip_intake', 'intake.preferences'):
        orig = app.view_functions.get(ep)
        if orig is None or getattr(orig, '_funnel_wrapped', False):
            continue

        def make(o):
            def wrapper(*a, **kw):
                resp = o(*a, **kw)
                try:
                    if request.method != 'POST' or _user_id_or_none() is None:
                        return resp
                    # A retry can return the next question or a stored result with HTTP 200.
                    # Only a fresh commit supplies these events (including a 303 preference).
                    commits = request.environ.pop('formyla.intake_commits', ())
                    for event, props in commits:
                        track(event, props)
                    if not 200 <= make_response(resp).status_code < 300:
                        return resp
                    data = _json_of(resp)
                    if not isinstance(data, dict) or data.get('error'):
                        return resp
                    if request.endpoint == 'intake.skip_intake':
                        track('intake_skip')
                        return resp
                    step = _issued_intake_step(data)
                    if step:
                        track('intake_step_v1', step)
                    # Keep the legacy once-per-user event. Merely reopening a completed
                    # questionnaire via /start is not a completion.
                    if (data.get('done') and data.get('result')
                            and (request.endpoint in ('intake.answer_intake', 'intake.submit_intake_anchor')
                                 or any(name == 'intake_finish_v1' for name, _ in commits))):
                        res = data.get('result') or {}
                        props = {'daily_tasks': res.get('daily_tasks')}
                        if res.get('quick_start') is True:
                            props['quick_start'] = True
                        else:
                            props['anchors_correct'] = res.get('anchors_correct')
                        track('intake_done', props)
                except Exception as e:
                    logger.debug('funnel intake wrapper: %r', e)
                return resp
            wrapper.__name__ = getattr(o, '__name__', 'view')
            wrapper._funnel_wrapped = True
            return wrapper
        app.view_functions[ep] = make(orig)


def _wrap_daily_submit(app):
    """Оборачиваем /daily_tasks/<id>/submit и /submit_ai по правилам url_map."""
    targets = []
    for rule in app.url_map.iter_rules():
        r = str(rule.rule)
        if r.startswith('/daily_tasks/') and (r.endswith('/submit') or r.endswith('/submit_ai')):
            targets.append(rule.endpoint)
    for ep in set(targets):
        orig = app.view_functions.get(ep)
        if orig is None or getattr(orig, '_funnel_wrapped', False):
            continue

        def make(o):
            def wrapper(*a, **kw):
                resp = o(*a, **kw)
                try:
                    response = make_response(resp)
                    data = _json_of(response)
                    if (200 <= response.status_code < 300 and isinstance(data, dict)
                            and data.get('is_correct') is True and not data.get('already_answered')
                            and data.get('status') not in ('already_answered', 'error')
                            and data.get('success') is not False and not data.get('error')
                            and not data.get('retryable')
                            and _user_id_or_none() is not None
                            and track('first_task_solved', {'ai': request.path.endswith('/submit_ai')})
                            and _is_student(current_user)):
                        data['metrika_goals'] = ['first_task_solved']
                        response.set_data(current_app.json.response(data).get_data())
                        response.cache_control.no_store = True
                        return response
                except Exception as e:
                    logger.debug('funnel daily wrapper: %r', e)
                return resp
            wrapper.__name__ = getattr(o, '__name__', 'view')
            wrapper._funnel_wrapped = True
            return wrapper
        app.view_functions[ep] = make(orig)


def _daily_milestones(resp):
    """Фиксировать сохранение, а не клик, открытие итогов или отказ в доступе."""
    if request.method != 'POST':
        return resp
    try:
        # choose_focus возвращает 303 после set_daily_focus и обновления цикла.
        # Пустой slug означает общую подготовку. Текст формы не сохраняем.
        if (request.endpoint == 'daily_tasks.choose_focus' and resp.status_code == 303
                and request.form.get('slug', '').strip()):
            track('daily_olympiad_saved_v1')
        elif (request.endpoint in ('prep.prep_answer', 'prep.probe_submit')
              and resp.status_code == 200):
            # Оба обработчика возвращают done только после фиксации результата
            # среза и отметки о пройденной теме в одной транзакции.
            data = _json_of(resp)
            if isinstance(data, dict) and not data.get('error'):
                if data.get('done') is True:
                    track('daily_probe_completed_v1')
                if (data.get('ai_feedback') or {}).get('verdict') == 'correct':
                    # The probe state disappears after question five. Keep only the
                    # accepted task identifier, never the answer, text or photo.
                    body = request.get_json(silent=True) if request.is_json else request.form
                    track('daily_probe_solved_v1', {'task_id': int(body['task_id'])})
        elif request.endpoint == 'check_adaptive_answer' and resp.status_code == 200:
            data = _json_of(resp)
            if isinstance(data, dict) and data.get('status') == 'success' and data.get('score') == 1:
                body = request.get_json(silent=True) or {}
                track('adaptive_solved_v1', {'task_id': int(body['task_id'])})
    except Exception as exc:
        logger.debug('funnel daily milestones skipped: %r', exc)
    return resp


# ──────────────────────────── API ────────────────────────────
@bp.route('/api/ev', methods=['POST'])
def api_event():
    data = request.get_json(silent=True)
    ev = data.get('event') if isinstance(data, dict) else None
    if ev in GUEST_CLIENT_EVENTS:
        if not session.get('anon_id') or _user_id_or_none() is not None:
            return jsonify(ok=False), 401
        return jsonify(ok=track(ev))
    if _user_id_or_none() is None:
        return jsonify(ok=False), 401
    if ev not in CLIENT_EVENTS:
        return jsonify(ok=False, error='event_not_allowed'), 400
    props = data.get('props') if isinstance(data.get('props'), dict) else {}
    if ev in DAILY_CONTROL_EVENTS or ev.startswith('daily_tasks_start_'):
        # No answer text, identifiers or other client fields in analytics.
        click = ev.endswith('_open') or ev in ('daily_tasks_start_yes', 'daily_tasks_start_later')
        props = {'after_view': True} if click and props.get('after_view') is True else {}
    return jsonify(ok=track(ev, props))


# ──────────────────────────── install ────────────────────────────
def install(app) -> None:
    if not ENABLED or app.extensions.get('funnel_installed'):
        return
    app.extensions['funnel_installed'] = True
    if 'funnel' not in app.blueprints:
        app.register_blueprint(bp)
    try:
        with app.app_context():
            ensure_tables()
    except Exception as e:
        logger.warning('funnel: ensure_tables at startup failed: %r', e)

    app.before_request(_capture_visit)
    user_logged_in.connect(_on_login, app)
    app.add_template_global(_take_metrika_goals, 'take_metrika_goals')

    # обёртки view-функций — после того, как все blueprint'ы зарегистрированы
    def _late_wrap():
        try:
            _wrap_intake(app)
            _wrap_daily_submit(app)
        except Exception as e:
            logger.warning('funnel: wrapping views failed: %r', e)
    app.before_request(_once(_late_wrap))
    app.after_request(_daily_milestones)

    @app.after_request
    def _inject_track(resp):
        if g.get('metrika_signup_delivered'):
            resp.cache_control.no_store = True
        try:
            if (resp.status_code == 200 and resp.mimetype == 'text/html'
                    and not resp.direct_passthrough and not request.path.startswith('/static/')):
                html = resp.get_data(as_text=True)
                if 'window.track=' not in html:
                    idx = html.rfind('</body>')
                    if idx != -1:
                        resp.set_data(html[:idx] + INJECT_TAG + html[idx:])
        except Exception as e:
            logger.debug('funnel inject skipped: %r', e)
        return resp

    logger.info('FUNNEL_V1 registered (/api/ev, funnel_events)')


def _once(fn):
    state = {'done': False}

    def runner():
        if not state['done']:
            state['done'] = True
            fn()
    runner.__name__ = 'funnel_late_wrap'
    return runner
