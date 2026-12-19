"""First daily lesson after intake. No live accounts, network or model calls."""
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]
BASE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>*{box-sizing:border-box}body{margin:0;font:16px sans-serif}</style>
{% block extra_css %}{% endblock %}
{% block content %}{% endblock %}
{% block extra_js %}{% endblock %}"""


def _render(name, **context):
    env = Environment(autoescape=True, loader=ChoiceLoader([
        DictLoader({"base.html": BASE, "partials/math_keyboard.html": ""}),
        FileSystemLoader(ROOT / "templates"),
    ]))
    return env.get_template(name).render(
        current_user={"id": 17, "role": "student"}, config={},
        url_for=lambda endpoint, filename=None: "/static/" + (filename or ""), **context)


def _lesson(status="blocked", focus="applied"):
    return _render("daily_tasks/daily_tasks_dashboard.html", data=dict(
        status=status, blocked_theme_title="Многочлены и алгебраические тождества",
        daily_context=dict(status=focus, name="Курчатов", grade=9),
        session=dict(active=True, plan=[], week_one=True, diag_day_num=1),
        items=[], progress={"completed": 0, "total": 0},
    ))


def test_blocked_lesson_explains_second_test_and_current_goal():
    page = _lesson()
    assert "Курчатов · 9 класс" in page
    assert "Многочлены и алгебраические тождества" in page
    assert "Анкета даёт общую оценку" in page
    assert "Пять задач" in page and "15 минут" in page
    assert 'href="/prep/probe"' in page and "Затем откроются задачи дня" in page
    assert "Тест по теме и практика · день 1 из 7" in page
    for status in ("pending", "no_profile", "stale_set", "no_olympiad"):
        assert 'class="dt-test-goal"' not in _lesson(focus=status)


def test_ready_lesson_does_not_repeat_the_test_in_week_plan():
    page = _lesson(status="ready")
    assert 'id="dt-blocked-state" class="dt-hidden"' in page
    assert "Задачи дня · день 1 из 7" in page
    assert "Тест по теме и практика" not in page


def test_intake_changed_choice_explains_save_and_leave():
    pw = pytest.importorskip("playwright.sync_api")
    intake = _render("intake.html")
    lesson = _lesson()
    picker = dict(grade=9, selected=None, csrf_token="fixture",
                  choices=[dict(slug="kurchatov", name="Курчатов")])

    def serve(route):
        path = urlsplit(route.request.url).path
        if path in ("/intake/", "/daily_tasks/"):
            return route.fulfill(content_type="text/html; charset=utf-8",
                                 body=intake if path == "/intake/" else lesson)
        if path == "/intake/start":
            return route.fulfill(json=dict(done=True, result=dict(
                anchors_count=5, anchors_correct=4, daily_focus_picker=picker)))
        return route.abort()

    with pw.sync_playwright() as driver:
        exe = next((p for p in (driver.chromium.executable_path,
                    "C:/Program Files/Google/Chrome/Application/chrome.exe",
                    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists()), None)
        if not exe:
            pytest.skip("No local Chromium")
        browser = driver.chromium.launch(headless=True, executable_path=exe)
        try:
            page = browser.new_page(viewport={"width": 320, "height": 740})
            page.route("**/*", serve)
            page.goto("https://formyla.invalid/intake/")
            select = page.locator("#intake-focus-select")
            select.wait_for()
            start = page.locator("#intake-daily-start")
            later = page.locator("#intake-later")
            assert "общий уровень" in page.locator("#intake-test-note").inner_text()
            select.select_option("kurchatov")
            assert "Сохранить цель" in start.inner_text()
            assert "без смены цели" in later.inner_text()
            assert page.locator("#intake-focus-note").is_visible()
            assert start.bounding_box()["y"] + start.bounding_box()["height"] <= 740
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            select.select_option("")
            assert "Сохранить" not in start.inner_text()
            assert "без смены цели" not in later.inner_text()
            assert page.locator("#intake-focus-note").is_hidden()
            page.goto("https://formyla.invalid/daily_tasks/")
            probe = page.locator("#dt-blocked-state a")
            assert probe.is_visible()
            assert probe.bounding_box()["y"] + probe.bounding_box()["height"] <= 740
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
