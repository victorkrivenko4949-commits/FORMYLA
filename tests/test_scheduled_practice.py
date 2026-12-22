"""Attendance, archived days and diagnostics share a single topic cursor."""
from datetime import datetime, timedelta, timezone
import json

import pytest


@pytest.fixture
def course(app, monkeypatch):
    from curator import monthly_cycle as cycle
    from services import daily_task_rotation as rotation
    from services.daily_olympiad import configure_daily_focus
    from models import User, db, OlympiadPrep
    from models_curator import CuratorState

    class Clock(datetime):
        instant = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(cycle, 'datetime', Clock)
    monkeypatch.setattr(rotation, 'datetime', Clock)
    def today():
        return (Clock.instant + timedelta(hours=3)).date()
    monkeypatch.setattr('daily_tasks.services.today_in_user_tz', today)
    monkeypatch.setattr('daily_tasks.routes.today_in_user_tz', today)
    monkeypatch.setattr(User, 'is_admin', property(lambda self: False))
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    monkeypatch.delenv('PROBNIK_IN_ROTATION', raising=False)
    student = User(email='practice-schedule@example.test', nickname='calendar')
    db.session.add(student)
    db.session.flush()
    uid = student.id
    db.session.add(CuratorState(user_id=uid, grade=9, prep_state={'intake': {'completed': True}}))
    db.session.add(OlympiadPrep(slug='kurchatov', name='Курчатов', short_name='Курчатов',
                                grades=json.dumps([9, 10])))
    db.session.commit()
    assert configure_daily_focus(uid, 'kurchatov')['applied']
    return uid, Clock


@pytest.mark.parametrize('days,span', [([0,2,4], 31), ([0], 64), (list(range(7)), 31)])
def test_real_schedule_covers_the_entire_window(course, days, span):
    from curator import monthly_cycle as cycle, session_plan as plan
    from services.schedule_days import save_user_days
    from services.daily_task_rotation import pick_daily_set
    from services.theme_registry import theme_title

    uid, clock = course
    assert save_user_days(uid, days, 'free')
    topics = cycle.get_cycle_info(uid)['themes']
    assert len(topics) == 7
    visits, methods = [], []
    for day in range(span):
        lesson = plan.current_lesson(uid)
        if day % 7 not in days:
            assert lesson is None
        elif lesson['lesson_type'] == 'method':
            methods.append(day + 1)
        else:
            ci = cycle.get_cycle_info(uid)
            topic = topics[len(visits) % 7]
            assert lesson['theme'] == ci['current_theme'] == topic
            assert ci['blocked'] == (len(visits) < 7)
            if ci['blocked']:
                assert pick_daily_set(uid)['theme_id'] == topic
                cycle.advance_day(uid)
            tasks = pick_daily_set(uid)['tasks']
            assert len(tasks) == (5 if len(visits) < 7 else 10)
            assert {t['topic'] for t in tasks} == {theme_title(topic)}
            assert pick_daily_set(uid)['tasks'] == tasks
            assert cycle.get_cycle_info(uid)['current_theme'] == topic
            visits.append(topic)
            if len(days) == 1 and len(visits) == 7:
                break
        clock.instant += timedelta(days=1)
    assert methods and visits[:7] == topics
    if len(days) == 7:
        assert methods == [8, 14, 20, 26]
    if len(days) == 1:
        assert day >= 31
        clock.instant += timedelta(days=1)
        assert cycle.get_cycle_info(uid)['day_index'] == 1


def test_absences_and_debt_never_skip_pending_probe(course):
    from curator import monthly_cycle as cycle, session_plan as plan
    from services.daily_task_rotation import pick_daily_set
    from services.schedule_days import save_user_days
    from daily_tasks.models import DailyTaskSet
    from models import db

    uid, clock = course
    themes = cycle.get_cycle_info(uid)['themes']
    assert plan.current_lesson(uid)['theme'] == themes[0]
    cycle.advance_day(uid)
    pick_daily_set(uid)
    db.session.add(DailyTaskSet(user_id=uid, target_date=clock.instant.date()+timedelta(days=1),
                                triggered_by='debt', status='ready'))
    db.session.commit()
    clock.instant += timedelta(days=3)
    assert plan.current_lesson(uid)['theme'] == themes[1]
    assert save_user_days(uid, [0,2,4], 'free')
    clock.instant += timedelta(days=1)
    assert plan.current_lesson(uid)['theme'] == themes[1]
    assert pick_daily_set(uid)['theme_id'] == themes[1]
    cycle.advance_day(uid)
    assert cycle.get_cycle_info(uid)['current_theme'] == themes[1]
    assert len(pick_daily_set(uid)['tasks']) == 5


@pytest.mark.parametrize("remaining", [1, 6, 7])
def test_late_goal_starts_at_first_topic_and_waits_for_practice(course, remaining):
    from curator import monthly_cycle as cycle
    from models import OlympiadPrep, db
    from services.daily_olympiad import configure_daily_focus
    from services.daily_task_rotation import pick_daily_set

    uid, clock = course
    db.session.add(OlympiadPrep(slug="rosatom", name="Росатом", short_name="Росатом",
                                grades="[9, 10]"))
    db.session.commit()
    clock.instant += timedelta(days=cycle.MONTH_DAYS - remaining)
    cycle.advance_day(uid)
    assert configure_daily_focus(uid, "rosatom")["applied"]
    expected = cycle._olympiad_cycle_themes(uid, 9, set())[0]
    for theme in expected:
        info = cycle.get_cycle_info(uid)
        assert info["current_theme"] == theme
        if info["blocked"]:
            cycle.advance_day(uid)
        assert pick_daily_set(uid)["tasks"]
        clock.instant += timedelta(days=3)
    # With fewer than seven days left the new plan got a full new month.
    assert cycle.get_cycle_info(uid)["day_index"] == (22 if remaining < 7 else 1)


@pytest.mark.parametrize("kind", ["rest_day", "method_day", "probnik_assignment"])
def test_direct_links_respect_the_lesson(course, client, monkeypatch, kind):
    from app import api_daily_task
    from curator import monthly_cycle, session_plan
    from daily_tasks.models import DailyTaskSet
    from services.schedule_days import save_user_days

    uid, clock = course
    client.application.add_url_rule('/api/daily-task', view_func=api_daily_task)
    if kind == "rest_day":
        assert save_user_days(uid, [1, 3], "free")
    elif kind == "method_day":
        monkeypatch.setattr(session_plan, "is_method_day", lambda user: True)
    else:
        monkeypatch.setattr("services.probnik_assign.for_date", lambda *args: {"code": "assigned"})
    topic = monthly_cycle.get_cycle_info(uid)["current_theme"]
    with client.session_transaction() as session:
        session["_user_id"] = str(uid)
        session["_fresh"] = True
    for path in ("/api/daily-task?regenerate=1", "/prep/probe?format=json"):
        response = client.get(path)
        assert response.status_code == 200
        data = response.get_json()
        assert data["status"] == kind and data["redirect"] == "/daily_tasks/"
        assert not data.get("tasks")
    assert not DailyTaskSet.query.filter_by(user_id=uid).count()
    clock.instant += timedelta(days=1)
    assert monthly_cycle.get_cycle_info(uid)["current_theme"] == topic


def test_day_rolls_over_at_moscow_midnight(course):
    from curator import monthly_cycle, session_plan
    from services.daily_task_rotation import pick_daily_set
    uid, clock = course
    clock.instant = clock.instant.replace(hour=20, minute=59, second=59)
    themes = monthly_cycle.get_cycle_info(uid)['themes']
    assert session_plan.current_lesson(uid)['theme'] == themes[0]
    monthly_cycle.advance_day(uid)
    pick_daily_set(uid)
    clock.instant += timedelta(seconds=1)
    assert session_plan.current_lesson(uid)['theme'] == themes[1]
    assert pick_daily_set(uid)['theme_id'] == themes[1]


def test_mock_and_debt_use_the_same_day_as_practice(course):
    from curator import session_plan as plan
    from services import probnik_daily, daily_debt
    from models import db
    from sqlalchemy import text

    uid, clock = course
    clock.instant = clock.instant.replace(hour=20, minute=59, second=59)
    assert plan.scheduled_alternative(uid, create_lesson=False) is None
    plan.ensure_tables()
    db.session.execute(text(
        "INSERT INTO curator_lessons (user_id, seq, lesson_type, probnik_code, assigned_date) "
        "VALUES (:uid, 1, 'probnik', 'fixture-paper', :day)"
    ), {"uid":uid, "day":clock.instant.date()})
    db.session.commit()
    assert plan.scheduled_alternative(uid, create_lesson=False) == "probnik"
    assert probnik_daily._current_probnik_lesson(uid)["probnik_code"] == "fixture-paper"
    assert daily_debt._today() == clock.instant.date()
    clock.instant += timedelta(seconds=1)
    assert daily_debt._today() == clock.instant.date() + timedelta(days=1)
    assert plan.scheduled_alternative(uid, create_lesson=False) is None
    assert probnik_daily._current_probnik_lesson(uid) is None


@pytest.mark.parametrize('goal,remaining,expected,stage', [
    ('win', 35, [2,2,2,3,3], 'final'),
    ('win', 10, [2,2,2,2,3], 'final'),
    ('diploma', 16, [2,2,2,2,3], 'final'),
    ('win', 2, [2,2,2,1,1], 'final'),
    ('final', 20, [2,2,2,2,2], 'qualifying'),
    ('score', 45, [2,2,2,2,1], None),
])
def test_student_sees_why_and_keeps_same_set_when_goal_changes(
        course, client, goal, remaining, expected, stage):
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models_curator import CuratorState
    from models import db
    from services.curator_goals import save_personal_goal
    from services.daily_olympiad import daily_context
    from services.practice_strategy import deadline_context
    from services.daily_task_rotation import pick_daily_set

    uid, clock = course
    state = CuratorState.query.filter_by(user_id=uid).one()
    topic = monthly_cycle.get_cycle_info(uid)['current_theme']
    state.level_by_theme = json.dumps({topic: {'mu': 2.0}})
    db.session.commit()
    save_personal_goal(uid, goal, deadline=(clock.instant.date()+timedelta(days=remaining)).isoformat(),
                       scope=deadline_context(uid)['scope'])
    db.session.commit()
    with client.session_transaction() as session:
        session['_user_id'] = str(uid)
        session['_fresh'] = True
        session['_csrf_token'] = 'personal-test-form'

    def page():
        response = client.get('/daily_tasks/')
        assert response.status_code == 200
        return response.get_data(as_text=True)

    before = page()
    assert 'Почему эта тема' in before and '6 из 61' in before
    assert f'Дней до цели — {remaining}' in before
    assert 'data-ticket="' not in before
    monthly_cycle.advance_day(uid)
    first = page()
    assert 'Уровень тренировки 2 из 4' in first
    assert 'data-ticket="' in first
    assert ('Пора потренироваться на время' in first) == (remaining == 10)
    context = daily_context(uid)
    assert context.get('preferred_round') == stage
    assert context['strategy']['goal'] == goal
    assert context['strategy']['days_left'] == remaining
    issued = DailyTaskSet.query.filter_by(user_id=uid).one()
    rows = DailyTaskItem.query.filter_by(daily_set_id=issued.id).order_by(DailyTaskItem.position).all()
    assert [row.difficulty_level for row in rows] == expected
    assert len({row.task_text for row in rows}) == 5
    assert all(row.correct_answer and row.solution for row in rows)
    assert len({row.topic for row in rows}) == 1
    original = pick_daily_set(uid)['tasks']
    assert all('correct_answer' not in task for task in original)
    save_personal_goal(uid, '')
    db.session.commit()
    assert 'Сегодняшние задачи сохранены' in page()
    assert daily_context(uid)['strategy']['goal'] == goal
    assert pick_daily_set(uid)['tasks'] == original
    clock.instant += timedelta(days=1)
    monthly_cycle.advance_day(uid)
    assert pick_daily_set(uid)['tasks']
    assert 'strategy' not in daily_context(uid)


def test_overnight_probe_pauses_on_rest_day_and_resumes_with_real_bank(course, client, monkeypatch):
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from routes import prep
    from services.schedule_days import save_user_days

    uid, clock = course
    assert save_user_days(uid, [0, 2, 4], "free")
    calls = []

    def grade(task, *args, **kwargs):
        calls.append(task.id)
        return True, {"verdict": "correct"}

    monkeypatch.setattr(prep, "_evaluate_solution", grade)
    monkeypatch.setattr("services.insight_queue.enqueue_screen", lambda **kwargs: None)
    monkeypatch.setattr("services.kimi_review.review_solution", lambda **kwargs: None)
    with client.session_transaction() as session:
        session["_user_id"] = str(uid)
        session["_fresh"] = True
    def question():
        return client.get("/prep/probe?format=json").get_json()

    def answer(task, path="/prep/answer"):
        solution = "Оцениваю выражение и проверяю, при каких условиях достигается равенство."
        return client.post(path, json=dict(task_id=task["id"], answer="1", solution_method="text",
                                          solution=solution, solution_text=solution))

    themes = monthly_cycle.get_cycle_info(uid)["themes"]
    first = question()
    assert first["theme_id"] == themes[0] == "G9_T07"
    assert answer(first["task"]).status_code == 200
    second = question()["task"]
    clock.instant += timedelta(days=1)
    assert question()["status"] == "rest_day"
    for path in ("/prep/answer", "/prep/probe/submit"):
        assert answer(second, path).status_code == 409
    assert len(calls) == 1
    clock.instant += timedelta(days=1)
    assert question()["task"]["id"] == second["id"]
    for index in range(1, 5):
        step = question()
        assert step["current_index"] == index
        assert answer(step["task"]).status_code == 200
    assert len(calls) == 5
    assert client.get("/daily_tasks/").status_code == 200
    today = clock.instant.date()
    issued = DailyTaskSet.query.filter_by(user_id=uid, target_date=today).one()
    assert issued.triggered_by == "formyla_bank"
    # Monday's unfinished lesson can produce a separate, backdated debt.
    # Tuesday was a rest day. Neither can replace or advance Wednesday.
    for past in DailyTaskSet.query.filter_by(user_id=uid).filter(DailyTaskSet.id != issued.id):
        assert past.target_date == today - timedelta(days=2)
        assert past.triggered_by == "debt_skipped"
    assert DailyTaskItem.query.filter_by(daily_set_id=issued.id).count() == 5
    clock.instant += timedelta(days=2)
    assert question()["theme_id"] == themes[1]


def test_mix_never_borrows_a_repeat_or_wrong_level(monkeypatch):
    from services.practice_mix import adapt_practice
    original = [{'task_text': 'A'}, {'task_text': 'B'}, {'task_text': 'C'}]
    monkeypatch.setattr('daily_tasks.formyla_bank.get_tasks', lambda *a, **k: [
        {'task_text': '$A$', 'level': 3}, {'task_text': 'old', 'level': 3},
        {'task_text': 'fresh', 'level': 4}])
    assert adapt_practice(original, {'challenge_count': 2}, grade=9, topic='G9_T07', level=2,
                          user_id=1, olympiad_slug='kurchatov', exclude_texts={'old'}, day_seed=1) == original


def test_coach_uses_saved_set_when_student_changes_days_and_goal(course, monkeypatch):
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import db
    from services.curator_chat import _context_block, _enforce_plan, _offline_reply, build_context
    from services.curator_goals import save_personal_goal
    from services.daily_task_rotation import pick_daily_set
    from services.schedule_days import save_user_days

    uid, clock = course
    assert save_user_days(uid, [0, 2, 4], "free")
    assert build_context(uid)["day_kind"] == "probe"
    monthly_cycle.advance_day(uid)
    prompt = _context_block(build_context(uid))
    assert "Сначала тест" not in prompt
    save_personal_goal(uid, "win")
    db.session.commit()
    initial = pick_daily_set(uid)
    assert len(initial["tasks"]) == 5
    assert not pick_daily_set(uid)["stale_context"]
    lesson = DailyTaskSet.query.filter_by(user_id=uid).one()
    items = DailyTaskItem.query.filter_by(daily_set_id=lesson.id).order_by(DailyTaskItem.position).all()
    items[0].user_answer = "private answer"
    items[0].answered_at = clock.instant.replace(tzinfo=None)
    items[0].is_correct = False
    db.session.commit()
    assert save_user_days(uid, [1, 3], "free")
    save_personal_goal(uid, "score")
    db.session.commit()
    ctx = build_context(uid)
    prompt = _context_block(ctx)
    assert ctx["day_kind"] == "practice" and ctx["daily_count"] == 5
    assert ctx["daily_remaining"] == 4
    assert "Осталось — 4" in _offline_reply(uid)["content"]
    monkeypatch.setattr("services.curator_chat._call_deepseek", lambda *a, **k: "Реши ещё 5 задач.")
    assert "5 задач" not in _enforce_plan([], "Реши 5 задач.", ctx)
    assert _enforce_plan([], "Реши 4 задачи.", ctx) == "Реши 4 задачи."
    assert "Осталось — 4" in prompt and "открытой тренировки" in prompt
    assert "со следующей выдачи" in prompt
    assert "выходной" not in prompt and "упражнения на закрепление" not in prompt
    assert "private answer" not in prompt and items[0].task_text not in prompt
    assert pick_daily_set(uid)["stale_context"]
    for row in items[1:]:
        row.user_answer = "1"
        row.answered_at = clock.instant.replace(tzinfo=None)
        row.is_correct = False
    db.session.commit()
    ctx = build_context(uid)
    assert ctx["day_kind"] == "done" and ctx["daily_count"] == 0
    assert "практика завершена" in _offline_reply(uid)["content"]
    prompt = _context_block(ctx)
    assert "практика завершена" in prompt and "сейчас занятие" not in prompt
    assert "задач дня сегодня" not in prompt


def test_coach_counts_direct_bank_answers_and_excludes_mock_questions(course):
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskSet
    from daily_tasks.services import today_in_user_tz
    from models import BankIssue, DailyTaskBank, db
    from services.curator_chat import _context_block, _offline_reply, build_context
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    uid, clock = course
    theme = monthly_cycle.get_cycle_info(uid)['current_theme']
    issues = []
    for i, subtopic in enumerate((theme, theme, PROBNIK_BANK_PREFIX + 'mock')):
        task = DailyTaskBank(subtopic=subtopic, section='algebra', level=2,
                             statement=f'Private statement {i}', answer='4', solution='2+2')
        db.session.add(task)
        db.session.flush()
        issue = BankIssue(user_id=uid, task_id=task.id, issued_date=today_in_user_tz(),
                          subtopic=subtopic, level=2)
        db.session.add(issue)
        issues.append(issue)
    issues[0].user_answer = 'Private attempt'
    db.session.commit()
    ctx = build_context(uid)
    assert ctx['day_kind'] == 'practice' and ctx['daily_count'] == 2
    assert ctx['daily_remaining'] == 1
    assert 'Private' not in _context_block(ctx)
    assert 'Осталось — 1' in _offline_reply(uid)['content']
    issues[1].user_answer = '4'
    db.session.commit()
    assert build_context(uid)['day_kind'] == 'done'
    assert DailyTaskSet.query.filter_by(user_id=uid).count() == 0


def test_coach_does_not_assign_tasks_on_a_rest_or_method_day(course, monkeypatch):
    from types import SimpleNamespace
    from services.curator_chat import _context_block, _offline_reply, build_context
    from services.curator_goals import save_personal_goal
    from services.schedule_days import save_user_days
    from models import db
    from daily_tasks.models import DailyTaskSet
    from curator import session_plan as plan

    uid, clock = course
    save_personal_goal(uid, "win")
    db.session.commit()
    assert save_user_days(uid, [0, 2, 4], "free")
    plan.current_lesson(uid)
    clock.instant += timedelta(days=1)
    ctx = build_context(uid)
    prompt = _context_block(ctx)
    assert ctx["day_kind"] == "rest" and ctx["daily_count"] == 0
    assert "Сегодня выходной" in prompt and "сейчас занятие" not in prompt
    assert "двух задач повышенной сложности" not in prompt and "задач дня сегодня" not in prompt
    assert "выходной" in _offline_reply(uid)["content"]
    with monkeypatch.context() as m:
        paper = SimpleNamespace(status="assigned")
        m.setattr("services.probnik_assign.for_date", lambda *args: paper)
        ctx = build_context(uid)
        assert ctx["day_kind"] == "mock" and "выходной" not in _context_block(ctx)
        paper.status = "grading"
        assert "на проверку" in build_context(uid)["day_description"]
        paper.status = "reviewed"
        assert build_context(uid)["day_kind"] == "done"
    clock.instant += timedelta(days=6)
    ctx = build_context(uid)
    prompt = _context_block(ctx)
    assert ctx["day_kind"] == "method"
    assert "изучение метода" in prompt and "задач дня сегодня" not in prompt
    assert "ближайший пробник" not in prompt and "тема задач дня сегодня" not in prompt
    assert "день метода" in _offline_reply(uid)["content"]
    assert not DailyTaskSet.query.filter_by(user_id=uid, target_date=clock.instant.date()).count()


def test_daily_reason_and_real_progress_on_mobile_and_desktop(course, client):
    from pathlib import Path
    from urllib.parse import urlsplit
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import db
    from routes.stats_nav import install_stats_nav
    from services.curator_goals import save_personal_goal
    from services.daily_task_rotation import pick_daily_set

    pw = pytest.importorskip("playwright.sync_api")
    uid, clock = course
    install_stats_nav(client.application)
    with client.session_transaction() as session:
        session["_user_id"] = str(uid)
        session["_fresh"] = True
    save_personal_goal(uid, "win")
    db.session.commit()
    monthly_cycle.advance_day(uid)
    assert pick_daily_set(uid)["tasks"]
    lesson = DailyTaskSet.query.filter_by(user_id=uid).one()
    first = DailyTaskItem.query.filter_by(daily_set_id=lesson.id, position=1).one()
    first.user_answer = "1"
    first.is_correct = False
    first.answered_at = clock.instant.replace(tzinfo=None)
    db.session.commit()
    static = Path(__file__).resolve().parents[1] / "static"

    def serve(route):
        path = urlsplit(route.request.url).path
        if path in ("/daily_tasks/", "/api/stats/theme-eval"):
            result = client.get(path)
            return route.fulfill(status=result.status_code, content_type=result.content_type,
                                 body=result.data)
        if path.startswith("/static/") and path.endswith((".css", ".js")):
            asset = (static / path.removeprefix("/static/")).resolve()
            if asset.is_relative_to(static) and asset.is_file():
                mime = "text/css" if path.endswith(".css") else "application/javascript"
                return route.fulfill(content_type=mime, body=asset.read_bytes())
        return route.abort()

    with pw.sync_playwright() as driver:
        exe = next((p for p in (driver.chromium.executable_path,
                    "C:/Program Files/Google/Chrome/Application/chrome.exe",
                    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists()), None)
        if not exe:
            pytest.skip("No local Chromium")
        browser = driver.chromium.launch(headless=True, executable_path=exe)
        try:
            page = browser.new_page(viewport={"width": 320, "height": 740})
            page.set_default_timeout(5000)
            page.route("**/*", serve)
            page.goto("https://formyla.invalid/daily_tasks/")
            assert "Победить в олимпиаде" in page.locator(".dt-why").inner_text()
            progress = page.locator("#dt-lesson-progress")
            total = DailyTaskItem.query.filter_by(daily_set_id=lesson.id).count()
            assert progress.get_attribute("max") == str(total)
            assert progress.get_attribute("value") == "1"
            assert page.locator("#dt-progress-summary").inner_text() == f"1/{total}"
            assert "Верно 0" in page.locator("#dt-correct-count").inner_text()
            assert page.locator("#dt-archive-note").is_visible()
            pw.expect(page.locator("#dt-next")).to_be_in_viewport()
            page.locator("#dt-why-detail summary").click()
            page.locator("#dt-theme-progress").filter(has_text="9 задач").wait_for()
            assert "6 из 61" in page.locator("#dt-why-detail").inner_text()
            assert page.locator("#dt-archive-example").is_hidden()
            for width in (320, 1280):
                page.set_viewport_size({"width":width, "height":740})
                box = page.locator(".dt-why").bounding_box()
                assert 0 <= box["x"] < box["x"] + box["width"] <= width
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for anchor in ("dt-focus-choice", "dt-practice-papers"):
                page.goto(f"https://formyla.invalid/daily_tasks/#{anchor}")
                pw.expect(page.locator(f"#{anchor} > summary")).to_be_focused()
                pw.expect(page.locator(f"#{anchor}[open] > summary")).to_be_in_viewport()
            for item in DailyTaskItem.query.filter_by(daily_set_id=lesson.id):
                item.user_answer = "1"
                item.is_correct = True
                item.answered_at = clock.instant.replace(tzinfo=None)
            db.session.commit()
            page.reload()
            assert progress.get_attribute("value") == str(total)
            assert page.locator("#dt-archive-note").is_hidden()
            assert page.locator("#dt-archive-example").is_visible()
            assert page.locator("#dt-next").get_attribute("data-daily-action") == "archive"
        finally:
            browser.close()
