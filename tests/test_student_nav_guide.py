"""Regression coverage for access to the guide from the shared navigation."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import render_template
from flask_login import login_user

GUIDE = '/olympiad-start'
STATIC = Path(__file__).resolve().parents[1] / 'static'


def render_page(path, template, role=None):
    from app import app
    from models import User

    with app.test_request_context(path):
        if role:
            login_user(User(id=424242, role=role, nickname='navigation-test'))
        return render_template(template)


@pytest.mark.parametrize('role', [None, 'student', 'teacher', 'parent'])
def test_guide_link_respects_navigation_roles(role):
    html = render_page('/misc', 'misc.html', role)
    desktop = html.split('<nav class="nav" id="navLinks">', 1)[1].split('</nav>', 1)[0]
    drawer = html.split('<nav class="drawer-nav"', 1)[1].split('</nav>', 1)[0]
    for nav in (desktop, drawer):
        assert nav.count(f'href="{GUIDE}"') == (0 if role == 'parent' else 1)
    if role == 'parent':
        assert 'href="/parent"' in desktop and 'href="/parent"' in drawer
    if role == 'teacher':
        assert 'href="/teacher"' in desktop and 'href="/teacher"' in drawer


def test_guide_navigation_on_phone_and_desktop():
    pw = pytest.importorskip('playwright.sync_api')
    pages = {
        '/misc': render_page('/misc', 'misc.html'),
        GUIDE: render_page(GUIDE, 'olympiad_start.html'),
    }

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname == 'formyla.invalid':
            if url.path in pages:
                return route.fulfill(content_type='text/html; charset=utf-8', body=pages[url.path])
            if url.path.startswith('/static/'):
                asset = (STATIC / url.path.removeprefix('/static/')).resolve()
                if asset.is_relative_to(STATIC) and asset.is_file():
                    mime = {'.css': 'text/css', '.js': 'application/javascript'}.get(asset.suffix)
                    if mime:
                        return route.fulfill(content_type=mime, body=asset.read_bytes())
        return route.abort()

    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip('No local Chromium')
            raise
        try:
            page = browser.new_page(viewport={'width': 390, 'height': 820})
            page.route('**/*', serve)
            page.add_init_script("""
                localStorage.setItem('formyla_start_first_visit_v1', '1');
            """)
            page.goto('https://formyla.invalid/misc')
            drawer = page.locator('#mobileDrawer')
            burger = page.get_by_role('button', name='Меню', exact=True)
            guide = drawer.get_by_role('link', name='С чего начать', exact=True)
            for theme in ('light', 'dark'):
                page.evaluate('(theme) => document.documentElement.dataset.theme = theme', theme)
                pw.expect(drawer).to_have_attribute('inert', '')
                burger.focus()
                page.keyboard.press('Enter')
                pw.expect(burger).to_have_attribute('aria-expanded', 'true')
                pw.expect(drawer.get_by_role('button', name='Закрыть меню')).to_be_focused()
                pw.expect(guide).to_be_in_viewport()
                page.keyboard.press('Escape')
                pw.expect(burger).to_be_focused()

            pw.expect(page.locator('.misc-page a[href="/articles"]')).to_have_count(1)
            pw.expect(page.locator(f'.misc-page a[href="{GUIDE}"]')).to_have_count(1)
            burger.click()
            guide.click()
            pw.expect(page).to_have_url(f'https://formyla.invalid{GUIDE}')
            pw.expect(page.locator('.bottom-nav-item.active')).to_have_attribute('href', '/misc')
            burger.click()
            pw.expect(guide).to_have_attribute('aria-current', 'page')
            desktop = page.locator(f'#navLinks a[href="{GUIDE}"]')
            for width in (769, 1024, 1181, 1280):
                page.set_viewport_size({'width': width, 'height': 820})
                pw.expect(desktop).to_be_visible()
                pw.expect(page.locator('header.header a[href="/login"]')).to_be_in_viewport()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            pw.expect(desktop).to_have_attribute('aria-current', 'page')
            pw.expect(page.locator('#formyla-start-notice, #ft-onboard-arrow')).to_have_count(0)
        finally:
            browser.close()
