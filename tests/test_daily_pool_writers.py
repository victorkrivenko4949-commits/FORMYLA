"""Protect saved work and the two different TaskPool writers. No model calls."""
from datetime import date
import json

import pytest

from daily_tasks import services
from daily_tasks.models import DailyTaskItem, DailyTaskSet, TaskPool, UserTaskAssignment
from daily_tasks.pipeline.orchestrator import PipelineResult
from models import User, db


@pytest.fixture
def daily(app, monkeypatch):
    user = User(email="pool-test@example.invalid", nickname="pool-test", role="student")
    db.session.add(user)
    db.session.flush()
    daily = DailyTaskSet(user_id=user.id, target_date=date.today(), status="generating")
    db.session.add(daily)
    db.session.commit()
    monkeypatch.setattr(services, "_get_daily_count_for_user", lambda uid: 1)
    return daily


def response(status="ready"):
    return PipelineResult(
        success=True, status=status,
        tasks=[dict(task_text=f"Чему равно {n}+1?", correct_answer=str(n+1), solution="Сложение")
               for n in (1, 2)],
        specs=[dict(topic="Сложение", subject="algebra", difficulty_level=1)] * 2,
        audit_entries=[{"issues": []}, {"issues": []}],
        is_flagged=[False, False], iteration_counts=[1, 2],
    )


@pytest.mark.parametrize("status", ["ready", "partial"])
def test_cache_persists_only_assigned_positions(daily, status):
    profile = dict(class_level=9, weak_topics=[dict(subject="algebra", topic="Сложение")])
    services._persist_pipeline_result(daily.id, 0, response(status), profile)
    assert daily.status == status
    assert DailyTaskItem.query.filter_by(daily_set_id=daily.id).count() == 1
    pool = TaskPool.query.filter_by(cache_key=services.compute_cache_key(profile)).one()
    assert pool.status == status
    tasks = json.loads(pool.tasks)
    assert len(tasks) == 2 and tasks[1]["_opus_iterations"] == 2
    assignment = UserTaskAssignment.query.filter_by(user_id=daily.user_id, pool_id=pool.id).one()
    assert json.loads(assignment.task_positions) == [0]


def test_separate_conveyor_writer_can_update_the_same_key(daily):
    args = dict(cache_key='test-conveyor', subject='algebra', grade=9, profile_json='{}')
    entry = services._save_to_task_pool(**args, result=response())
    again = services._save_to_task_pool(**args, result=response("partial"))
    assert entry.id == again.id and again.status == 'partial'
    assert TaskPool.query.count() == 1 and not UserTaskAssignment.query.count()


@pytest.mark.parametrize('failed', [True, False])
def test_late_pipeline_result_never_erases_an_answer(daily, failed):
    daily.status = "ready"
    item = DailyTaskItem(daily_set_id=daily.id, position=1, task_text="Сохранённая задача",
                         is_correct=False, user_answer="8", status="approved")
    db.session.add(item)
    db.session.commit()
    result = PipelineResult(success=False, status='failed', error='test') if failed else response()
    services._persist_pipeline_result(daily.id, 0, result, dict(class_level=9))
    db.session.expire_all()
    saved = DailyTaskItem.query.filter_by(daily_set_id=daily.id).one()
    assert daily.status == 'ready'
    assert saved.user_answer == "8" and saved.task_text == "Сохранённая задача"
    assert not TaskPool.query.count()


def test_empty_item_never_reenters_through_a_cache_hit(daily):
    result = response()
    result.tasks[1]["task_text"] = " "
    services._persist_pipeline_result(daily.id, 0, result, dict(class_level=9))
    assert DailyTaskItem.query.filter_by(daily_set_id=daily.id).one().task_text == "Чему равно 1+1?"
    assert not TaskPool.query.count()


def test_no_usable_tasks_is_a_failure(daily):
    result = response()
    result.tasks[0]["task_text"] = ""
    services._persist_pipeline_result(daily.id, 0, result, dict(class_level=9))
    assert daily.status == "failed"
    assert not DailyTaskItem.query.count() and not TaskPool.query.count()


def test_profile_error_cannot_hide_a_saved_photo(daily):
    daily.status = "partial"
    item = DailyTaskItem(daily_set_id=daily.id, position=1, task_text="Проверка фото",
                         solution_photos_json='["local"]', status="approved")
    db.session.add(item)
    db.session.commit()
    services._mark_set_failed(daily.id, "late error")
    assert daily.status == "partial"
    services._persist_pipeline_result(daily.id, 0, response(), dict(class_level=9))
    assert DailyTaskItem.query.one().solution_photos_json == '["local"]'


def test_cache_failure_rolls_back_only_cache_write(daily, monkeypatch):
    def broken(*args):
        db.session.add(DailyTaskItem(daily_set_id=daily.id, position=42, task_text="not issued"))
        db.session.flush()
        raise ValueError("simulated cache failure")

    monkeypatch.setattr(services, "_cache_generated_daily_set", broken)
    services._persist_pipeline_result(daily.id, 0, response(), dict(class_level=9))
    assert daily.status == "ready"
    assert DailyTaskItem.query.one().position == 1
