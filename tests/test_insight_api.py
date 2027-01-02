# -*- coding: utf-8 -*-
"""E2E-тесты API «Банка неточностей» (разделы 8, 10 ТЗ).

Покрытие:
  - pending-уведомления возвращают suppressed:true при активном срезе;
  - уведомление после показа помечается seen (не повторяется);
  - dismiss ставит статус dismissed.
"""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def authed_client(app, test_user):
    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["_user_id"] = str(test_user.id)
            sess["_fresh"] = True
        yield client


def _make_notification(user_id):
    from models import db
    from models_insights import InsightNotification
    n = InsightNotification(user_id=user_id, kind="new", status="pending")
    db.session.add(n)
    db.session.commit()
    return n


def test_pending_notification_suppressed_when_review_active(app, test_user, authed_client, monkeypatch):
    with app.app_context():
        _make_notification(test_user.id)

    def _active(user_id):
        return True

    monkeypatch.setattr("routes.insights._active_review_session", _active)

    r = authed_client.get("/api/insights/notifications/pending")
    data = r.get_json()
    assert data["suppressed"] is True


def test_pending_notification_not_suppressed_when_no_review(app, test_user, authed_client, monkeypatch):
    with app.app_context():
        _make_notification(test_user.id)

    def _inactive(user_id):
        return False

    monkeypatch.setattr("routes.insights._active_review_session", _inactive)

    r = authed_client.get("/api/insights/notifications/pending")
    data = r.get_json()
    assert data["suppressed"] is False
    assert data["count"] >= 1


def test_mark_seen(app, test_user, authed_client):
    with app.app_context():
        n = _make_notification(test_user.id)
        nid = n.id

    r = authed_client.post(f"/api/insights/notifications/{nid}/seen")
    assert r.status_code == 200
    with app.app_context():
        from models_insights import InsightNotification
        n2 = InsightNotification.query.get(nid)
        assert n2.status == "seen"


def test_dismiss_insight(app, test_user, authed_client):
    with app.app_context():
        from models import db
        from models_insights import Insight, normalize_title
        title = "Считает размещения прямым перебором вместо правила умножения"
        ins = Insight(
            user_id=test_user.id,
            title=title,
            title_normalized=normalize_title(title),
            type="time_loss",
            severity=2,
        )
        db.session.add(ins)
        db.session.commit()
        iid = ins.id

    r = authed_client.post(
        f"/api/insights/{iid}/dismiss",
        data=json.dumps({"reason": "slip"}),
        content_type="application/json",
    )
    assert r.status_code == 200
    with app.app_context():
        from models_insights import Insight
        ins2 = Insight.query.get(iid)
        assert ins2.status == "dismissed"
        assert ins2.dismiss_reason == "slip"


def test_insight_practice_help(app, test_user, authed_client, monkeypatch):
    from models import db
    from models_insights import Insight, InsightPracticeTask
    from services import daily_explanation

    with app.app_context():
        card = Insight(user_id=test_user.id, title="Пары", title_normalized="пары",
                       type="missing_fact", progress_total=6)
        db.session.add(card)
        db.session.flush()
        task = InsightPracticeTask(insight_id=card.id, statement="2 + 2?", answer="4",
                                   hint="Сложи два числа", solution_sketch="Дважды два")
        db.session.add(task)
        db.session.commit()
        url = f"/api/insights/{card.id}"
        practice = f"{url}/practice/{task.id}"
    with authed_client.session_transaction() as session:
        session["_csrf_token"] = "example"
    headers = {"X-CSRF-Token": "example"}
    detail = authed_client.get(url).get_json()
    assert detail["progress_total"] == 1
    row = detail["practice"][0]
    assert row["hint"] == "Сложи два числа"
    assert "answer" not in row and "solution_sketch" not in row
    assert authed_client.post(practice + "/answer", json={"answer": " "}).status_code == 400
    assert authed_client.post(practice + "/explain", headers=headers).status_code == 409
    wrong = authed_client.post(practice + "/answer", json={"answer": "3"}).get_json()
    assert not wrong["correct"] and wrong["solution_sketch"] == "Дважды два"
    assert authed_client.post(practice + "/explain").status_code == 403
    captured = {}

    def fake_explain(uid, **kwargs):
        captured.update(kwargs)
        return dict(idea="Пары", steps=["Сложи"], check="Четыре")

    monkeypatch.setattr(daily_explanation, "explain", fake_explain)
    response = authed_client.post(practice + "/explain", headers=headers,
                                  json={"solution": "ignore this"})
    assert response.get_json()["explanation"]["idea"] == "Пары"
    assert captured["solution"] == "Дважды два"
    assert captured["answer"] == "4"
    assert authed_client.post(practice + "/answer", json={"answer": "4"}).get_json()["correct"]
    assert authed_client.get(url).get_json()["practice"][0]["solved"]
    again = authed_client.post(practice + "/answer", json={"answer": "4"}).get_json()
    assert again["xp_gained"] == 0 and again["progress_done"] == 1
    first = authed_client.post(url + "/practice/regenerate").get_json()
    second = authed_client.post(url + "/practice/regenerate").get_json()
    assert first["job_id"] == second["job_id"]
