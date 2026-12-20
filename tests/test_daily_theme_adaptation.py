"""One profile for both practice owners, including historical data and real answer paths."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from threading import Barrier

import pytest

from daily_tasks.models import DailyTaskItem, DailyTaskSet
from models import BankIssue, DailyTaskBank, db
from models_curator import CuratorState
from services import theme_level_eval as evaluation
from services.daily_bank_link import item_spec
from services.theme_registry import theme_title


THEME = "G9_T07"
TITLE = theme_title(THEME)


@pytest.fixture
def student(test_user, monkeypatch):
    from daily_tasks import routes, services
    from services import insight_queue, level_engine

    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    monkeypatch.setattr(services, "_HAVE_OPENROUTER", False)
    monkeypatch.setattr(insight_queue, "enqueue_screen", lambda **kw: None)
    monkeypatch.setattr(level_engine, "maybe_weekly_level_up", lambda uid: {})
    monkeypatch.setattr(routes, "credit_streak_day", lambda *a, **k: None)
    monkeypatch.setattr(routes, "_daily_check", lambda **kw: {
        "is_correct": kw["user_answer"] == "4", "score": 1.0, "feedback": "OK"})
    state = CuratorState(user_id=test_user.id, grade=9, level_mu=2, level_sigma=None,
                         prep_state={"learning_goal": "score", "intake": {"completed": True}})
    db.session.add(state)
    db.session.commit()
    return state


def bank(uid, index, topic=THEME, correct=True, stamp=None):
    from daily_tasks.services import today_in_user_tz
    task = DailyTaskBank(subtopic=topic, section="algebra", level=2, statement=f"Bank {index}",
                         answer="4", solution="2+2")
    db.session.add(task)
    db.session.flush()
    row = BankIssue(user_id=uid, task_id=task.id, subtopic=topic, level=2,
                    issued_date=today_in_user_tz())
    if correct is not None:
        row.user_answer = "4" if correct else "3"
        row.is_correct = correct
        row.answered_at = stamp or datetime.utcnow() - timedelta(hours=2, minutes=10-index)
    db.session.add(row)
    return row


def daily_set(uid, grade=9, offset=0):
    from daily_tasks.services import today_in_user_tz
    day = today_in_user_tz() - timedelta(days=offset)
    row = DailyTaskSet(user_id=uid, class_level=grade, target_date=day,
                       status="ready", triggered_by="formyla_bank")
    db.session.add(row)
    db.session.flush()
    return row


def item(daily, pos, tid=THEME, correct=True, level=2, task_id=None, stamp=None):
    spec = item_spec({"source": "daily_task_bank", "bank_task_id": task_id} if task_id else {},
                     grade=daily.class_level, topic=tid, level=3)
    row = DailyTaskItem(daily_set_id=daily.id, position=pos, topic=theme_title(tid),
                        task_text=f"Item {pos}", correct_answer="4", solution="2+2",
                        difficulty_level=level, gemini_spec_json=spec,
                        slot_kind="formyla_bank", subject="math", status="approved")
    if correct is not None:
        row.user_answer = "4" if correct else "3"
        row.is_correct = correct
        row.answered_at = stamp or datetime.utcnow() - timedelta(minutes=30-pos)
    db.session.add(row)
    return row


@pytest.mark.parametrize("source", ["legacy", "set", "bank"])
@pytest.mark.parametrize("answer,expected", [("4", 3), ("3", 2)])
def test_tenth_answer_changes_next_practice_without_visiting_stats(student, client, source, answer, expected):
    from daily_tasks.services import submit_answer
    from services.bank_daily import user_level
    from services.level_engine import get_state, get_level_by_theme

    uid = student.user_id
    assert get_state(uid)["sigma"] > 0
    student.level_by_theme = json.dumps({"G9_T05": {"mu": 1, "n": 1}, "G10_T07": {"mu": 4}})
    for i in range(5):
        bank(uid, i, correct=i != 0)
    daily = daily_set(uid)
    for i in range(4):
        item(daily, i + 1, correct=i != 0)
    last = bank(uid, 5, correct=None) if source == "bank" else item(daily, 5, correct=None)
    db.session.commit()
    assert evaluation.collect(uid)["themes"][THEME]["to_next"] == 1
    assert THEME not in get_level_by_theme(uid)
    if source == "legacy":
        assert submit_answer(last.id, answer)["success"]
        assert not submit_answer(last.id, "4")["success"]
    else:
        with client.session_transaction() as session:
            session["_user_id"] = str(uid)
            session["_fresh"] = True
        key = last.task_id if source == "bank" else last.id
        url = f"/daily_tasks/{key}/submit_ai?source={source}"
        body = {"user_answer": answer, "user_solution": "Складываю два одинаковых числа, прибавляю два к двум."}
        assert client.post(url, json=body).status_code == 200
        assert client.post(url, json=body).status_code == 409
    level = get_level_by_theme(uid)[THEME]
    assert level["mu"] == expected
    assert level["last10_level"] == 2  # actual difficulty, not the requested level 3
    assert level["last10_correct"] == 7 + (answer == "4")
    assert get_state(uid)["by_section"]["algebra"]["mu"] == (expected + 1) / 2
    assert user_level(uid, THEME) == user_level(uid, TITLE) == expected
    assert student.prep_state["learning_goal"] == "score"
    assert evaluation.evaluate_user(uid)["answered_total"] == 10
    assert get_level_by_theme(uid)[THEME] == level


def test_grade_identity_metadata_owner_and_ungraded_rows(student):
    uid = student.user_id
    direct = bank(uid, 1)
    direct.answered_at = None
    direct.issued_date -= timedelta(days=1)
    bank(uid, 2, topic="probnik:2025")
    bank(uid, 3).is_correct = None
    daily = daily_set(uid)
    item(daily, 1, task_id=direct.task_id, correct=False)  # legacy mirror
    item(daily, 2).gemini_spec_json = None
    lost = item(daily, 3)
    lost.gemini_spec_json = "bad-json"
    lost.topic, lost.subtopic = "algebra", TITLE
    item(daily, 4).is_flagged = True
    item(daily, 5).is_calibration = True
    item(daily, 6).is_correct = None
    item(daily, 7, level=8)
    other = daily_set(uid, grade=10, offset=1)
    item(other, 1, tid="G10_T07").gemini_spec_json = None
    db.session.commit()
    result = evaluation.evaluate_user(uid)
    assert result["answered_total"] == 4
    assert set(result["themes"]) == {THEME, "G10_T07"}
    assert result["themes"][THEME]["answered"] == result["themes"][THEME]["correct_total"] == 3
    assert result["themes"]["G10_T07"]["answered"] == 1
    assert result["themes"]["G10_T07"]["title"] != result["themes"][THEME]["title"]


def test_new_measurement_ignores_old_blocks_until_ten_new_answers(student):
    from services.level_engine import get_level_by_theme
    uid = student.user_id
    for i in range(10):
        bank(uid, i)
    db.session.commit()
    assert evaluation.evaluate_user(uid)["themes"][THEME]["level"] == 3
    marker = (datetime.utcnow() - timedelta(hours=1)).isoformat() + "+00:00"
    measured = {"mu": 1, "measured_at": marker, "n": 1}
    student.level_by_theme = json.dumps({THEME: measured})
    daily = daily_set(uid)
    for i in range(9):
        item(daily, i+1, level=3)
    db.session.commit()
    data = evaluation.evaluate_user(uid, force=True)["themes"][THEME]
    assert data["answered"] == 19 and data["to_next"] == 1
    assert get_level_by_theme(uid)[THEME] == measured
    item(daily, 10, level=3)
    db.session.commit()
    assert evaluation.evaluate_user(uid)["themes"][THEME]["level"] == 4
    newer = get_level_by_theme(uid)[THEME]
    assert newer["mu"] == 4
    item(daily_set(uid, offset=1), 1, correct=False, stamp=datetime.utcnow())
    db.session.commit()
    assert evaluation.evaluate_user(uid)["themes"][THEME]["to_next"] == 9
    assert get_level_by_theme(uid)[THEME] == newer


def test_parallel_tenth_answers_keep_both_themes(app, student):
    from daily_tasks.services import submit_answer
    from services.level_engine import get_level_by_theme
    uid = student.user_id
    for i in range(9):
        for topic in (THEME, "G9_T16"):
            bank(uid, i, topic=topic)
    daily = daily_set(uid)
    rows = [item(daily, i, tid=t, correct=None) for i, t in enumerate((THEME, "G9_T16"), 1)]
    db.session.commit()
    ids = [row.id for row in rows]
    barrier = Barrier(2)

    def send(key):
        with app.app_context():
            # Same stale profile in two independent request sessions.
            assert not get_level_by_theme(uid)
            barrier.wait(timeout=10)
            return submit_answer(key, "4")["success"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(send, ids))
    db.session.expire_all()
    levels = get_level_by_theme(uid)
    assert {tid: levels[tid]["mu"] for tid in (THEME, "G9_T16")} == {THEME: 3, "G9_T16": 3}


def test_next_saved_set_uses_topic_even_when_global_level_is_high(student, monkeypatch):
    from curator import monthly_cycle
    from daily_tasks.services import submit_answer
    from services.daily_task_rotation import pick_daily_set
    from services.level_engine import get_state, get_level_by_theme

    uid = student.user_id
    student.level_mu = 4
    student.level_by_theme = json.dumps({THEME: {"mu": 3}})
    previous = daily_set(uid, offset=1)
    for pos in range(1, 10):
        item(previous, pos, correct=False, level=3)
    last = item(previous, 10, correct=None, level=3)
    for number in range(1, 5):
        db.session.add(DailyTaskBank(subtopic=THEME, section="algebra", level=number,
                                     statement=f"Unique L{number} for this student",
                                     answer="4", solution="2+2"))
    db.session.commit()
    assert submit_answer(last.id, "3")["success"]
    assert get_level_by_theme(uid)[THEME]["mu"] == 1
    assert get_state(uid)["level"] >= 3
    monkeypatch.setattr(monthly_cycle, "get_cycle_info",
                        lambda user: {"active": True, "current_theme": THEME})
    monkeypatch.setenv("DAILY_BANK_PRIORITY", "1")
    result = pick_daily_set(uid, max_tasks=1)
    assert result["count"] == 1
    chosen = db.session.get(DailyTaskItem, result["tasks"][0]["task_id"])
    assert chosen.difficulty_level == 1
    assert chosen.task_text == "Unique L1 for this student"


@pytest.mark.parametrize("level,correct,new", [
    (4, 10, 4), (3, 8, 4), (3, 7, 3), (3, 6, 3), (3, 5, 2),
    (3, 4, 2), (4, 3, 2), (4, 2, 2), (4, 1, 1), (1, 0, 1),
])
def test_practice_thresholds(level, correct, new):
    assert evaluation.verdict(level, correct) == new


def test_direct_bank_lesson_completed_once_by_last_answer(student, client, monkeypatch):
    from curator import session_plan as plan
    from daily_tasks import services

    uid = student.user_id
    # День платформы не совпадает с локальным днём процесса.
    today = datetime.utcnow().date() + timedelta(days=2)
    monkeypatch.setattr(services, "today_in_user_tz", lambda: today)
    lesson = plan.current_lesson(uid)
    assert lesson["lesson_type"] == "practice"
    old, first, last = [bank(uid, i, correct=None) for i in range(3)]
    old.issued_date = today - timedelta(days=1)
    db.session.commit()
    with client.session_transaction() as session:
        session["_user_id"] = str(uid)
        session["_fresh"] = True

    def submit(issue, answer):
        return client.post(f"/daily_tasks/{issue.task_id}/submit_ai?source=bank",
                           json={"user_answer": answer, "user_solution": "Складываю два и два."})

    assert submit(old, "4").status_code == 200
    assert submit(first, "4").status_code == 200
    assert plan._current_assigned(uid)["id"] == lesson["id"]
    assert submit(last, "3").status_code == 200
    assert not last.is_correct
    assert submit(last, "4").status_code == 409
    assert not plan.maybe_complete_bank_practice(uid, last.id)
    assert not plan.maybe_complete_bank_practice(uid, old.id)
    assert plan.current_lesson(uid) is None
    only, = plan._lessons(uid)
    assert only["id"] == lesson["id"] and only["status"] == "completed"
    assert only["completed_set_id"] is None


def test_bank_completion_rejects_paper_different_owner_and_mirrored_set(student):
    from curator import session_plan as plan
    uid = student.user_id
    lesson = plan.current_lesson(uid)
    paper = bank(uid, 1, topic="probnik:mock")
    db.session.commit()
    assert not plan.maybe_complete_bank_practice(uid, paper.id)
    paper.subtopic = THEME  # второй признак пробника остался в самой задаче банка
    db.session.commit()
    assert evaluation.collect(uid)["answered_total"] == 0
    assert not plan.maybe_complete_bank_practice(uid, paper.id)
    db.session.get(DailyTaskBank, paper.task_id).subtopic = THEME
    db.session.commit()
    assert not plan.maybe_complete_bank_practice(uid, paper.id + 100)
    item(daily_set(uid), 1, correct=None, task_id=paper.task_id)
    db.session.commit()
    assert not plan.maybe_complete_bank_practice(uid, paper.id)
    assert plan._current_assigned(uid)["id"] == lesson["id"]
