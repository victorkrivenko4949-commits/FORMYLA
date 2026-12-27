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
