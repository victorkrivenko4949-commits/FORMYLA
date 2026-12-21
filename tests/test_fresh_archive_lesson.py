"""Only replace an exercise if the seven-day exclusion hides a stage match."""
from datetime import date, datetime, timedelta
import json

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_math_normalize import normalize_math_full
from services.practice_mix import avoid_recent_example
from services.practice_strategy import stage_for
from services.theme_registry import theme_title


def items(tasks):
    return [dict(id=i, topic=t["topic"], text=normalize_math_full(t["task_text"]))
            for i, t in enumerate(tasks, 1)]


@pytest.fixture
def lessons(monkeypatch):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    ctx = dict(olympiad_slug="kurchatov", grade=9, profile_version=12,
               preferred_round="qualifying")
    opts = dict(grade=9, level=3, user_id=1, olympiad_slug="kurchatov",
                preferred_round="qualifying", use_plan_grade=True, count=5)
    first = bank.get_tasks(topic=theme_title("G9_T07"), day_seed=1, **opts)
    past = {t["text"] for t in items(first)}
    today = bank.get_tasks(topic=theme_title("G9_T05"), day_seed=3, exclude_texts=past, **opts)
    args = dict(grade=9, topic=theme_title("G9_T05"), level=3, user_id=1,
                day_seed=3, exclude_texts=past, on_date=date(2026, 12, 23))
    return ctx, first, today, args


def test_reuse_the_same_saved_history_for_practice_and_card(app, lessons):
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import BankIssue, User, db
    ctx, first, today, args = lessons
    user = User(email="fresh9@example.invalid", nickname="fresh9", role="student")
    db.session.add(user)
    db.session.flush()
    args["user_id"] = user.id
    row = DailyTaskSet(user_id=user.id, target_date=args["on_date"] - timedelta(days=7),
                       status="ready", class_level=9, triggered_by="formyla_bank",
                       generated_at=datetime.utcnow(), olympiad_context=json.dumps(ctx))
    db.session.add(row)
    db.session.flush()
    for task in items(first):
        db.session.add(DailyTaskItem(daily_set_id=row.id, position=task["id"],
                                     topic=task["topic"], task_text=task["text"]))
    db.session.commit()
    profile = dict(ctx, status="applied", slug="kurchatov", practice_examples=1)

    def card(tasks, day=args["on_date"]):
        return daily.archive_example(profile, items(tasks), set_grade=9, user_id=user.id, on_date=day)

    yesterday = card(first, row.target_date)
    old = card(today)
    assert yesterday.get("skill") and not old.get("skill")
    result = avoid_recent_example(today, ctx, **args)
    changed, = [i for i in range(len(today)) if result[i] != today[i]]
    blocked = daily._pick_archive(profile, [items(today)[changed]], args["on_date"], set())
    assert daily._exercise_id(blocked) == daily._exercise_id(yesterday)
    assert len(result) == len(today) == 5
    assert (result[changed]["topic"], result[changed]["level"]) == (args["topic"], 3)
    assert len({t["text"] for t in items(first + result)}) == 10
    current = card(result)
    assert current["practice_id"] == changed + 1 and current["skill"]
    assert daily._exercise_id(current) != daily._exercise_id(yesterday)
    assert stage_for(current["label"]) == "qualifying"
    assert avoid_recent_example(result, ctx, **args) == result
    assert not BankIssue.query.filter_by(user_id=user.id).count()
    assert DailyTaskSet.query.filter_by(user_id=user.id).count() == 1

    # On the eighth day the original link is valid again.
    args["on_date"] += timedelta(days=1)
    assert avoid_recent_example(today, ctx, **args) == today
    assert daily._exercise_id(card(today, args["on_date"])) == daily._exercise_id(yesterday)


def test_refuse_reserves_and_unrelated_students(lessons, monkeypatch):
    ctx, first, today, args = lessons
    profile = dict(ctx, slug="kurchatov")
    recent = daily._pick_archive(profile, items(first), args["on_date"] - timedelta(days=2), set())
    monkeypatch.setattr(daily, "recent_archive_ids", lambda *a: {daily._exercise_id(recent)})
    result = avoid_recent_example(today, ctx, **args)
    good, = [t for t in result if t not in today]
    for wrong in (dict(good, grade=10), dict(good, topic=first[0]["topic"]),
                  dict(good, level=4), today[0], first[0]):
        monkeypatch.setattr(bank, "fresh_level_candidates", lambda *a, **kw: [wrong])
        assert avoid_recent_example(today, ctx, **args) == today
    monkeypatch.setattr(bank, "fresh_level_candidates", lambda *a, **kw: [good])
    old = args["exclude_texts"] | {normalize_math_full(good["task_text"])}
    assert avoid_recent_example(today, ctx, **dict(args, exclude_texts=old)) == today
    for changes in (dict(grade=11), dict(olympiad_slug="other"), dict(preferred_round=None)):
        assert avoid_recent_example(today, dict(ctx, **changes), **args) == today
    assert avoid_recent_example(today[:1], ctx, **args) == today[:1]


def test_save_the_blocked_exercise_for_the_return_visit(monkeypatch):
    """Two qualifying links are enough for two lessons if one is held back."""
    monkeypatch.setattr(bank, "_from_main_bank", lambda *a, **kw: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    profile = dict(olympiad_slug="kurchatov", grade=8, preferred_round="qualifying")
    ctx = dict(profile, slug="kurchatov")
    opts = dict(grade=8, topic=theme_title("G8_T12"), level=4, user_id=1)
    args = dict(olympiad_slug="kurchatov", preferred_round="qualifying", use_plan_grade=True)
    start = date(2026, 12, 21)
    first = bank.get_tasks(**opts, **args, count=5, day_seed=10)
    original = daily._pick_archive(ctx, items(first), start, set())
    assert original["skill"]
    recent = {daily._exercise_id(original)}
    monkeypatch.setattr(daily, "recent_archive_ids", lambda *a: recent)
    changed = avoid_recent_example(first, profile, **opts, on_date=start,
                                   day_seed=10, exclude_texts=set())
    selected = daily._pick_archive(ctx, items(changed), start, recent)
    assert selected.get("skill") and stage_for(selected["label"]) == "qualifying"
    assert daily._exercise_id(selected) not in recent

    later = start + timedelta(days=19)
    excluded = {t["text"] for t in items(changed)}
    next_set = bank.get_tasks(**opts, **args, count=10, day_seed=29, exclude_texts=excluded)
    assert len({t["text"] for t in items(changed + next_set)}) == 15
    returned = daily._pick_archive(ctx, items(next_set), later, set())
    assert returned.get("skill") and daily._exercise_id(returned) == daily._exercise_id(original)
