import json

from flask import session
from flask_login import login_user


def test_push_self_then_everyone_once(app, test_user, monkeypatch):
    import pywebpush
    from models import PushSubscription, User, db
    from routes import admin_mailing as m
    monkeypatch.setenv('VAPID_PRIVATE_KEY', 'k')
    other = User(email='other@example.com', nickname='other')
    db.session.add(other)
    db.session.commit()
    for u in (test_user, other):
        db.session.add(PushSubscription(user_id=u.id, endpoint=f'https://p/{u.id}', p256dh_key='a', auth_key='b'))
    db.session.commit()
    box = []
    monkeypatch.setattr(pywebpush, 'webpush', lambda **k: box.append(k))
    monkeypatch.setattr(User, 'can_support_stats', property(lambda s: True))
    monkeypatch.setattr(m, '_require_admin', lambda: None)
    monkeypatch.setattr(m, 'PUSH_TEST_DELAY', 0)
    with app.test_request_context('/', method='POST', data={'csrf': 'x'}):
        login_user(test_user)
        session['mailing_csrf'] = 'x'
        assert m.push_test().json['sent'] == 1
        assert [k['subscription_info']['endpoint'] for k in box] == [f'https://p/{test_user.id}']
        assert box[0]['headers']['Urgency'] == 'high' and box[0]['ttl'] > 0
        data = json.loads(box[0]['data'])
        assert 'push_free_v3.png' in data['image'] and data['actions'][0]['title'] == 'Перейти на сайт' and data['data']['url'] == '/'
        page = m.push_page()
        assert 'Прислать мне' in page
        assert m.push_send().json == {'sent': 2, 'done': 2, 'left': 0}
        assert m.push_send().json['sent'] == 0
        assert len(box) == 3


def test_push_needs_rights(app, test_user):
    import pytest
    from werkzeug.exceptions import Forbidden
    from models import User, db
    student = User(email='student@example.com', nickname='student')
    db.session.add(student)
    db.session.commit()
    from routes import admin_mailing as m
    with app.test_request_context('/', method='POST'):
        login_user(student)
        for view in (m.push_page, m.push_test, m.push_send):
            with pytest.raises(Forbidden):
                view()
