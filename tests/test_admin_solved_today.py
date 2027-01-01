"""Real outcome tables, synthetic users. Never query a live account."""
from datetime import datetime, timedelta

import pytest
from flask import Flask, jsonify

from daily_tasks.models import DailyTaskItem, DailyTaskSet
from models import BankIssue, DailyTaskBank, TestResult as Practice, User, VerifiedProblemCheck, db
from models_insights import Insight, InsightPracticeTask
from models_olympiad import Probnik, OlympiadTask, TaskAttempt
from models_probnik_assign import ProbnikAssignment, ProbnikAssignmentAnswer
from routes import admin_stats
from services import funnel
from services.admin_solved_today import solved_today
from services.solved_stats import task_counts_by_user


@pytest.fixture
def overview(app, monkeypatch):
    monkeypatch.setattr(funnel, "ENABLED", True)
    monkeypatch.setattr(funnel, "_tables_ready", False)
    funnel.ensure_tables()
    if admin_stats.admin_stats_bp.name not in app.blueprints:
        app.register_blueprint(admin_stats.admin_stats_bp)
    return app


def sample(uid, start):
    """Two people, repeated and wrong answers, two exercise formats and a swapped mock."""
    second = User(email="second@example.invalid", nickname="Second")
    daily = DailyTaskSet(user_id=uid, target_date=start.date(), status="ready")
    book = Probnik(code="overview-fixture", type="topic", number=1, title="Проверка")
    issue = DailyTaskBank(statement="Сумма", subtopic="A", level=1, section="algebra")
    old_paper = DailyTaskBank(statement="Пример", subtopic="probnik:past", level=1, section="algebra")
    db.session.add_all([second, daily, book, issue, old_paper])
    db.session.flush()
    olymp = OlympiadTask(probnik_id=book.id, number="1", method_primary="M1",
                         condition_md="Текст", idea_md="Идея", solution_md="Решение")
    insight = Insight(user_id=second.id, title="Ошибка", title_normalized="ошибка", type="logic")
    paper = ProbnikAssignment(user_id=second.id, assigned_date=start.date(), variant_key="current",
                              olympiad_slug="mmo", title="ММО", tasks_json="[]",
                              status="reviewed", graded_at=start)
    db.session.add_all([olymp, insight, paper])
    db.session.flush()
    db.session.add_all([
        DailyTaskItem(daily_set_id=daily.id, position=1, task_text="ok", answered_at=start, is_correct=True),
        DailyTaskItem(daily_set_id=daily.id, position=2, task_text="no", answered_at=start, is_correct=False),
        BankIssue(task_id=issue.id, user_id=uid, issued_date=start.date(), level=1, subtopic="A",
                  answered_at=start, is_correct=True),
        BankIssue(task_id=old_paper.id, user_id=uid, issued_date=start.date(), level=1,
                  subtopic="probnik:past", answered_at=start, is_correct=True),
        InsightPracticeTask(insight_id=insight.id, statement="Пример", is_correct=False, solved_at=start),
        TaskAttempt(user_id=second.id, task_id=olymp.id, status="solved", finished_at=start),
        VerifiedProblemCheck(user_id=uid, problem_id="123", solved_at=start, is_correct=True),
        *[Practice(user_id=uid, test_type="practice", task_id=9, created_at=start, is_correct=True)
          for _ in range(2)],
        *[ProbnikAssignmentAnswer(assignment_id=paper.id, variant_key=k, task_idx=n, verdict=v)
          for k, n, v in [("current", 1, "full"), ("current", 2, "partial"), ("old", 1, "full")]],
    ])
    db.session.commit()
    return second.id


def test_solved_across_sections_and_moscow_midnight(overview, test_user):
    day = datetime(2026, 12, 21).date()
    start, end = admin_stats._utc_bounds(day, day)
    assert start == datetime(2026, 12, 20, 21)
    uid = test_user.id
    second = sample(uid, start)
    assert task_counts_by_user(since=start) == {uid: 5, second: 2}
    for i, dt in enumerate((start-timedelta(microseconds=1), end-timedelta(microseconds=1), end)):
        db.session.add(Practice(user_id=uid, test_type="practice", task_id=20+i, created_at=dt, is_correct=True))
    db.session.commit()
    report = solved_today(start, end)
    assert (report["people"], report["tasks"]) == (2, 9)
    assert [r["tasks"] for r in report["students"]] == [6, 3]
    assert {row["title"]: (row["people"], row["tasks"]) for row in report["sections"]} == {
        "Задачи дня": (1, 2), "Пробники": (2, 2), "Олимпиадные задачи": (1, 1),
        "Тренажёры": (1, 2), "Отработка ошибок": (1, 1), "Обычные задачи": (1, 1),
    }


def test_overview_today_ignores_period_has_private_links_and_safe_failure(
        overview, auth_client, test_user, monkeypatch):
    monkeypatch.setattr(User, "is_admin", property(lambda self: False))
    url = "/admin/stats/overview?p=custom&from=2025-01-01&to=2025-01-02"
    assert auth_client.get(url).status_code == 403
    monkeypatch.setattr(User, "is_admin", property(lambda self: True))
    assert "Сегодня пока нет верных решений" in auth_client.get(url).get_data(as_text=True)
    test_user.nickname = "<script>unsafe</script>"
    second = sample(test_user.id, datetime.utcnow())
    response = auth_client.get(url)
    assert response.status_code == 200 and response.cache_control.no_store and response.cache_control.private
    body = response.get_data(as_text=True)
    assert 'id="so-people">2<' in body and 'id="so-tasks">8<' in body
    assert f"/admin/stats/person?id={second}" in body
    assert "<script>unsafe</script>" not in body and "&lt;script&gt;" in body
    assert "01.01.2025" in body
    monkeypatch.setattr("services.admin_solved_today.PAGE_SIZE", 1)
    more = auth_client.get(url+"&solvers=2").get_data(as_text=True)
    assert "2 из 2" in more and 'id="so-tasks">8<' in more and 'id="solvers" open' in more

    def broken(*args, **kw):
        raise RuntimeError("PRIVATE DATA")
    monkeypatch.setattr("services.admin_solved_today.solved_today", broken)
    failed = auth_client.get(url).get_data(as_text=True)
    assert "Не удалось загрузить данные" in failed and 'id="so-tasks"' not in failed
    assert "PRIVATE DATA" not in failed and "Вчера и за выбранный период" in failed


def test_only_confirmed_test_answers_are_recorded(monkeypatch):
    server = Flask(__name__)
    server.after_request(funnel._daily_milestones)
    events = []
    monkeypatch.setattr(funnel, "track", lambda event, props=None: events.append((event, props)))

    @server.post("/probe/<verdict>", endpoint="prep.prep_answer")
    def probe(verdict):
        return jsonify(ai_feedback=dict(verdict=verdict)), 409 if verdict == "stale" else 200

    @server.post("/legacy", endpoint="prep.probe_submit")
    def legacy():
        return jsonify(ai_feedback=dict(verdict="correct"), done=True)

    @server.post("/adaptive/<int:score>", endpoint="check_adaptive_answer")
    def adaptive(score):
        return jsonify(score=score, status="success")

    client = server.test_client()
    data = {"task_id": "-873456789012345", "solution_text": "private"}
    for verdict in ("wrong", "partial", "stale"):
        client.post("/probe/"+verdict, json=data)
    client.post("/adaptive/0", json=data)
    assert not events
    client.post("/probe/correct", data=data)
    client.post("/legacy", json={"task_id": 45})
    client.post("/adaptive/1", json={"task_id": 52})
    assert events == [("daily_probe_solved_v1", {"task_id": -873456789012345}),
                      ("daily_probe_completed_v1", None), ("daily_probe_solved_v1", {"task_id": 45}),
                      ("adaptive_solved_v1", {"task_id": 52})]
    assert all(event not in funnel.CLIENT_EVENTS for event, _ in events)


def test_same_task_in_test_once_per_section(overview, test_user):
    start, end = admin_stats._utc_bounds(admin_stats.msk_today(), admin_stats.msk_today())
    with overview.test_request_context("/"):
        for event in ("daily_probe_solved_v1", "daily_probe_solved_v1", "adaptive_solved_v1"):
            assert funnel.track(event, {"task_id": 10}, user_id=test_user.id)
    data = solved_today(start, end)
    assert data["people"] == 1 and data["tasks"] == 2
    assert {s["title"] for s in data["sections"]} == {"Тест по теме", "Адаптивный тест"}


def test_daily_answers_page(overview, auth_client, test_user, monkeypatch):
    url = "/admin/stats/daily_tasks?day=2026-01-01"
    monkeypatch.setattr(User, "is_admin", property(lambda self: False))
    assert auth_client.get(url).status_code == 403
    monkeypatch.setattr(User, "is_admin", property(lambda self: True))
    start = datetime(2025, 12, 31, 21)
    sample(test_user.id, start)
    rows = admin_stats._daily_answer_week(datetime(2026, 1, 1).date())
    assert len(rows) == 7 and rows[1]["total"] == 0
    assert rows[0] == dict(day=datetime(2026, 1, 1).date(), tried=1, people=1, solved=1, total=3,
                           correct=2, wrong=1, percent=66.7)
    response = auth_client.get(url)
    assert response.status_code == 200 and response.cache_control.no_store
    body = response.get_data(as_text=True)
    assert 'id="daily-total">3<' in body and '66,7%' in body
    assert '?day=2025-12-31' in body
    before = auth_client.get("/admin/stats/daily_tasks?day=2025-12-31")
    assert 'id="daily-total">0<' in before.get_data(as_text=True)
