"""Render the actual page chrome offline. Fixed toolbars must not cover a primary action."""
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import Flask, flash, render_template, session

from services.logic_bank import BANK

ROOT = Path(__file__).resolve().parents[1]


def _pages():
    app = Flask(__name__, template_folder=str(ROOT / 'templates'))
    app.secret_key = 'layout-test'
    user = dict(is_authenticated=False, is_guest=False, role='student', today_quest=lambda: None)

    def url_for(endpoint, **kw):
        if endpoint == 'static':
            return '/static/' + kw['filename']
        return '/daily_tasks/' if endpoint == 'daily_tasks.get_daily_tasks' else '/' + endpoint

    app.jinja_env.globals.update(current_user=user, url_for=url_for, asset_version='test', free_access=True)
    with app.test_request_context('/login'):
        flash('Пожалуйста, войдите для доступа к этой странице')
        login = render_template('login.html')
    with app.test_request_context('/verify-code'):
        session['login_delivery'] = dict(state='accepted', resend_at=60, until=600)
        verify = render_template('verify_code.html', email='new-student@example.invalid', server_time=0)
    user.update(is_authenticated=True, id=2, nickname='Ученик')
    with app.test_request_context('/daily_tasks/'):
        # Long enough to push the primary button behind the phone toolbar without scrolling.
        puzzle = next(p for p in BANK if p.key == 'key')
        active = dict(id=1, position=1, slot_kind='logic_core', is_correct=True,
                      user_answer=str(puzzle.answer), correct_answer=puzzle.answer,
                      solution=puzzle.solution)
        daily = render_template('daily_tasks/logic.html', token='local-test', done=1, goal=3,
                                stats=dict(day=1, correct=1), active=active, tasks=[active],
                                puzzle=puzzle)
    return {'/login': login, '/verify-code': verify, '/daily_tasks/': daily}


def test_first_actions_clear_the_navigation():
    pw = pytest.importorskip('playwright.sync_api')
    pages = _pages()
    static = ROOT / 'static'

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname == 'formyla.invalid':
            if url.path in pages:
                return route.fulfill(content_type='text/html; charset=utf-8', body=pages[url.path])
            if url.path.startswith('/static/'):
                file = (static / url.path.removeprefix('/static/')).resolve()
                if file.is_relative_to(static) and file.is_file():
                    return route.fulfill(path=file)
        return route.abort()

    with pw.sync_playwright() as driver:
        exe = os.getenv('CHROMIUM') or driver.chromium.executable_path
        if not Path(exe).exists():
            pytest.skip('No local Chromium')
        browser = driver.chromium.launch(executable_path=exe)
        try:
            page = browser.new_page()
            page.route('**/*', serve)
            page.add_init_script("localStorage.setItem('formyla_theme', innerWidth === 390 ? 'light' : 'dark')")
            for path, controls in (
                ('/login', ['#email', '#submit-btn', '.login-warmup a[href="/about#warmup"]']),
                ('/verify-code', ['#code', '.code-card .primary', '#send-again']),
                ('/daily_tasks/', ['.ls-result', '.ls-result + a.ls-btn[href="/daily_tasks/"]']),
            ):
                for width, height in ((320, 568), (390, 844), (1366, 768)):
                    page.set_viewport_size(dict(width=width, height=height))
                    page.goto('https://formyla.invalid' + path)
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    if path == '/verify-code':
                        assert page.locator('.code-card .primary').evaluate(
                            'el => getComputedStyle(el).color') == 'rgb(255, 255, 255)'
                    for selector in controls:
                        assert page.locator(selector).evaluate("""el => {
                            const b = el.getBoundingClientRect();
                            const nav = document.querySelector('#mobileBottomNav').getBoundingClientRect();
                            const top = document.querySelector('header.header').getBoundingClientRect().bottom;
                            return b.height >= 44 && b.top >= top &&
                                b.bottom <= (nav.height ? nav.top : innerHeight);
                        }"""), (path, width, selector)
        finally:
            browser.close()


def test_class_selection_recovers_from_timeout_and_expired_session():
    pw = pytest.importorskip('playwright.sync_api')
    from jinja2 import ChoiceLoader, DictLoader
    app = Flask(__name__, template_folder=str(ROOT / 'templates'))
    app.jinja_loader = ChoiceLoader([DictLoader({
        'base.html': '{% block extra_css %}{% endblock %}{% block content %}{% endblock %}'
    }), app.jinja_loader])
    with app.test_request_context('/intake/'):
        html = render_template('intake.html', token='demo', current_user=dict(role='student'))

    with pw.sync_playwright() as driver:
        exe = os.getenv('CHROMIUM') or driver.chromium.executable_path
        if not Path(exe).exists():
            pytest.skip('No local Chromium')
        browser = driver.chromium.launch(executable_path=exe)
        try:
            page = browser.new_page(viewport=dict(width=360, height=680))
            page.set_default_timeout(4000)
            page.route('**/*', lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html)
                       if route.request.url == 'https://formyla.invalid/intake/' else route.abort())
            # Only the app's deadline is shortened. A stalled request never replies on its own.
            page.add_init_script("""(() => {
                const timer = window.setTimeout;
                window.setTimeout = (fn, ms, ...args) => timer(fn, ms === 15000 ? 40 : ms, ...args);
                window.fetch = (url, config) => {
                    const state = localStorage.getItem('mode');
                    if (state === 'wait') return new Promise((resolve, reject) => {
                        config.signal.addEventListener('abort', () => reject(config.signal.reason));
                    });
                    if (state === 'expired') return Promise.resolve(new Response('', {status: 401}));
                    const step = {question:{id:'class',text:'Класс',options:[{key:'8',label:'8 класс'}]},
                                  total_questions:1,q_index:1};
                    return Promise.resolve(Response.json(state === 'empty' ? {} : step));
                };
            })();""")
            page.goto('https://formyla.invalid/intake/')
            grade = page.get_by_role('button', name='8 класс')
            grade.wait_for()
            page.evaluate("localStorage.setItem('mode', 'wait')")
            grade.click()
            page.locator('#intake-step-error').wait_for()
            assert grade.is_enabled()
            assert not page.locator('#intake-card').get_attribute('aria-busy')
            page.evaluate("localStorage.setItem('mode', 'expired')")
            grade.click()
            page.locator('#intake-card a[href="/login"]').wait_for()
            assert page.locator('.intake-skip').is_hidden()
            for value in ('empty', 'wait'):
                page.evaluate("v => localStorage.setItem('mode', v)", value)
                page.reload()
                page.locator('#intake-card a[href="/intake/"]').wait_for()
                assert page.locator('.intake-skip').is_enabled()
            page.evaluate("localStorage.removeItem('mode')")
            page.locator('#intake-card a').click()
            grade.wait_for()
        finally:
            browser.close()
