# -*- coding: utf-8 -*-
"""
routes/intake.py — Blueprint новой анкеты входа (P9 Intake).

Endpoints:
  GET  /intake           — страница анкеты (HTML)
  GET/POST /intake/preferences — добровольные настройки после выбора класса
  POST /intake/start     — начать анкету (JSON)
  POST /intake/answer    — записать ответ (JSON)
  POST /intake/anchor    — проверить якорь (JSON)
  POST /intake/back      — вернуться на шаг назад (JSON)
  POST /intake/restart   — сбросить анкету и пройти заново (JSON)
  GET  /intake/restart   — то же, но редиректом на /intake/ (для ссылок)
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from flask import Blueprint, abort, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

logger = logging.getLogger(__name__)

intake_bp = Blueprint('intake', __name__, url_prefix='/intake')


# ══════════════════════════════════════════════════════════════════════
# GET /intake — страница анкеты
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/', methods=['GET'])
@login_required
def intake_page():
    """Страница анкеты входа."""
    # FULL_ACCESS_V1 (25.09.2026): учитель и родитель тоже могут пройти
    # анкету (у них всё, что у ученика). Раньше их редиректило в их раздел.

    # Анкету всегда рендерим: если она уже пройдена, фронтенд через
    # POST /intake/start получит сохранённый результат (решения переживают
    # перезагрузку страницы), а не редирект на главную.
    from services.security import get_csrf_token
    return render_template('intake.html', token=get_csrf_token())


# ══════════════════════════════════════════════════════════════════════
# POST /intake/start
# ══════════════════════════════════════════════════════════════════════

def _daily_focus_picker():
    """A compatible landing-page choice is only a suggestion until confirmed."""
    try:
        from services.daily_olympiad import focus_choices, user_cycle_grade, user_olympiad
        from services.olympiad_landing import LANDING_FOCUS_SESSION_KEY
        from services.security import get_csrf_token
        grade = user_cycle_grade(current_user.id)
        choices = focus_choices(grade, current_user.id)
        if choices:
            current = user_olympiad(current_user.id) or {}
            selected = current.get('slug')
            slugs = {o['slug'] for o in choices}
            picker = dict(grade=grade, choices=choices,
                          selected=selected if selected in slugs else None,
                          csrf_token=get_csrf_token())
            suggested = session.get(LANDING_FOCUS_SESSION_KEY)
            if not selected and suggested in slugs:
                picker['suggested'] = suggested
            return picker
    except Exception:
        logger.exception('Could not offer daily focus after intake')
    return None


def _intake_response(payload):
    """Skip catalog work during a direct transition to the first exercise."""
    result = payload.get('result')
    if (payload.get('done') and isinstance(result, dict)
            and current_user.role == 'student' and not payload.get('redirect_url')):
        picker = _daily_focus_picker()
        if picker:
            result['daily_focus_picker'] = picker
    return jsonify(payload), 200


def _valid_token(token):
    from services.security import validate_csrf
    return isinstance(token, str) and token.isascii() and validate_csrf(token)


@intake_bp.route('/preferences', methods=['GET', 'POST'])
@login_required
def preferences():
    """One voluntary profile answer at a time, separate from the diagnostic."""
    from services import intake_service
    from services.olympiad_landing import LANDING_FOCUS_SESSION_KEY
    from services.security import get_csrf_token
    if current_user.role != 'student' or current_user.is_guest:
        abort(403)
    post = request.method == 'POST'
    if post and not _valid_token(request.form.get('csrf_token')):
        abort(403)
    step = request.form.get('qid') if post else request.args.get('step')
    if (post or step is not None) and step not in intake_service.PREFERENCES:
        abort(400)
    settings = intake_service.preferences(current_user.id, step)
    if not settings:
        return redirect('/intake/', code=303)
    error = None
    if post:
        try:
            if not intake_service.save_preference(current_user.id, step, request.form.getlist('key')):
                return redirect('/intake/', code=303)
        except ValueError as exc:
            error = str(exc)
        else:
            if settings['following'] and request.form.get('next') == 'continue':
                return redirect(url_for('intake.preferences', step=settings['following']), code=303)
            return redirect('/daily_tasks/', code=303)

    suggestion = None
    if settings['index'] == 1 and session.get(LANDING_FOCUS_SESSION_KEY):
        picker = _daily_focus_picker()
        if picker and picker.get('suggested'):
            suggestion = next(o for o in picker['choices'] if o['slug'] == picker['suggested'])
    return render_template('intake.html', settings=settings, token=get_csrf_token(),
                           error=error, suggestion=suggestion), 400 if error else 200


@intake_bp.route('/start', methods=['POST'])
@login_required
def start_intake():
    """Начать анкету. Возвращает первый вопрос."""
    from services.intake_service import start
    result = start(current_user.id)
    return _intake_response(result)


# ══════════════════════════════════════════════════════════════════════
# POST /intake/answer
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/answer', methods=['POST'])
@login_required
def answer_intake():
    """Записать ответ на вопрос анкеты.

    Request JSON: {"qid": "goal", "key": "region"}
    """
    data: Dict[str, Any] = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'done': False, 'error': 'Нужен объект с ответом.'}), 400
    qid = str(data.get('qid', '') or '')
    key = str(data.get('key', '') or '')

    if not qid or not key:
        return jsonify({'done': False, 'error': 'qid и key обязательны.'}), 400

    if qid == 'quick_start' and not _valid_token(data.get('csrf_token')):
        return jsonify(done=False, error='Обнови страницу и повтори попытку.'), 403

    from services.intake_service import answer
    result = answer(current_user.id, qid, key)
    if result.get('error') and not result.get('done'):
        return jsonify(result), 400
    return _intake_response(result)


# ══════════════════════════════════════════════════════════════════════
# POST /intake/skip — пропустить анкету (она становится необязательной)
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/skip', methods=['POST'])
@login_required
def skip_intake():
    """Пользователь пропускает анкету и уходит читать, что за сайт.

    Незавершённые ответы сохранятся, анкету можно продолжить позже.
    """
    from services.intake_service import _mark_intake_skipped
    _mark_intake_skipped(current_user.id)
    return jsonify({'done': True, 'redirect_url': '/olympiad-start'})


# ══════════════════════════════════════════════════════════════════════
# POST|GET /intake/restart — сбросить анкету и пройти заново
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/restart', methods=['GET', 'POST'])
@login_required
def restart_intake():
    """Сбросить пройденную анкету и начать её заново (без удаления аккаунта).

    Используется кнопкой «Пройти анкету заново» в профиле. Старые ответы
    уходят в prep_state.intake_history, intake.completed сбрасывается —
    всё, что зависит от анкеты (гейт, задачи дня, ИИ-куратор), начинает
    опираться на новое прохождение.

    POST → JSON {done: true, redirect_url: '/intake/'}
    GET  → redirect на /intake/
    """
    from services.intake_service import restart
    try:
        restart(current_user.id)
    except Exception as e:
        logger.exception('intake: restart failed for user=%s', current_user.id)
        if request.method == 'GET':
            return redirect('/intake/')
        return jsonify({'done': False, 'error': f'Не удалось сбросить анкету: {e}'}), 500

    if request.method == 'GET':
        return redirect('/intake/')
    return jsonify({'done': True, 'redirect_url': '/intake/'}), 200


# ══════════════════════════════════════════════════════════════════════
# POST /intake/anchor
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/anchor', methods=['POST'])
@login_required
def submit_intake_anchor():
    """Проверить ответ на якорную задачу.

    Request JSON: {"task_id": 1234, "answer": "42"}
    """
    data: Dict[str, Any] = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'done': False, 'error': 'Нужен объект с ответом.'}), 400
    task_id = data.get('task_id')
    raw = data.get('answer')
    if type(raw) not in (str, int, float):
        return jsonify(done=False, error='Введи ответ или выбери «Не знаю».'), 400
    user_answer = str(raw)

    if (type(task_id) not in (str, int) or not str(task_id).isascii()
            or not str(task_id).isdecimal() or len(str(task_id)) > 20 or int(task_id) <= 0
            or not user_answer.strip()):
        return jsonify({'done': False, 'error': 'task_id и answer обязательны.'}), 400

    from services.intake_service import submit_anchor
    result = submit_anchor(current_user.id, int(task_id), user_answer)
    if result.get('invalid_answer'):
        return jsonify(result), 422
    return _intake_response(result)


# ══════════════════════════════════════════════════════════════════════
# POST /intake/back
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/back', methods=['POST'])
@login_required
def intake_back():
    """Вернуться на шаг назад без потери ответов.

    Возвращает предыдущий вопрос с сохранённым ответом.
    """
    from services.intake_service import back
    body = request.get_json(silent=True) or {}
    step = body.get('step') if isinstance(body, dict) else None
    payload = back(current_user.id, step)
    if payload.get('error'):
        return jsonify(payload), 400
    return _intake_response(payload)
