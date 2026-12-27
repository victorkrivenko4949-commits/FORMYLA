"""Survey deferral exercises the real HTML hooks without a site database."""
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import Flask, render_template_string
from flask_login import LoginManager, UserMixin, login_user

from routes.surveys import install_surveys
from services.site_stats import INJECT_TAG

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def pages(monkeypatch):
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    app = Flask(__name__, template_folder=str(ROOT / 'templates'))
    app.config.update(TESTING=True, SECRET_KEY='test')
    manager = LoginManager(app)

    class Student(UserMixin):
        id = 9

    manager.user_loader(lambda uid: Student())
    install_surveys(app)

    @app.get('/<path:path>')
    def render(path):
        login_user(Student())
        return render_template_string(
            """<body class="{{ page_class }}">{% include 'partials/feedback_modal.html' %}
            {{ tag|safe }}</body>""", tag=INJECT_TAG,
            page_class='page-' + path.split('/')[0].replace('_', '-'))

    client = app.test_client()
    return {path: client.get(path).get_data(as_text=True)
            for path in ('/intake/', '/daily_tasks/', '/profile')}


def test_study_pages_keep_consent_and_time_tracking(pages):
    for path, html in pages.items():
        assert 'id="ft-linkreq-overlay"' in html and INJECT_TAG in html
        for name in ('feedback-overlay', 'notice-overlay', 'readiness-script', 'retake-overlay'):
            assert (f'id="ft-{name}"' in html) == (path == '/profile')


def test_delayed_prompts_never_mark_an_obscured_calendar_seen(pages):
    pw = pytest.importorskip('playwright.sync_api')
    writes = []

    def serve(route):
        path = urlsplit(route.request.url).path
        if path in pages:
            return route.fulfill(content_type='text/html; charset=utf-8', body=pages[path])
        if path in ('/static/js/readiness_survey.js', '/static/js/site_time.js'):
            return route.fulfill(path=ROOT / path[1:], content_type='application/javascript')
        if route.request.method == 'POST':
            writes.append(path)
        return route.fulfill(json={'pending': True, 'data': {}, 'csrf': 'fixture'})

    with pw.sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip('No local Chromium')
        browser = driver.chromium.launch(headless=True)
        try:
            tab = browser.new_page(service_workers='block')
            tab.route('**/*', serve)
            tab.clock.install()
            for path in pages:
                tab.goto('https://formyla.invalid' + path)
                if path == '/profile':
                    pw.expect(tab.locator('#ft-readiness-overlay')).to_be_visible()
                tab.clock.fast_forward(31000)
                tab.wait_for_load_state('networkidle')
                assert not tab.locator('#ft-section-fb, #ft-notice-overlay:visible, #ft-feedback-overlay:visible').count()
                assert '/api/site-notice/seen' not in writes
            assert '/api/track/beat' in writes
        finally:
            browser.close()
