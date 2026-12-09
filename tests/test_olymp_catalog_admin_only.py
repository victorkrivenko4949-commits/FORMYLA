# -*- coding: utf-8 -*-
"""Каталог олимпиад убран с сайта для всех, кроме админа.

Политика доступа (routes/olymp_catalog.py::is_catalog_user):
  • по умолчанию (OLYMP_CATALOG_USERS не задан) — видит только админ
    (models.User.is_admin: user_id == 1 или email владельца);
  • обычный пользователь, Premium и аноним получают 404 — раздел не светится;
  • OLYMP_CATALOG_USERS="*" возвращает прежний открытый доступ всем
    авторизованным, явный список логинов/email — белый список (404 у прочих);
  • инжектор меню не добавляет ссылку тем, кому раздел недоступен.

ИИ-тьютор каталога остаётся за paywall Premium —
см. test_free_tier_gating.py::test_olymp_tutor_api_gated.

Запуск: pytest tests/test_olymp_catalog_admin_only.py -q
"""
import pytest


def _mk_user(appl, email):
    """Обычный пользователь (не админ).

    В свежей тестовой БД первый пользователь получает user_id == 1, а
    User.is_admin считает админом именно id == 1. Поэтому сначала занимаем
    id == 1 служебной «заглушкой», чтобы тестовый пользователь был рядовым.
    """
    from models import db, User
    if db.session.query(User).count() == 0:
        db.session.add(User(email='seed-admin-slot@x.invalid', is_guest=False))
        db.session.commit()
    u = User(email=email, is_guest=False)
    db.session.add(u)
    db.session.commit()
    assert u.id != 1
    return u


def _client(appl, user):
    c = appl.test_client()
    with c.session_transaction() as s:
        s['_user_id'] = str(user.id)
    return c


@pytest.fixture
def catalog_app(app):
    """Тестовое приложение + blueprint каталога (conftest его не регистрирует)."""
    from routes.olymp_catalog import olymp_catalog_bp
    if 'olymp_catalog' not in app.blueprints:
        app.register_blueprint(olymp_catalog_bp)
    return app


def test_catalog_hidden_for_regular_user(catalog_app, monkeypatch):
    """Дефолт: обычный пользователь раздела не видит — 404, а не 403/200."""
    monkeypatch.delenv('OLYMP_CATALOG_USERS', raising=False)
    u = _mk_user(catalog_app, 'catalog_hidden@x.invalid')
    c = _client(catalog_app, u)
    r = c.get('/olymp-catalog/')
    assert r.status_code == 404


def test_catalog_hidden_for_anonymous(catalog_app, monkeypatch):
    """Аноним тоже получает 404: раздел убран, ссылок на него нет."""
    monkeypatch.delenv('OLYMP_CATALOG_USERS', raising=False)
    c = catalog_app.test_client()
    r = c.get('/olymp-catalog/')
    assert r.status_code == 404


def test_catalog_tutor_api_hidden_for_regular_user(catalog_app, monkeypatch):
    """JSON-API каталога для обычного пользователя — 404 (not_found)."""
    monkeypatch.delenv('OLYMP_CATALOG_USERS', raising=False)
    u = _mk_user(catalog_app, 'catalog_api_hidden@x.invalid')
    c = _client(catalog_app, u)
    r = c.post('/olymp-catalog/api/tutor/prepare', json={'slug': 'vsosh', 'uid': 'x'})
    assert r.status_code == 404
    assert (r.get_json() or {}).get('error') == 'not_found'


def test_catalog_open_still_supported(catalog_app, monkeypatch):
    """OLYMP_CATALOG_USERS="*" возвращает открытый доступ всем авторизованным."""
    monkeypatch.setenv('OLYMP_CATALOG_USERS', '*')
    from routes.olymp_catalog import is_catalog_user
    u = _mk_user(catalog_app, 'catalog_open@x.invalid')
    assert is_catalog_user(u) is True


def test_catalog_whitelist_still_supported(catalog_app, monkeypatch):
    """OLYMP_CATALOG_USERS="lavrik,victor" — белый список, прочие получают 404."""
    monkeypatch.setenv('OLYMP_CATALOG_USERS', 'lavrik,victor')
    u = _mk_user(catalog_app, 'catalog_denied@x.invalid')
    c = _client(catalog_app, u)
    r = c.get('/olymp-catalog/')
    assert r.status_code == 404


def test_catalog_visible_for_admin(catalog_app, monkeypatch):
    """Админ-аккаунт видит каталог независимо от env."""
    monkeypatch.delenv('OLYMP_CATALOG_USERS', raising=False)
    from models import User
    from routes.olymp_catalog import is_catalog_user
    u = User(email='kr1venkovictor@yandex.ru', is_guest=False)
    assert u.is_admin is True
    assert is_catalog_user(u) is True
