"""Тесты тарифа «Лёгкий» (premium_light, 1 занятие/нед, 250 ₽/мес)
и перехода между тарифами (пропорциональный апгрейд и бесплатный даунгрейд).
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json as _json
import os
import sys

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_premium_gift import _login, _make_user as _gift_make_user


_RAW_TABLES = (
    """CREATE TABLE IF NOT EXISTS yookassa_config (
        config_key VARCHAR(64) PRIMARY KEY, config_value TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS yookassa_payments (
        id {pk}, order_id VARCHAR(64) UNIQUE NOT NULL, payment_id VARCHAR(128),
        user_id INTEGER NOT NULL, item_code VARCHAR(64) NOT NULL DEFAULT 'diamond_badge',
        amount_rub NUMERIC(10, 2) NOT NULL DEFAULT 10.00,
        status VARCHAR(32) NOT NULL DEFAULT 'pending', confirmation_url TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, paid_at TIMESTAMP,
        beneficiary_user_id INTEGER)""",
    """CREATE TABLE IF NOT EXISTS subscriptions (
        id {pk}, user_id INTEGER NOT NULL, plan TEXT NOT NULL DEFAULT 'free',
        status TEXT NOT NULL DEFAULT 'active', started_at TIMESTAMP, expires_at TIMESTAMP,
        payment_method TEXT, payment_id TEXT, amount_rub INTEGER, is_trial INTEGER DEFAULT 0,
        is_beta_access INTEGER DEFAULT 1, created_at TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS premium_auto_renewals (
        id {pk}, user_id INTEGER NOT NULL UNIQUE, plan VARCHAR(64) NOT NULL,
        price_rub NUMERIC(10, 2) NOT NULL, payment_method_id VARCHAR(128),
        method_label VARCHAR(64), enabled INTEGER NOT NULL DEFAULT 1,
        next_charge_at TIMESTAMP, fail_count INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS premium_renewal_attempts (
        id {pk}, renewal_id INTEGER NOT NULL, period_start TIMESTAMP NOT NULL,
        period_end TIMESTAMP NOT NULL, order_id VARCHAR(64) UNIQUE NOT NULL,
        payment_id VARCHAR(128), status VARCHAR(32) NOT NULL DEFAULT 'pending', error TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE (renewal_id, period_start))""",
)


def _make_user(nick: str, role: str = 'student'):
    return _gift_make_user(f'{nick}@example.invalid', nick, role=role)


def _grant_wish_discount(client):
    r0 = client.get('/api/wish-survey/pending')
    assert r0.status_code == 200
    token = r0.get_json()['csrf']
    r1 = client.post(
        '/api/wish-survey',
        json={'answer': 'Хочу подготовиться к региональному этапу по математике и понять геометрию'},
        headers={'X-Wish-CSRF': token},
    )
    assert r1.status_code == 200
    assert r1.get_json().get('granted') is True


def _csrf_headers(client) -> dict:
    """Генерирует и возвращает валидный X-CSRF-Token в текущей сессии test_client."""
    tok = 'test-csrf-token-12345'
    with client.session_transaction() as sess:
        sess['_csrf_token'] = tok
    return {'X-CSRF-Token': tok}


@pytest.fixture
def papp(app, monkeypatch):
    """Изолированное Flask-приложение с подключёнными роутами оплаты и опроса."""
    monkeypatch.delenv('YOOKASSA_SHOP_ID', raising=False)
    monkeypatch.delenv('YOOKASSA_SECRET_KEY', raising=False)
    monkeypatch.setenv('PREMIUM_OPEN_SALES', '1')

    from models import db
    from routes.premium_pay import install_premium_pay
    from routes.surveys import install_surveys
    from services import plan_switch, schedule_days, auto_renew
    from services.security import get_csrf_token

    install_premium_pay(app)
    install_surveys(app)
    app.context_processor(lambda: {
        'tg_trial_state': lambda: {'state': 'hidden'},
        'csrf_token': get_csrf_token,
    })

    db.create_all()
    pk = ('SERIAL PRIMARY KEY' if db.engine.dialect.name == 'postgresql'
          else 'INTEGER PRIMARY KEY AUTOINCREMENT')
    with db.engine.begin() as conn:
        for ddl in _RAW_TABLES:
            conn.execute(text(ddl.format(pk=pk)))

    # Сброс флагов инициализации для свежего tmp SQLite движка (L4)
    auto_renew._TABLES_ENSURED = False
    plan_switch.ensure_tables()
    schedule_days._ensure_table()
    auto_renew.ensure_tables()

    yield app

    db.session.rollback()
    db.session.remove()
    with db.engine.begin() as conn:
        for name in ('wish_discount_orders', 'wish_survey_answers', 'readiness_survey_answers'):
            conn.execute(text(f'DROP TABLE IF EXISTS {name}'))


def _grant_sub(user_id: int, plan: str, *,
               days_left: float = 21.0, started_days_ago: float = 9.0,
               is_trial: bool = False, is_beta_access: bool = False,
               payment_id: str | None = 'yk-orig-1',
               amount_rub: int | None = None,
               now: datetime | None = None) -> tuple[int, datetime]:
    from models import db
    from services.subscription import PLAN_LIMITS

    now = now or datetime.utcnow().replace(microsecond=0)
    started_at = now - timedelta(days=started_days_ago)
    expires_at = now + timedelta(days=days_left)
    price = PLAN_LIMITS[plan]['price_rub'] if amount_rub is None else amount_rub

    db.session.execute(
        text(
            "INSERT INTO subscriptions "
            "(user_id, plan, status, started_at, expires_at, payment_id, amount_rub, "
            " is_trial, is_beta_access, created_at) "
            "VALUES (:uid, :plan, 'active', :st, :exp, :pid, :amt, :tr, :beta, :now)"
        ),
        {
            'uid': user_id, 'plan': plan, 'st': started_at, 'exp': expires_at,
            'pid': payment_id, 'amt': price,
            'tr': 1 if is_trial else 0,
            'beta': 1 if is_beta_access else 0,
            'now': now,
        },
    )
    db.session.execute(
        text("UPDATE users SET current_plan = :p, plan_expires_at = :exp WHERE id = :uid"),
        {'p': plan, 'exp': expires_at, 'uid': user_id},
    )
    db.session.commit()
    sid = db.session.execute(
        text("SELECT MAX(id) FROM subscriptions WHERE user_id = :uid"), {'uid': user_id}
    ).scalar()
    return int(sid), expires_at


# ─────────────────────────────────────────────────────────────────────────────
# 1. Конфигурация тарифа premium_light и логика обучения 1 раз в неделю
# ─────────────────────────────────────────────────────────────────────────────


def test_premium_light_config_and_pricing():
    from services.subscription import PLAN_LIMITS
    from routes.premium_pay import PLAN_INFO
    from services.pilot import PILOT_PLANS
    from services.schedule_days import PILOT_SCHEDULE_REQUIRED

    assert 'premium_light' in PLAN_LIMITS
    assert PLAN_LIMITS['premium_light']['price_rub'] == 250
    assert PLAN_LIMITS['premium_light']['duration_days'] == 30
    assert PLAN_LIMITS['premium_light']['ai_explanations_per_month'] == 150

    assert 'premium_light' in PLAN_INFO
    assert PLAN_INFO['premium_light']['price_rub'] == 250
    assert PLAN_INFO['premium_light']['icon'] == '🌱'

    assert 'premium_light' in PILOT_PLANS
    assert PILOT_SCHEDULE_REQUIRED['premium_light'] == 1


def test_premium_light_schedule_stretch_and_method_cycle(papp):
    """1 раз в неделю: в неделю 1 выбранное воскресенье разрешено (diagnostic),
    в недели 2–7 метод ровно 1 раз в 6 недель (блок из 6 занятий = 6 недель).
    """
    from services import pilot
    from services.schedule_days import save_user_days

    u = _make_user('light_cycle', 'student')
    # Подписка стартовала в понедельник 2026-11-02; выбран единственный день — воскресенье (6)
    start = datetime(2026, 11, 2, 10, 0, 0)
    _grant_sub(u.id, 'premium_light', days_left=90, started_days_ago=0, now=start)
    assert save_user_days(u.id, [6], plan='premium_light') is True

    # Неделя 1, пн–сб — дни отдыха (не выбранный день)
    for delta in range(6):
        res = pilot.pilot_session_today(u.id, now=start + timedelta(days=delta))
        assert res['enabled'] is True
        assert res['session_type'] == 'rest'

    # Неделя 1, воскресенье (выбранный день!) — диагностическое занятие, НЕ отдых
    res_w1_sun = pilot.pilot_session_today(u.id, now=start + timedelta(days=6))
    assert res_w1_sun['enabled'] is True
    assert res_w1_sun['week'] == 1
    assert res_w1_sun['session_type'] == 'diagnostic'

    # Недели 2–7 (6 недель подряд по воскресеньям): ровно 1 метод и 5 дней задач
    types = []
    for week_offset in range(1, 7):
        res = pilot.pilot_session_today(u.id, now=start + timedelta(days=6 + 7 * week_offset))
        types.append(res['session_type'])

    assert types.count('method') == 1
    assert types.count('tasks') == 5
    # На неделе 2 (1-е занятие 6-недельного блока) — метод
    assert types[0] == 'method'


def test_premium_light_schedule_days_and_session_info(papp):
    from curator.session_plan import session_info
    from services.schedule_days import save_user_days, days_for_plan, required_days_count

    u = _make_user('light_student', 'student')
    _grant_sub(u.id, 'premium_light', days_left=25, started_days_ago=5)

    # Пока день не выбран — days_for_plan возвращает None, required == 1
    assert required_days_count('premium_light') == 1
    assert days_for_plan(u.id, 'premium_light') is None

    # Отказ на 2 дня или 0 дней
    assert save_user_days(u.id, [0, 2], plan='premium_light') is False
    assert save_user_days(u.id, [], plan='premium_light') is False

    # Сохраняем 1 день (среда = 2)
    assert save_user_days(u.id, [2], plan='premium_light') is True
    assert days_for_plan(u.id, 'premium_light') == [2]

    # 7-дневная полоса в session_info: 1 занятие + 6 выходных
    info = session_info(u.id)
    assert info['active'] is True
    assert info['lessons_per_week'] == 1
    assert info['rest_days_count'] == 6
    assert len(info['plan']) == 7
    assert sum(1 for item in info['plan'] if item.get('lesson_type') == 'rest') == 6


# ─────────────────────────────────────────────────────────────────────────────
# 2. Математика пропорционального расчёта доплаты (proration)
# ─────────────────────────────────────────────────────────────────────────────


def test_proration_exact_9_days_used_21_left(papp):
    """Кейс пользователя: 9 дней прошло, 21 день остался — точные целые суммы."""
    from models import db
    from services.plan_switch import quote_plan_switch

    now = datetime(2026, 12, 10, 12, 0, 0)
    u = _make_user('prorate_u', 'student')
    sid, _ = _grant_sub(u.id, 'premium_light', days_left=21, started_days_ago=9, now=now)

    # 250 -> 500 на 21/30 дней: (500 - 250) * 21 / 30 = 175 ₽ ровно
    q_calm = quote_plan_switch(u.id, 'premium_calm', now=now)
    assert q_calm['mode'] == 'upgrade'
    assert q_calm['remaining_days'] == 21
    assert q_calm['amount_rub'] == 175
    assert q_calm['from_plan'] == 'premium_light'
    assert q_calm['to_plan'] == 'premium_calm'

    # 250 -> 800 на 21/30 дней: (800 - 250) * 21 / 30 = 385 ₽ ровно
    q_intense = quote_plan_switch(u.id, 'premium_intense', now=now)
    assert q_intense['mode'] == 'upgrade'
    assert q_intense['amount_rub'] == 385

    # Тот же тариф
    q_same = quote_plan_switch(u.id, 'premium_light', now=now)
    assert q_same['mode'] == 'same'
    assert q_same['amount_rub'] == 0

    # 500 -> 800 на 21/30 дней: (800 - 500) * 21 / 30 = 210 ₽ ровно
    db.session.execute(text("UPDATE subscriptions SET plan = 'premium_calm' WHERE id = :id"), {'id': sid})
    db.session.commit()
    q_500_800 = quote_plan_switch(u.id, 'premium_intense', now=now)
    assert q_500_800['mode'] == 'upgrade'
    assert q_500_800['amount_rub'] == 210

    # 500 -> 250: бесплатный даунгрейд
    q_down = quote_plan_switch(u.id, 'premium_light', now=now)
    assert q_down['mode'] == 'downgrade'
    assert q_down['amount_rub'] == 0


def test_proration_edge_cases(papp):
    """Полные 30 дней, 1 день, >30 дней (бонус), и <1 часа (expiring_soon)."""
    from models import db
    from services.plan_switch import quote_plan_switch

    now = datetime(2026, 12, 10, 12, 0, 0)
    u = _make_user('edge_u', 'student')
    sid, _ = _grant_sub(u.id, 'premium_light', days_left=30, started_days_ago=0, now=now)

    # Полные 30 дней: 250 -> 500 = 250 ₽, 250 -> 800 = 550 ₽
    assert quote_plan_switch(u.id, 'premium_calm', now=now)['amount_rub'] == 250
    assert quote_plan_switch(u.id, 'premium_intense', now=now)['amount_rub'] == 550

    # 1 день: (500-250)*1/30 = 8.33 -> 8 ₽; (800-250)*1/30 = 18.33 -> 18 ₽
    db.session.execute(
        text("UPDATE subscriptions SET expires_at = :exp WHERE id = :id"),
        {'exp': now + timedelta(hours=12), 'id': sid},
    )
    db.session.commit()
    q1 = quote_plan_switch(u.id, 'premium_calm', now=now)
    assert q1['remaining_days'] == 1
    assert q1['amount_rub'] == 8
    assert quote_plan_switch(u.id, 'premium_intense', now=now)['amount_rub'] == 18

    # >30 дней (например 35 дней): 250 * 35 / 30 = 291.67 -> 292 ₽
    db.session.execute(
        text("UPDATE subscriptions SET expires_at = :exp WHERE id = :id"),
        {'exp': now + timedelta(days=35), 'id': sid},
    )
    db.session.commit()
    q35 = quote_plan_switch(u.id, 'premium_calm', now=now)
    assert q35['remaining_days'] == 35
    assert q35['amount_rub'] == 292

    # <1 часа до истечения: expiring_soon
    db.session.execute(
        text("UPDATE subscriptions SET expires_at = :exp WHERE id = :id"),
        {'exp': now + timedelta(minutes=30), 'id': sid},
    )
    db.session.commit()
    q_soon = quote_plan_switch(u.id, 'premium_calm', now=now)
    assert q_soon['mode'] == 'expiring_soon'


def test_exclusions_not_switchable(papp):
    """Триал, бета, семейное/школьное место (seat:), и legacy premium_monthly не переключаются."""
    from services.plan_switch import quote_plan_switch

    cases = [
        ('u_trial', 'premium_light', True, False, 'trial-1'),
        ('u_beta', 'premium_light', False, True, 'beta-1'),
        ('u_seat', 'premium_intense', False, False, 'seat:42'),
        ('u_legacy', 'premium_monthly', False, False, 'legacy-1'),
    ]
    for uname, plan, is_trial, is_beta, pid in cases:
        u = _make_user(uname, 'student')
        _grant_sub(u.id, plan, days_left=20,
                   is_trial=is_trial, is_beta_access=is_beta, payment_id=pid)
        assert quote_plan_switch(u.id, 'premium_calm') is None, f'{uname} should not be switchable'


# ─────────────────────────────────────────────────────────────────────────────
# 3. E2E апгрейд через checkout -> create -> return/activation (demo + YooKassa)
# ─────────────────────────────────────────────────────────────────────────────


def test_upgrade_e2e_demo_preserves_expiry_and_updates_autorenew(papp):
    """Апгрейд 250 -> 500 на 21 день: доплата 175 ₽, точный expires_at сохранён,
    автопродление обновлено на premium_calm / 500 ₽, скидка опроса не потрачена,
    повторная активация идемпотентна.
    """
    from models import db
    from services.plan_switch import get_upgrade_order, _as_dt
    from routes.wish_survey import survey_state
    from routes.premium_pay import activate_premium_for_payment

    u = _make_user('up_student', 'student')
    _, orig_expires = _grant_sub(u.id, 'premium_light', days_left=20.95, started_days_ago=9.05)

    # Автопродление на старом тарифе 250 ₽
    db.session.execute(
        text(
            "INSERT INTO premium_auto_renewals "
            "(user_id, plan, price_rub, payment_method_id, enabled, next_charge_at) "
            "VALUES (:uid, 'premium_light', 250, 'pm_test_1', 1, :nxt)"
        ),
        {'uid': u.id, 'nxt': orig_expires},
    )
    db.session.commit()

    client = papp.test_client()
    _login(client, u)

    # Выдадим неиспользованную скидку 30% из опроса — она НЕ должна применяться/тратиться на апгрейде
    _grant_wish_discount(client)
    assert survey_state(u.id)['available'] is True

    # 0) Открытие checkout своего же тарифа показывает список switch_options без ошибок
    r_own = client.get('/payments/premium/checkout?plan=premium_light')
    assert r_own.status_code == 200
    html_own = r_own.get_data(as_text=True)
    assert 'Перейти на другой тариф на оставшийся срок' in html_own
    assert '+175 ₽' in html_own
    assert '+385 ₽' in html_own

    # 1) Checkout на premium_calm показывает формулу доплаты 175 ₽
    r_chk = client.get('/payments/premium/checkout?plan=premium_calm')
    assert r_chk.status_code == 200
    html_chk = r_chk.get_data(as_text=True)
    assert 'Доплатить 175 ₽' in html_chk
    assert '(500 − 250)' in html_chk

    # 2) Несовпадение expected_amount -> 409 price_changed
    r_bad = client.post('/payments/premium/create', json={
        'plan': 'premium_calm', 'expected_amount': 500,
    })
    assert r_bad.status_code == 409
    assert r_bad.get_json()['price_changed'] is True

    # 3) Создание демо-платежа на 175 ₽
    r_create = client.post('/payments/premium/create', json={
        'plan': 'premium_calm', 'expected_amount': 175,
    })
    assert r_create.status_code == 200
    cdata = r_create.get_json()
    assert cdata['ok'] is True
    assert cdata['demo'] is True
    assert cdata['upgrade'] is True
    oid = cdata['order_id']

    # Метаданные апгрейда сохранены в premium_upgrade_orders
    uord = get_upgrade_order(order_id=oid)
    assert uord is not None
    assert uord['from_plan'] == 'premium_light'
    assert uord['to_plan'] == 'premium_calm'
    assert uord['surcharge_rub'] == 175
    pid = uord['payment_id']

    # 4) Возврат с демо-оплаты активирует апгрейд и показывает «Тариф обновлён!»
    r_ret = client.get(cdata['redirect'])
    assert r_ret.status_code == 200
    html_ret = r_ret.get_data(as_text=True)
    assert 'Тариф обновлён!' in html_ret
    assert '175 ₽' in html_ret
    assert 'Выбрать дни занятий' in html_ret

    # Подписка переключилась на premium_calm с СОХРАНЕНИЕМ expires_at
    active_rows = db.session.execute(
        text("SELECT plan, expires_at, amount_rub FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).fetchall()
    assert len(active_rows) == 1
    assert active_rows[0][0] == 'premium_calm'
    assert _as_dt(active_rows[0][1]) == orig_expires
    assert float(active_rows[0][2]) == 175.0

    # Старая подписка помечена superseded
    sup_rows = db.session.execute(
        text("SELECT plan FROM subscriptions WHERE user_id = :u AND status = 'superseded'"),
        {'u': u.id},
    ).fetchall()
    assert len(sup_rows) == 1
    assert sup_rows[0][0] == 'premium_light'

    # 5) Автопродление обновлено на ПОЛНУЮ цену 500 ₽ (а не 175 ₽!)
    ar = db.session.execute(
        text("SELECT plan, price_rub FROM premium_auto_renewals WHERE user_id = :uid"),
        {'uid': u.id},
    ).fetchone()
    assert ar[0] == 'premium_calm'
    assert float(ar[1]) == 500.0

    # 6) Скидка 30% из опроса НЕ потрачена на апгрейде
    st = survey_state(u.id)
    assert st['available'] is True
    assert st['used'] is False

    # 7) Повторный вызов активации (идемпотентность webhook/return) не создаёт дубль
    res_dup = activate_premium_for_payment(u.id, 'premium_calm', payment_id=pid, order_id=oid)
    assert res_dup['ok'] is True
    cnt = db.session.execute(
        text("SELECT COUNT(*) FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).scalar()
    assert cnt == 1


def test_upgrade_yookassa_live_mock_and_race_guard(papp, monkeypatch):
    """Проверка создания платежа в YooKassa (mock) + защита от гонки двух ордеров
    (второй, более дешёвый ордер НЕ даунгрейдит уже применённый более высокий тариф).
    """
    from models import db
    import routes.premium_pay as pp
    from services.plan_switch import _as_dt

    u = _make_user('yk_race_u', 'student')
    _, orig_expires = _grant_sub(u.id, 'premium_light', days_left=20.95, started_days_ago=9.05)

    monkeypatch.setattr(pp, '_yk_config', lambda: {
        'configured': True, 'shop_id': '12345', 'secret_key': 'test_secret_key',
        'send_receipt': True, 'is_test': True,
    })

    sent_payloads = []
    counter = {'n': 0}

    class _Resp:
        def __init__(self, idx):
            self.status_code = 200
            self.content = b'1'
            self._idx = idx

        def json(self):
            return {
                'id': f'yk-live-{self._idx}',
                'status': 'pending',
                'confirmation': {'confirmation_url': f'https://yookassa.test/pay/{self._idx}'},
            }

    def fake_post(url, auth=None, headers=None, data=None, timeout=None):
        counter['n'] += 1
        sent_payloads.append(_json.loads(data.decode('utf-8')))
        return _Resp(counter['n'])

    monkeypatch.setattr(pp.requests, 'post', fake_post)

    client = papp.test_client()
    _login(client, u)

    # Создаём два ордера: один на Спокойный (175 ₽), второй на Работягу (385 ₽)
    r1 = client.post('/payments/premium/create', json={'plan': 'premium_calm', 'expected_amount': 175})
    assert r1.status_code == 200, r1.get_json()
    assert r1.get_json()['upgrade'] is True
    oid_calm = sent_payloads[0]['metadata']['order_id']

    r2 = client.post('/payments/premium/create', json={'plan': 'premium_intense', 'expected_amount': 385})
    assert r2.status_code == 200, r2.get_json()
    assert r2.get_json()['upgrade'] is True
    oid_intense = sent_payloads[1]['metadata']['order_id']

    # Проверяем, что в YooKassa и в чек ушли точные суммы доплаты
    assert sent_payloads[0]['amount'] == {'value': '175.00', 'currency': 'RUB'}
    assert sent_payloads[0]['receipt']['items'][0]['amount'] == {'value': '175.00', 'currency': 'RUB'}
    assert sent_payloads[0]['metadata']['upgrade_from'] == 'premium_light'

    assert sent_payloads[1]['amount'] == {'value': '385.00', 'currency': 'RUB'}
    assert sent_payloads[1]['receipt']['items'][0]['amount'] == {'value': '385.00', 'currency': 'RUB'}
    assert sent_payloads[1]['metadata']['upgrade_from'] == 'premium_light'

    # Сначала проходит платёж на «Работягу» (800 ₽)
    res_hi = pp.activate_premium_for_payment(
        u.id, 'premium_intense', payment_id='yk-live-2', order_id=oid_intense
    )
    assert res_hi['ok'] is True
    row = db.session.execute(
        text("SELECT plan, expires_at FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).fetchone()
    assert row[0] == 'premium_intense'
    assert _as_dt(row[1]) == orig_expires

    # Затем с опозданием приходит вебхук по ордеру «Спокойный» (500 ₽) — НЕ должен понизить!
    res_lo = pp.activate_premium_for_payment(
        u.id, 'premium_calm', payment_id='yk-live-1', order_id=oid_calm
    )
    assert res_lo['ok'] is True
    plan_after = db.session.execute(
        text("SELECT plan FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).scalar()
    assert plan_after == 'premium_intense'


def test_late_settling_upgrade_floor_one_day(papp):
    """Если ордер создан незадолго до истечения, а оплата прошла чуть позже срока,
    ученик получает минимум +1 день на новом тарифе.
    """
    from models import db
    from services.plan_switch import record_upgrade_order, _as_dt
    from routes.premium_pay import activate_premium_for_payment

    u = _make_user('late_u', 'student')
    now = datetime.utcnow().replace(microsecond=0)
    past_exp = now - timedelta(hours=2)
    sid, _ = _grant_sub(u.id, 'premium_light', days_left=-2/24, started_days_ago=30, now=now)

    oid = 'pm-late-ord-1'
    pid = 'yk-late-1'
    db.session.execute(
        text(
            "INSERT INTO yookassa_payments "
            "(order_id, payment_id, user_id, item_code, amount_rub, status, created_at) "
            "VALUES (:oid, :pid, :uid, 'premium_calm', 17, 'pending', :now)"
        ),
        {'oid': oid, 'pid': pid, 'uid': u.id, 'now': now},
    )
    record_upgrade_order(
        order_id=oid,
        user_id=u.id,
        payer_user_id=u.id,
        quote={
            'from_plan': 'premium_light',
            'to_plan': 'premium_calm',
            'source_subscription_id': sid,
            'expires_at': past_exp,
            'remaining_days': 2,
            'amount_rub': 17,
        },
        payment_id=pid,
    )
    db.session.commit()

    res = activate_premium_for_payment(u.id, 'premium_calm', payment_id=pid, order_id=oid)
    assert res['ok'] is True
    assert res.get('upgraded') is True
    row = db.session.execute(
        text("SELECT plan, expires_at FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).fetchone()
    assert row is not None
    assert row[0] == 'premium_calm'
    assert _as_dt(row[1]) > datetime.utcnow() + timedelta(hours=23)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Бесплатный даунгрейд через POST /payments/premium/switch
# ─────────────────────────────────────────────────────────────────────────────


def test_free_downgrade_e2e(papp):
    """Бесплатный переход 800 -> 250 сохраняет expires_at, пишет amount_rub=0,
    обновляет автопродление на 250 ₽ и требует выбрать 1 день занятий.
    """
    from models import db
    from services.plan_switch import _as_dt
    from services.schedule_days import save_user_days, days_for_plan

    u = _make_user('down_student', 'student')
    _, orig_expires = _grant_sub(u.id, 'premium_intense', days_left=18, started_days_ago=12)
    assert save_user_days(u.id, [0, 1, 2, 3, 4, 5], plan='premium_intense') is True

    db.session.execute(
        text(
            "INSERT INTO premium_auto_renewals "
            "(user_id, plan, price_rub, payment_method_id, enabled, next_charge_at) "
            "VALUES (:uid, 'premium_intense', 800, 'pm_ar_2', 1, :nxt)"
        ),
        {'uid': u.id, 'nxt': orig_expires},
    )
    db.session.commit()

    client = papp.test_client()
    _login(client, u)

    # Checkout для даунгрейда показывает 0 ₽ и кнопку бесплатного перехода
    r_chk = client.get('/payments/premium/checkout?plan=premium_light')
    assert r_chk.status_code == 200
    html = r_chk.get_data(as_text=True)
    assert 'бесплатный переход' in html
    assert 'pmSwitch()' in html

    # M3: без CSRF-токена /switch отклоняется с 403
    r_no_csrf = client.post('/payments/premium/switch', json={'plan': 'premium_light'})
    assert r_no_csrf.status_code == 403

    hdrs = _csrf_headers(client)

    # Попытка переключиться на свой же тариф -> 409
    r_same = client.post('/payments/premium/switch', json={'plan': 'premium_intense'}, headers=hdrs)
    assert r_same.status_code == 409

    # Бесплатный переход на premium_light
    r_sw = client.post('/payments/premium/switch', json={'plan': 'premium_light'}, headers=hdrs)
    assert r_sw.status_code == 200
    data = r_sw.get_json()
    assert data['ok'] is True
    assert data['from_plan'] == 'premium_intense'
    assert data['plan'] == 'premium_light'
    assert data['redirect'] == '/schedule'

    active_rows = db.session.execute(
        text("SELECT plan, expires_at, amount_rub FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).fetchall()
    assert len(active_rows) == 1
    assert active_rows[0][0] == 'premium_light'
    assert _as_dt(active_rows[0][1]) == orig_expires
    assert float(active_rows[0][2]) == 0.0

    # Автопродление обновлено на 250 ₽
    ar = db.session.execute(
        text("SELECT plan, price_rub FROM premium_auto_renewals WHERE user_id = :uid"),
        {'uid': u.id},
    ).fetchone()
    assert ar[0] == 'premium_light'
    assert float(ar[1]) == 250.0

    # Расписание: было 6 дней, теперь требуется 1 день -> days_for_plan возвращает None (нужно выбрать заново)
    assert days_for_plan(u.id, 'premium_light') is None

    # Попытка апгрейда через /switch (теперь мы на light, хотим calm) -> 400
    r_up_via_switch = client.post('/payments/premium/switch', json={'plan': 'premium_calm'}, headers=hdrs)
    assert r_up_via_switch.status_code == 400


def test_wish_discount_applies_to_new_premium_light_purchase(papp):
    """Новая покупка «Лёгкого» со скидкой 30% из опроса стоит ровно 175 ₽."""
    from models import db
    from routes.wish_survey import price_for_plan

    u = _make_user('wish_light_u', 'student')
    client = papp.test_client()
    _login(client, u)
    _grant_wish_discount(client)

    p = price_for_plan(250, u.id)
    assert p['base'] == 250
    assert p['discount_pct'] == 30
    assert p['amount'] == 175

    # И через /payments/premium/create создаётся заказ ровно на 175 ₽
    r = client.post('/payments/premium/create', json={'plan': 'premium_light', 'expected_amount': 175})
    assert r.status_code == 200, r.get_json()
    oid = r.get_json()['order_id']
    amt = db.session.execute(
        text("SELECT amount_rub FROM yookassa_payments WHERE order_id = :o"),
        {'o': oid},
    ).scalar()
    assert int(amt) == 175


def test_parent_gift_upgrade_and_unauthorized_for_user_blocked(papp):
    """Родитель может апгрейдить тариф привязанного ребёнка; чужой пользователь — 403."""
    from models import db, ParentChildLink
    from services.plan_switch import _as_dt

    parent = _make_user('par_u', 'parent')
    stranger = _make_user('stranger_u', 'parent')
    child = _make_user('child_u', 'student')
    _, orig_expires = _grant_sub(child.id, 'premium_light', days_left=20.95, started_days_ago=9.05)

    link = ParentChildLink(parent_id=parent.id, child_id=child.id, status='accepted')
    db.session.add(link)
    db.session.commit()

    # Чужой родитель не может переключить тариф чужому ребёнку
    c_stranger = papp.test_client()
    _login(c_stranger, stranger)
    r_403 = c_stranger.post('/payments/premium/switch', json={'plan': 'premium_light', 'for_user': child.id})
    assert r_403.status_code == 403

    # Свой родитель апгрейдит ребёнка с light (250) на calm (500) за 175 ₽
    c_parent = papp.test_client()
    _login(c_parent, parent)
    r_up = c_parent.post('/payments/premium/create', json={
        'plan': 'premium_calm', 'for_user': child.id, 'expected_amount': 175,
    })
    assert r_up.status_code == 200, r_up.get_json()
    cdata = r_up.get_json()
    assert cdata['upgrade'] is True

    # Переходим по demo return — подписка ребёнка обновляется с сохранением expires_at
    r_ret = c_parent.get(cdata['redirect'])
    assert r_ret.status_code == 200

    row = db.session.execute(
        text("SELECT plan, expires_at FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': child.id},
    ).fetchone()
    assert row[0] == 'premium_calm'
    assert _as_dt(row[1]) == orig_expires


def test_subscribe_template_shows_light_plan_and_switch_quotes(papp):
    """Шаблон templates/subscribe.html рендерит 3 тарифа (250/500/800 ₽),
    а для активного ученика на «Лёгком» (21 день остался) — кнопки перехода за 175 ₽ и 385 ₽.
    """
    from flask import render_template
    from flask_login import login_user
    from services.plan_switch import quotes_for_user

    u = _make_user('sub_page_u', 'student')

    with papp.test_request_context('/subscribe'):
        login_user(u)
        h0 = render_template(
            'subscribe.html',
            current_plan='free',
            is_parent_or_teacher=False,
            user_role='student',
            is_pilot=True,
            is_diamond_buyer=False,
            show_payments_catalog=True,
            wish={'available': False},
            wish_prices={},
            switch_quotes={},
        )
        assert '250 ₽' in h0
        assert '500 ₽' in h0
        assert '800 ₽' in h0
        assert '/payments/premium/checkout?plan=premium_light' in h0
        assert '/payments/premium/checkout?plan=premium_calm' in h0
        assert '/payments/premium/checkout?plan=premium_intense' in h0

    # С активным «Лёгким» (21 день до конца): видны доплаты 175 ₽ и 385 ₽
    _grant_sub(u.id, 'premium_light', days_left=20.95, started_days_ago=9.05)
    with papp.test_request_context('/subscribe'):
        login_user(u)
        h1 = render_template(
            'subscribe.html',
            current_plan='premium_light',
            is_parent_or_teacher=False,
            user_role='student',
            is_pilot=True,
            is_diamond_buyer=False,
            show_payments_catalog=True,
            wish={'available': False},
            wish_prices={},
            switch_quotes=quotes_for_user(u.id),
        )
        assert 'Перейти за 175 ₽' in h1
        assert 'Перейти за 385 ₽' in h1
        assert 'Ваш текущий тариф' in h1


# ─────────────────────────────────────────────────────────────────────────────
# 5. Регрессионные тесты по итогам аудита безопасности и биллинга (B1, H1–H7, M3, M5, L1–L3)
# ─────────────────────────────────────────────────────────────────────────────


def test_b1_inflight_renewal_blocks_switch_and_uses_charged_plan(papp):
    """B1: незавершённое автосписание блокирует смену тарифа; а если списание
    завершается позже, handle_succeeded_payment активирует ИМЕННО списанный тариф
    из yookassa_payments (250 ₽ -> premium_light), а не изменённый premium_auto_renewals.
    """
    from models import db
    from services.auto_renew import handle_succeeded_payment
    from services.plan_switch import quote_plan_switch

    u = _make_user('b1_user', 'student')
    now = datetime.utcnow().replace(microsecond=0)
    _, orig_exp = _grant_sub(u.id, 'premium_light', days_left=0.5, started_days_ago=29.5, now=now)

    # Создаём запись автопродления и pending-попытку списания на 250 ₽ (premium_light)
    db.session.execute(text(
        "INSERT INTO premium_auto_renewals"
        " (user_id, plan, price_rub, payment_method_id, enabled, next_charge_at)"
        " VALUES (:u, 'premium_light', 250.0, 'pm_b1', 1, :exp)"
    ), {'u': u.id, 'exp': orig_exp})
    ren_id = db.session.execute(
        text("SELECT id FROM premium_auto_renewals WHERE user_id = :u"), {'u': u.id}
    ).scalar()
    p_start = orig_exp
    p_end = orig_exp + timedelta(days=30)
    db.session.execute(text(
        "INSERT INTO premium_renewal_attempts"
        " (renewal_id, period_start, period_end, order_id, payment_id, status)"
        " VALUES (:rid, :ps, :pe, 'ord_b1', 'pay_b1', 'pending')"
    ), {'rid': ren_id, 'ps': p_start, 'pe': p_end})
    db.session.execute(text(
        "INSERT INTO yookassa_payments"
        " (order_id, payment_id, user_id, item_code, amount_rub, status)"
        " VALUES ('ord_b1', 'pay_b1', :u, 'premium_light', 250.0, 'pending')"
    ), {'u': u.id})
    db.session.commit()

    # Пока попытка в статусе pending — quote_plan_switch заблокирован (None)
    assert quote_plan_switch(u.id, 'premium_intense', now=now) is None

    # Даже если premium_auto_renewals успели переключить на premium_intense (800 ₽),
    # финализация списания на 250 ₽ обязана выдать именно premium_light!
    db.session.execute(text(
        "UPDATE premium_auto_renewals SET plan = 'premium_intense', price_rub = 800.0"
        " WHERE user_id = :u"
    ), {'u': u.id})
    db.session.commit()

    handled = handle_succeeded_payment('ord_b1', 'pay_b1', u.id, 'premium_light')
    assert handled is True

    renewed = db.session.execute(text(
        "SELECT plan, amount_rub FROM subscriptions"
        " WHERE user_id = :u AND payment_id = 'yookassa:pay_b1'"
    ), {'u': u.id}).fetchone()
    assert renewed is not None
    assert renewed[0] == 'premium_light'
    assert int(renewed[1]) == 250


def test_h1_future_sub_blocks_switch_and_next_charge_never_moves_backwards(papp):
    """H1: наличие уже оплаченного будущего периода блокирует смену тарифа;
    _sync_auto_renew_plan никогда не сдвигает next_charge_at назад.
    """
    from models import db
    from services.plan_switch import quote_plan_switch, _sync_auto_renew_plan, _as_dt

    u = _make_user('h1_user', 'student')
    now = datetime.utcnow().replace(microsecond=0)
    _, cur_exp = _grant_sub(u.id, 'premium_light', days_left=5, started_days_ago=25, now=now)

    # Добавляем оплаченный будущий период (cur_exp .. cur_exp + 30д)
    future_exp = cur_exp + timedelta(days=30)
    db.session.execute(text(
        "INSERT INTO subscriptions"
        " (user_id, plan, status, started_at, expires_at, payment_id, amount_rub, is_beta_access, is_trial)"
        " VALUES (:u, 'premium_light', 'active', :s, :e, 'yk:fut', 250, 0, 0)"
    ), {'u': u.id, 's': cur_exp.isoformat(), 'e': future_exp.isoformat()})
    db.session.execute(text(
        "INSERT INTO premium_auto_renewals"
        " (user_id, plan, price_rub, payment_method_id, enabled, next_charge_at)"
        " VALUES (:u, 'premium_light', 250.0, 'pm_h1', 1, :exp)"
    ), {'u': u.id, 'exp': future_exp})
    db.session.commit()

    # Смена тарифа заблокирована, пока есть будущий оплаченный период
    assert quote_plan_switch(u.id, 'premium_calm', now=now) is None

    # Даже при прямом вызове _sync_auto_renew_plan с более ранним cur_exp дата не откатится
    _sync_auto_renew_plan(u.id, 'premium_calm', cur_exp, now)
    db.session.commit()
    nxt = db.session.execute(
        text("SELECT next_charge_at FROM premium_auto_renewals WHERE user_id = :u"),
        {'u': u.id},
    ).scalar()
    assert _as_dt(nxt) == future_exp


def test_h2_partial_amount_and_db_error_fail_closed(papp, monkeypatch):
    """H2: частичная сумма без записи в premium_upgrade_orders и без скидки
    wish_discount_orders НЕ выдаёт 30 дней (fail-closed + откат paid_at);
    ошибка чтения premium_upgrade_orders также откатывает транзакцию.
    """
    from models import db
    from routes.premium_pay import activate_premium_for_payment
    import services.plan_switch as ps

    u = _make_user('h2_user', 'student')
    oid1 = 'ord_h2_partial'
    db.session.execute(text(
        "INSERT INTO yookassa_payments (order_id, payment_id, user_id, item_code, amount_rub, status)"
        " VALUES (:oid, 'pay_h2_1', :u, 'premium_intense', 175.0, 'succeeded')"
    ), {'oid': oid1, 'u': u.id})
    db.session.commit()

    res1 = activate_premium_for_payment(u.id, 'premium_intense', payment_id='pay_h2_1', order_id=oid1)
    assert res1['ok'] is False
    assert res1['error'] == 'partial_amount_mismatch'
    # paid_at откатился, подписка не создана
    paid_at = db.session.execute(
        text("SELECT paid_at FROM yookassa_payments WHERE order_id = :o"), {'o': oid1}
    ).scalar()
    assert paid_at is None
    assert db.session.execute(
        text("SELECT COUNT(*) FROM subscriptions WHERE user_id = :u"), {'u': u.id}
    ).scalar() == 0

    # Ошибка чтения get_upgrade_order также fail-closed
    oid2 = 'ord_h2_dberr'
    db.session.execute(text(
        "INSERT INTO yookassa_payments (order_id, payment_id, user_id, item_code, amount_rub, status)"
        " VALUES (:oid, 'pay_h2_2', :u, 'premium_calm', 500.0, 'succeeded')"
    ), {'oid': oid2, 'u': u.id})
    db.session.commit()

    def _boom(*args, **kwargs):
        raise RuntimeError('db timeout')

    monkeypatch.setattr(ps, 'get_upgrade_order', _boom)
    res2 = activate_premium_for_payment(u.id, 'premium_calm', payment_id='pay_h2_2', order_id=oid2)
    assert res2['ok'] is False
    assert db.session.execute(
        text("SELECT paid_at FROM yookassa_payments WHERE order_id = :o"), {'o': oid2}
    ).scalar() is None


def test_h3_and_m5_stale_upgrade_keeps_longer_sub_and_late_upgrade_grants_paid_days(papp):
    """H3: устаревший апгрейд не укорачивает более новую подписку и помечается refund_needed.
    M5: если апгрейд дошёл после истечения исходной подписки (и новой нет),
    ученик получает оплаченные remaining_days (не обрезается до 1 дня).
    """
    from models import db
    from routes.premium_pay import activate_premium_for_payment
    from services.plan_switch import record_upgrade_order, _as_dt

    now = datetime.utcnow().replace(microsecond=0)

    # H3: у ученика уже есть свежая подписка до now + 30д, а старый апгрейд был до now + 10д
    u1 = _make_user('h3_stale_u', 'student')
    _, newer_exp = _grant_sub(u1.id, 'premium_calm', days_left=30, started_days_ago=0, now=now)
    stale_target = now + timedelta(days=10)
    db.session.execute(text(
        "INSERT INTO yookassa_payments (order_id, payment_id, user_id, item_code, amount_rub, status)"
        " VALUES ('ord_h3', 'pay_h3', :u, 'premium_intense', 100.0, 'succeeded')"
    ), {'u': u1.id})
    record_upgrade_order(
        order_id='ord_h3', user_id=u1.id, payer_user_id=u1.id,
        quote={
            'from_plan': 'premium_calm', 'to_plan': 'premium_intense',
            'source_subscription_id': 999, 'expires_at': stale_target,
            'remaining_days': 10, 'amount_rub': 100,
        },
        payment_id='pay_h3',
    )
    db.session.commit()

    res_h3 = activate_premium_for_payment(u1.id, 'premium_intense', payment_id='pay_h3', order_id='ord_h3')
    assert res_h3['ok'] is True
    assert res_h3['refund_needed'] is True
    assert res_h3['upgraded'] is False
    row1 = db.session.execute(
        text("SELECT plan, expires_at FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u1.id},
    ).fetchone()
    assert row1[0] == 'premium_calm'
    assert _as_dt(row1[1]) == newer_exp

    # M5: исходная подписка уже истекла, но ученик оплатил апгрейд на 15 дней
    u2 = _make_user('m5_late_u', 'student')
    sid2, _ = _grant_sub(u2.id, 'premium_light', days_left=-1, started_days_ago=31, now=now)
    db.session.execute(text(
        "INSERT INTO yookassa_payments (order_id, payment_id, user_id, item_code, amount_rub, status)"
        " VALUES ('ord_m5', 'pay_m5', :u, 'premium_calm', 125.0, 'succeeded')"
    ), {'u': u2.id})
    record_upgrade_order(
        order_id='ord_m5', user_id=u2.id, payer_user_id=u2.id,
        quote={
            'from_plan': 'premium_light', 'to_plan': 'premium_calm',
            'source_subscription_id': sid2, 'expires_at': now - timedelta(hours=3),
            'remaining_days': 15, 'amount_rub': 125,
        },
        payment_id='pay_m5',
    )
    db.session.commit()

    res_m5 = activate_premium_for_payment(u2.id, 'premium_calm', payment_id='pay_m5', order_id='ord_m5')
    assert res_m5['ok'] is True
    exp2 = _as_dt(db.session.execute(
        text("SELECT expires_at FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u2.id},
    ).scalar())
    assert exp2 >= now + timedelta(days=14, hours=23)


def test_h4_and_h5_parent_cannot_downgrade_and_gift_upgrade_preserves_child_autorenew(papp):
    """H4: родитель не может бесплатно понизить тариф ребёнка (403, на checkout нет даунгрейда).
    H5: подарочный апгрейд родителем НЕ меняет автопродление ребёнка.
    """
    from models import db, ParentChildLink

    parent = _make_user('h45_par', 'parent')
    child = _make_user('h45_child', 'student')
    now = datetime.utcnow().replace(microsecond=0)
    _, exp = _grant_sub(child.id, 'premium_calm', days_left=21, started_days_ago=9, now=now)

    db.session.add(ParentChildLink(parent_id=parent.id, child_id=child.id, status='accepted'))
    db.session.execute(text(
        "INSERT INTO premium_auto_renewals"
        " (user_id, plan, price_rub, payment_method_id, enabled, next_charge_at)"
        " VALUES (:u, 'premium_calm', 500.0, 'pm_child', 1, :exp)"
    ), {'u': child.id, 'exp': exp})
    db.session.commit()

    c = papp.test_client()
    _login(c, parent)
    hdrs = _csrf_headers(c)

    # H4: POST /switch для ребёнка -> 403
    r_down = c.post('/payments/premium/switch', json={'plan': 'premium_light', 'for_user': child.id}, headers=hdrs)
    assert r_down.status_code == 403

    # H4: GET /checkout для даунгрейда ребёнка не показывает pmSwitch()
    r_chk = c.get(f'/payments/premium/checkout?plan=premium_light&for_user={child.id}')
    assert r_chk.status_code == 200
    assert 'pmSwitch()' not in r_chk.get_data(as_text=True)

    # H5: родитель апгрейдит ребёнка на premium_intense -> автопродление ребёнка остаётся 500 ₽!
    r_up = c.post('/payments/premium/create', json={
        'plan': 'premium_intense', 'for_user': child.id, 'expected_amount': 210,
    })
    assert r_up.status_code == 200, r_up.get_json()
    r_ret = c.get(r_up.get_json()['redirect'])
    assert r_ret.status_code == 200

    ar = db.session.execute(
        text("SELECT plan, price_rub FROM premium_auto_renewals WHERE user_id = :u"),
        {'u': child.id},
    ).fetchone()
    assert ar[0] == 'premium_calm'
    assert int(float(ar[1])) == 500


def test_h6_and_l1_upgrade_never_enrolls_auto_renew_and_renders_from_to_titles(papp, monkeypatch):
    """H6: при апгрейде save_payment_method=False и upsert_from_payment НЕ вызывается
    ни на /return, ни в реальном вебхуке routes/yookassa_pay.py.
    L1: на странице результата отображается «🌱 «Лёгкий» → 🌿 «Спокойный»».
    """
    from models import db
    from routes import premium_pay as pp
    from routes import yookassa_pay as ykp
    from services import auto_renew

    monkeypatch.setenv('YOOKASSA_RECURRING_PAYMENTS', '1')
    monkeypatch.setenv('YOOKASSA_SHOP_ID', 'shop_h6')
    monkeypatch.setenv('YOOKASSA_SECRET_KEY', 'sec_h6')

    upsert_calls = []
    monkeypatch.setattr(auto_renew, 'upsert_from_payment', lambda *a, **kw: upsert_calls.append((a, kw)))

    sent_payloads = []

    class _Resp:
        status_code = 200
        content = b'{"id":"yk-h6","status":"pending","confirmation":{"confirmation_url":"https://yk/h6"}}'
        def json(self):
            return _json.loads(self.content)

    def _fake_post(url, data=None, **kw):
        sent_payloads.append(_json.loads(data.decode('utf-8')))
        return _Resp()

    monkeypatch.setattr(pp.requests, 'post', _fake_post)

    u = _make_user('h6_user', 'student')
    _grant_sub(u.id, 'premium_light', days_left=20.95, started_days_ago=9.05)

    c = papp.test_client()
    _login(c, u)
    r = c.post('/payments/premium/create', json={'plan': 'premium_calm', 'expected_amount': 175})
    assert r.status_code == 200
    assert sent_payloads[0]['save_payment_method'] is False

    oid = db.session.execute(
        text("SELECT order_id FROM yookassa_payments WHERE user_id = :u"), {'u': u.id}
    ).scalar()

    # Реальный вебхук yookassa_pay: бьём по /api/payments/yookassa/webhook
    class _VerifyResp:
        status_code = 200
        def json(self):
            return {
                'id': 'yk-h6', 'status': 'succeeded', 'paid': True,
                'amount': {'value': '175.00', 'currency': 'RUB'},
                'metadata': {'order_id': oid, 'user_id': str(u.id), 'item': 'premium_calm'},
            }

    monkeypatch.setattr(ykp.requests, 'get', lambda *a, **kw: _VerifyResp())

    r_wh = c.post('/api/payments/yookassa/webhook', json={
        'event': 'payment.succeeded',
        'object': {
            'id': 'yk-h6', 'status': 'succeeded', 'paid': True,
            'amount': {'value': '175.00', 'currency': 'RUB'},
            'metadata': {'order_id': oid, 'user_id': str(u.id), 'item': 'premium_calm'},
        },
    })
    assert r_wh.status_code == 200
    assert upsert_calls == []
    # Подписка активировалась через вебхук на premium_calm
    active_plan = db.session.execute(
        text("SELECT plan FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).scalar()
    assert active_plan == 'premium_calm'

    # L1: страница возврата показывает переход от исходного тарифа к новому
    class _RetResp:
        status_code = 200
        def json(self):
            return {'id': 'yk-h6', 'status': 'succeeded'}

    monkeypatch.setattr(pp.requests, 'get', lambda *a, **kw: _RetResp())
    r_ret = c.get(f'/payments/premium/return?order_id={oid}')
    assert r_ret.status_code == 200
    html = r_ret.get_data(as_text=True)
    assert 'Лёгкий' in html and 'Спокойный' in html and '→' in html
    assert upsert_calls == []


def test_h7_and_l3_duplicate_same_plan_upgrade_and_paylink_isolation(papp):
    """H7+L3: дублирующий апгрейд того же тарифа помечается refund_needed (не перезаписывает);
    _recent_paylink разделяет обычные заказы и заказы апгрейда.
    """
    from models import db
    from routes.premium_pay import activate_premium_for_payment, _recent_paylink
    from services.plan_switch import quote_plan_switch, record_upgrade_order

    u = _make_user('h7_user', 'student')
    now = datetime.utcnow().replace(microsecond=0)
    sid, orig_exp = _grant_sub(u.id, 'premium_light', days_left=20.95, started_days_ago=9.05, now=now)

    # Два параллельных апгрейда light -> calm (175 ₽)
    for oid, pid in (('ord_h7_1', 'pay_h7_1'), ('ord_h7_2', 'pay_h7_2')):
        db.session.execute(text(
            "INSERT INTO yookassa_payments"
            " (order_id, payment_id, user_id, item_code, amount_rub, status, confirmation_url)"
            " VALUES (:o, :p, :u, 'premium_calm', 175.0, 'pending', :url)"
        ), {'o': oid, 'p': pid, 'u': u.id, 'url': f'https://yk/{oid}'})
        record_upgrade_order(
            order_id=oid, user_id=u.id, payer_user_id=u.id,
            quote={
                'from_plan': 'premium_light', 'to_plan': 'premium_calm',
                'source_subscription_id': sid, 'expires_at': orig_exp,
                'remaining_days': 21, 'amount_rub': 175,
            },
            payment_id=pid,
        )
    db.session.commit()

    # L3: обычная ссылка на 175 ₽ (без switch_quote) НЕ переиспользует апгрейд-ссылку!
    assert _recent_paylink(u.id, 'premium_calm', 175, switch_quote=None) is None
    # А повторный запрос ссылки на тот же апгрейд переиспользует существующую!
    sq = quote_plan_switch(u.id, 'premium_calm', now=now)
    assert _recent_paylink(u.id, 'premium_calm', 175, switch_quote=sq) in ('https://yk/ord_h7_1', 'https://yk/ord_h7_2')

    # Первый апгрейд применяется успешно
    r1 = activate_premium_for_payment(u.id, 'premium_calm', payment_id='pay_h7_1', order_id='ord_h7_1')
    assert r1['ok'] is True
    assert r1['upgraded'] is True

    # Второй дублирующий апгрейд того же тарифа -> refund_needed=True, не создаёт вторую подписку
    r2 = activate_premium_for_payment(u.id, 'premium_calm', payment_id='pay_h7_2', order_id='ord_h7_2')
    assert r2['ok'] is True
    assert r2['refund_needed'] is True
    assert r2['upgraded'] is False
    sub_count = db.session.execute(
        text("SELECT COUNT(*) FROM subscriptions WHERE user_id = :u AND status = 'active'"),
        {'u': u.id},
    ).scalar()
    assert sub_count == 1


def test_light_plan_present_in_about_curator_and_marketing_pages(app):
    """Тариф «Лёгкий» (250 ₽) и смена тарифов есть на /about, в кураторах и на промо-страницах."""
    import json
    from services.site_concierge import build_site_context_for_llm
    from services.curator_chat import _guide_text

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # 1. templates/about.html — тарифный блок id="pricing" и FAQ (не спрятан под is_pilot)
    with open(os.path.join(root, 'templates', 'about.html'), encoding='utf-8') as f:
        about_html = f.read()
    assert 'id="pricing"' in about_html
    assert 'Лёгкий' in about_html
    assert '250 ₽' in about_html
    assert '500 ₽' in about_html
    assert '800 ₽' in about_html
    assert 'Переход между тарифами' in about_html

    # 2. Страницы family / teachers / demo / profile
    for rel in ('templates/family.html', 'templates/teachers.html', 'templates/demo.html'):
        with open(os.path.join(root, rel), encoding='utf-8') as f:
            html = f.read()
        assert 'Лёгкий · 1 день' in html, rel
    with open(os.path.join(root, 'templates', 'profile.html'), encoding='utf-8') as f:
        prof = f.read()
    assert '«Лёгкий» (250 ₽' in prof

    # 3. Куратор (curator_guide.md), куратор подготовки (site_concierge + curator_faq.json), site_kb.json
    guide = _guide_text()
    assert '«Лёгкий»: 250 ₽' in guide
    assert '500 ₽' in guide and '800 ₽' in guide

    llm_ctx = build_site_context_for_llm()
    assert 'Лёгкий' in llm_ctx and '250 ₽' in llm_ctx
    assert '/subscribe' in llm_ctx

    with open(os.path.join(root, 'data', 'curator_faq.json'), encoding='utf-8') as f:
        faq = json.load(f)
    tariffs_faq = [q for q in faq.get('faq', []) if q.get('id') == 'faq_tariffs']
    assert tariffs_faq and '250 ₽' in tariffs_faq[0]['answer'] and 'Лёгкий' in tariffs_faq[0]['answer']

    with open(os.path.join(root, 'data', 'site_kb.json'), encoding='utf-8') as f:
        kb = json.load(f)
    pricing_kb = [e for e in kb if e.get('id') == 'pricing']
    assert pricing_kb and '250 ₽' in pricing_kb[0]['answer'] and 'Лёгкий' in pricing_kb[0]['answer']


