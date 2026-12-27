# -*- coding: utf-8 -*-
"""victor2: только поддержка и статистика, без остальных админ-прав."""
from datetime import datetime

import pytest

from app import app as real_app
from models import db, User
from models_curator import CuratorState
from services import staff_access


def _cleanup():
    db.session.rollback()
    db.session.execute(db.text(
        'CREATE TABLE IF NOT EXISTS app_config (config_key VARCHAR(64) PRIMARY KEY, '
        'config_value TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)'))
    db.session.execute(db.text('DELETE FROM app_config WHERE config_key = :k'),
                       {'k': staff_access.CONFIG_KEY})
    CuratorState.query.filter(CuratorState.user_id.in_([901901, 901902])).delete(synchronize_session=False)
    User.query.filter(User.id.in_([901901, 901902])).delete(synchronize_session=False)
    db.session.commit()


@pytest.fixture
def people():
    real_app.config['TESTING'] = True
    with real_app.app_context():
        db.create_all()
        _cleanup()
        staff = User(id=901901, email='s@example.invalid', nickname='Victor2',
                     created_at=datetime(2026, 1, 1), onboarded_at=datetime(2026, 1, 1))
        plain = User(id=901902, email='p@example.invalid', nickname='plain_s',
                     created_at=datetime(2026, 1, 1), onboarded_at=datetime(2026, 1, 1))
        db.session.add_all([staff, plain])
        for u in (staff, plain):  # анкета пройдена, иначе редирект на /intake
            db.session.add(CuratorState(user_id=u.id, prep_state={'intake': {'completed': True}}))
        db.session.commit()
        yield staff, plain
        _cleanup()


def test_only_pinned_account(people):
    staff, plain = people
    assert staff.can_support_stats and not staff.is_admin
    assert not plain.can_support_stats
    staff.nickname, plain.nickname = 'renamed', 'victor2'
    db.session.commit()
    assert staff.can_support_stats
    assert not plain.can_support_stats


def test_late_account_gets_nothing(people):
    staff, _ = people
    staff.created_at = datetime(2027, 1, 1)
    db.session.commit()
    assert not staff.can_support_stats


def _login(client, user_id):
    with client.session_transaction() as s:
        s['_user_id'] = str(user_id)
        s['_fresh'] = True


def test_routes(people):
    client = real_app.test_client()
    _login(client, 901901)
    for url in ('/admin/support', '/admin/stats/overview', '/admin/stats/users', '/admin/preview',
                '/admin/users/surveys?embed=1'):
        assert client.get(url).status_code == 200, url
    for url in ('/admin/stats/env_flags', '/admin/stats/daily_pool', '/admin/daily_pool',
                '/admin/tutor_stats', '/admin/base'):
        assert client.get(url).status_code in (403, 404), url
    html = client.get('/profile').get_data(as_text=True)
    assert 'href="/admin/stats"' in html and 'href="/admin/support"' in html
    assert 'Аккаунт поддержки' not in html and 'Админ-раздел' not in html
    with real_app.app_context():  # новый g: Flask-Login кэширует пользователя
        other = real_app.test_client()
        _login(other, 901902)
        assert other.get('/admin/support').status_code == 403
        assert other.get('/admin/stats/overview').status_code == 403
        assert 'href="/admin/stats"' not in other.get('/profile').get_data(as_text=True)
