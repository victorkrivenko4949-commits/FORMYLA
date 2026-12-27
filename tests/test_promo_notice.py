from flask_login import login_user
from sqlalchemy import text


def test_promo_goes_first_and_once(app, test_user, monkeypatch):
    from models import db
    from routes import admin_notices, site_notices
    for mod in (admin_notices, site_notices):
        monkeypatch.setattr(mod, '_table_ready', False)
    admin_notices._ensure_table()
    db.session.execute(text(
        "INSERT INTO admin_notices (title, body, link_url) VALUES "
        "('Поддержка', 'Старое', NULL), ('Анонс', 'Бесплатно', '/daily_tasks')"))
    db.session.commit()
    with app.test_request_context('/', method='POST', json={'id': 2}):
        login_user(test_user)
        notice = admin_notices.api_pending().json['notice']
        assert (notice['sender'], notice['link_url']) == ('promo', '/daily_tasks')
        admin_notices.api_seen()
        assert admin_notices.api_pending().json['notice']['body'] == 'Старое'


def test_seed_only_for_victor2(app, test_user, monkeypatch):
    from flask import session
    from models import db
    from routes import admin_notices as an, site_notices
    for mod in (an, site_notices):
        monkeypatch.setattr(mod, '_table_ready', False)
    an._ensure_table()
    with app.test_request_context('/', method='POST', data={'csrf': 'x'}):
        login_user(test_user)
        an._seed_free_notice()
        an._seed_free_notice()
        assert db.session.execute(text('SELECT COUNT(*) FROM admin_notices')).scalar() == 1
        test_user.nickname = 'someone'
        assert an.api_pending().json == {'pending': False}
        test_user.nickname = 'Victor2'
        assert an.api_pending().json['notice']['link_url'] == '/daily_tasks'
        test_user.nickname = 'someone'
        monkeypatch.setattr(an, '_is_admin', lambda: True)
        session['admin_notices_csrf'] = 'x'
        assert 'Видит только victor2' in an.admin_page().get_data(as_text=True)
        an.admin_show_all(1)
        assert an.api_pending().json['pending'] is True
