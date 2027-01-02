"""Render the actual page chrome offline. Fixed toolbars must not cover a primary action."""
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import Flask, flash, render_template, session

from services.logic_bank import BANK

ROOT = Path(__file__).resolve().parents[1]


def _pages(**config):
    app = Flask(__name__, template_folder=str(ROOT / 'templates'))
    app.secret_key = 'layout-test'
    app.config.update(config)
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


def test_only_auth_pages_skip_external_lesson_dependencies():
    pages = _pages()
    for asset in ('chart.umd.min.js', 'katex.min.js', 'katex.min.css',
                  'auto-render.min.js', 'marked.min.js', 'formyla_dark.css'):
        assert asset in pages['/daily_tasks/']
        for path in ('/login', '/verify-code'):
            assert asset not in pages[path]
    assert '.login-shell' in pages['/login']  # child stylesheet still renders


def test_first_actions_clear_the_navigation():
    pw = pytest.importorskip('playwright.sync_api')
    pages = _pages(PLAUSIBLE_DOMAIN='formyla.invalid')
    static = ROOT / 'static'
    held = []
    stall_external = False

    def serve(route):
        url = urlsplit(route.request.url)
        if stall_external and url.hostname != 'formyla.invalid':
            return held.append(route)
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

            # Aborting external requests right away also unblocks synchronous
            # scripts. Instead, verify both forms while the CDN never replies.
            stall_external = True
            page.set_viewport_size(dict(width=360, height=640))
            for path, field, value in (('/login', '#email', 'a@example.invalid'),
                                       ('/verify-code', '#code', '012345')):
                held.clear()
                page.goto('https://formyla.invalid' + path, wait_until='commit')
                try:
                    page.locator(field).fill(value, timeout=4000)
                    assert page.locator(field).input_value() == value
                    assert held
                finally:
                    for route in held:
                        route.abort()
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


def test_inline_code_keeps_input_when_request_is_interrupted():
    """Browser has no network. A held form request simulates slow mail."""
    pw = pytest.importorskip('playwright.sync_api')
    pages = _pages()
    origin = 'https://formyla.invalid'
    login_js = ROOT / 'static/js/login_code.js'
    held = []

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname != 'formyla.invalid':
            return route.abort()
        if url.path == '/login' and route.request.method == 'POST':
            return held.append(route)
        if url.path in pages:
            return route.fulfill(content_type='text/html; charset=utf-8', body=pages[url.path])
        if url.path == '/static/js/login_code.js':
            return route.fulfill(path=login_js)
        if url.path.startswith('/static/'):
            path = (ROOT / url.path[1:]).resolve()
            if path.is_relative_to(ROOT / 'static') and path.is_file():
                return route.fulfill(path=path)
        return route.abort()

    with pw.sync_playwright() as driver:
        exe = os.getenv('CHROMIUM') or driver.chromium.executable_path
        if not Path(exe).exists():
            pytest.skip('No local Chromium')
        browser = driver.chromium.launch(executable_path=exe)
        try:
            page = browser.new_page(viewport=dict(width=320, height=568))
            page.set_default_timeout(5000)
            page.route('**/*', serve)
            page.goto(origin + '/login')
            assert page.locator('#resume-code').is_hidden()
            page.locator('#email').fill('student@example.invalid')
            page.locator('#submit-btn').click()
            field = page.locator('#code')
            field.wait_for()
            submit = page.locator('#verify-form button')
            assert submit.is_disabled() and page.locator('#send-again').is_hidden()
            assert page.locator('#email').is_hidden()
            assert len(held) == 1 and held[0].request.headers['x-formyla-login'] == 'inline-v1'
            field.evaluate("""el => {
                const data = new DataTransfer();
                data.setData('text/plain', ' 012–345 ');
                el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data}));
            }""")
            assert field.input_value() == '012345'
            held.pop().abort()
            page.locator('#code-error').wait_for()
            assert submit.is_disabled()
            page.locator('#send-again').click()
            page.wait_for_function("document.querySelector('#code-error').hidden")
            assert len(held) == 1
            retry = held.pop()
            assert 'continue' in retry.request.post_data and '012345' not in retry.request.post_data
            retry.fulfill(json=dict(state='cooldown', server_time=200, resend_at=220, until=270))
            page.wait_for_function("!document.querySelector('#verify-form button').disabled")
            assert field.input_value() == '012345'
            assert page.locator('#send-again').is_disabled()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert 'student' not in page.url and '012345' not in page.url
            saved = page.evaluate('JSON.stringify([localStorage,sessionStorage])')
            assert 'student@example.invalid' not in saved and '012345' not in saved
        finally:
            browser.close()
