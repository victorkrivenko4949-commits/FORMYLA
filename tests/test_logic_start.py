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


@pytest.mark.parametrize('second_answer', ['2', '5'])
def test_open_cups_card_uses_new_wording_without_resetting_attempts(student, second_answer):
    user, client = student
    page(client)
    item = logic.history(user.id)[0]
    cups = next(p for p in BANK if p.key == 'cups')
    old = 'В ряд стоят 3 полных стакана, затем 3 пустых. Стаканы не двигай.'
    item.reason, item.difficulty_level, item.correct_answer = cups.key, cups.level, '2'
    item.task_text, item.hints, item.solution = old, '["Старая подсказка"]', 'Старое решение'
    db.session.commit()
    before = page(client)
    assert cups.text in before and cups.hint in before and old not in before
    assert before.count('class="ls-glasses"') == 1 and cups.solution not in before
    assert item.task_text == old  # Opening the page does not change the saved assignment.
    send(client, 'answer', item=item.id, answer='5')
    retry = page(client)
    assert cups.hint in retry and 'Попробуй ещё раз' in retry and cups.solution not in retry
    assert retry.count('class="ls-glasses"') == 1
    response = send(client, 'answer', item=item.id, answer=second_answer, retry=1)
    result = client.get(response.location).get_data(as_text=True)
    assert result.count('class="ls-glasses"') == 2 and cups.solution in result
    assert item.task_text == cups.text and item.solution == cups.solution
    assert item.is_correct == (second_answer == '2')
    send(client, 'answer', item=item.id, answer='2', retry=1)
    assert item.user_answer == second_answer
    assert user.experience_points == (5 if second_answer == '2' else 0)


def test_saved_variant_and_completed_work_keep_their_own_text(student):
    user, client = student
    page(client)
    item = logic.history(user.id)[0]
    item.reason, item.difficulty_level, item.correct_answer = 'cups', 2, '5'
    item.task_text = 'В какой стакан налили воду?'
    db.session.commit()
    body = page(client)
    assert item.task_text in body and 'class="ls-glasses"' not in body
    item.correct_answer = item.user_answer = '2'
    item.task_text = 'Уже решённая задача'
    item.status, item.is_correct = 'answered', True
    db.session.commit()
    body = client.get(f'/daily_tasks/?task={item.id}').get_data(as_text=True)
    assert item.task_text in body and 'class="ls-glasses"' not in body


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


def test_intro_counts_only_one_server_confirmed_solve(student, monkeypatch):
    from services import funnel

    monkeypatch.setattr(funnel, 'ENABLED', True)
    monkeypatch.setattr(funnel, '_tables_ready', False)
    funnel.ensure_tables()
    user, client = student

    def solves():
        return db.session.execute(db.text(
            "SELECT COUNT(*) FROM funnel_events WHERE user_id=:uid AND event='first_task_solved'"
        ), {'uid': user.id}).scalar()

    assert 'data-practice-start="first"' in page(client)
    first, second, third = logic.history(user.id)
    wrong = str(int(first.correct_answer) + 1)
    send(client, 'answer', item=first.id, answer=wrong)
    assert 'data-practice-start' not in page(client)
    send(client, 'answer', item=first.id, answer=wrong, retry=1)
    assert solves() == 0
    send(client, 'answer', item=second.id, answer=str(int(second.correct_answer) + 1))
    assert solves() == 0
    send(client, 'answer', item=second.id, answer=second.correct_answer, retry=1)
    assert solves() == 1
    send(client, 'answer', item=second.id, answer=second.correct_answer, retry=1)
    send(client, 'answer', item=third.id, answer=third.correct_answer)
    assert solves() == 1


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


def test_finish_is_visible_on_the_answer_and_uses_the_next_chosen_day(student, monkeypatch):
    user, client = student
    today = services.today_in_user_tz()
    monkeypatch.setattr(session_plan, '_chosen_days', lambda *_: [today.weekday()])
    assert 'Занятие завершено' not in page(client)
    main = logic.history(user.id)
    first = main[0]
    send(client, 'answer', item=first.id, answer='999999')
    retry = page(client)
    assert 'Попробуй ещё раз' in retry and first.solution not in retry
    assert 'Бонус посложнее' not in retry
    for row in main:
        response = send(client, 'answer', item=row.id, answer=row.correct_answer,
                        retry=int(row.id == first.id))
    html = client.get(response.location).get_data(as_text=True)
    next_day = today + timedelta(days=7)
    assert 'Занятие завершено' in html and 'Верно 3 из 3' in html
    assert f'{next_day.day} {session_plan.MONTH_GENITIVE[next_day.month-1]}' in html
    assert 'К итогам' not in html and 'Завершить занятие' not in html
    assert 'data-logic-review' in html
    # The next date is a preview, not a second issued lesson.
    assert logic.today_set(user.id, next_day) is None


def test_harder_never_repeats_the_highest_difficulty_or_changes_the_goal(student):
    user, client = student
    page(client)
    core = logic.history(user.id)
    for task in core:
        send(client, 'answer', item=task.id, answer=task.correct_answer)
    highest = max(t.difficulty_level for t in core)
    while highest < 3:
        before = logic.history(user.id)
        assert 'value="harder"' in page(client)
        send(client, 'harder', set=core[0].daily_set_id, count=len(before))
        bonus = logic.history(user.id)[-1]
        assert bonus.slot_kind == logic.EXTRA and bonus.difficulty_level > highest
        highest = bonus.difficulty_level
        send(client, 'answer', item=bonus.id, answer=bonus.correct_answer)
    size = len(logic.history(user.id))
    html = page(client)
    assert 'value="harder"' not in html and 'value="extra"' in html
    assert 'Верно 3 из 3' in html
    send(client, 'harder', set=core[0].daily_set_id, count=size)
    assert len(logic.history(user.id)) == size


@pytest.mark.parametrize('corrected', [False, True])
def test_optional_repeat_after_error_keeps_core_and_uses_new_story(student, monkeypatch, corrected):
    user, client = student
    with monkeypatch.context() as m:
        m.setattr(logic, 'BANK', tuple(p for p in BANK if p.key in ('stairs', 'cake', 'brothers')))
        page(client)
    first, *rest = logic.history(user.id)
    assert first.reason == 'stairs'
    send(client, 'answer', item=first.id, answer='48')
    send(client, 'answer', item=first.id, answer='36' if corrected else '24', retry=1)
    for row in rest:
        send(client, 'answer', item=row.id, answer=row.correct_answer)
    day = services.today_in_user_tz()
    score = logic.view(user.id, day, first.daily_set, None)['stats']
    for _ in range(2):  # delayed duplicate click
        send(client, 'extra', set=first.daily_set_id, count=3)
    rows = logic.history(user.id)
    assert len(rows) == 4 and rows[-1].slot_kind == logic.EXTRA
    assert rows[-1].reason == 'lantern' and rows[-1].difficulty_level == first.difficulty_level
    send(client, 'answer', item=rows[-1].id, answer=rows[-1].correct_answer)
    assert logic.view(user.id, day, first.daily_set, None)['stats'] == score


def test_related_bonus_respects_grade_history_and_first_try_success():
    from types import SimpleNamespace
    task = SimpleNamespace(id=1, position=1, reason='hands', is_correct=False, difficulty_level=2)
    assert logic._related_bonus(5, [task], {'hands'}, set()) is None  # net is for grade 7+
    assert logic._related_bonus(7, [task], {'hands', 'net'}, set()) is None
    assert logic._related_bonus(7, [task], {'hands'}, set()).key == 'net'
    task.is_correct = True
    assert logic._related_bonus(7, [task], {'hands'}, set()) is None
    task2 = SimpleNamespace(id=2, position=2, reason='cuts', is_correct=False, difficulty_level=1)
    assert logic._related_bonus(7, [task, task2], {'hands', 'cuts'}, {1}).key == 'chocolate'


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


@pytest.mark.parametrize("field,value", [
    ("class_level", None), ("difficulty_level", None),
    ("hints", None), ("hints", "[]"), ("hints", "legacy hint"),
])
def test_incomplete_saved_lesson_remains_answerable(student, field, value):
    """Missing optional metadata must not block an already issued lesson."""
    user, client = student
    page(client)
    uid = user.id
    rows = logic.history(uid)
    first = rows[0]
    before = [(t.id, t.task_text, t.correct_answer) for t in rows]
    setattr(first.daily_set if field == 'class_level' else first, field, value)
    db.session.commit()
    body = page(client)
    assert 'Введи число' in body and first.task_text in body
    if field != 'hints':
        assert 'value="harder"' not in body
        send(client, 'harder', set=first.daily_set_id, count=3)
        assert len(logic.history(uid)) == 3
    send(client, 'answer', item=first.id, answer='999999')
    assert 'Попробуй ещё раз' in page(client)
    send(client, 'answer', item=first.id, answer=first.correct_answer, retry=1)
    send(client, 'answer', item=first.id, answer=first.correct_answer, retry=1)
    assert user.experience_points == 5
    assert [(t.id, t.task_text, t.correct_answer) for t in logic.history(uid)] == before
