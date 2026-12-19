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

from flask import (Blueprint, jsonify, render_template, request)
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


@curator_chat_bp.route('/curator')
@login_required
def curator_page():
    return render_template('curator_chat.html', daily_goal=_daily_goal())


@curator_chat_bp.route('/api/curator/chat/history')
@login_required
def chat_history():
    try:
        from services.curator_chat import get_history
        # Ленивый триггер: приветствие на старте + недельный отчёт — НЕ ждём
        # генерацию (фоновый поток; планировщик также делает это раз в час).
        try:
            import threading as _th
            from services.curator_chat import send_welcome_message, send_week1_message

            def _bg():
                try:
                    send_welcome_message(current_user.id)
                    send_week1_message(current_user.id)
                except Exception:
                    pass
            _th.Thread(target=_bg, daemon=True).start()
        except Exception:
            pass
        return jsonify({'ok': True, 'messages': get_history(current_user.id)})
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] history failed: %s', e)
        return jsonify({'ok': False, 'error': 'Не удалось загрузить чат'}), 500


@curator_chat_bp.route('/api/curator/chat', methods=['POST'])
@login_required
def chat_send():
    payload = request.get_json(silent=True) or {}
    text = (payload.get('text') or '').strip()
    if not text:
        return jsonify({'ok': False, 'error': 'Пустое сообщение'}), 400
    if len(text) > 2000:
        text = text[:2000]
    try:
        from services.curator_chat import add_message, generate_reply, get_history
        add_message(current_user.id, 'user', text)
        db.session.commit()
        reply = generate_reply(current_user.id, text)
        add_message(current_user.id, 'curator', reply['content'],
                    meta={'fallback': reply.get('fallback', False)})
        db.session.commit()
        response = {'ok': True, 'messages': get_history(current_user.id)}
        if any(a.get('type') == 'set_olympiad' and a.get('ok') for a in reply.get('actions', [])):
            goal = _daily_goal()
            if goal and goal.get('grade'):
                response['daily_goal'] = {'selected': goal['selected'], 'stale': goal['stale']}
                try:
                    from services.funnel import track
                    track('daily_olympiad_saved_v1')
                except Exception:
                    logger.warning('curator_chat: failed to record olympiad selection')
        return jsonify(response)
    except Exception as e:  # noqa: BLE001
        logger.warning('[curator_chat] send failed: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
        # Пользователь никогда не видет «тишину»: сохраняем его сообщение
        # и отдаём fallback-ответ без обращения к модели.
        try:
            from services.curator_chat import FALLBACK_MESSAGE, add_message, get_history
            add_message(current_user.id, 'user', text)
            add_message(current_user.id, 'curator', FALLBACK_MESSAGE,
                        meta={'fallback': True})
            db.session.commit()
            return jsonify({'ok': True, 'messages': get_history(current_user.id)})
        except Exception:
            return jsonify({'ok': False, 'error': 'Сообщение не отправлено'}), 500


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
