# -*- coding: utf-8 -*-
"""routes/curator_chat.py — чат с куратором и поддержкой.

Страница /curator — два аккуратных чата:
  * Куратор — ИИ-эксперт по олимпиадам (DeepSeek): отвечает на вопросы по
    математике и по сайту FORMYLA; посторонние темы вежливо отклоняет.
    Приветствие — сразу на старте, с fallback-сообщением при сбоях;
  * Поддержка — сообщения попадают в админ-инбокс (support_messages).

CURATOR_FREE_V1 (19.11.2026): куратор доступен ВСЕМ, включая бесплатный
тариф — замок Premium снят.
"""
from __future__ import annotations

import logging

from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from models import db

logger = logging.getLogger('formyla.curator_chat_routes')

curator_chat_bp = Blueprint('curator_chat', __name__)


def _daily_goal():
    if current_user.role != 'student':
        return None
    from services.daily_olympiad import catalog_slug, daily_context, focus_choices, user_cycle_grade
    from services.security import get_csrf_token

    uid = current_user.id
    grade = user_cycle_grade(uid)
    if not grade:
        return {'grade': None}
    choices = focus_choices(grade, uid)
    if not choices:
        return None
    context = daily_context(uid)
    selected = next((o['slug'] for o in choices
                     if catalog_slug(o['slug']) == catalog_slug(context.get('slug'))), '')
    return dict(grade=grade, selected=selected, choices=choices, csrf_token=get_csrf_token(),
                stale=context['status'] == 'stale_set')


def _deadline_fields():
    from daily_tasks.services import today_in_user_tz
    from services.practice_strategy import deadline_context, practice_strategy

    today = today_in_user_tz()
    context = deadline_context(current_user.id)
    if not context:
        return None
    strategy = practice_strategy(current_user.id, today, context=context)
    if (context.get('plan_date') or '') < today.isoformat():
        context['plan_date'] = None
    return dict(**context, today=today.isoformat(), date=strategy['deadline'],
                source=strategy['date_source'], advice=strategy['advice'])


@curator_chat_bp.route('/curator')
@login_required
def curator_page():
    from services.curator_goals import GOALS, personal_goal
    from services.security import get_csrf_token

    student = current_user.role == 'student'
    return render_template('curator_chat.html', daily_goal=_daily_goal(),
                           learning_goals=GOALS if student else None,
                           learning_goal=personal_goal(current_user.id) if student else None,
                           deadline_fields=_deadline_fields() if student else None,
                           learning_token=get_csrf_token() if student else None)


@curator_chat_bp.route('/curator/goal', methods=['POST'])
@login_required
def choose_personal_goal():
    from services.curator_goals import GOALS, save_personal_goal
    from services.practice_strategy import InvalidDeadline
    from services.security import validate_csrf

    if current_user.role != 'student' or not validate_csrf(request.form.get('csrf_token')):
        abort(403)
    key = request.form.get('goal')
    if key != '' and key not in GOALS:
        abort(400)
    as_json = request.accept_mimetypes.best == 'application/json'
    try:
        save_personal_goal(current_user.id, key, deadline=request.form.get('deadline'),
                           scope=request.form.get('deadline_scope'),
                           source=request.form.get('date_source', 'personal'))
        db.session.commit()
    except InvalidDeadline as exc:
        db.session.rollback()
        if as_json:
            return jsonify(ok=False, error=str(exc)), 400
        abort(400, description=str(exc))
    except Exception:
        db.session.rollback()
        logger.exception('curator_chat: failed to update personal goal')
        abort(503)
    if as_json:
        if 'deadline' in request.form:
            return jsonify(ok=True, deadline_fields=_deadline_fields())
        return jsonify(ok=True)
    return redirect(url_for('curator_chat.curator_page', _anchor='personal-goal'), code=303)


@curator_chat_bp.route('/api/curator/chat/history')
@login_required
def chat_history():
    from services.curator_chat import get_history
    from services.curator_replies import introduction

    try:
        uid = current_user.id
        messages = get_history(uid)
        if not messages and current_user.role == 'student':
            # A preview, not a stored chat turn. No generation or background request proxy.
            welcome = introduction(uid)
            messages.append(dict(id=None, role='curator', content=welcome['content'],
                                 next_step=welcome.get('next_step'), created_at=None))
        return jsonify(ok=True, messages=messages)
    except Exception as e:
        logger.warning('[curator_chat] history failed: %s', e)
        return jsonify(ok=False, error='Не удалось загрузить чат'), 500


@curator_chat_bp.route('/api/curator/chat', methods=['POST'])
@login_required
def chat_send():
    from services.curator_chat import FALLBACK_MESSAGE, add_message, generate_reply, get_history
    from services.curator_limits import ChatLimit, finish_upload, reserve_message

    uid = current_user.id
    image = None
    if request.mimetype == 'multipart/form-data':
        from services.security import validate_csrf
        if current_user.role != 'student' or not validate_csrf(request.headers.get('X-CSRF-Token')):
            return jsonify(ok=False, error='Обнови страницу перед отправкой скриншота.'), 403
        if (request.content_length or 0) > 9 * 1024 * 1024:
            return jsonify(ok=False, error='Загрузи одно изображение до 8 МБ.'), 413
        files = list(request.files.items(multi=True))
        if len(files) != 1 or files[0][0] != 'image':
            return jsonify(ok=False, error='Прикрепи один скриншот.'), 400
        image = files[0][1]
        text = request.form.get('text', '')
    else:
        payload = request.get_json(silent=True) or {}
        text = payload.get('text') if isinstance(payload, dict) else None
    if not isinstance(text, str) or (not text.strip() and image is None):
        return jsonify(ok=False, error='Пустое сообщение'), 400
    text = text.strip()
    if len(text) > 2000:
        return jsonify(ok=False, error='Сократи сообщение до 2000 символов.'), 400
    try:
        if image is not None:
            from services.curator_image import ScreenshotError, read_screenshot
        message_id = reserve_message(uid, text, image=image is not None)
        attachment = {}
        if image is not None:
            try:
                attachment['screenshot'] = read_screenshot(image)
            except ScreenshotError as exc:
                finish_upload(uid, message_id)
                return jsonify(ok=False, error=str(exc)), exc.status
            except Exception:
                db.session.rollback()
                finish_upload(uid, message_id)
                logger.warning('[curator_chat] screenshot processing failed')
                return jsonify(ok=False, error='Не удалось прочитать скриншот. Попробуй ещё раз.'), 503
            finish_upload(uid, message_id, text)
        try:
            reply = generate_reply(uid, text, current_message_id=message_id, **attachment)
        except Exception:
            logger.warning('[curator_chat] generation failed')
            db.session.rollback()
            reply = {'content': FALLBACK_MESSAGE, 'fallback': True}
        add_message(uid, 'curator', reply['content'],
                    meta={'fallback': reply.get('fallback', False), 'next_step': reply.get('next_step')})
        db.session.commit()
        response = {'ok': True, 'messages': get_history(uid)}
        if any(a.get('type') == 'set_olympiad' and a.get('ok') for a in reply.get('actions', [])):
            goal = _daily_goal()
            if goal and goal.get('grade'):
                response['daily_goal'] = {'selected': goal['selected'], 'stale': goal['stale']}
                response['deadline_fields'] = _deadline_fields()
                try:
                    from services.funnel import track
                    track('daily_olympiad_saved_v1')
                except Exception:
                    logger.warning('curator_chat: failed to record olympiad selection')
        return jsonify(response)
    except ChatLimit as exc:
        return jsonify(ok=False, error=str(exc), retry_after=exc.retry_after), 429, {'Retry-After': str(exc.retry_after)}
    except Exception:
        logger.warning('[curator_chat] send failed')
        db.session.rollback()
        return jsonify(ok=False, error='Не удалось сохранить переписку'), 500


@curator_chat_bp.route('/api/curator/support/history')
@login_required
def support_history():
    """История переписки с поддержкой: сообщения ученика + ответы команды.

    Читает support_messages (сообщения ученика) и support_replies
    (ответы команды) — тот же инбокс, что и в админке.
    """
    try:
        from sqlalchemy import text
        rows = db.session.execute(text(
            'SELECT id, message, created_at FROM support_messages '
            'WHERE user_id = :u AND deleted_at IS NULL '
            'ORDER BY id DESC LIMIT 50'), {'u': current_user.id}).mappings().all()
        msg_ids = [r['id'] for r in rows]
        replies = {}
        if msg_ids:
            in_clause = ','.join(str(int(i)) for i in msg_ids)
            rep_rows = db.session.execute(text(
                f'SELECT support_message_id, reply_text, created_at '
                f'FROM support_replies WHERE support_message_id IN ({in_clause}) '
                f'AND deleted_at IS NULL '
                f'ORDER BY created_at ASC')).mappings().all()
            for rp in rep_rows:
                replies.setdefault(rp['support_message_id'], []).append(rp)
        out = []
        for r in reversed(rows):  # хронология
            created = r['created_at']
            out.append({
                'role': 'user',
                'content': r['message'],
                'created_at': created.isoformat() if created else None,
            })
            for rp in replies.get(r['id'], []):
                created = rp['created_at']
                out.append({
                    'role': 'support',
                    'content': rp['reply_text'],
                    'created_at': created.isoformat() if created else None,
                })
        return jsonify({'ok': True, 'messages': out})
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] support history failed: %s', e)
        return jsonify({'ok': False, 'error': 'Не удалось загрузить историю'}), 500


@curator_chat_bp.route('/api/curator/support', methods=['POST'])
@login_required
def support_send():
    """Вкладка «Поддержка»: сообщение уходит в админ-инбокс."""
    payload = request.get_json(silent=True) or {}
    text = (payload.get('text') or '').strip()
    if not text:
        return jsonify({'ok': False, 'error': 'Пустое сообщение'}), 400
    if len(text) > 2000:
        text = text[:2000]
    try:
        from sqlalchemy import text as _sql_text
        db.session.execute(_sql_text(
            'INSERT INTO support_messages '
            '(user_id, user_nickname, user_email, category, message, page_url) '
            'VALUES (:u, :n, :e, :c, :m, :p)'),
            {'u': current_user.id,
             'n': (getattr(current_user, 'nickname', None) or '')[:120],
             'e': (getattr(current_user, 'email', None) or '')[:200],
             'c': 'premium_pilot',
             'm': text,
             'p': '/curator'},
        )
        db.session.commit()
        return jsonify({'ok': True,
                        'message': 'Отправлено в поддержку — ответ придёт в этот чат.'})
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] support failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({'ok': False, 'error': 'Не удалось отправить'}), 500
