# -*- coding: utf-8 -*-
"""
routes/intake.py — Blueprint новой анкеты входа (P9 Intake).

Endpoints:
  GET  /intake           — страница анкеты (HTML)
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

from flask import Blueprint, jsonify, redirect, render_template, request, session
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
    return render_template('intake.html')


# ══════════════════════════════════════════════════════════════════════
# POST /intake/start
# ══════════════════════════════════════════════════════════════════════

def _intake_response(payload):
    """Offer a real olympiad before opening the first daily set."""
    result = payload.get('result')
    if (payload.get('done') and isinstance(result, dict)
            and current_user.role == 'student'):
        try:
            from services.daily_olympiad import focus_choices, user_cycle_grade, user_olympiad
            from services.security import get_csrf_token
            grade = user_cycle_grade(current_user.id)
            choices = focus_choices(grade, current_user.id)
            if choices:
                current = user_olympiad(current_user.id) or {}
                result['daily_focus_picker'] = {
                    'grade': grade,
                    'choices': choices,
                    'selected': current.get('slug'),
                    'csrf_token': get_csrf_token(),
                }
        except Exception:
            # The completed questionnaire must survive missing catalog data.
            logger.exception('Could not offer daily focus after intake')
    return jsonify(payload), 200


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
    qid = str(data.get('qid', '') or '')
    key = str(data.get('key', '') or '')

    if not qid or not key:
        return jsonify({'done': False, 'error': 'qid и key обязательны.'}), 400

    from services.intake_service import answer
    result = answer(current_user.id, qid, key)
    return _intake_response(result)


# ══════════════════════════════════════════════════════════════════════
# POST /intake/skip — пропустить анкету (она становится необязательной)
# ══════════════════════════════════════════════════════════════════════

@intake_bp.route('/skip', methods=['POST'])
@login_required
def skip_intake():
    """Пользователь пропускает анкету и уходит читать, что за сайт.

    Отмечаем intake.completed=True (skipped=True) в CuratorState, чтобы
    гейт app.before_request больше не редиректил на /intake. Пройти анкету
    можно в любой момент позже — ссылка остаётся на странице /about и
    на /olympiad-start.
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
    task_id = data.get('task_id')
    user_answer = str(data.get('answer', '') or '')

    if not task_id or not user_answer:
        return jsonify({'done': False, 'error': 'task_id и answer обязательны.'}), 400

    from services.intake_service import submit_anchor
    result = submit_anchor(current_user.id, int(task_id), user_answer)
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
    from services.intake_service import _get_session_state
    state = _get_session_state()
    if not state:
        return jsonify({'done': False, 'error': 'Нет активной анкеты.'}), 400

    current_step = state.get('step', 'q1')

    from services.intake_questions import (
        Q1_CLASS, Q2_GOAL, Q3_EXPERIENCE, Q4_TIME, Q5_WEAK_SECTIONS,
        Q6_COMMITMENT,
    )

    # Определяем предыдущий шаг
    steps = ['q1', 'q2', 'q3', 'q4', 'q5', 'q6']
    if current_step not in steps:
        return jsonify({'done': False, 'error': f'Нельзя вернуться с шага {current_step}.'}), 400

    idx = steps.index(current_step)
    if idx == 0:
        return jsonify({'done': False, 'error': 'Вы на первом вопросе.'}), 400

    prev_step = steps[idx - 1]
    questions = {
        'q1': Q1_CLASS,
        'q2': Q2_GOAL,
        'q3': Q3_EXPERIENCE,
        'q4': Q4_TIME,
        'q5': Q5_WEAK_SECTIONS,
        'q6': Q6_COMMITMENT,
    }
    q_index = idx  # 1-based after going back

    state['step'] = prev_step
    state['q_index'] = q_index
    from services.intake_service import _save_session_state
    _save_session_state(state)

    prev_q = questions[prev_step]
    return jsonify({
        'done': False,
        'question': {
            'id': prev_q['id'],
            'text': prev_q['text'],
            'options': [{'key': o['key'], 'label': o['label']} for o in prev_q['options']],
            'multi': prev_q.get('multi', False),
        },
        'step': prev_step,
        'q_index': q_index,
        'total_questions': 6,
        'saved_answer': state['answers'].get(prev_q['id'], None),
        'anchor': None,
    }), 200
