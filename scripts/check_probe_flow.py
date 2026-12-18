"""Offline test of the actual thematic-test template with an intercepted checker."""
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
BASE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>*{box-sizing:border-box}body{margin:0;font:16px sans-serif}</style>
{% block extra_css %}{% endblock %}
<main>{% block content %}{% endblock %}</main>"""


def render(**values):
    loader = ChoiceLoader([
        DictLoader({"base.html": BASE, "partials/math_keyboard.html": ""}),
        FileSystemLoader(str(ROOT / "templates")),
    ])
    view = Environment(autoescape=True, loader=loader).get_template("prep/probe.html")
    return view.render(section="Алгебра", theme_title="Неравенства", total=5,
                       url_for=lambda name: "/prep/answer" if name.endswith("prep_answer") else "/prep/probe",
                       **values)


def challenge(browser, width, level):
    page = browser.new_page(viewport={"width": width, "height": 740})
    page.set_default_timeout(30000)
    alerts, errors, checks = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda ev: (alerts.append(ev.message), ev.dismiss()))
    simple = level == 1
    task = dict(id=-700001, difficulty_level=level,
                task_text="Найди сумму 1 и 1." if simple else "Докажите, что сумма положительна.")
    html = render(task=task, current_index=4, current_level=level)
    endpoint = "http://formyla.test/prep/probe"

    def route_mock(route):
        path = urlsplit(route.request.url).path
        if path == "/prep/probe":
            return route.fulfill(content_type="text/html", body=html)
        if path != "/prep/answer":
            return route.abort()
        checks.append(route.request.post_data_json)
        if len(checks) == 1:
            return route.fulfill(status=503, json={"error": "Проверка недоступна", "retryable": True})
        if len(checks) == 2:
            return route.fulfill(json={})
        return route.fulfill(json=dict(done=True, ai_feedback=dict(
            verdict="correct", correct_answer="2", message="Верно", solution="Получаем два.")))

    page.route("**/*", route_mock)
    page.goto(endpoint)
    field = page.locator("#solutionText")
    if simple:
        page.locator("#userAnswer").fill("2")
    else:
        expect(page.locator("#userAnswer")).to_be_hidden()
    body = "1+1=2" if simple else "Оба слагаемых положительны, значит, их сумма тоже положительна."
    field.fill(body)
    button = page.locator("#submitBtn")
    for step in (1, 2):
        button.click()
        expect(button).to_be_enabled()
        assert len(checks) == step
        expect(page.locator("#verdictBlock")).to_be_hidden()
        expect(field).to_have_value(body)
        expect(page.locator("#probeNotice")).to_contain_text("Проверка" if step == 1 else "проверки")
        assert not alerts
    button.click()
    expect(page.locator("#verdictExplain")).to_contain_text("Получаем два")
    expect(page.locator("#nextBtn")).to_contain_text("итог")
    assert checks == [dict(task_id=task["id"], answer="2" if simple else "",
                           solution_method="text", solution_text=body)] * 3
    html = render(done=True, previous_mu=None, final_mu=3)
    page.locator("#nextBtn").click()
    expect(page.locator(".final-card")).to_contain_text("из 4")
    expect(page.locator(".final-card a")).to_have_attribute("href", "/daily_tasks")
    html = render(error="Не удалось загрузить тест", retryable=True)
    page.reload()
    expect(page.locator(".next-btn")).to_have_attribute("href", "/prep/probe")
    assert not errors and not alerts, (errors, alerts)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.close()
    print("Probe", width, level, "OK")


def main():
    with sync_playwright() as pw:
        exe = next(p for p in (pw.chromium.executable_path,
                   "C:/Program Files/Google/Chrome/Application/chrome.exe",
                   "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists())
        browser = pw.chromium.launch(headless=True, executable_path=exe)
        try:
            expect.set_options(timeout=30000)
            for width, level in [(320, 1), (390, 2), (1280, 3)]:
                challenge(browser, width, level)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
