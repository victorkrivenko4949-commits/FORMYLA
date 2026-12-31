"""Regression tests for the account card and the profile's mobile menu."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from flask import Flask, render_template, url_for

ROOT = Path(__file__).resolve().parents[1]
ALIAS = "tg_1234567890@telegram.formyla.local"
LONG_EMAIL = "a" * 60 + "@" + "b" * 60 + ".example.org"


def render_profile(email, telegram_id):
    # Render the actual templates independently of login and the database.
    app = Flask(__name__, template_folder=str(ROOT / "templates"),
                static_folder=str(ROOT / "static"))
    user = SimpleNamespace(
        id=1, username="Test", email=email, telegram_id=telegram_id, nickname="W" * 30,
        role="student", is_authenticated=True, is_guest=False, is_admin=False,
        can_support_stats=True, created_at=datetime(2026, 1, 1), last_login=datetime(2026, 2, 1),
        today_quest=lambda: None,
        oauth_accounts=SimpleNamespace(filter_by=lambda **kw: SimpleNamespace(first=lambda: None)),
    )

    def link(endpoint, **kwargs):
        return url_for("static", **kwargs) if endpoint == "static" else "/" + endpoint

    with app.test_request_context("/profile"):
        return render_template("profile.html", user=user, current_user=user, user_role=user.role,
                               url_for=link, free_access=True, asset_version="test")


@pytest.mark.parametrize("email, telegram_id, expected", [
    (ALIAS, "1234567890", "Вход через Telegram"),
    (ALIAS, None, "Не указана"),
    (LONG_EMAIL, "1234567890", LONG_EMAIL),
])
def test_profile_email(email, telegram_id, expected):
    html = render_profile(email, telegram_id)
    assert ALIAS not in html
    assert expected in html
    if email == LONG_EMAIL:
        assert html.count(LONG_EMAIL) == 2  # Account card and drawer, never the heading.


def test_mobile_account_fields_fit_inside_card():
    pw = pytest.importorskip("playwright.sync_api")
    static = ROOT / "static"

    def serve(route):
        path = urlsplit(route.request.url).path
        if path.startswith("/static/") and path.endswith(".css"):
            sheet = (static / path[8:]).resolve()
            if sheet.is_relative_to(static) and sheet.is_file():
                return route.fulfill(path=sheet, content_type="text/css")
        return route.abort()

    with pw.sync_playwright() as driver:
        chromium = driver.chromium.executable_path
        if not Path(chromium).is_file():
            pytest.skip("No local Chromium")
        browser = driver.chromium.launch(executable_path=chromium)
        try:
            tab = browser.new_page(is_mobile=True, has_touch=True, service_workers="block")
            tab.route("**/*", serve)
            for email, value in [(ALIAS, "Telegram"), (LONG_EMAIL, LONG_EMAIL)]:
                html = render_profile(email, "1234567890")
                tab.route("https://formyla.invalid/profile", lambda r: r.fulfill(
                    content_type="text/html; charset=utf-8", body=html), times=1)
                tab.goto("https://formyla.invalid/profile")
                card = tab.locator(".profile-account")
                assert value in card.inner_text()
                for width in (320, 345, 768):
                    tab.set_viewport_size({"width": width, "height": 800})
                    for button in ("Изменить никнейм", "Отмена"):
                        assert tab.evaluate("document.documentElement.scrollWidth") <= width
                        assert card.evaluate("""card => {
                            const box = card.getBoundingClientRect();
                            return [...card.querySelectorAll('span,button,input')].every(el => {
                                const rect = el.getBoundingClientRect();
                                return !rect.width || (rect.left >= box.left && rect.right <= box.right);
                            });
                        }""")
                        card.get_by_role("button", name=button, exact=True).tap()
        finally:
            browser.close()
