# -*- coding: utf-8 -*-
"""Разовое письмо всем пользователям: /admin/mailing (только User.is_admin).

Порции по BATCH писем; адресат отмечается в БД ДО отправки, поэтому повторный
запуск, перезагрузка сервера или две вкладки не дают дублей. При ошибке почты
(например, дневной лимит) отметка снимается и рассылка останавливается —
продолжить можно той же кнопкой позже.
"""
from __future__ import annotations

import logging
import re
import secrets
import time
from datetime import datetime

from flask import (Blueprint, abort, current_app, jsonify,
                   render_template_string, request, session, url_for)
from flask_login import current_user, login_required
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from models import db
from utils.mail import send_email

logger = logging.getLogger(__name__)
admin_mailing_bp = Blueprint('admin_mailing', __name__)

CAMPAIGN = 'free_2026_12'
BATCH = 20
PAUSE = 0.6  # Resend: не чаще 2 запросов в секунду
SITE = 'https://formyla.net'
SUBJECT = 'FORMYLA теперь полностью бесплатна, а обучение обновлено'
BODY = (
    'Привет!',
    'FORMYLA.net теперь полностью бесплатна. Все учебные инструменты доступны сразу, '
    'без подписки и пробного периода.',
    'Мы также обновили обучение: задачи дня стали проще и удобнее, перед тестом есть '
    'разминка, в расписании появились короткие занятия на логику, а после ответа можно '
    'нажать «Объяснить проще».',
)
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _ensure_tables():
    for ddl in (
        'CREATE TABLE IF NOT EXISTS mailing_sent (campaign VARCHAR(40) NOT NULL, '
        'user_id INTEGER NOT NULL, sent_at TIMESTAMP, PRIMARY KEY (campaign, user_id))',
        'CREATE TABLE IF NOT EXISTS mailing_optout (user_id INTEGER PRIMARY KEY, created_at TIMESTAMP)',
    ):
        db.session.execute(text(ddl))
    db.session.commit()


def _recipients():
    """Ещё не получившие письмо: не гости, с настоящим адресом, не отписавшиеся."""
    rows = db.session.execute(text(
        'SELECT u.id, u.email FROM users u WHERE NOT COALESCE(u.is_guest, FALSE) '
        'AND u.id NOT IN (SELECT user_id FROM mailing_optout) '
        'AND u.id NOT IN (SELECT user_id FROM mailing_sent WHERE campaign = :c) '
        'ORDER BY u.id'), {'c': CAMPAIGN}).all()
    # *.local — технические адреса входа через Telegram
    return [(uid, mail) for uid, mail in rows
            if mail and _EMAIL_RE.match(mail) and not mail.lower().endswith('.local')]


def _serializer():
    return URLSafeSerializer(current_app.config['SECRET_KEY'], salt='mailing-unsubscribe')


def _letter(user_id):
    link = SITE + url_for('admin_mailing.unsubscribe', token=_serializer().dumps(user_id))
    html = ('<div style="font-family:sans-serif;max-width:560px;margin:0 auto;padding:24px;color:#1f2937">'
            + ''.join(f'<p>{p}</p>' for p in BODY)
            + f'<p><a href="{SITE}/daily_tasks">Открыть задачи дня</a></p>'
            + f'<p style="color:#6b7280;font-size:13px">Письмо отправлено, потому что вы регистрировались '
              f'на FORMYLA.net. <a href="{link}">Отписаться</a></p></div>')
    plain = '\n\n'.join(BODY) + f'\n\n{SITE}/daily_tasks\n\nОтписаться: {link}'
    return html, plain


def _send(user_id, email):
    html, plain = _letter(user_id)
    send_email(email, SUBJECT, html, text=plain)


def _require_admin():
    if getattr(current_user, 'is_admin', False) is not True:
        abort(403)


def _check_csrf():
    expected = session.get('mailing_csrf')
    if not expected or not secrets.compare_digest(expected, request.form.get('csrf', '')):
        abort(403)


PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Рассылка</title>
<body style="font-family:sans-serif;max-width:600px;margin:0 auto;padding:16px">
<h2>{{ subject }}</h2>{% for p in body %}<p>{{ p }}</p>{% endfor %}<hr>
<p>Осталось получателей: <b id="left">{{ left }}</b></p>
<p><button onclick="run('test')">Отправить тест мне</button>
<button onclick="if(confirm('Отправить письмо всем оставшимся?'))run('send')">Отправить всем</button></p>
<p id="log"></p>
<script>
async function run(kind){
  const log=document.getElementById('log');
  document.querySelectorAll('button').forEach(b=>b.disabled=true);
  let total=0;
  try{
    while(true){
      const r=await fetch('/admin/mailing/'+kind,{method:'POST',body:new URLSearchParams({csrf:{{ csrf|tojson }}})});
      const d=await r.json();
      if(d.left!==undefined) document.getElementById('left').textContent=d.left;
      total+=d.sent||0;
      log.textContent='Отправлено: '+total+(d.error?'. Остановлено: '+d.error:'');
      if(kind==='test'||d.error||!d.left||!d.sent) break;
    }
  }catch(e){log.textContent='Ошибка связи, отправлено: '+total;}
  document.querySelectorAll('button').forEach(b=>b.disabled=false);
}
</script></body></html>"""


@admin_mailing_bp.route('/admin/mailing')
@login_required
def page():
    _require_admin()
    _ensure_tables()
    token = session.setdefault('mailing_csrf', secrets.token_urlsafe(32))
    return render_template_string(PAGE, subject=SUBJECT, body=BODY, csrf=token,
                                  left=len(_recipients()))


@admin_mailing_bp.route('/admin/mailing/test', methods=['POST'])
@login_required
def test_letter():
    _require_admin()
    _check_csrf()
    try:
        _send(current_user.id, current_user.email)
    except Exception as e:  # noqa: BLE001
        logger.warning('[mailing] test failed: %s', type(e).__name__)
        return jsonify(sent=0, error='почтовый сервис не принял письмо')
    return jsonify(sent=1)


@admin_mailing_bp.route('/admin/mailing/send', methods=['POST'])
@login_required
def send_batch():
    _require_admin()
    _check_csrf()
    _ensure_tables()
    sent, error = 0, None
    for user_id, email in _recipients()[:BATCH]:
        key = {'c': CAMPAIGN, 'u': user_id}
        try:
            db.session.execute(text('INSERT INTO mailing_sent (campaign, user_id, sent_at) '
                                    'VALUES (:c, :u, :t)'), dict(key, t=datetime.utcnow()))
            db.session.commit()
        except IntegrityError:  # другой запрос уже взял этого адресата
            db.session.rollback()
            continue
        try:
            _send(user_id, email)
            sent += 1
        except Exception as e:  # noqa: BLE001
            db.session.execute(text('DELETE FROM mailing_sent WHERE campaign = :c AND user_id = :u'), key)
            db.session.commit()
            logger.warning('[mailing] stopped at user %s: %s', user_id, type(e).__name__)
            error = 'почтовый сервис не принял письмо (возможно, лимит). Нажмите кнопку позже'
            break
        time.sleep(PAUSE)
    return jsonify(sent=sent, left=len(_recipients()), error=error)


@admin_mailing_bp.route('/mailing/unsubscribe/<token>', methods=['GET', 'POST'])
def unsubscribe(token):
    try:
        user_id = int(_serializer().loads(token))
    except (BadSignature, ValueError, TypeError):
        abort(404)
    # GET только спрашивает: почтовые сканеры открывают ссылки сами.
    if request.method == 'GET':
        return ('<meta charset="utf-8"><form method="post"><p>Не получать новости FORMYLA?</p>'
                '<button>Отписаться</button></form>')
    _ensure_tables()
    try:
        db.session.execute(text('INSERT INTO mailing_optout (user_id, created_at) VALUES (:u, :t)'),
                           {'u': user_id, 't': datetime.utcnow()})
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
    return '<meta charset="utf-8"><p>Вы отписаны от новостей FORMYLA.</p>'
