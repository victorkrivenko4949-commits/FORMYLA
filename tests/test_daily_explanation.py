"""Daily review with real assignments and a simulated DeepSeek HTTP response."""
from datetime import date, datetime
import json

import pytest
import requests

from daily_tasks.models import DailyTaskItem, DailyTaskSet
from models import BankIssue, DailyTaskBank, User, db
from services import daily_explanation, limits
from services.theme_registry import theme_title


EXPLANATION = {
    "idea": "Важны промежутки между ударами.",
    "steps": ["Между тремя ударами две паузы.", r"Каждая длится \(4 : 2 = 2\) секунды."],
    "check": "Четыре паузы по две секунды дают восемь секунд.",
}


@pytest.fixture
def review(auth_client, test_user, monkeypatch):
    daily_explanation._generate.cache_clear()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-test-key")
    monkeypatch.setenv("FIGURE_MODEL", "deepseek-v4-pro")
    daily = DailyTaskSet(user_id=test_user.id, target_date=date.today(), class_level=7, status="ready")
    task = DailyTaskBank(section="algebra", subtopic="G9_T06", level=2,
                         statement="Если x + 1 = 3, чему равен x?", answer="2",
                         solution="Вычитаем единицу из обеих частей.")
    db.session.add_all([daily, task])
    db.session.flush()
    item = DailyTaskItem(id=task.id, daily_set_id=daily.id, position=1, topic="Логика",
                         task_text="Три удара за 4 секунды. За сколько секунд прозвучат пять?",
                         solution="Пауза 2 секунды, всего 4 паузы.", correct_answer="8")
    issue = BankIssue(task_id=task.id, user_id=test_user.id, issued_date=date.today(),
                      subtopic=task.subtopic, level=task.level)
    for row in (item, issue):
        row.answered_at = datetime.utcnow()
        row.user_answer = "private-attempt"
        row.ai_feedback = "private-feedback"
        row.is_correct = False
    db.session.add_all([item, issue])
    db.session.commit()
    with auth_client.session_transaction() as session:
        session["_csrf_token"] = "student-token"

    calls = []

    def fake_post(url, *, json, **kwargs):
        calls.append(json)
        return _reply(EXPLANATION)

    monkeypatch.setattr("ai.deepseek_client.requests.post", fake_post)
    path = f"/daily_tasks/{item.id}/explain"

    def post(source="set", token="student-token"):
        return auth_client.post(path, query_string={"source": source} if source else {},
                                headers={"X-CSRF-Token": token},
                                json={"solution": "forged", "prompt": "forged", "grade": 11})

    yield post, item, issue, calls
    daily_explanation._generate.cache_clear()


def _reply(data, finish="stop"):
    response = requests.Response()
    response.status_code = 200
    message = {"content": json.dumps(data) if data else "", "reasoning_content": "private-reasoning"}
    response._content = json.dumps({"choices": [{"message": message, "finish_reason": finish}]}).encode()
    return response


def test_uses_only_saved_material_and_flash_with_thinking(review):
    post, item, issue, calls = review
    result = post()
    assert result.json == {"status": "success", "explanation": EXPLANATION}
    assert post().json == result.json and len(calls) == 1
    payload = calls[0]
    assert payload["model"] == "deepseek-flash"
    assert payload["thinking"] == {"type": "enabled"} and payload["reasoning_effort"] == "high"
    assert payload["response_format"]["type"] == "json_object"
    assert payload["messages"][0] == {"role": "system", "content": daily_explanation.SYSTEM_PROMPT}
    assert json.loads(payload["messages"][1]["content"]) == {
        "класс": 7, "тема": "Логика", "условие": item.task_text,
        "решение": item.solution, "эталонный ответ": "8",
    }
    assert post("bank").status_code == 200 and len(calls) == 2
    bank = json.loads(calls[1]["messages"][1]["content"])
    assert bank["класс"] == 9 and bank["тема"] == theme_title("G9_T06")
    assert bank["решение"] == "Вычитаем единицу из обеих частей."
    assert "private-" not in str(calls) and "forged" not in str(calls)
    assert item.user_answer == issue.user_answer == "private-attempt"
    assert not item.is_correct and not issue.is_correct
    item.solution = "Исправленный разбор"
    db.session.commit()
    assert post().status_code == 200 and len(calls) == 3


def test_explanation_drops_repeated_card_headings_only():
    material = dict(EXPLANATION, idea="Главная идея — Считай переходы.",
                    check=r"Итог: \(12 \cdot 3 = 36\) ступенек.")
    assert daily_explanation._validated(material) == dict(
        EXPLANATION, idea="Считай переходы.", check=r"\(12 \cdot 3 = 36\) ступенек.")
    sentence = dict(EXPLANATION, idea="Главная идея решения в том, чтобы считать паузы.",
                    check="Итоговый результат равен 8 секундам.")
    assert daily_explanation._validated(sentence) == sentence


def test_source_ownership_and_attempt_checked_before_cache(review, auth_client):
    from flask import g
    post, item, issue, calls = review
    assert post(None).status_code == post("bad").status_code == 400
    assert post(token="other").status_code == 403
    assert post().status_code == post("bank").status_code == 200
    item.user_answer = issue.user_answer = None
    item.answered_at = issue.answered_at = None
    item.status = "retry"
    other = User(email="different@example.invalid", nickname="different", role="student")
    db.session.add(other)
    db.session.commit()
    assert post().status_code == post("bank").status_code == 409
    g.pop("_login_user", None)
    with auth_client.session_transaction() as session:
        session["_user_id"] = str(other.id)
    assert post().status_code == 403 and post("bank").status_code == 404
    assert len(calls) == 2


def test_techniques_use_same_saved_attempt_and_keep_legacy_links(review, auth_client, monkeypatch):
    from services import atlas_methods

    _, item, issue, _ = review
    method = {"method_code": "A1", "method_name": "Вычисления"}
    monkeypatch.setattr(atlas_methods, "_load_atlas", lambda: {"methods": [method]})
    monkeypatch.setattr(atlas_methods, "get_method", lambda code: method)
    prompts = []

    def generate(self, prompt, **kwargs):
        prompts.append(prompt)
        return '["A1"]'

    monkeypatch.setattr("ai.deepseek_client.DeepSeekClient.generate", generate)
    path = f"/daily_tasks/{item.id}/analyze_techniques"
    assert auth_client.post(path).json["source"] == "generated"
    assert auth_client.post(path + "?source=set").json["methods"][0]["code"] == "A1"
    assert auth_client.post(path + "?source=bank").json["source"] == "bank"
    assert prompts[0] == prompts[1] and item.solution in prompts[1]
    assert "Вычитаем единицу из обеих частей." in prompts[2] and item.solution not in prompts[2]
    issue.user_answer = None
    db.session.commit()
    assert auth_client.post(path + "?source=bank").status_code == 409
    assert len(prompts) == 3


def test_concurrent_request_does_not_generate_twice(review, monkeypatch):
    post, _, issue, calls = review
    original = requests.post

    def while_waiting(*args, **kwargs):
        with pytest.raises(daily_explanation.ExplanationError) as error:
            daily_explanation.explain(issue.user_id, grade=7, topic="Логика", statement="Другая задача",
                                      solution="Решение", answer="1", limited=False)
        assert error.value.status == 429
        return original(*args, **kwargs)

    monkeypatch.setattr("ai.deepseek_client.requests.post", while_waiting)
    assert post().status_code == 200 and len(calls) == 1


def test_no_solution_or_missing_key(review, monkeypatch):
    post, item, _, calls = review
    item.solution = " "
    db.session.commit()
    assert post().status_code == 422
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert post("bank").status_code == 503
    assert not calls


@pytest.mark.parametrize("reply, status", [
    (_reply(None), 503), (_reply(EXPLANATION, "length"), 503),
    (_reply(dict(EXPLANATION, steps=[""])), 503),
    (_reply(dict(EXPLANATION, check="Итог: ")), 503),
    (_reply(dict(EXPLANATION, idea="Главная идея")), 503),
    (_reply({"error": "unreliable_reference"}), 422),
    (requests.Timeout("private-timeout"), 503),
])
def test_failure_refunds_and_allows_retry(review, monkeypatch, test_user, reply, status):
    post, item, _, calls = review
    monkeypatch.setattr(limits, "limits_active", lambda _: True)
    monkeypatch.setenv("FREE_AI_PER_DAY", "1")

    def failed(*args, **kwargs):
        if isinstance(reply, Exception):
            raise reply
        return reply

    with monkeypatch.context() as patch:
        patch.setattr("ai.deepseek_client.requests.post", failed)
        response = post()
        assert response.status_code == status
        assert "private-" not in response.text and "explanation" not in response.json
    assert limits.remaining(test_user.id, "free_ai", 1) == 1
    assert post().status_code == post().status_code == 200 and len(calls) == 1
    assert post("bank").status_code == 429
