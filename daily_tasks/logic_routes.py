"""HTML-only actions. POST/redirect/GET makes refresh safe after an answer."""
from flask import abort, redirect, request, render_template, url_for
from flask_login import current_user, login_required

from daily_tasks import daily_tasks_bp
from services import logic_start as logic
from services.security import get_csrf_token, validate_csrf


def start_page(day, session, blocked):
    daily = logic.prepare(current_user, day, session)
    if daily is None:
        return None
    context = logic.view(current_user.id, day, daily, request.args.get('task', type=int))
    return render_template('daily_tasks/logic.html', **context, token=get_csrf_token(),
                           daily=daily, plan=session, probe=blocked)


@daily_tasks_bp.post('/logic')
@login_required
def logic_action():
    from daily_tasks.services import today_in_user_tz
    if not logic.eligible(current_user) or not validate_csrf(request.form.get('csrf_token')):
        abort(403)
    uid = current_user.id
    day = today_in_user_tz()
    action = request.form.get('action')
    selected = None
    if action in ('later', 'promote', 'leave'):
        logic.decide(uid, day, action)
    elif action in ('extra', 'harder'):
        selected = logic.extra(uid, day, request.form.get('set', type=int),
                               action == 'harder', request.form.get('count', type=int))
    elif action == 'answer':
        raw = request.form.get('answer', '').strip()
        if not 1 <= len(raw) <= 6 or not raw.isascii() or not raw.isdecimal():
            abort(400)
        selected = request.form.get('item', type=int)
        logic.answer(uid, day, selected, raw, request.form.get('retry') == '1')
    else:
        abort(400)
    return redirect(url_for('daily_tasks.get_daily_tasks', task=selected), code=303)
