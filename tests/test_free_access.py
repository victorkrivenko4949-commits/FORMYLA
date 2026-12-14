"""Бесплатный режим без переменной окружения и при старых флагах продаж."""
import pytest
from flask import render_template
from flask_login import login_user
from sqlalchemy import text

from test_subscription_purchases_disabled import (
    disabled_app, _csrf_headers, _grant_premium, _login, _make_user,
)
from services.free_access import FREE_NOTICE


@pytest.fixture(autouse=True)
def free_mode(monkeypatch):
    monkeypatch.delenv('FORMYLA_FREE_ACCESS', raising=False)
    monkeypatch.setenv('PAYWALL_ENABLED', '1')
    monkeypatch.setenv('PAYWALL_MODE', 'rollout')
    monkeypatch.setenv('FREE_LIMITS_DISABLED', '0')
    monkeypatch.setenv('SUBSCRIPTION_PURCHASES_DISABLED', '0')
    monkeypatch.setenv('FIGURE_CREDITS_ENFORCED', '1')


def test_access_without_payment_or_trial(app, test_user):
    from method_week.paywall import paywall_active, user_has_paid_access
    from services import ab, limits, pilot, tg_trial
    from services.free_access import free_access_for
    from curator.session_plan import _pilot
    assert not free_access_for(None)
    assert test_user.has_access() and user_has_paid_access(test_user)
    assert pilot.has_premium_access(test_user.id) and _pilot(test_user.id)
    assert pilot.can_take_theme_test(test_user)
    assert not paywall_active() and not ab.apply_limits(test_user)
    ctx = limits.daily_context(test_user)
    assert not ctx['active'] and ctx['upgrade_url'] is None
    assert ctx['tasks_limit'] is ctx['ai_limit'] is None
    assert tg_trial.get_state(test_user)['state'] == 'hidden'
    with pytest.raises(tg_trial.TgTrialError, match='бесплатно'):
        tg_trial.claim_week(test_user)


def test_no_quotas_and_no_subscription_changes(service, db, sub_test_user, sub_premium_user):
    before = db.execute('SELECT * FROM subscriptions').fetchall()
    for uid in (sub_test_user, sub_premium_user):
        info = service.get_user_plan(uid)
        assert info['is_premium'] == (uid == sub_premium_user)
        assert info['ai_max_tokens'] == 12000
        for key in ('tasks_per_day', 'tasks_per_day_soft', 'ai_explanations_per_day',
                    'ai_explanations_per_month', 'history_days'):
            assert info['limits'][key] is None
        for feature in ('task', 'ai_explanation'):
            assert service.can_use_feature(uid, feature) == (True, '')
    assert db.execute('SELECT * FROM subscriptions').fetchall() == before


def test_existing_daily_answers_preserved(app, test_user, monkeypatch):
    from test_trial_daily_topup import _fake_bank, _mk_set
    from daily_tasks.models import DailyTaskItem
    from daily_tasks.services import top_up_undersized_set_for_paid
    from models import db
    _fake_bank(monkeypatch)
    short = _mk_set(test_user, n=1)
    first = DailyTaskItem.query.filter_by(daily_set_id=short.id).one()
    first.user_answer = '42'
    db.session.commit()
    assert top_up_undersized_set_for_paid(test_user) > 0
    assert top_up_undersized_set_for_paid(test_user) == 0
    assert db.session.get(DailyTaskItem, first.id).user_answer == '42'


def test_bank_topup_keeps_order_and_answers(app, test_user):
    from datetime import date
    from test_bank_daily import _make_assignments, _make_bank_tasks
    from models import BankIssue, db
    from services.bank_daily import build_daily_set
    uid, today = test_user.id, date.today()
    _make_assignments(app, uid, ['w1a', 'w1b', 'w1c', 'w1d', 'w1e', 'w1f', 'w1g'])
    _make_bank_tasks(app, 'w1a', 3, 7)
    old = build_daily_set(uid, today, max_items=1)['items']
    assert len(old) == 1
    issue = BankIssue.query.filter_by(user_id=uid).one()
    issue.user_answer = '42'
    db.session.commit()
    full = build_daily_set(uid, today)['items']
    assert len(full) == 5 and full[0].id == old[0].id
    assert build_daily_set(uid, today)['items'] == full
    assert BankIssue.query.filter_by(user_id=uid).count() == 5 and issue.user_answer == '42'


def test_student_sees_initial_practice_without_subscription(disabled_app):
    from curator.session_plan import current_lesson
    from method_week.paywall import install_paywall
    from services.limits import install_limits_hooks
    install_paywall(disabled_app)
    install_limits_hooks(disabled_app)
    user = _make_user('open@example.invalid', 'open_daily')
    client = disabled_app.test_client()
    _login(client, user)
    assert client.get('/probniks').status_code == 200
    response = client.get('/daily_tasks/')
    assert response.status_code == 200
    assert 'Дневной лимит' not in response.get_data(as_text=True)
    assert current_lesson(user.id)['lesson_type'] == 'practice'


def test_sales_and_trial_stay_off(disabled_app, monkeypatch):
    import app as main
    from services.auto_renew import run_renewal_job
    from services.billing.service import create_allowed_for
    from models import db
    monkeypatch.setenv('SUBSCRIPTION_PURCHASES_DISABLED', '0')
    user = _make_user('free-pay@example.invalid', 'free_pay')
    _grant_premium(user.id)
    assert not create_allowed_for(user)
    assert run_renewal_job() == {'skipped': 'purchases_disabled'}
    client = disabled_app.test_client()
    _login(client, user)
    for path in ('/payments/premium/create', '/payments/premium/switch',
                 '/payments/seats/create', '/billing/create', '/api/figures/purchase'):
        res = client.post(path, json={'plan': 'premium_calm'}, headers=_csrf_headers())
        assert res.status_code == 403, path
        assert FREE_NOTICE in res.get_json().values(), path
    for view in (main.api_subscribe, main.api_subscribe_trial):
        with disabled_app.test_request_context(method='POST', json={}):
            login_user(user)
            res = disabled_app.make_response(view())
            assert res.status_code == 403 and res.json['error'] == FREE_NOTICE
    assert db.session.execute(text('SELECT plan FROM subscriptions')).scalars().all() == ['premium_intense']


def test_public_pages_and_assistants(disabled_app):
    from services.site_concierge import build_site_context_for_llm
    from services.curator_chat import _guide_text
    with disabled_app.test_request_context('/about'):
        about = render_template('about.html')
    assert 'FORMYLA.net полностью бесплатна' in about
    for content in (about, build_site_context_for_llm(), _guide_text()):
        for old in ('через месяц', '250 ₽', '800 ₽', '/subscribe', '1 задача в день'):
            assert old not in content, old


def test_old_links_and_tutor(disabled_app, test_user):
    import app as main
    client = disabled_app.test_client()
    _login(client, test_user)
    with disabled_app.test_request_context('/subscribe'):
        login_user(test_user)
        assert main.subscribe_page().location == '/about#pricing'
        assert 'TUTOR_MESSAGE_LIMIT = Infinity' in render_template('tutor_widget.html')
    assert client.get('/payments/premium/checkout').location == '/about#pricing'
    assert client.get('/payment-stub').location == '/geometry/draw/'
    # В тестовом приложении /pricing перекрыт заглушкой conftest.
    from routes.figures import pricing_page
    with disabled_app.test_request_context('/pricing'):
        assert pricing_page().location == '/geometry/draw/'
    assert client.get('/api/figures/balance').json['unlimited']


def test_drawing_does_not_use_credits(app, test_user, figure_build_job, monkeypatch):
    from routes import figures_generator as fg
    from models import db
    monkeypatch.setattr(fg, 'FIGURE_CREDITS_ENFORCED', True)
    test_user.figure_credits = 0
    db.session.commit()
    assert fg._charge_credit(figure_build_job.id)[0]
    assert not figure_build_job.credit_charged and test_user.figure_credits == 0


def test_drawing_only_limits_bursts(app, test_user, monkeypatch):
    from datetime import datetime, timedelta
    from models import db, FigureBuildJob
    from routes import figures_generator as fg
    monkeypatch.setattr(fg, 'RATE_LIMIT_MAX', 10)
    monkeypatch.setattr(fg, 'RATE_LIMIT_WINDOW', 3600)
    with app.test_request_context():
        login_user(test_user)
        for minutes in (5, 0):
            stamp = datetime.utcnow() - timedelta(minutes=minutes)
            for i in range(10):
                db.session.add(FigureBuildJob(user_id=test_user.id, problem_text=f'Чертёж {i}',
                                               status='done', model_name='test', created_at=stamp))
            db.session.commit()
            allowed, retry = fg._rate_check()
            assert allowed == (minutes == 5)
            assert retry <= 61


def test_flexible_schedule(disabled_app, test_user, monkeypatch):
    from routes.schedule_days import schedule_days_bp
    from services import schedule_days as sd
    from services.curator_actions import set_days
    from curator.session_plan import _chosen_days, _pilot_variant
    from models import db
    disabled_app.register_blueprint(schedule_days_bp)
    uid = test_user.id
    assert _chosen_days(uid, _pilot_variant(uid)) == list(range(7))
    assert sd.save_user_days(uid, [1], 'premium_light')
    client = disabled_app.test_client()
    _login(client, test_user)
    assert 'var chosen = [1]' in client.get('/schedule').get_data(as_text=True)
    for days in ([0], [1, 6], list(range(7)), [], [1, 1], [7]):
        res = client.post('/schedule/save', json={'days': days})
        assert res.json['ok'] == (days in ([0], [1, 6], list(range(7))))
    assert set_days(uid, [0, 3, 4, 5])['ok']
    monkeypatch.setattr(db.session, 'commit', lambda: pytest.fail('Чтение изменило БД'))
    assert _chosen_days(uid, _pilot_variant(uid)) == [0, 3, 4, 5]


@pytest.mark.parametrize('role', ['parent', 'teacher'])
def test_unlimited_seats_require_consent(disabled_app, student_users, role):
    from models import ParentChildLink, T10GroupMember
    from routes.seat_pay import seat_gate
    from test_seat_limits import _make_group
    owner = _make_user(f'{role}@example.invalid', f'free_{role}', role)
    gate = seat_gate(owner.id, role)
    assert gate['can_add'] and gate['unlimited'] and not gate['sub']
    client = disabled_app.test_client()
    _login(client, owner)
    assert client.get('/tariffs/' + role).location == '/' + role
    assert client.get('/payments/seats/checkout').location == '/' + role
    html = client.get('/' + role).get_data(as_text=True)
    assert 'через месяц' not in html and '/tariffs/' not in html
    assert 'Мест по подписке' not in html and '/payments/' not in html
    if role == 'teacher':
        group = _make_group(owner)
    for student in student_users:
        _login(client, owner)
        if role == 'teacher':
            client.post(f'/teacher/group/{group.id}/add-student', data={'nickname': student.nickname})
            link = T10GroupMember.query.filter_by(group_id=group.id, user_id=student.id).one()
        else:
            client.post('/parent/bind-child', data={'child_nickname': student.nickname})
            link = ParentChildLink.query.filter_by(parent_id=owner.id, child_id=student.id).one()
        assert link.status == 'pending'
        _login(client, student)
        res = client.post('/api/link-requests/respond',
                          json={'kind': role, 'id': link.id, 'action': 'accept'})
        assert res.json['ok'] and link.status == 'accepted'


def test_skip_only_old_premium_announcement(app, test_user, monkeypatch):
    from routes import admin_notices, site_notices
    from models import db
    for mod in (admin_notices, site_notices):
        monkeypatch.setattr(mod, '_table_ready', False)
    admin_notices._ensure_table()
    db.session.execute(text(
        "INSERT INTO admin_notices (title, body, link_url) VALUES "
        "('Тарифы', 'Оплата', '/subscribe'), ('Новости', 'Занятия', NULL)"))
    db.session.commit()
    with app.test_request_context('/api/admin-notices/pending'):
        login_user(test_user)
        assert admin_notices.api_pending().json['notice']['body'] == 'Занятия'
