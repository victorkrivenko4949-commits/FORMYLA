"""Offline browser regression for intake, repeat submits and connection errors.

Run with python -m scripts.check_intake_flow using the same browser as the dashboard.
"""
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright

from scripts.check_daily_dashboard import BASE, ROOT
from services.intake_questions import Q1_CLASS, Q3_EXPERIENCE, Q5_WEAK_SECTIONS, Q6_COMMITMENT


def check(browser, width):
    loader = ChoiceLoader([
        DictLoader({"base.html": BASE.split("<script defer")[0]}),
        FileSystemLoader(str(ROOT / "templates")),
    ])
    page = browser.new_page(viewport={"width": width, "height": 740})
    page.set_default_timeout(30000)
    expect.set_options(timeout=30000)
    html = Environment(autoescape=True, loader=loader).get_template("intake.html").render(config={})
    errors, calls, pending = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def question(step, index, q, saved):
        return dict(done=False, step=step, question=q, total_questions=5,
                    q_index=index, saved_answer=saved)

    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/intake/":
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        if path == "/intake/start":
            return route.fulfill(json=question("q1", 1, Q1_CLASS, "9"))
        if path in {"/intake/back", "/intake/answer", "/intake/anchor"}:
            calls.append((path, route.request.post_data_json))
            pending.append(route)
            return
        return route.abort()

    def reply(result):
        assert len(pending) == 1
        pending.pop().fulfill(json=result)

    def enter_button(btn, path):
        with page.expect_request("**/intake/" + path):
            btn.click()
        expect(btn).to_be_disabled()

    page.route("**/*", serve)
    page.goto("http://127.0.0.1/intake/")
    el = page.locator
    klass = el(".intake-classes .multi-selected")
    expect(klass).to_have_text("9 класс")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    enter_button(klass, "answer")
    assert calls[-1] == ("/intake/answer", {"qid": "class", "key": "9"})
    reply(question("q5", 4, Q5_WEAK_SECTIONS, "logic,geometry"))
    chosen = el('.intake-option[aria-pressed="true"]')
    expect(chosen).to_have_count(2)
    el('[data-key="dont_know"]').click()
    expect(chosen).to_have_text("Не знаю")
    el('[data-key="algebra"]').click()
    expect(chosen).to_have_text("Алгебра")
    enter_button(el(".intake-btn-back"), "back")
    assert calls[-1] == ("/intake/back", {"step": "q5"})
    reply(question("q3", 3, Q3_EXPERIENCE, "none"))
    expect(el("#intake-progress-text")).to_have_text("Вопрос 3 из 5")
    enter_button(el(".multi-selected"), "answer")
    reply(question("q5", 4, Q5_WEAK_SECTIONS, "geometry"))
    expect(chosen).to_have_text("Геометрия")
    enter_button(el("#intake-submit-btn"), "answer")
    assert calls[-1][1]["key"] == "geometry"
    reply(question("q6", 5, Q6_COMMITMENT, None))
    expect(el("#intake-progress-text")).to_have_text("Вопрос 5 из 5")
    enter_button(el(".intake-option").first, "answer")
    answer = el("#anchor-answer")
    reply(dict(done=False, step="anchors", total_questions=7, q_index=6,
               anchor=dict(section_ru="Алгебра", task_id=100, anchor_idx=1, total_anchors=2,
                           statement="2 < 3 и <b>текст</b>")))
    expect(el("#intake-progress-text")).to_have_text("Задача 1 из 2")
    expect(el(".intake-anchor-statement")).to_contain_text("<b>текст</b>")
    expect(el(".intake-anchor-statement b")).to_have_count(0)
    answer.fill("42")
    with page.expect_request("**/intake/anchor"):
        answer.press("Enter")
    answer.press("Enter")
    assert calls[-1][1] == {"task_id": 100, "answer": "42"}
    expect(el(".intake-btn-primary")).to_be_disabled()
    pending.pop().fulfill(status=503, content_type="text/plain", body="offline")
    expect(el("#intake-step-error")).to_be_visible()
    expect(answer).to_have_value("42")
    expect(answer).to_be_editable()
    enter_button(el(".intake-btn-primary"), "anchor")
    reply(dict(done=False, step="anchors", total_questions=7, q_index=7,
               anchor=dict(section_ru="Алгебра", task_id=101, anchor_idx=2, total_anchors=2,
                           statement="3 + 4")))
    expect(answer).to_be_empty()
    expect(el("#intake-progress-text")).to_have_text("Задача 2 из 2")
    enter_button(el(".intake-btn-back"), "anchor")
    assert calls[-1][1] == {"task_id": 101, "answer": "__skip__"}
    reply(dict(done=True, result=dict(anchors_count=2, anchors_correct=1, anchor_solutions=[
        dict(statement="3 + 4", section_ru="Алгебра", answer="7", solution=r"\[x<y\] <b>итог</b>")
    ])))
    expect(el(".intake-solution-block")).to_contain_text(r"\[x<y\] <b>итог</b>")
    expect(el("#intake-daily-start")).to_be_visible()
    assert not errors and not pending and len(calls) == 8, (errors, calls)
    page.close()
    print(width, "intake interactions OK")


def main():
    with sync_playwright() as pw:
        exe = next(p for p in (pw.chromium.executable_path,
                   "C:/Program Files/Google/Chrome/Application/chrome.exe",
                   "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists())
        browser = pw.chromium.launch(headless=True, executable_path=exe)
        try:
            for width in (320, 390, 1280):
                check(browser, width)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
