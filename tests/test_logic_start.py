"""First-week regression checks on the real daily route and a temporary DB."""
from datetime import timedelta

import pytest

from curator import session_plan
from daily_tasks import services
from models import db
from services import logic_start as logic
from services.logic_bank import BANK


@pytest.fixture
def student(auth_client, test_user, monkeypatch):
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    monkeypatch.setattr(session_plan, '_chosen_days', lambda *_: list(range(7)))
    test_user.role = 'student'
    test_user.preferred_grade = 8
    db.session.commit()
    return test_user, auth_client


def page(client):
    result = client.get('/daily_tasks/')
    assert result.status_code == 200
    return result.get_data(as_text=True)


def send(client, action, **kwargs):
    with client.session_transaction() as sess:
        token = sess['_csrf_token']
    r = client.post('/daily_tasks/logic', data=dict(csrf_token=token, action=action, **kwargs))
    assert r.status_code == 303
    return r


def test_bank_and_ramp():
    assert len(BANK) == len({p.key for p in BANK}) == len({p.text for p in BANK}) == 100
    assert all(p.answer >= 0 and p.solution and p.hint and p.level in (1, 2, 3) for p in BANK)
    assert logic.level_for(4, 1, None, 1) == 1
    assert logic.level_for(4, 4, .4, 2) == 1
    assert logic.level_for(3, 4, .8, 2) == 2
    assert logic.level_for(4, 4, 1, 2) == 3


def test_intro(student):
    user, client = student
    body = page(client)
    assert 'Введи число' in body
    first, second, third = logic.history(user.id)
    assert first.solution not in body and second.task_text not in body
    assert first.task_text in page(client)
    assert services.top_up_undersized_set_for_paid(user) == 0
    assert services.maybe_upgrade_undersized_sets() == 0
    assert client.post('/daily_tasks/logic', data={'action': 'harder'}).status_code == 403
    send(client, 'harder', set=first.daily_set_id, count=3)
    send(client, 'harder', set=first.daily_set_id, count=3)
    rows = logic.history(user.id)
    assert len(rows) == 4 and rows[-1].difficulty_level > 1
    send(client, 'answer', item=first.id, answer='999')
    assert 'Попробуй ещё раз' in page(client)
    assert first.solution not in page(client)
    send(client, 'answer', item=first.id, answer='999')
    assert first.user_answer is None
    send(client, 'answer', item=first.id, answer=first.correct_answer, retry=1)
    send(client, 'answer', item=first.id, answer=first.correct_answer, retry=1)
    db.session.refresh(user)
    assert user.experience_points == 5 and first.is_correct
    for row in (second, third):
        send(client, 'answer', item=row.id, answer=row.correct_answer)
    assert 'Занятие завершено' in page(client)
    assert session_plan._lessons(user.id)[0]['status'] == 'completed'
    assert rows[-1].user_answer is None
    assert not any(x.debt_status == 'active' for x in rows)


def move_day(monkeypatch, day):
    monkeypatch.setattr(services, 'today_in_user_tz', lambda: day)
    monkeypatch.setattr('daily_tasks.routes.today_in_user_tz', lambda: day)
    monkeypatch.setattr(session_plan, '_today', lambda: day)


def test_offer_after_week(student, monkeypatch):
    user, client = student
    day = services.today_in_user_tz()
    for offset in (0, 1):
        move_day(monkeypatch, day + timedelta(days=offset))
        assert 'Введи число' in page(client)
        for row in logic.history(user.id):
            if row.user_answer is None:
                send(client, 'answer', item=row.id, answer=row.correct_answer)
    send(client, 'promote')
    assert not logic.enrollment(user.id).finished
    move_day(monkeypatch, day + timedelta(days=7))
    html = page(client)
    assert '<dialog' in html and 'верно 6 из 6' in html
    assert len(logic.history(user.id)) == 6
    send(client, 'later')
    assert 'Введи число' in page(client)
    assert len(logic.history(user.id)) == 10
    move_day(monkeypatch, day + timedelta(days=8))
    assert 'Ты готов к уровню 2!' in page(client)
    send(client, 'promote')
    assert logic.enrollment(user.id).promoted
    assert not logic.prepare(user, day + timedelta(days=8), {})
    move_day(monkeypatch, day + timedelta(days=9))
    assert session_plan.current_lesson(user.id)['lesson_type'] == 'method'


def test_slow_schedule_and_wrong_answers(student, monkeypatch):
    user, client = student
    day = services.today_in_user_tz()
    page(client)
    for offset in (7, 14):
        move_day(monkeypatch, day + timedelta(days=offset))
        for row in logic.history(user.id):
            row.user_answer = '0'
            row.is_correct = False
        db.session.commit()
        assert 'Введи число' in page(client)
        send(client, 'promote')
        assert logic.enrollment(user.id).finished is None
    rows = logic.history(user.id)
    assert len(rows) == len({r.reason for r in rows}) == 10
    assert all(r.difficulty_level == 1 for r in rows)


def test_does_not_replace_existing_practice(student, daily_set_with_items):
    user, client = student
    assert logic.prepare(user, services.today_in_user_tz(), {'week_one': True}) is None
    assert logic.enrollment(user.id) is None


def test_layout_and_dialog(student, monkeypatch, tmp_path):
    from pathlib import Path
    from urllib.parse import urlsplit
    import os
    pw = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(type(student[0]), 'is_admin', property(lambda _: False))
    uid, client = student[0].id, student[1]
    root = Path(__file__).resolve().parents[1] / 'static'
    day = services.today_in_user_tz()
    first = page(client)
    for n in (0, 1):
        move_day(monkeypatch, day + timedelta(days=n))
        page(client)
        for t in logic.history(uid):
            if t.user_answer is None:
                send(client, 'answer', item=t.id, answer=t.correct_answer)
    move_day(monkeypatch, day + timedelta(days=7))
    offer = page(client)

    def serve(route):
        path = urlsplit(route.request.url).path
        if path in ('/daily_tasks/', '/offer'):
            return route.fulfill(content_type='text/html; charset=utf-8',
                                 body=first if path.endswith('/') else offer)
        if path.startswith('/static/') and path.endswith(('.js', '.css')):
            f = (root / path[8:]).resolve()
            if f.is_relative_to(root) and f.is_file():
                mime = 'text/css' if path.endswith('.css') else 'application/javascript'
                return route.fulfill(body=f.read_bytes(), content_type=mime)
        return route.abort()

    with pw.sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip('No local Chromium')
        browser = driver.chromium.launch(headless=True)
        try:
            for path in ('daily_tasks/', 'offer'):
                tab = browser.new_page(service_workers='block')
                tab.set_default_timeout(10000)
                tab.route('**/*', serve)
                tab.goto('https://formyla.invalid/' + path, wait_until='domcontentloaded')
                assert tab.locator('html').get_attribute('data-theme') == 'dark'
                if path == 'daily_tasks/':
                    for theme in ('light', 'dark'):
                        tab.locator(f'.dt-theme [data-theme-set="{theme}"]').click()
                        assert tab.locator('html').get_attribute('data-theme') == theme
                        assert tab.evaluate("localStorage.getItem('formyla_theme')") == theme
                for width in (320, 1280):
                    tab.set_viewport_size({'width': width, 'height': 740})
                    assert tab.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    if path == 'offer':
                        pw.expect(tab.locator('dialog[open]')).to_be_in_viewport()
                        tab.keyboard.press('Escape')
                        tab.locator('#ls-show').click()
                        pw.expect(tab.locator('dialog button').last).to_be_in_viewport()
                    else:
                        pw.expect(tab.locator('.ls-answer button')).to_be_in_viewport()
                    button = tab.locator('dialog .ls-btn' if path == 'offer' else '.ls-answer button')
                    assert button.evaluate("el => getComputedStyle(el).color") == 'rgb(255, 255, 255)'
                    if os.getenv('LOGIC_PREVIEW'):
                        tab.wait_for_timeout(500)
                        tab.screenshot(path=str(Path(os.environ['LOGIC_PREVIEW']) /
                                                f'dark-{path.strip("/")}-{width}.png'))
        finally:
            browser.close()
