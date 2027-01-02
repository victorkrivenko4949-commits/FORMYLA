"""Carry a voluntary three-question warm-up through sign-in.

Only the first completed guest round goes into the learner's private profile.
It is separate from graded tasks, skill levels, XP, streaks and assignments.
"""
from __future__ import annotations

import json
import time
from urllib.parse import urlencode

from flask import current_app, g, has_request_context, redirect, request, session
from flask_login import current_user, user_logged_in
from itsdangerous import BadData, URLSafeTimedSerializer

from services.security import get_csrf_token, validate_csrf

COOKIE = 'formyla_guest_start'
KEY = 'guest_start_v1'
TTL = 30 * 60
# (permitted values, correct value) in display order, not option indices.
TASKS = (((1, 2, 3), 2), ((2, 4, 0), 4), ((6, 8, 12), 6))


def landing_url(*, warmup=True, daily=False):
    """Keep campaign attribution across a redirect, even before the visit hook runs."""
    from services.funnel import UTM_KEYS

    allowed = (*UTM_KEYS, 'ref', 'gclid', 'utm_id', 'ysclid', 'fbclid', 'vk_click_id')
    if daily and any(k not in allowed and not k.startswith('utm_') for k in request.args):
        return None  # A specific task, date or lesson keeps its original handler.
    tags = [(k, request.args[k][:120]) for k in allowed if request.args.get(k)]
    return '/about' + ('?' + urlencode(tags) if tags else '') + ('#warmup' if warmup else '')


def grade(raw):
    """Discard individual guesses. Never accept a client-supplied score."""
    if not isinstance(raw, str) or len(raw) > 128:
        return None
    try:
        rows = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(rows, list) or len(rows) != len(TASKS):
        return None
    solved = first = 0
    for attempts, (choices, answer) in zip(rows, TASKS):
        if (not isinstance(attempts, list) or len(attempts) not in (1, 2)
                or any(type(n) is not int or n not in choices for n in attempts)
                or len(set(attempts)) != len(attempts)
                or (len(attempts) == 1) != (attempts[0] == answer)):
            return None
        solved += attempts[-1] == answer
        first += attempts[0] == answer
    return {'solved': solved, 'first': first}


def _signer():
    # A separate short-lived cookie avoids racing the ordinary session cookie
    # when the last asynchronous analytics request finishes after the form POST.
    return URLSafeTimedSerializer(current_app.secret_key, salt=KEY + '.' + get_csrf_token())


def _read():
    token = request.cookies.get(COOKIE)
    if token:
        try:
            return _signer().loads(token, max_age=TTL)
        except BadData:
            pass
    return None


def _track(event):
    try:
        from services import funnel
        funnel.track(event)
    except Exception:
        current_app.logger.warning('Warm-up measurement unavailable')


def save():
    if current_user.is_authenticated and not getattr(current_user, 'is_guest', False):
        return redirect('/daily_tasks/', 303)
    token = request.form.get('csrf_token', '')
    if not token.isascii() or not validate_csrf(token):
        # Refresh the form token. The tab can recover the round from sessionStorage.
        return redirect('/about?guest_retry=1#warmup', 303)
    result = grade(request.form.get('answers'))
    if result is None:
        return redirect('/about?guest_retry=1#warmup', 303)
    response = redirect('/login', 303)
    response.set_cookie(COOKIE, _signer().dumps(result), max_age=TTL, httponly=True,
                        samesite='Lax', secure=request.is_secure)
    response.cache_control.no_store = True
    _track('guest_start_save_v1')
    return response


def _login(sender, user, **kwargs):
    # Bind once to the authenticated account, including OAuth callbacks.
    if not has_request_context() or getattr(user, 'is_guest', False):
        return
    pending = session.get(KEY)
    if pending and (pending[0] != user.id or pending[1] < time.time() or user.role != 'student'):
        session.pop(KEY, None)
    if session.get('guest_start_notice') != user.id:
        session.pop('guest_start_notice', None)
    if COOKIE not in request.cookies:
        return
    g.clear_guest_start = True
    result = _read()
    if result and user.role == 'student':
        session[KEY] = (user.id, int(time.time()) + TTL, result)


def _persist():
    """An unfinished account may still choose the teacher or parent role."""
    from models import db
    from models_curator import CuratorState
    from services.intake_service import _prep_state_dict

    uid, until, result = session[KEY]
    if (time.time() > until or not current_user.is_authenticated or current_user.id != uid
            or current_user.role != 'student' or getattr(current_user, 'is_guest', False)):
        session.pop(KEY, None)
        return
    try:
        state = (CuratorState.query.filter_by(user_id=uid)
                 .populate_existing().with_for_update().first())
        data = _prep_state_dict(state) if state else {}
        intake = data.get('intake') or {}
        if not isinstance(intake, dict) or not intake.get('completed') or intake.get('skipped'):
            return
        if KEY in data:
            session.pop(KEY, None)
            return
        data[KEY] = result
        state.prep_state = data
        db.session.commit()
    except Exception:
        db.session.rollback()
        # Keep the bound result for retry without blocking login or the lesson.
        current_app.logger.warning('Warm-up import deferred')
        return
    session.pop(KEY, None)
    session['guest_start_notice'] = uid
    _track('guest_start_saved_v1')


def _finish(response):
    login = getattr(g, 'clear_guest_start', False)
    if login or request.endpoint == 'logout':
        response.delete_cookie(COOKIE, httponly=True, samesite='Lax', secure=request.is_secure)
    if KEY in session and response.status_code < 400 and (login or request.endpoint in (
            'intake.answer_intake', 'intake.submit_intake_anchor', 'daily_tasks.get_daily_tasks', 'profile')):
        _persist()
    return response


def _context():
    if request.endpoint == 'login':
        return {'pending_warmup': _read()}
    if request.endpoint not in ('daily_tasks.get_daily_tasks', 'profile'):
        return {}
    if (not current_user.is_authenticated or current_user.role != 'student'
            or getattr(current_user, 'is_guest', False)):
        return {}
    from services.intake_service import _prep_state_dict, next_preference_from_intake
    data = _prep_state_dict(getattr(current_user, 'curator_state', None))
    intake = data.get('intake')
    result = data.get(KEY)
    notice = session.pop('guest_start_notice', None) == current_user.id
    return dict(saved_warmup=result, warmup_just_saved=bool(result and notice),
                next_preference=next_preference_from_intake(intake),
                quick_start=isinstance(intake, dict) and intake.get('quick_start', False))


def install(app):
    app.add_url_rule('/intake/guest-save', 'guest_start_save', save, methods=['POST'])
    user_logged_in.connect(_login, app)
    app.after_request(_finish)
    app.context_processor(_context)
