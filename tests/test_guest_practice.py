"""Guest exercise, facts on the landing page and optional offline Chromium coverage."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_daily_statement_lower_bound():
    from services.daily_bank_keys import statement_key
    from services.daily_bank_source import theme_id_for
    from services.daily_reviewed_topics import reviewed_theme_id
    from services.daily_bank_hold import is_deferred

    statements = set()
    with (ROOT / 'FORMYLA_BANK.jsonl').open(encoding='utf-8') as bank:
        for record in map(json.loads, bank):
            grade = record['grade']
            if not (5 <= grade <= 11 and 1 <= record['level'] <= 4
                    and record.get('verified') and not record.get('failed')
                    and all(str(record.get(key) or '').strip()
                            for key in ('task_text', 'solution', 'correct_answer'))
                    and not is_deferred(grade, record['task_text'])
                    and (theme_id_for(grade, record['topic']) or reviewed_theme_id(record))):
                continue
            statements.add(statement_key(record['task_text']))
    assert len(statements) >= 18000
    about = (ROOT / 'templates/about.html').read_text(encoding='utf-8')
    assert '18 000<sup>+</sup>' in about
    assert '30 000' not in about and 'больше 80%' not in about


def test_feature_links_resolve_for_guests_and_students(monkeypatch):
    import re
    import app as main
    from flask import render_template
    from flask_login import login_user
    from models import User

    monkeypatch.setitem(main.app.config, 'TESTING', True)
    routes = main.app.url_map.bind('formyla.invalid')
    for authenticated in (False, True):
        with main.app.test_request_context('/about'):
            if authenticated:
                login_user(User(id=424242, role='student', nickname='student-example'))
            html = render_template('about.html')
            links = re.findall(r'class="toc__row reveal" href="([^"]+)"', html)
            assert len(links) == 8 and links[-1] == '/geometry/draw/'
            for link in links:
                routes.match(urlsplit(link).path, method='GET')
            assert routes.match(links[0])[0] == 'daily_tasks.get_daily_tasks'
            if authenticated:
                assert links[3] == '/misc#tutor-entry'
                misc = render_template('misc.html')
                assert misc.count('id="tutor-entry"') == 1
                assert 'id="tutorBtn"' in misc
            else:
                assert links[3] == '/login'


def test_practice_as_guest(monkeypatch):
    import app as main

    pw = pytest.importorskip('playwright.sync_api')
    static = ROOT / 'static'
    monkeypatch.setitem(main.app.config, 'TESTING', True)
    landing = main.app.test_client().get('/about')
    assert landing.status_code == 200
    assert 'Разминка без входа' in landing.get_data(as_text=True)

    def serve(route):
        url = urlsplit(route.request.url)
        path = url.path
        if url.hostname != 'formyla.invalid':
            return route.abort()
        if path == '/about':
            return route.fulfill(content_type=landing.content_type, body=landing.data)
        if path.startswith('/static/') and path.endswith(('.css', '.js')):
            asset = (static / path.removeprefix('/static/')).resolve()
            if asset.is_relative_to(static) and asset.is_file():
                mime = 'text/css' if path.endswith('.css') else 'application/javascript'
                return route.fulfill(content_type=mime, body=asset.read_bytes())
        return route.abort()

    with pw.sync_playwright() as driver:
        exe = os.getenv('CHROMIUM') or next((p for p in (driver.chromium.executable_path,
                    'C:/Program Files/Google/Chrome/Application/chrome.exe',
                    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe') if Path(p).exists()), None)
        if not exe:
            pytest.skip('No local Chromium')
        browser = driver.chromium.launch(headless=True, executable_path=exe)
        try:
            page = browser.new_page()
            page.set_default_timeout(5000)
            page.route('**/*', serve)
            page.goto('https://formyla.invalid/about')
            game = page.locator('#warmup')
            game.locator('.guest-choices').wait_for()

            def fits(width):
                page.set_viewport_size({'width': width, 'height': 568 if width == 320 else 820})
                box = game.bounding_box()
                assert 0 <= box['x'] < box['x'] + box['width'] <= width
                assert game.evaluate('el => el.scrollWidth <= el.clientWidth')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')

            for width in (1280, 1181, 1024, 901, 769, 768, 390, 360, 320):
                fits(width)
                buttons = game.locator('[data-guest-choice]')
                assert buttons.count() == 3
                for button in buttons.all():
                    box = button.bounding_box()
                    assert box['height'] >= 44
                    assert 60 < box['y'] < box['y'] + box['height'] < page.viewport_size['height'] - 60
                assert page.locator('.hero__cta-row a[href="/login"]').is_visible()
                if width > 768:
                    cta = page.locator('header.header a[href="/login"]').first.bounding_box()
                    assert cta and cta['x'] + cta['width'] <= width
            game.locator('[data-guest-choice][value="1"]').click()
            assert game.locator('.guest-clue p').is_visible()
            page.reload()
            assert game.locator('.guest-clue p').is_visible()
            assert game.locator('[data-guest-choice][value="1"]').is_disabled()
            game.locator('[data-guest-choice][value="2"]').press('Enter')
            assert 'Со второй попытки получилось' in game.locator('.guest-review').inner_text()
            game.locator('#guest-next').click()
            game.locator('[data-guest-choice][value="4"]').click()
            game.locator('#guest-next').click()
            game.locator('[data-guest-choice][value="6"]').click()
            assert game.locator('#guest-score').inner_text() == 'Верно 3 из 3'
            assert game.locator('.guest-finish [name=answers]').input_value() == '[[1,2],[4],[6]]'
            assert game.locator('.guest-finish [name=csrf_token]').input_value()
            save = game.locator('.guest-finish button').bounding_box()
            toolbar = page.locator('#mobileBottomNav').bounding_box()
            assert save['y'] + save['height'] <= toolbar['y']
            page.reload()
            page.locator('.hero__cta-row a[href="#warmup"]').click()
            assert game.locator('.guest-finish button').evaluate('el => el === document.activeElement')
            game.locator('#guest-reset').click()
            assert game.locator('.guest-finish').is_hidden()
            assert page.locator('.hero__cta-row a[href="/login"]').is_visible()
            game.locator('[href="#number-game"]').click()
            game.locator('.warmup__game').wait_for()
            assert page.url.endswith('#number-game')
            assert game.locator('[aria-current=true]').evaluate(
                'el => getComputedStyle(el).color') != 'rgb(255, 255, 255)'
            game.locator('.warmup__hint summary').click()
            assert game.locator('.warmup__hint p').is_visible()
            assert not game.locator('.warmup__solution p').is_visible()

            def enter(digits):
                for digit in digits:
                    game.locator(f'[data-digit="{digit}"]').press('Enter')

            enter('53')
            assert game.locator('.warmup__found').is_hidden()
            enter('2121')
            assert 'уже есть' in game.locator('.warmup__message').inner_text()
            assert game.locator('.warmup__found').inner_text().endswith('(1) — 121')
            enter('2325414547')
            assert game.locator('.warmup__found').inner_text().endswith('121, 123, 125, 141, 145, 147')
            assert game.locator('.warmup__solution p').is_visible()
            game.locator('a[href="/login"]').wait_for()
            enter('22')
            assert 'Все 6' in game.locator('.warmup__message').inner_text()
            for width in (320, 390, 1280):
                fits(width)
            page.reload()
            assert game.locator('.warmup__found').is_hidden()
            game.locator('.guest-back').click()
            assert page.url.endswith('#warmup')
            game.locator('.guest-choices').wait_for()

            offline = browser.new_page(java_script_enabled=False)
            offline.route('**/*', serve)
            offline.goto('https://formyla.invalid/about')
            assert offline.locator('.warmup__fallback').is_visible()
            offline.locator('.warmup__solution summary').click()
            assert '6 разных чисел' in offline.locator('.warmup__solution p').inner_text()
        finally:
            browser.close()
