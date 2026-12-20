"""Run offline in Chromium. A delayed observation must not hold up the student."""
from pathlib import Path
from urllib.parse import parse_qs

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
HTML = """<!doctype html><meta charset="utf-8">
  <main data-activity-csrf="test">
    <section id="dt-archive-example">
      <details>
        <summary data-daily-action="archive">Вариант</summary>
        <textarea>Не отправлять</textarea>
        <button id="dt-archive-compare" data-ticket="paper">Сверить</button>
        <p id="proof">Разбор</p>
      </details>
    </section>
    <details data-help-event="daily_hint_open_v1" data-task-source="set" data-task-id="45">
      <summary>Подсказка</summary><p>Предложение первого шага</p>
    </details>
  </main>
  <script>window.track=()=>{};</script>
  <script src="/daily_activity.js"></script>"""


def check(browser, status):
    requests, pending, errors = [], [], []
    page = browser.new_page(viewport={"width": 360, "height": 780})
    page.set_default_timeout(30000)
    page.on("pageerror", lambda e: errors.append(str(e)))

    def handle(route):
        if route.request.url == "http://formyla.test/":
            return route.fulfill(content_type="text/html; charset=utf-8", body=HTML)
        if route.request.url == "http://formyla.test/daily_activity.js":
            return route.fulfill(path=ROOT / "static/js/daily_activity.js")
        if route.request.url != "http://formyla.test/daily_tasks/activity":
            return route.abort()
        payload = parse_qs(route.request.post_data)
        event = payload.pop("event")[0]
        requests.append((event, payload))
        if event == "daily_example_shown_v1":
            pending.append(route)
            return
        return route.fulfill(json={"ok": True})

    page.route("**/*", handle)
    with page.expect_request("**/daily_tasks/activity"):
        page.goto("http://formyla.test/", wait_until="domcontentloaded")
    page.locator("#dt-archive-example details").evaluate(
        "el=>el.addEventListener('toggle',()=>el.dataset.opened='1',{once:true})"
    )
    page.locator("#dt-archive-example summary").click()
    expect(page.locator("#dt-archive-example details")).to_have_attribute("data-opened", "1")
    expect(page.locator("#proof")).to_be_visible()
    page.locator("#proof").evaluate("el=>el.dispatchEvent(new Event('daily:archive-reviewed',{bubbles:true}))")
    with page.expect_response(lambda r: "daily_hint_open_v1" in (r.request.post_data or "")):
        page.locator("[data-help-event] summary").click()
    example = {"csrf_token": ["test"], "ticket": ["paper"]}
    assert requests == [
        ("daily_example_shown_v1", example),
        ("daily_hint_open_v1", {"csrf_token": ["test"], "source": ["set"], "task_id": ["45"]}),
    ], requests
    with page.expect_response(lambda r: "daily_example_review_v1" in (r.request.post_data or "")):
        if status == "offline":
            pending.pop().abort()
        else:
            pending.pop().fulfill(json={"ok": True})
    assert requests[2:] == [("daily_example_open_v1", example), ("daily_example_review_v1", example)], requests
    assert not errors, errors
    page.close()
    print("Archive sequence OK", status)


if __name__ == "__main__":
    with sync_playwright() as pw:
        exe = next(p for p in (pw.chromium.executable_path,
                   "C:/Program Files/Google/Chrome/Application/chrome.exe",
                   "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists())
        browser = pw.chromium.launch(headless=True, executable_path=exe)
        try:
            for status in ("delayed", "offline"):
                check(browser, status)
        finally:
            browser.close()
