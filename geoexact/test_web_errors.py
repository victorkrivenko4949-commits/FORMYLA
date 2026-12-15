# -*- coding: utf-8 -*-
"""Раздел «Чертёж по условию»: ошибки сервера — JSON с причиной, а не HTML.

Регрессия: после слияния 94c8509 в web.py пропало объявление
_VISION_THINKING_UNSUPPORTED, распознавание фото падало с NameError,
приложение отдавало HTML-страницу 500, а draw.js показывал
«Ошибка сервера. Попробуйте позже.» без причины.
"""
import types

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin

from geoexact import web


class _User(UserMixin):
    id = "7"
    is_guest = False
    is_admin = True


class _Queue:
    def ensure_started(self):
        pass

    def get(self, jid, owner):
        return None


@pytest.fixture
def client(monkeypatch):
    return _client(monkeypatch, _User())


def _client(monkeypatch, user):
    app = Flask(__name__)
    app.secret_key = "test"
    app.extensions["geoexact"] = _Queue()
    login = LoginManager(app)
    login.request_loader(lambda request: user)

    @app.errorhandler(500)
    def html_500(e):  # как в app.py: HTML-страница для не-/api/ путей
        return "<h1>500</h1>", 500

    @app.errorhandler(404)
    def html_404(e):
        return "<h1>404</h1>", 404

    app.register_blueprint(web.bp)
    import services.security as security
    monkeypatch.setattr(security, "validate_csrf", lambda token: True)
    for key in ("OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("DRAWING_GENERATOR_PUBLIC", raising=False)
    web._PHOTO_RATE_LIMIT.clear()
    return app.test_client()


def _fake_post(responses):
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "json": json, "timeout": timeout})
        status, body = responses[min(len(calls), len(responses)) - 1]
        return types.SimpleNamespace(status_code=status, text=str(body),
                                     json=lambda: body)
    return post, calls


def test_recognize_photo_works(client, monkeypatch):
    import requests
    post, calls = _fake_post([(200, {"choices": [{"message": {
        "content": "В треугольнике ABC угол C равен 90°."}}]})])
    monkeypatch.setattr(requests, "post", post)
    r = client.post("/geometry/draw/recognize-photo", json={"image": "aGVsbG8=", "mime": "image/png"})
    assert r.status_code == 200, r.data
    assert r.get_json()["engine"] == "deepseek_vision"
    assert calls[0]["json"]["thinking"] == {"type": "disabled"}
    connect, read = calls[0]["timeout"]
    assert connect <= 15 and read <= web._PHOTO_BUDGET_SEC


def test_thinking_rejected_is_remembered(client, monkeypatch):
    import requests
    web._VISION_THINKING_UNSUPPORTED.clear()
    post, calls = _fake_post([
        (400, "thinking is not supported"),
        (200, {"choices": [{"message": {"content": "Найдите угол ABC треугольника."}}]}),
    ])
    monkeypatch.setattr(requests, "post", post)
    r = client.post("/geometry/draw/recognize-photo", json={"image": "aGVsbG8="})
    assert r.status_code == 200, r.data
    assert "thinking" not in calls[1]["json"]
    assert web._VISION_THINKING_UNSUPPORTED
    web._VISION_THINKING_UNSUPPORTED.clear()


def test_unhandled_error_is_json(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(web, "_vision_request", boom)
    r = client.post("/geometry/draw/recognize-photo", json={"image": "aGVsbG8="})
    assert r.status_code == 500
    data = r.get_json()
    assert data and data["error"] and data["error_id"]


def test_missing_job_is_json_404(client):
    r = client.get("/geometry/draw/jobs/" + "0" * 32)
    assert r.status_code == 404
    assert r.get_json()["error"]


class _Student(_User):
    is_admin = False


def test_generator_hidden_from_non_admin(monkeypatch):
    student = _client(monkeypatch, _Student())
    r = student.get("/geometry/draw/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    r = student.post("/geometry/draw/jobs", json={"problem": "В треугольнике ABC найдите угол C."})
    assert r.status_code == 404
    assert r.get_json()["error"] == "Раздел недоступен."


def test_generator_can_be_reopened_by_env(monkeypatch):
    student = _client(monkeypatch, _Student())
    monkeypatch.setenv("DRAWING_GENERATOR_PUBLIC", "1")
    r = student.get("/geometry/draw/jobs/" + "0" * 32)
    assert r.status_code == 404
    assert r.get_json()["error"] != "Раздел недоступен."
