"""Проверка оформления в Chromium без базы и внешних запросов.

Запуск из корня проекта через python tests/browser_theme.py с Playwright.
"""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"
ENV = Environment(loader=FileSystemLoader(TEMPLATES))
ORIGIN = "https://formyla.test"


def template(name):
    return (TEMPLATES / name).read_text(encoding="utf-8")


def head(name):
    source = template(name).split("{% include 'partials/theme_bootstrap.html' %}")
    assert len(source) == 2, name
    return ENV.from_string(source[0]).render() + ENV.get_template("partials/theme_bootstrap.html").render()


def pages():
    profile = template("profile.html")
    card = profile[profile.index('<div class="theme-switch-card"'):]
    card = card[:card.index("</div>", card.index("data-theme-status"))] + "</div></div>"
    atlas = template("olympiad/methods_atlas.html").split("{% block content %}")[1].split("{% endblock %}")[0]
    css = (ROOT / "static/css/theme.css").read_text(encoding="utf-8")
    js = (ROOT / "static/js/theme.js").read_text(encoding="utf-8")
    first = head("base.html")
    return {
        "/": first + f"<style>{css}</style></head><body>{card}<script>{js}</script>",
        "/first": first,
        "/method": head("olympiad/method.html"),
        "/atlas": first + "</head><body>" + atlas,
        "/olympiads/methods/atlas.html": '<html data-theme="light"><body>Атлас</body></html>',
    }


def check(page, theme):
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    expect(page.locator("html")).to_have_css("color-scheme", theme)
    color = "#070c18" if theme == "dark" else "#f4f7fc"
    expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", color)


def run(browser):
    docs = pages()
    context = browser.new_context(color_scheme="light")
    context.route("**/*", lambda route: route.fulfill(
        content_type="text/html; charset=utf-8", body=docs.get(route.request.url[len(ORIGIN):], "")
    ))
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    for path in ("/first", "/method", "/"):
        page.goto(ORIGIN + path)
        check(page, "dark")
    assert page.evaluate("localStorage.getItem('formyla_theme')") is None
    expect(page.locator('[data-theme-set="dark"]')).to_have_attribute("aria-pressed", "true")
    other = context.new_page()
    other.goto(ORIGIN + "/")
    page.locator('[data-theme-set="light"]').click()
    check(other, "light")
    for path in ("/first", "/method", "/atlas", "/"):
        page.goto(ORIGIN + path)
        check(page, "light")
        if path == "/atlas":
            expect(page.frame_locator("iframe").locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator('[data-theme-set="light"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("[data-theme-status]")).to_contain_text("светлая")
    page.locator('[data-theme-set="dark"]').click()
    check(page, "dark")
    check(other, "dark")
    page.reload()
    check(page, "dark")
    assert page.evaluate("localStorage.getItem('formyla_theme')") == "dark"
    page.evaluate("localStorage.setItem('formyla_theme', 'unknown')")
    page.reload()
    check(page, "dark")
    page.add_init_script("Object.defineProperty(window, 'localStorage', {get() { throw Error('disabled') }})")
    for path in ("/first", "/method", "/"):
        page.goto(ORIGIN + path)
        check(page, "dark")
    page.locator('[data-theme-set="light"]').click()
    check(page, "light")
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        chromium = pw.chromium.launch()
        try:
            run(chromium)
            print("Theme checks passed")
        finally:
            chromium.close()
