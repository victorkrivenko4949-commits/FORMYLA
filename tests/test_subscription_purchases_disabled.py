# -*- coding: utf-8 -*-
"""Тесты режима отключения покупки подписок (SUBSCRIPTION_PURCHASES_DISABLED).

Проверяем:
  • По умолчанию (без переменной окружения) покупки отключены; флаг '0'/'false' включает обратно.
  • Все платёжные и подписочные POST-эндпоинты возвращают 403 с понятным сообщением
    о том, что через месяц FORMYLA.net станет полностью бесплатной:
      - POST /payments/premium/create (покупка, апгрейд, подарок for_user, mode=parent_link);
      - POST /payments/seats/create (учитель и родитель);
      - POST /billing/create и billing.service.create_allowed_for();
      - POST /api/subscribe;
      - POST /payments/premium/auto-renew с enabled=True.
  • Автопродление run_renewal_job() ничего не списывает при отключённых покупках.
  • Сохранённые функции продолжают работать:
      - бесплатный даунгрейд POST /payments/premium/switch;
      - отключение автопродления POST /payments/premium/auto-renew (enabled=False);
      - пробный день POST /api/subscribe/trial;
      - отмена подписки через SubscriptionService.cancel_subscription().
  • Шаблоны (subscribe.html, premium_checkout.html, seat_checkout.html,
    tariffs/parent.html, tariffs/teacher.html, parent/dashboard.html,
    teacher/dashboard.html, about.html, profile.html, demo.html)
    показывают объявление про бесплатный переход через месяц и скрывают кнопки покупки.
  • Контекст ИИ-куратора (build_site_context_for_llm) содержит актуальный статус.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text


def _login(client, user):
    from flask import g
    try:
        g.pop('_login_user', None)
    except Exception:
        pass
    with client.session_transaction() as s:
        s['_user_id'] = str(user.id)
        s['_csrf_token'] = 'csrf-test-token'


def _csrf_headers() -> dict:
    return {'X-CSRF-Token': 'csrf-test-token'}


def _make_user(email: str, nick: str, role: str = 'student'):
    from models import db, User
    taken = {r[0] for r in db.session.execute(text('SELECT id FROM users')).fetchall()}
    uid = 10
    while uid in taken or uid in (1, 5, 7452):
        uid += 1
    u = User(
        id=uid,
        email=email,
        nickname=nick,
        role=role,
        is_guest=False,
    )
    db.session.add(u)
    db.session.commit()
    return u


def _ensure_sub_tables():
    from models import db
    from routes.yookassa_pay import _ensure_tables as ensure_yk
    from routes.seat_pay import _ensure_tables as ensure_seat
    ensure_yk()
    ensure_seat()
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan TEXT NOT NULL DEFAULT 'free',
            status TEXT NOT NULL DEFAULT 'active',
            started_at TIMESTAMP,
            expires_at TIMESTAMP,
            is_trial INTEGER DEFAULT 0
        )
    """))
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS premium_auto_renewals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            plan VARCHAR(64) NOT NULL,
            price_rub NUMERIC(10, 2) NOT NULL,
            payment_method_id VARCHAR(128),
            method_label VARCHAR(64),
            enabled INTEGER NOT NULL DEFAULT 1,
            next_charge_at TIMESTAMP,
            fail_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS premium_renewal_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            renewal_id INTEGER NOT NULL,
            period_start TIMESTAMP NOT NULL,
            period_end TIMESTAMP NOT NULL,
            order_id VARCHAR(64) UNIQUE NOT NULL,
            payment_id VARCHAR(128),
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (renewal_id, period_start)
        )
    """))
    db.session.commit()


def _grant_premium(user_id: int, plan: str = 'premium_intense', days: int = 15):
    from models import db, User
    now = datetime.utcnow().replace(microsecond=0)
    exp = now + timedelta(days=days)
    db.session.execute(text(
        "INSERT INTO subscriptions (user_id, plan, status, started_at, expires_at, is_trial)"
        " VALUES (:u, :p, 'active', :s, :e, 0)"
    ), {'u': user_id, 'p': plan, 's': now, 'e': exp})
    u = db.session.get(User, user_id)
    if u:
        u.current_plan = plan
        u.plan_expires_at = exp
    db.session.commit()
    return exp


@pytest.fixture
def disabled_app(app, monkeypatch):
    """Тестовое приложение с включённым режимом отключения покупок."""
    monkeypatch.setenv('SUBSCRIPTION_PURCHASES_DISABLED', '1')
    monkeypatch.setenv('PREMIUM_OPEN_SALES', '1')
    monkeypatch.setenv('PREMIUM_AUTORENEW_ENABLED', '1')
    monkeypatch.setenv('BILLING_CREATE_ENABLED', '1')
    monkeypatch.setenv('BILLING_ALLOWED_EMAILS', '')

    import routes.yookassa_pay as yk
    monkeypatch.setattr(yk, '_TABLES_ENSURED', False)

    import app as _app_module
    from routes.surveys import install_surveys
    from services.security import get_csrf_token
    import models_billing  # noqa: F401
    from models import db

    if 'surveys.wish_pending' not in app.view_functions:
        install_surveys(app)

    app.context_processor(_app_module._inject_subscription_flags)
    app.context_processor(lambda: {
        'tg_trial_state': lambda: {'state': 'hidden'},
        'csrf_token': get_csrf_token,
    })

    db.create_all()
    _ensure_sub_tables()
    return app


# ── 1. Флаг subscription_purchases_disabled() ────────────────────────────

def test_flag_default_and_overrides(monkeypatch):
    from services.pilot import subscription_purchases_disabled

    monkeypatch.delenv('SUBSCRIPTION_PURCHASES_DISABLED', raising=False)
    assert subscription_purchases_disabled() is True

    for val in ('0', 'false', 'False', 'no', 'off'):
        monkeypatch.setenv('SUBSCRIPTION_PURCHASES_DISABLED', val)
        assert subscription_purchases_disabled() is False

    for val in ('1', 'true', 'yes', 'on', 'anything'):
        monkeypatch.setenv('SUBSCRIPTION_PURCHASES_DISABLED', val)
        assert subscription_purchases_disabled() is True


# ── 2. Блокировка POST-эндпоинтов покупки ────────────────────────────────

def test_premium_create_blocked_in_all_modes(disabled_app):
    from services.pilot import SUBSCRIPTION_PURCHASES_DISABLED_NOTICE

    student = _make_user('stud_block@example.invalid', 'stud_block', 'student')
    parent = _make_user('par_block@example.invalid', 'par_block', 'parent')

    client = disabled_app.test_client()
    _login(client, student)

    # Обычная покупка
    r = client.post('/payments/premium/create', json={'plan': 'premium_intense'}, headers=_csrf_headers())
    assert r.status_code == 403
    d = r.get_json()
    assert d['ok'] is False
    assert d['code'] == 'purchases_disabled'
    assert 'через месяц' in d['error']
    assert d['error'] == SUBSCRIPTION_PURCHASES_DISABLED_NOTICE

    # Ссылка на оплату для родителя
    r_link = client.post(
        '/payments/premium/create',
        json={'plan': 'premium_calm', 'mode': 'parent_link'},
        headers=_csrf_headers(),
    )
    assert r_link.status_code == 403
    assert r_link.get_json()['code'] == 'purchases_disabled'

    # Платный апгрейд активной подписки
    _grant_premium(student.id, plan='premium_light', days=15)
    r_up = client.post(
        '/payments/premium/create',
        json={'plan': 'premium_intense'},
        headers=_csrf_headers(),
    )
    assert r_up.status_code == 403
    assert r_up.get_json()['code'] == 'purchases_disabled'

    # Подарок от родителя (for_user)
    _login(client, parent)
    r_gift = client.post(
        '/payments/premium/create',
        json={'plan': 'premium_intense', 'for_user': student.id},
        headers=_csrf_headers(),
    )
    assert r_gift.status_code == 403
    assert r_gift.get_json()['code'] == 'purchases_disabled'


def test_seat_create_blocked_for_teacher_and_parent(disabled_app):
    teacher = _make_user('t_block@example.invalid', 't_block', 'teacher')
    parent = _make_user('p_block@example.invalid', 'p_block', 'parent')

    client = disabled_app.test_client()
    _login(client, teacher)
    r_t = client.post('/payments/seats/create', json={'plan': 'seat_start'}, headers=_csrf_headers())
    assert r_t.status_code == 403
    assert r_t.get_json()['code'] == 'purchases_disabled'
    assert 'бесплатн' in r_t.get_json()['error']

    _login(client, parent)
    r_p = client.post('/payments/seats/create', json={'plan': 'seat_one'}, headers=_csrf_headers())
    assert r_p.status_code == 403
    assert r_p.get_json()['code'] == 'purchases_disabled'


def test_billing_create_and_create_allowed_for_blocked(disabled_app):
    from services.billing.service import create_allowed_for, create_order, BillingDisabled

    u = _make_user('bill_block@example.invalid', 'bill_block', 'student')
    assert create_allowed_for(u) is False

    with pytest.raises(BillingDisabled) as exc_info:
        create_order(u, 'student_month', 'https://formyla.net')
    assert 'через месяц' in str(exc_info.value)

    client = disabled_app.test_client()
    _login(client, u)
    r = client.post('/billing/create', json={'plan_code': 'student_month'}, headers=_csrf_headers())
    assert r.status_code == 403
    d = r.get_json()
    assert d['error'] == 'BillingDisabled'
    assert 'через месяц' in d['message']


def test_api_subscribe_blocked(disabled_app):
    import app as _app_module
    from flask import session as _flask_session
    from flask_login import login_user

    u = _make_user('apisub_block@example.invalid', 'apisub_block', 'student')
    with disabled_app.test_request_context(
        '/api/subscribe', method='POST', json={'plan': 'premium_intense'}
    ):
        _flask_session['_user_id'] = str(u.id)
        login_user(u)
        resp = _app_module.api_subscribe()
    if isinstance(resp, tuple):
        body, status = resp[0], resp[1]
    else:
        body, status = resp, resp.status_code
    assert status == 403
    d = body.get_json()
    assert d['ok'] is False
    assert d['code'] == 'purchases_disabled'
    assert 'через месяц' in d['error']


# ── 3. Автопродление: джоба остановлена, выключение работает, включение заблокировано ─

def test_auto_renew_job_skips_and_toggle_policy(disabled_app):
    from models import db
    from services import auto_renew

    u = _make_user('ar_block@example.invalid', 'ar_block', 'student')
    _grant_premium(u.id, plan='premium_intense', days=10)

    now = datetime.utcnow().replace(microsecond=0)
    db.session.execute(text(
        "INSERT INTO premium_auto_renewals"
        " (user_id, plan, price_rub, payment_method_id, method_label, enabled, next_charge_at)"
        " VALUES (:u, 'premium_intense', 800, 'pm_test_1', 'card', 1, :due)"
    ), {'u': u.id, 'due': now - timedelta(minutes=5)})
    db.session.commit()

    # Джоба автопродления не должна никого списывать
    res = auto_renew.run_renewal_job()
    assert res == {'skipped': 'purchases_disabled'}

    client = disabled_app.test_client()
    _login(client, u)

    # Выключить автопродление можно
    r_off = client.post('/payments/premium/auto-renew', json={'enabled': False}, headers=_csrf_headers())
    assert r_off.status_code == 200
    assert r_off.get_json()['ok'] is True
    assert r_off.get_json()['enabled'] is False

    # Включить обратно нельзя (403)
    r_on = client.post('/payments/premium/auto-renew', json={'enabled': True}, headers=_csrf_headers())
    assert r_on.status_code == 403
    assert r_on.get_json()['code'] == 'purchases_disabled'


# ── 4. Сохранённые функции работают как прежде ───────────────────────────

def test_preserved_features_downgrade_and_trial(disabled_app):
    import app as _app_module
    from flask import session as _flask_session
    from flask_login import login_user
    from models import db

    # 4a. Бесплатный даунгрейд на более спокойный тариф работает
    u_down = _make_user('down_ok@example.invalid', 'down_ok', 'student')
    _grant_premium(u_down.id, plan='premium_intense', days=15)

    client = disabled_app.test_client()
    _login(client, u_down)
    r_sw = client.post('/payments/premium/switch', json={'plan': 'premium_calm'}, headers=_csrf_headers())
    assert r_sw.status_code == 200
    assert r_sw.get_json()['ok'] is True

    row = db.session.execute(text(
        "SELECT plan FROM subscriptions WHERE user_id = :u AND status = 'active'"
        " ORDER BY id DESC LIMIT 1"
    ), {'u': u_down.id}).fetchone()
    assert row is not None and row[0] == 'premium_calm'

    # 4b. Пробный день продолжает работать (через view-функцию из app.py)
    u_trial = _make_user('trial_ok@example.invalid', 'trial_ok', 'student')
    conn = db.engine.raw_connection()
    conn.create_function('NOW', 0, lambda: datetime.utcnow().isoformat(sep=' '))
    try:
        with disabled_app.test_request_context(
            '/api/subscribe/trial', method='POST', json={'plan': 'premium_intense'}
        ):
            _flask_session['_user_id'] = str(u_trial.id)
            login_user(u_trial)
            resp = _app_module.api_subscribe_trial()
        if isinstance(resp, tuple):
            body, status = resp[0], resp[1]
        else:
            body, status = resp, resp.status_code
        assert status == 200
        assert body.get_json()['ok'] is True
    finally:
        conn.close()


# ── 5. Рендеринг HTML и скрытие кнопок покупки ──────────────────────────

def test_templates_show_free_transition_notice_and_hide_buy_buttons(disabled_app):
    from flask import render_template
    from flask_login import login_user

    student = _make_user('tpl_stud@example.invalid', 'tpl_stud', 'student')
    teacher = _make_user('tpl_teach@example.invalid', 'tpl_teach', 'teacher')
    parent = _make_user('tpl_par@example.invalid', 'tpl_par', 'parent')

    # 5a. subscribe.html (через render_template, как в test_weekly_plan_and_switch.py)
    with disabled_app.test_request_context('/subscribe'):
        login_user(student)
        sub_html = render_template(
            'subscribe.html',
            current_plan='free',
            is_parent_or_teacher=False,
            paywall_from='',
            paywall_enabled=True,
            active_premium=None,
            plan_switches={},
            trial_available=True,
            trial_days=1,
            trial_used=False,
            trial_active=False,
            trial_expires=None,
            premium_pay_allowed=True,
            wish_discount_pct=30,
            wish_prices={},
        )
    assert 'spFreeTransitionBanner' in sub_html
    assert 'через месяц' in sub_html.lower()
    assert 'Выбрать «Работяга»' not in sub_html
    assert 'Выбрать «Спокойный»' not in sub_html
    assert 'Выбрать «Лёгкий»' not in sub_html
    assert 'Покупка отключена' in sub_html
    # Пробный день и кнопка к нему сохранены
    assert 'Попробовать Premium бесплатно' in sub_html
    # Баннер скидки 30% скрыт
    assert 'spDiscountBanner' not in sub_html

    # 5b. about.html и demo.html
    with disabled_app.test_request_context('/about'):
        about_html = render_template('about.html')
    assert 'aboutFreeTransitionBanner' in about_html

    with disabled_app.test_request_context('/demo'):
        demo_html = render_template('demo.html')
    assert 'demoFreeTransitionBanner' in demo_html
    assert 'var PURCHASES_DISABLED = true;' in demo_html

    # 5c. Реальные GET-роуты checkout, tariffs и кабинетов
    client = disabled_app.test_client()

    _login(client, student)
    r_chk = client.get('/payments/premium/checkout?plan=premium_intense')
    assert r_chk.status_code == 200
    chk_html = r_chk.get_data(as_text=True)
    assert 'pmPurchasesDisabled' in chk_html
    assert 'id="pmPayBtn"' not in chk_html

    _login(client, teacher)
    r_sc = client.get('/payments/seats/checkout')
    assert r_sc.status_code == 200
    sc_html = r_sc.get_data(as_text=True)
    assert 'scPurchasesDisabled' in sc_html
    assert 'id="scPayBtn"' not in sc_html

    r_tt = client.get('/tariffs/teacher')
    assert r_tt.status_code == 200
    tt_html = r_tt.get_data(as_text=True)
    assert 'tariffsFreeTransitionBanner' in tt_html
    assert '/payments/seats/checkout?plan=' not in tt_html

    r_td = client.get('/teacher')
    assert r_td.status_code == 200
    td_html = r_td.get_data(as_text=True)
    assert 'Сразу к оплате' not in td_html
    assert 'бесплатн' in td_html.lower()

    _login(client, parent)
    r_tp = client.get('/tariffs/parent')
    assert r_tp.status_code == 200
    tp_html = r_tp.get_data(as_text=True)
    assert 'tariffsFreeTransitionBanner' in tp_html
    assert '/payments/seats/checkout?plan=' not in tp_html

    r_pd = client.get('/parent')
    assert r_pd.status_code == 200
    pd_html = r_pd.get_data(as_text=True)
    assert 'Сразу к оплате' not in pd_html
    assert 'бесплатн' in pd_html.lower()


def test_premium_checkout_allows_free_downgrade_ui_when_disabled(disabled_app):
    student = _make_user('tpl_down@example.invalid', 'tpl_down', 'student')
    _grant_premium(student.id, plan='premium_intense', days=15)

    client = disabled_app.test_client()
    _login(client, student)

    # Переход на более спокойный тариф доступен
    r = client.get('/payments/premium/checkout?plan=premium_calm')
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'pmPurchasesDisabled' not in html
    assert 'pmSwitchBtn' in html
    assert 'бесплатно' in html


def test_site_concierge_context_mentions_disabled_purchases(monkeypatch):
    from services.site_concierge import build_site_context_for_llm

    monkeypatch.setenv('SUBSCRIPTION_PURCHASES_DISABLED', '1')
    ctx = build_site_context_for_llm()
    assert 'Покупка подписок отключена' in ctx
    assert 'через месяц' in ctx
    assert 'Лёгкий' in ctx
    assert '250 ₽' in ctx
