# -*- coding: utf-8 -*-
"""Generation errors remain diagnosable while students receive bank tasks."""
from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import patch, AsyncMock

import pytest


@pytest.fixture
def daily_user(app):
    """Use the per-test database, leaving every existing student's set alone."""
    from models import db, User

    student = User(id=1, email="daily-generation@test.invalid", nickname="daily-generation", role="student")
    db.session.add(student)
    db.session.commit()
    return student


def test_classify_provider_status():
    """Sanity: 402 -> 'http_402', 503 -> 'http_503', 0 -> 'network'."""
    from daily_tasks.pipeline.step1_gemini import _classify_error
    from services.openrouter_client import OpenRouterError
    assert _classify_error(OpenRouterError("", status_code=402)) == "http_402"
    assert _classify_error(OpenRouterError("", status_code=429)) == "http_429"
    assert _classify_error(OpenRouterError("", status_code=503)) == "http_503"
    assert _classify_error(OpenRouterError("", status_code=0)) == "network"


def test_gemini_plan_raises_classified_error_on_402():
    """When OpenRouter returns 402, step1 raises GeminiPlanError with
    category='http_402' and a human-readable message."""
    from daily_tasks.pipeline.step1_gemini import (
        generate_gemini_plan, GeminiPlanError,
    )
    from daily_tasks.pipeline.slot_planner import PlannedSlot
    from services.openrouter_client import OpenRouterError

    profile = {
        "user_id": 1, "class_level": 9, "class_expected_level": 4,
        "weak_topics": [{"topic": "T1", "subject": "algebra"}],
        "strong_topics": [], "subject": "algebra",
    }

    fake_chat = AsyncMock(side_effect=OpenRouterError(
        "OpenRouter returned 402", status_code=402,
        body='{"error":{"message":"insufficient credits"}}',
    ))

    # plan_slots requires DB access (CuratorState query). Mock it so the
    # test stays focused on OpenRouter 402 -> classified error propagation.
    fake_slots = [
        PlannedSlot(
            position=1, slot_kind="weak", subject="algebra",
            topic="T1", topic_key="T1_key", difficulty_level=4,
            target_level=4, level_window=(3, 5), is_calibration=False,
            measured=False, pct=None, test_correct=None, test_total=None,
            final_level=None, reason_hint="test",
        )
    ]

    with patch("daily_tasks.pipeline.step1_gemini.OpenRouterClient") as MockClient, \
         patch("daily_tasks.pipeline.step1_gemini.plan_slots", return_value=fake_slots):
        instance = MockClient.return_value.__aenter__.return_value
        instance.chat = fake_chat
        with pytest.raises(GeminiPlanError) as exc_info:
            asyncio.run(generate_gemini_plan(profile))

    err = exc_info.value
    assert err.category == "http_402"
    assert err.status_code == 402
    assert "402" in str(err) or "баланс" in str(err).lower()


def test_orchestrator_propagates_http_402_into_result_error():
    """run_daily_generation_pipeline catches GeminiPlanError and writes
    the classified human-readable message into result.error."""
    from daily_tasks.pipeline.orchestrator import (
        run_daily_generation_pipeline, PipelineResult,
    )
    from daily_tasks.pipeline.step1_gemini import GeminiPlanError

    profile = {
        "user_id": 1, "class_level": 9, "class_expected_level": 4,
        "weak_topics": [{"topic": "T1", "subject": "algebra"}],
        "strong_topics": [], "subject": "algebra",
    }

    err = GeminiPlanError(
        "Закончился баланс OpenRouter (HTTP 402). "
        "Пополни счёт на openrouter.ai/credits и попробуй снова.",
        category="http_402", status_code=402,
    )
    with patch(
        "daily_tasks.pipeline.orchestrator.generate_gemini_plan",
        new=AsyncMock(side_effect=err),
    ):
        result: PipelineResult = asyncio.run(run_daily_generation_pipeline(profile))

    assert result.success is False
    assert result.status == "failed"
    assert result.error is not None
    assert "402" in result.error or "баланс" in result.error.lower()
    # The OLD bug returned generic "Gemini вернул 0 specs". Must NOT appear.
    assert "вернул 0 specs" not in result.error
    assert "вернул 0 задач" not in result.error  # also not the new generic


def test_persist_does_not_create_zombie_items_on_failure(daily_user):
    """When pipeline returns status='failed', _persist_pipeline_result
    must NOT insert 10 empty DailyTaskItem rows with task_text=''."""
    from models import db
    from daily_tasks.models import (
        DailyTaskSet, DailyTaskItem, DailyGenerationJob,
    )
    from daily_tasks.pipeline.orchestrator import PipelineResult
    from daily_tasks.services import _persist_pipeline_result

    today = date.today()
    daily_set = DailyTaskSet(
        user_id=1, target_date=today, status="generating",
        triggered_by="test",
    )
    db.session.add(daily_set)
    db.session.flush()
    job = DailyGenerationJob(
        user_id=1, target_date=today, daily_set_id=daily_set.id,
        state="running",
    )
    db.session.add(job)
    db.session.commit()
    set_id = daily_set.id

    failure = PipelineResult(
        success=False, status="failed",
        error="Закончился баланс OpenRouter (HTTP 402). Пополни счёт.",
    )

    profile = {
        "user_id": 1, "class_level": 9, "class_expected_level": 4,
        "weak_topics": [], "strong_topics": [],
    }
    _persist_pipeline_result(
        daily_set_id=set_id, job_id=job.id,
        result=failure, profile=profile,
    )
    db.session.expire_all()

    items = DailyTaskItem.query.filter_by(daily_set_id=set_id).all()
    assert len(items) == 0, (
        f"Expected 0 items on failure, got {len(items)} "
        f"(task_texts: {[repr(it.task_text)[:30] for it in items]})"
    )
    s = DailyTaskSet.query.get(set_id)
    assert s.status == "failed"
    assert s.reason_summary and "402" in s.reason_summary


def test_failed_set_does_not_reactivate_disabled_generator(client, daily_user):
    """A failed set may not turn manual AI generation back on."""
    from models import db
    from daily_tasks.models import DailyTaskSet
    from daily_tasks.services import today_in_user_tz

    failed = DailyTaskSet(user_id=daily_user.id, target_date=today_in_user_tz(),
                          status="failed", triggered_by="manual")
    db.session.add(failed)
    db.session.commit()
    with client.session_transaction() as session:
        session["_user_id"] = str(daily_user.id)
        session["_fresh"] = True
    with patch("daily_tasks.routes.services.enqueue_daily_generation") as enqueue:
        rv = client.post("/daily_tasks/regenerate", json={})
    assert rv.status_code == 200
    assert rv.get_json()["status"] == "disabled"
    enqueue.assert_not_called()
    db.session.refresh(failed)
    assert failed.status == "failed"


@pytest.mark.parametrize('code, calls', [(402, 1), (429, 3), (503, 3)])
def test_deepseek_preserves_http_error_after_retries(code, calls):
    from unittest.mock import MagicMock
    from daily_tasks.pipeline.deepseek_client import DeepSeekClient, DeepSeekHTTPError
    from daily_tasks.pipeline.step1_gemini import _plan_error

    client = DeepSeekClient.__new__(DeepSeekClient)
    client._model = 'local-test'
    client._session = MagicMock()
    resp = client._session.post.return_value.__aenter__.return_value
    resp.status = code
    resp.text = AsyncMock(return_value='provider-only')
    with patch('daily_tasks.pipeline.deepseek_client.asyncio.sleep', new_callable=AsyncMock) as sleep:
        with pytest.raises(DeepSeekHTTPError) as err:
            asyncio.run(client.chat('local-test', []))
    assert client._session.post.call_count == calls
    assert sleep.await_count == calls - 1
    plan = _plan_error(err.value)
    assert plan.status_code == code and plan.category == f'http_{code}'
    assert 'provider-only' not in str(plan)
    assert 'пополни' not in str(plan).lower()


def test_runtime_error_without_status_survives_thematic_plan():
    from daily_tasks.pipeline.step1_gemini import generate_gemini_thematic_plan, GeminiPlanError

    with patch('daily_tasks.pipeline.step1_gemini._format_thematic_prompt', return_value='test'), \
         patch('daily_tasks.pipeline.step1_gemini.OpenRouterClient') as client:
        client.return_value.__aenter__.return_value.chat = AsyncMock(side_effect=RuntimeError('detail'))
        with pytest.raises(GeminiPlanError) as err:
            asyncio.run(generate_gemini_thematic_plan(dict(subject_constraint='algebra')))
    assert err.value.category == 'network'
    assert 'detail' not in str(err.value)
