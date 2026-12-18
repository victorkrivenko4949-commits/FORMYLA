"""Exercise the statistics view offline, including month changes and delayed responses."""
from calendar import monthrange
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
BASE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>*{box-sizing:border-box}body{margin:0;font:16px sans-serif}</style>
{% block extra_css %}{% endblock %}
<main class="main">{% block content %}{% endblock %}</main>
{% block extra_js %}{% endblock %}"""


def html(role="student"):
    loader = ChoiceLoader([DictLoader({"base.html": BASE}), FileSystemLoader(str(ROOT / "templates"))])
    return Environment(loader=loader, autoescape=True).get_template("prep/coach.html").render(
        current_user=dict(role=role, total_problems_solved=23), mastery_list_json="[]",
        url_for=lambda _, filename: "/static/" + filename,
    )


def exercise(browser, width):
    context = browser.new_context(timezone_id="America/Los_Angeles", viewport={"width": width, "height": 780})
    page = context.new_page()
    page.set_default_timeout(30000)
    page.add_init_script("Date.now = () => Date.parse('2026-12-31T21:15:00Z')")
    errors, requests, pending = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    el = page.locator

    def serve(route):
        url = urlsplit(route.request.url)
        if url.path == "/prep/coach":
            return route.fulfill(content_type="text/html", body=html())
        if url.path == "/api/stats/theme-eval":
            return route.fulfill(status=503, json={"error": "offline"})
        if url.path != "/daily_tasks/calendar":
            return route.abort()
        args = parse_qs(url.query)
        year, month = (int(args[k][0]) for k in ("year", "month"))
        requests.append((year, month))
        if len(requests) == 1:
            return route.fulfill(status=503, json={"error": "offline"})
        if len(requests) == 2:
            return route.fulfill(json={"success": True, "days": []})
        if month == 12:
            pending.append(route)
            return
        return route.fulfill(json={
            "today": "2027-01-01", "success": True, "year": year, "month": month,
            "days": [dict(day=d, solved=3 if d == 1 else 0, total=3 if d == 1 else 0)
                     for d in range(1, monthrange(year, month)[1] + 1)],
        })

    page.route("**/*", serve)
    page.goto("http://formyla.test/prep/coach")
    expect(el(".stats-practice")).to_have_attribute("href", "/daily_tasks/")
    expect(el("#themeEvalCard")).to_contain_text("Не удалось")
    expect(el("#stCalTitle")).to_have_text("Январь 2027")
    for step in (1, 2):
        expect(el("#stCalRetry")).to_be_visible()
        assert len(requests) == step
        expect(el("#statMonthSolved")).to_have_text("—")
        expect(el("#statMonthDays")).to_have_text("—")
        el("#stCalRetry").click()
    expect(el("#statMonthSolved")).to_have_text("3")
    expect(el("#statMonthDays")).to_have_text("1")
    expect(el(".st-cal-today .st-cal-daynum")).to_have_text("1")
    expect(el("#stCalMonthTotal")).to_have_text("Верно за месяц — 3")
    with page.expect_request("**/calendar?year=2026&month=12"):
        el("#stCalPrev").click()
    expect(el("#statMonthSolved")).to_have_text("—")
    el("#stCalNext").click()
    expect(el("#statMonthSolved")).to_have_text("3")
    with page.expect_response("**/calendar?year=2026&month=12"):
        pending.pop().fulfill(status=500, body="Unavailable")
    expect(el("#stCalTitle")).to_have_text("Январь 2027")
    expect(el("#stCalRetry")).to_be_hidden()
    assert requests == [(2027, 1)] * 3 + [(2026, 12)]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    context.close()
    print("Progress", width, "OK")


def main():
    assert 'href="/daily_tasks/"' not in html("teacher")
    with sync_playwright() as pw:
        exe = next(p for p in (pw.chromium.executable_path,
                   "C:/Program Files/Google/Chrome/Application/chrome.exe",
                   "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists())
        browser = pw.chromium.launch(headless=True, executable_path=exe)
        try:
            expect.set_options(timeout=30000)
            for width in (320, 390, 1280):
                exercise(browser, width)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
