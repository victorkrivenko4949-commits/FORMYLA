"""Navigation and progress in the theme test using ordinary Flask fixtures."""
from datetime import datetime, timezone

import pytest


@pytest.fixture
def probe_session(auth_client, test_user, monkeypatch):
    from curator import monthly_cycle
    from models import db
    from models_curator import CuratorState
    from routes import prep
    from services import srez_bank, theme_probe

    test_user.preferred_grade = 9
    state = CuratorState(
        user_id=test_user.id,
        grade=10,
        prep_state={"intake": {"completed": True, "class_level": 10}},
    )
    db.session.add(state)
    monthly_cycle._save_monthly_cycle(state, {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "themes": ["G10_T07", "G10_T05"],
        "done_themes": [],
    })
    db.session.commit()
    calls = []

    def fixture_tasks(grade, theme_id, level, count, exclude_texts):
        if grade != 10 or theme_id not in {"G10_T07", "G10_T05"}:
            return []
        idx = len(exclude_texts) + 1
        return [dict(statement=f"Вычисли {idx} + 1", theme=theme_id,
                     level=level, answer=str(idx + 1), solution=f"{idx} + 1 = {idx + 1}")]

    def grade(task, *args, **kwargs):
        calls.append(task.id)
        return True, {"verdict": "correct"}

    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    monkeypatch.setattr("services.pilot.can_take_theme_test", lambda user: True)
    monkeypatch.setattr(theme_probe, "resolve_start_level", lambda *args: 1)
    monkeypatch.setattr(srez_bank, "get_tasks", fixture_tasks)
    monkeypatch.setattr(srez_bank, "has_rows", lambda: True)
    monkeypatch.setattr(srez_bank, "load_figure_svg", lambda *args, **kwargs: None)
    monkeypatch.setattr(prep, "_probe_original_grader", prep._evaluate_solution, raising=False)
    monkeypatch.setattr(prep, "_evaluate_solution", grade)
    monkeypatch.setattr("services.insight_queue.enqueue_screen", lambda **kwargs: None)
    monkeypatch.setattr("services.kimi_review.review_solution", lambda **kwargs: None)
    return auth_client, state, calls


def _page(client):
    return client.get("/prep/probe?format=json")


def _submit(client, task_id, *, text="Прибавляем единицу и получаем следующий элемент.", path="/prep/answer"):
    return client.post(path, json={
        "task_id": task_id, "answer": "2", "solution_method": "text",
        "solution_text": text, "solution": text,
    })


def _last_question(client):
    for i in range(4):
        page = _page(client).json
        assert page["current_index"] == i
        assert _submit(client, page["task"]["id"]).status_code == 200
    return _page(client).json["task"]["id"]


def test_probe_displays_one_reference_and_only_a_diagnosis(probe_session, monkeypatch):
    import json
    from routes import prep
    from services import solution_check_pipeline as pipeline

    client, _, _ = probe_session
    monkeypatch.setattr(prep, "_evaluate_solution", prep._probe_original_grader)

    class Checker:
        def generate(self, **kw):
            return json.dumps(dict(answer_correct=False, method_correct=False, confidence=1,
                                   error_kind="arithmetic", error_line=2,
                                   feedback="ВТОРОЙ СПОСОБ", solution="ВТОРОЙ СПОСОБ"))

    monkeypatch.setattr(pipeline, "_pick_deepseek", lambda: (Checker, True))
    monkeypatch.setattr("services.kimi_review.review_solution",
                        lambda **kw: pytest.fail("No second grader in the test"))
    first = _page(client).json["task"]
    response = client.post("/prep/answer", json={
        "task_id": first["id"], "answer": "3", "solution_method": "text",
        "solution_text": "Прибавляю к единице ещё одну единицу.\n1 + 1 = 3",
    })
    assert response.status_code == 200
    ai = response.json["ai_feedback"]
    assert ai["verdict"] == "wrong"
    assert "Строка 2" in ai["message"] and "вычислениях" in ai["message"]
    assert "уровень" not in ai["message"] and "**" not in ai["message"]
    assert "1 + 1 = 2" in ai["solution"] and "1 + 1 = 2" not in ai["message"]
    assert "ВТОРОЙ СПОСОБ" not in str(response.json) and "kimi_review" not in response.json


def test_grade_solution_and_stale_task(probe_session):
    from services.theme_probe import _get_probe_state

    client, state, calls = probe_session
    response = _page(client)
    assert response.status_code == 200 and response.json["theme_id"] == "G10_T07"
    first = response.json["task"]
    private = {"correct_answer", "solution", "figure_svg"}
    assert not private.intersection(first)
    assert _submit(client, first["id"], text="").status_code == 400
    assert not calls
    accepted = _submit(client, first["id"], text="1 + 1 = 2")
    assert accepted.status_code == 200
    assert accepted.json["ai_feedback"]["solution"]
    second = accepted.json["task"]
    assert not private.intersection(second)
    assert second["id"] != first["id"]
    assert _submit(client, second["id"], text="2 + 1 = 3").status_code == 400
    for route in ("/prep/answer", "/prep/probe/submit"):
        rejected = _submit(client, first["id"], path=route)
        assert rejected.status_code == 409 and rejected.json["reload_probe"]
    assert calls == [first["id"]]
    assert _get_probe_state(state)["current_index"] == 1
    assert _page(client).json["task"]["id"] == second["id"]


def test_empty_pool_never_replays_previous_question(probe_session, monkeypatch):
    from services import srez_bank, theme_probe

    client, state, calls = probe_session
    with monkeypatch.context() as m:
        m.setattr(srez_bank, "get_tasks", lambda **kwargs: [])
        failed = _page(client)
        assert failed.status_code == 503 and failed.json["retryable"]
        assert not theme_probe._get_probe_state(state)
    first_id = _page(client).json["task"]["id"]
    with monkeypatch.context() as m:
        m.setattr(srez_bank, "get_tasks", lambda **kwargs: [])
        accepted = _submit(client, first_id)
        assert accepted.status_code == 200 and accepted.json["next_unavailable"]
        assert _page(client).status_code == 503
        assert _submit(client, first_id).status_code == 409
        assert theme_probe._get_probe_state(state)["current_index"] == 1
    assert _page(client).json["task"]["id"] != first_id
    assert calls == [first_id]


def test_fifth_answer_and_reward_require_saved_progress(probe_session, test_user, monkeypatch):
    from curator import monthly_cycle
    from services.theme_probe import _get_probe_state

    client, state, calls = probe_session
    fifth = _last_question(client)
    initial = test_user.experience_points or 0

    def interrupted(*args, **kwargs):
        raise RuntimeError("Simulated interruption before commit")

    with monkeypatch.context() as m:
        m.setattr(monthly_cycle, "advance_day", interrupted)
        assert _submit(client, fifth).status_code == 503
    assert (test_user.experience_points or 0) == initial
    assert _get_probe_state(state)["current_index"] == 4
    assert _page(client).json["task"]["id"] == fifth
    assert _submit(client, fifth).json["done"]
    assert _page(client).json["done"]
    assert _submit(client, fifth).status_code == 409
    assert test_user.experience_points == initial + 20
    assert monthly_cycle.get_cycle_info(test_user.id)["done_themes"] == ["G10_T07"]


def test_old_tab_cannot_complete_a_different_theme(probe_session):
    from curator import monthly_cycle
    from models import db

    client, state, calls = probe_session
    fifth = _last_question(client)
    mc = monthly_cycle._get_monthly_cycle(state)
    mc["themes"].reverse()
    monthly_cycle._save_monthly_cycle(state, mc)
    db.session.commit()
    assert _submit(client, fifth).status_code == 409
    assert len(calls) == 4
    assert not monthly_cycle.get_cycle_info(state.user_id)["done_themes"]
    current = _page(client).json
    assert current["current_index"] == 0 and current["theme_id"] == "G10_T05"


def test_checker_failure_has_no_credit_or_answer_leak(probe_session, monkeypatch):
    from routes import prep
    from services.theme_probe import _get_probe_state

    client, state, _ = probe_session
    first = _page(client).json["task"]["id"]
    monkeypatch.setattr(prep, "_evaluate_solution", prep._probe_original_grader)
    for payload in [
        {"ai_failure": True, "is_correct": False},
        {"is_correct": "false"},
        {"status": "failed", "is_correct": False},
        {"is_correct": True, "score": "NaN"},
        {"ocr_failed": True},
        None,
    ]:
        monkeypatch.setattr("services.solution_check_pipeline.check_solution", lambda **kw: payload)
        for endpoint in ("/prep/probe/submit", "/prep/answer"):
            response = _submit(client, first, path=endpoint)
            assert response.status_code == (400 if payload and payload.get("ocr_failed") else 503)
            assert response.json["retryable"] and "ai_feedback" not in response.json
            assert _get_probe_state(state)["current_index"] == 0
    assert _page(client).json["task"]["id"] == first
    monkeypatch.setattr("services.solution_check_pipeline.check_solution",
                        lambda **kw: {"is_correct": False, "score": 0.0, "feedback": "Ошибка в сумме."})
    res = _submit(client, first)
    assert res.status_code == 200 and res.json["ai_feedback"]["verdict"] == "wrong"
    assert _get_probe_state(state)["current_index"] == 1


def test_uncertain_photo_returns_only_transcription_and_accepts_corrected_text(
        probe_session, test_user, monkeypatch):
    from io import BytesIO

    from routes import prep
    from services.theme_probe import _get_probe_state

    client, state, _ = probe_session
    first = _page(client).json["task"]["id"]
    points = test_user.experience_points or 0
    monkeypatch.setattr(prep, "_evaluate_solution", prep._probe_original_grader)
    monkeypatch.setattr("services.photo_upload.prepare_photo", lambda *args: (b"png", "image/png"))
    monkeypatch.setattr("services.storage.upload_photo", lambda *a, **k: pytest.fail("saved rejected photo"))
    preview = 'На фото: х < 5, <script>текст</script>'

    def fail_ocr(**kw):
        assert kw['images_b64']
        return dict(ocr_failed=True, is_correct=False, feedback='SECRET REFERENCE',
                    correct_answer='SECRET ANSWER', solution='SECRET SOLUTION',
                    ocr={'text': preview, 'warning': 'SECRET DETAILS'})

    monkeypatch.setattr('services.solution_check_pipeline.check_solution', fail_ocr)
    response = client.post('/prep/answer', data={
        'task_id': str(first), 'answer': '2', 'solution_method': 'photo',
        'solution_photo': (BytesIO(b'png'), 'exercise.png'),
    })
    assert response.status_code == 400
    assert response.json['retryable'] and response.json['ocr_failed']
    assert response.json['ocr_text'] == preview
    assert set(response.json) == {'retryable', 'error', 'ocr_failed', 'ocr_text'}
    assert 'SECRET' not in response.get_data(as_text=True)
    assert _get_probe_state(state)['current_index'] == 0
    assert (test_user.experience_points or 0) == points
    assert _page(client).json['task']['id'] == first

    def corrected(**kw):
        assert kw['user_solution'] == 'Прибавляем единицу и получаем следующий элемент.'
        assert not kw['images_b64']
        return dict(is_correct=True, score=1, feedback='Верно')

    monkeypatch.setattr('services.solution_check_pipeline.check_solution', corrected)
    assert _submit(client, first).status_code == 200
    assert _get_probe_state(state)['current_index'] == 1
