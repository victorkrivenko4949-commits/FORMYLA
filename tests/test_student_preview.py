"""Focused integration tests for the read-only support screen."""
from datetime import date, timedelta
from pathlib import Path

from flask import Flask
from flask_login import LoginManager


def build_preview_app():
    from models import db, User, DailyTaskBank, BankIssue
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from routes.admin_support import admin_support_bp

    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
    app.config.update(TESTING=True, SECRET_KEY='fixture', SQLALCHEMY_DATABASE_URI='sqlite://')
    db.init_app(app)
    manager = LoginManager(app)

    @manager.user_loader
    def load(uid):
        return db.session.get(User, int(uid))

    app.register_blueprint(admin_support_bp)
    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=[m.__table__ for m in
            (User, DailyTaskBank, BankIssue, DailyTaskSet, DailyTaskItem)])
        db.session.add_all([User(id=1, email='admin@example.invalid'),
                            User(id=2, nickname='Student', email='student@example.invalid'),
                            User(id=3, nickname='Another', email='other@example.invalid')])
        db.session.commit()
    return app


def test_preview_access_and_isolation(monkeypatch):
    from models import db, BankIssue
    from services import daily_debt
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from tests.test_daily_debt_bank_path import _make_bank_tasks
    import hmac

    app = build_preview_app()
    client = app.test_client()
    url = '/admin/preview/2'
    assert client.get(url).status_code == 401
    with client.session_transaction() as session:
        session['_user_id'] = '3'
    assert client.get(url).status_code == 403
    assert client.get('/admin/preview?q=Student').status_code == 403
    with client.session_transaction() as session:
        session['_user_id'] = '1'
    today = date(2026, 12, 24)
    monkeypatch.setattr(daily_debt, '_today', lambda: today)
    tag = hmac.digest(b'fixture', b'daily-debt:2026-12-24:student@example.invalid', 'sha256')
    monkeypatch.setattr(daily_debt, '_SUPPORT_TAG', tag.hex())
    with app.app_context():
        ids = _make_bank_tasks(count=2)
        for uid in (2, 3):
            parent = DailyTaskSet(user_id=uid, target_date=today - timedelta(days=2))
            db.session.add(DailyTaskItem(daily_set=parent, position=1,
                task_text='<b>Target</b>' if uid == 2 else 'PrivateOther',
                correct_answer='hidden-solution'))
        db.session.add(BankIssue(user_id=2, task_id=ids[0], issued_date=today-timedelta(days=8),
                                 subtopic='s1', level=3))
        db.session.add(BankIssue(user_id=2, task_id=ids[1], issued_date=today,
                                 subtopic='s1', level=3, user_answer='private-answer', is_correct=True))
        db.session.commit()
    for path in [url, '/admin/preview?q=2', '/admin/preview?q=Student',
                 '/admin/preview?q=STUDENT%40example.invalid']:
        response = client.get(path)
        assert response.status_code == 200
        assert 'no-store' in response.headers['Cache-Control']
        page = response.get_data(as_text=True)
        assert '&lt;b&gt;Target&lt;/b&gt;' in page
        assert '05.01.2027' in page and '30.12.2026' in page
        assert page.count('+7 дн.') == 2
        assert not any(s in page for s in ['PrivateOther', 'private-answer', 'hidden-solution'])
    assert client.get('/admin/preview/9999').status_code == 404
    assert client.post(url).status_code == 405
    assert 'не найден' in client.get('/admin/preview?q=absent').get_data(as_text=True)
    with client.session_transaction() as session:
        assert session['_user_id'] == '1'
    with app.app_context():
        assert DailyTaskItem.query.filter(DailyTaskItem.debt_status.isnot(None)).count() == 0
        assert BankIssue.query.count() == 2
        assert DailyTaskSet.query.count() == 2
