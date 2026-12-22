"""Проверки входа с временной БД и имитацией почтового сервиса."""
import pytest
from sqlalchemy import text

import app as main
from models import db, User
from services import funnel
from utils import mail


@pytest.fixture
def login(monkeypatch):
    monkeypatch.setitem(main.app.config, "TESTING", True)
    monkeypatch.setitem(main.app.config, "MAIL_PASSWORD", "")
    monkeypatch.setattr(mail, "is_configured", lambda: False)
    monkeypatch.setattr(main, "_AUTH_RATE", main._dd(lambda: main._dd(main._dq)))
    monkeypatch.setattr(funnel, "_tables_ready", False)
    monkeypatch.setattr(funnel, "ENABLED", True)
    with main.app.app_context():
        db.create_all()
        funnel.ensure_tables()
    return main.app.test_client()


@pytest.fixture
def steps(login):
    # Другие тесты удаляют временных пользователей. SQLite может выдать их
    # id повторно, поэтому учитываем все события только с начала этого теста.
    with main.app.app_context():
        start = db.session.execute(text("SELECT COALESCE(MAX(id), 0) FROM funnel_events")).scalar_one()

    def read(address):
        with main.app.app_context():
            uid = User.query.filter_by(email=address).one().id
            return [r[0] for r in db.session.execute(text(
                "SELECT event FROM funnel_events WHERE user_id=:uid AND id>:start AND event LIKE 'login_code_%' ORDER BY id"
            ), {"uid": uid, "start": start})]
    return read


@pytest.mark.parametrize("configured", [False, True])
def test_mail_outage(login, monkeypatch, configured, steps):
    address = f"outage{int(configured)}@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: configured)

    def offline(*_):
        raise RuntimeError("PRIVATE_PROVIDER_DETAIL")

    monkeypatch.setattr(main, "send_auth_email", offline)
    response = login.post("/login", data={"email": address}, follow_redirects=True)
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and "Не удалось отправить письмо" in page
    assert "Код отправлен" not in page and "PRIVATE_PROVIDER_DETAIL" not in page
    assert "Повторить отправку" in page
    outcome = "failed" if configured else "unavailable"
    assert steps(address) == ["login_code_request_v1", f"login_code_{outcome}_v1", "login_code_view_v1"]
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    monkeypatch.setattr(main, "send_auth_email", lambda *_: True)
    page = login.post("/login", data={"email": address}, follow_redirects=True).get_data(as_text=True)
    assert "Не удалось" not in page and "Проверьте почту" in page


def test_repeated_send_and_entry(login, monkeypatch, steps):
    address = "entry@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    sent = []
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    for _ in range(2):
        result = login.post("/login", data={"email": address}, follow_redirects=True)
        assert result.status_code == 200
        assert 'autocomplete="one-time-code"' in result.get_data(as_text=True)
    assert len(sent) == 1
    assert login.post("/verify-code", data={"code": sent[0]}).status_code == 302
    assert steps(address) == [
        "login_code_request_v1", "login_code_accepted_v1", "login_code_view_v1",
        "login_code_request_v1", "login_code_cooldown_v1", "login_code_view_v1",
        "login_code_success_v1",
    ]
    with login.session_transaction() as state:
        assert 'login_delivery' not in state


def test_no_mail_body_in_diagnostics(monkeypatch, capsys, caplog):
    from types import SimpleNamespace
    monkeypatch.setattr(mail, "_get_api_key", lambda: "test")
    monkeypatch.setattr(mail, "_get_default_sender", lambda: "sender@example.test")
    monkeypatch.setattr(mail.requests, "post", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"id": "test_message"}))
    assert mail.send_email("student@example.test", "Код входа", "432100")["id"]
    captured = capsys.readouterr()
    assert "432100" not in captured.out + captured.err + caplog.text


def test_new_code_after_login_cannot_inherit_a_previous_cooldown(login, monkeypatch, steps):
    address = "retry-after-login@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    sent = []
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    assert login.post("/login", data={"email": address}, follow_redirects=True).status_code == 200
    assert login.post("/verify-code", data={"code": sent[0]}).status_code == 302
    # Second device, same minute. Delivery of a freshly created code fails.
    second = main.app.test_client()
    monkeypatch.setattr(main, "send_auth_email", lambda *args: False)
    first = second.post("/login", data={"email": address}, follow_redirects=True)
    assert "Не удалось отправить письмо" in first.get_data(as_text=True)
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    retry = second.post("/login", data={"email": address}, follow_redirects=True)
    assert len(sent) == 2 and "Проверьте почту" in retry.get_data(as_text=True)
    assert steps(address)[-2:] == ["login_code_accepted_v1", "login_code_view_v1"]


def test_direct_post_has_one_anonymous_marker_through_entry(login, monkeypatch):
    address = "cached-form@example.test"
    monkeypatch.setattr(mail, "is_configured", lambda: True)
    monkeypatch.setattr('services.email_service.send_welcome_email', lambda *_: None)
    sent = []
    monkeypatch.setattr(main, "send_auth_email", lambda recipient, code: sent.append(code))
    login.post("/login", data={"email": address}, follow_redirects=True)
    assert login.post("/verify-code", data={"code": sent[0]}).status_code == 302
    with main.app.app_context():
        uid = User.query.filter_by(email=address).one().id
        rows = list(db.session.execute(text(
            "SELECT anon_id FROM funnel_events WHERE user_id=:uid AND event LIKE 'login_code_%'"
        ), {"uid": uid}))
        assert len(rows) == 4 and rows[0][0] and len({row[0] for row in rows}) == 1


def test_guest_entry_point_is_before_the_feature_list(login):
    response = login.get("/", follow_redirects=True)
    assert response.status_code == 200 and response.request.path == "/about"
    body = response.get_data(as_text=True)
    hero = body.split('class="hero__in"', 1)[1].split('class="hero__figure"', 1)[0]
    assert hero.index('href="/login"') < hero.index('class="hero__proof"')
    assert "Начать подготовку" in hero and "по коду из письма" in hero
    assert "10 новых задач" not in hero and "серия не прерывается" not in hero
    assert login.get("/login").status_code == 200
