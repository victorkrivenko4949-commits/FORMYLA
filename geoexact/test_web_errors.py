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
    for key in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "ODIROUTER_API_KEY",
                "GEOEXACT_PHOTO_BUDGET_SEC", "OCR_OPENROUTER_MODEL", "GEMINI_VISION_MODEL",
                "DEEPSEEK_VISION_MODEL", "GEMINI_API_BASE", "ODIROUTER_BASE_URL"):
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


def test_solution_uses_labels_from_the_saved_svg(client, monkeypatch):
    queue = client.application.extensions["geoexact"]
    result = {"ok": True, "problem_text": "Найдите высоту.", "plan": {
        "constructions": [{"op": "free_point", "out": "C"}, {"op": "foot", "out": "F", "args": list("CAD")}],
        "draw": {"aux_segments": [list("CF"), list("CK")]}},
        "svg": "<svg>" + "".join(f'<text data-point="{p}"/>' for p in "CADF") + "</svg>"}
    monkeypatch.setattr(queue, "get", lambda jid, owner: {"status": "done", "result": result})
    received = {}

    def submit(owner, problem, history, *, drawing):
        received.update(drawing)
        return "b" * 32

    monkeypatch.setattr(queue, "submit_solution", submit, raising=False)
    response = client.post("/geometry/draw/solution", json={"job_id": "a" * 32})
    assert response.status_code == 202
    assert received == {"points": list("CADF"), "definitions": ["F = foot(C, A, D)"], "segments": ["CF"]}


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


_PHOTO = "/geometry/draw/recognize-photo"
_IMAGE = {"image": "aGVsbG8=", "mime": "image/png"}
_READABLE = {"choices": [{"message": {"content": "В треугольнике ABC найдите угол B."}}]}


@pytest.fixture
def no_local_ocr(monkeypatch):
    from geoexact import printed_ocr
    monkeypatch.setattr(printed_ocr, "recognize", lambda *a, **k: (None, "unavailable"))


def test_photo_service_failure_is_not_blamed_on_last_engine(client, monkeypatch, no_local_ocr, caplog):
    import requests
    post, _ = _fake_post([(401, "credentials-and-image-must-stay-private")])
    monkeypatch.setattr(requests, "post", post)
    r = client.post(_PHOTO, json=_IMAGE)
    assert r.status_code == 503
    data = r.get_json()
    assert data["error_id"] in caplog.text and "HTTP 401" in caplog.text
    assert "detail" not in data and "tesseract" not in str(data).lower()
    assert "credentials-and-image" not in str(data) + caplog.text
    assert not web._PHOTO_RATE_LIMIT["gx-photo:7"]


def test_photo_unreadable_offers_crop_instead_of_backend_error(client, monkeypatch, no_local_ocr):
    import requests
    post, _ = _fake_post([(200, {"choices": [{"message": {"content": "UNREADABLE"}}]})])
    monkeypatch.setattr(requests, "post", post)
    r = client.post(_PHOTO, json=_IMAGE)
    assert r.status_code == 422
    assert "обреж" in r.get_json()["error"].lower()
    assert "detail" not in r.get_json()


@pytest.mark.parametrize("key, expected_calls", [("unit-deepseek", 1), ("", 0)])
def test_photo_only_contacts_deepseek_even_with_legacy_settings(client, monkeypatch, no_local_ocr,
                                                               key, expected_calls):
    import requests
    monkeypatch.setenv("DEEPSEEK_API_KEY", key)
    monkeypatch.setenv("DEEPSEEK_VISION_MODEL", "gemini-3.7-flash")
    for name in ("ODIROUTER_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "old-key")
    post, calls = _fake_post([(401, "bad key"), (200, _READABLE)])
    monkeypatch.setattr(requests, "post", post)
    assert client.post(_PHOTO, json=_IMAGE).status_code == 503
    assert len(calls) == expected_calls
    for call in calls:
        assert call["url"] == "https://api.deepseek.com/v1/chat/completions"
        assert call["json"]["model"] == "deepseek-v4-flash-vision-exp"


@pytest.mark.parametrize("data", [["wrong"], {"image": 42}, {"image": "!!!"}])
def test_bad_photo_stops_before_ocr(client, monkeypatch, data):
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("unexpected network call"))
    assert client.post(_PHOTO, json=data).status_code == 400
    assert not web._PHOTO_RATE_LIMIT["gx-photo:7"]


def test_tesseract_recovers_after_service_failure(client, monkeypatch):
    import requests

    from geoexact import printed_ocr

    post, calls = _fake_post([(401, "bad key")])
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(printed_ocr.importlib.util, "find_spec", lambda name: object())

    def local(cmd, **kwargs):
        assert kwargs["input"] == b"hello"
        assert 0 < kwargs["timeout"] <= web._PHOTO_BUDGET_SEC
        return types.SimpleNamespace(returncode=0, stdout="В треугольнике АВС высота АН.".encode())

    monkeypatch.setattr(printed_ocr.subprocess, "run", local)
    r = client.post(_PHOTO, json=_IMAGE)
    assert r.get_json() == {"engine": "tesseract", "text": "В треугольнике ABC высота AH."}
    assert len(calls) == 1
    assert len(web._PHOTO_RATE_LIMIT["gx-photo:7"]) == 1


def test_printed_geometry_labels_leave_russian_words_alone():
    from geoexact.printed_ocr import _point_labels
    text = "В треугольнике АВС высота АН. С точки К виден отрезок ВC. НО это условие. АВ = ВС."
    assert _point_labels(text) == (
        "В треугольнике ABC высота AH. С точки K виден отрезок BC. НО это условие. AB = BC."
    )


def test_geometry_lists_normalize_every_segment_without_changing_prose():
    from geoexact.printed_ocr import _point_labels
    text = "Отрезки ОА, ОВ, ОС, OD и стороны АВ и АС. В условии А и С остаются."
    expected = "Отрезки OA, OB, OC, OD и стороны AB и AC. В условии А и С остаются."
    assert _point_labels(text) == expected


def test_photo_point_letters_require_context_and_matching_pixels():
    from geoexact.printed_ocr import _confirmed_points

    text = "Точки P и © лежат на прямой. Отметьте точку №, где BN = MN."
    primary = [(w, (i, 0, i + 1, 1), 88) for i, w in enumerate(text.split())]
    proposals = [(w.replace("©", "Q").replace("№", "N"), box, 80)
                 for w, box, _ in primary if w[0] in "©№"]
    assert _confirmed_points(text, primary, proposals) == text.replace("©", "Q").replace("№", "N")
    assert _confirmed_points(text, primary[:-1], proposals) == text
    assert _confirmed_points(text, primary, [(w, b, 40) for w, b, _ in proposals]) == text
    assert _confirmed_points(text, primary, [(w, (0, 0, 1, 1), v) for w, _, v in proposals]) == text
    assert _confirmed_points(text, primary, [("B", b, v) for _, b, v in proposals]) == text
    for literal in ("Задача № 3", "© Автор", "Для точки № 5", "Точки P и © 2025"):
        marks = [(w, (i, 0, i + 1, 1), 88) for i, w in enumerate(literal.split())]
        english = [(w.replace("©", "Q").replace("№", "N"), b, 96) for w, b, _ in marks]
        assert _confirmed_points(literal, marks, english) == literal


def test_local_ocr_respects_deadline_and_stops_on_timeout(monkeypatch):
    from geoexact import printed_ocr
    monkeypatch.setattr(printed_ocr.importlib.util, "find_spec", lambda name: object())
    calls = []

    def too_slow(cmd, **kwargs):
        calls.append(kwargs["timeout"])
        raise printed_ocr.subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(printed_ocr.subprocess, "run", too_slow)
    assert printed_ocr.recognize(b"test", timeout=-1) == (None, "timeout")
    assert printed_ocr.recognize(b"test", timeout=1.5) == (None, "timeout")
    assert calls == [1.5]


def test_retry_without_thinking_cannot_use_time_for_local_ocr(client, monkeypatch):
    import requests

    from geoexact import printed_ocr

    monkeypatch.setattr(web, "_VISION_THINKING_UNSUPPORTED", set())
    clock = [0.0]
    monkeypatch.setattr(web, "time", types.SimpleNamespace(time=lambda: 1, monotonic=lambda: clock[0]))
    calls = []
    remaining = []

    def delayed(url, **kwargs):
        calls.append(url)
        clock[0] += sum(kwargs["timeout"])
        return types.SimpleNamespace(status_code=400, text="thinking not supported")

    def local(image, timeout):
        remaining.append(timeout)
        return None, "timeout"

    monkeypatch.setattr(requests, "post", delayed)
    monkeypatch.setattr(printed_ocr, "recognize", local)
    assert client.post(_PHOTO, json=_IMAGE).status_code == 503
    assert len(calls) == 1
    assert remaining == [pytest.approx(8)]


def test_photo_csrf_before_ocr(client, monkeypatch):
    import services.security as security
    monkeypatch.setattr(security, "validate_csrf", lambda token: False)
    assert client.post(_PHOTO, json=_IMAGE).status_code == 403
    assert not web._PHOTO_RATE_LIMIT


def test_photo_limit_counts_successes_only(client, monkeypatch):
    import requests
    post, calls = _fake_post([(200, _READABLE)])
    monkeypatch.setattr(requests, "post", post)
    for _ in range(20):
        assert client.post(_PHOTO, json=_IMAGE).status_code == 200
    assert client.post(_PHOTO, json=_IMAGE).status_code == 429
    assert len(calls) == 20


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


def _diagnostic_page(client, monkeypatch, tmp_path):
    from jinja2 import DictLoader
    from geoexact import photo_status
    from services import security

    client.application.jinja_loader = DictLoader({
        "base.html": "{% block content %}{% endblock %}"
    })
    monkeypatch.setattr(security, "get_csrf_token", lambda: "csrf-test")
    path = tmp_path / "app.log"
    monkeypatch.setattr(photo_status, "_LOG", path)
    return path


def test_photo_status_only_returns_fixed_labels_for_old_and_new_events(client, monkeypatch, tmp_path):
    path = _diagnostic_page(client, monkeypatch, tmp_path)
    path.write_text(
        "2026-12-17 01:02:03 [WARNING] [geoexact photo] deepseek vision MODEL_PRIVATE failed: "
        "HTTP 401: API_PRIVATE\n"
        "2026-12-17 01:02:03 [ERROR] [geoexact photo] all engines failed for user USER_PRIVATE: "
        "deepseek MODEL_PRIVATE: HTTP 401: API_PRIVATE | tesseract: Tesseract не установлен\n"
        "2026-12-18 01:02:03 [WARNING] [geoexact photo] id=012345ef gemini_vision MODEL_PRIVATE: timeout\n"
        "2026-12-18 01:02:04 [WARNING] [geoexact photo] id=012345ef tesseract: BAD_PRIVATE\n"
        "2026-12-18 01:02:05 [ERROR] unrelated HTTP 502 IMAGE_PRIVATE\n",
        encoding="utf-8",
    )
    response = client.get("/geometry/draw/")
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    html = response.get_data(as_text=True)
    assert "DeepSeek" in html and "HTTP 401" in html and "Tesseract" in html
    assert "Проверьте ключ сервиса" in html and "Движок не установлен" in html
    assert "Gemini" in html and "время ожидания" in html
    assert "_PRIVATE" not in html and "502" not in html and "012345ef" not in html


def test_public_generator_never_reads_status_for_student(monkeypatch, tmp_path):
    from geoexact import photo_status
    student = _client(monkeypatch, _Student())
    _diagnostic_page(student, monkeypatch, tmp_path)
    monkeypatch.setenv("DRAWING_GENERATOR_PUBLIC", "1")
    monkeypatch.setattr(photo_status, "recent_errors", lambda: pytest.fail("student read the log"))
    response = student.get("/geometry/draw/")
    assert response.status_code == 200
    assert "Диагностика распознавания" not in response.get_data(as_text=True)


def test_photo_status_unavailable_or_partial_log_keeps_page_working(client, monkeypatch, tmp_path):
    from geoexact import photo_status
    path = _diagnostic_page(client, monkeypatch, tmp_path)
    response = client.get("/geometry/draw/")
    assert response.status_code == 200 and "Журнал недоступен" in response.get_data(as_text=True)
    path.write_bytes(b"2026-12-18 11:10:01 [WARNING] [geoexact photo] deepseek vision v1 failed: HTTP 401\n"
                     + b"x" * 280000 + b"\n\xffpartial\n"
                     + b"2026-12-18 11:10:05 [WARNING] [geoexact photo] id=deadbeef tesseract: timeout\n" * 20)
    rows = photo_status.recent_errors()
    assert len(rows) == 6 and "401" not in str(rows)
