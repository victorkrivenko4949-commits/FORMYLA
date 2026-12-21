"""Contract for individually selected exercises, independent of full papers."""
from datetime import datetime
from pathlib import Path

from services import daily_archive as archive, daily_olympiad as daily
from services.theme_registry import themes_of_grade


def test_supplemental_cards_are_available_without_unlocking_other_problems():
    from services.real_probnik import _SHARED_QUALIFIERS
    seen = {}
    full = set()
    individual = set()
    for (slug, grade), cards in daily._practice_data().items():
        options = daily.practice_variants(slug, grade, include_individual=True)
        codes = {row["code"] for row in daily.practice_options(slug, grade)}
        approved = daily._reviewed_by_uid(slug, grade)
        assert cards and cards.keys() <= approved.keys(), (slug, grade, cards.keys() - approved.keys())
        by_uid = {}
        full.update(codes)
        for option in options:
            if option.get("individual"):
                assert option["code"] not in codes
                individual.add(option["code"])
                assert all(row["uid"] in cards for row in option["variant"]["tasks"])
            for task in option["variant"]["tasks"]:
                by_uid[task["uid"]] = task
        themes = set(themes_of_grade(grade))
        for uid, metadata in cards.items():
            theme, card = approved[uid]
            row = by_uid[uid]
            if uid in seen:
                other_slug, other_grade, other_row = seen[uid]
                assert other_slug == slug == "kurchatov"
                assert row["round"] == "Отборочный этап" and not card.get("individual")
                assert dict(row, grade=other_row["grade"]) == other_row
                assert any(y == row["year"] and {g1, g2} == {grade, other_grade}
                           and doc == row["source"].split("#")[0]
                           for y, g1, g2, doc in _SHARED_QUALIFIERS)
            seen[uid] = slug, grade, row
            assert str(row["grade"]) == str(grade)
            assert card["text"] == row["text"] and theme == metadata["theme_id"] and theme in themes
            assert card["hint"] == metadata["method"] and card["hint"].strip()
            assert not {"solution", "answer", "source", "skill"}.intersection(card)
            if row.get("fig_statement"):
                path = card.get("image") or card.get("diagram")
                assert path and (Path(__file__).resolve().parents[1] / path.lstrip("/")).is_file()
            proof = archive._review(row)
            assert proof["source"] and proof["solution"] and proof["answer"]
    assert daily._EXTRA_PAPERS <= full
    assert individual and full.isdisjoint(individual)
    assert "real-formula-unity-2019-finalpg9wdj-g5" not in full


def test_standalone_card_review_requires_completed_training(app, monkeypatch):
    from models import User, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from daily_tasks.services import today_in_user_tz

    user = User(email="standalone@example.test", nickname="standalone", role="student")
    db.session.add(user)
    db.session.flush()
    uid = user.id
    training = DailyTaskSet(user_id=uid, target_date=today_in_user_tz(), status="ready")
    db.session.add(training)
    db.session.flush()
    item = DailyTaskItem(daily_set_id=training.id, position=1, task_text="2 + 2",
                         correct_answer="4", solution="Дважды два", status="approved")
    db.session.add(item)
    db.session.commit()
    context = dict(status="applied", slug="vysshaya-proba", grade=11, reviewed_tasks=0,
                   practice_examples=4, profile_version=1)
    monkeypatch.setattr(archive, "daily_context", lambda user_id: context)
    theme = next(iter(daily._examples_by_topic(context["slug"], 11)))
    dashboard = dict(daily_context=context, daily_set_id=training.id,
                     items=[dict(id=item.id, subtopic=theme)])
    example = daily.archive_example(context, dashboard["items"])
    assert example["individual"] and example["hint"]
    token = archive.sign_exercise(uid, dashboard, example)
    assert token and archive.exercise_review(uid, token) is None
    item.user_answer = "4"
    item.answered_at = datetime.utcnow()
    db.session.commit()
    proof = archive.exercise_review(uid, token)
    assert proof["answer"] and proof["solution"] and proof["source"]
    assert archive.exercise_review(uid + 1, token) is None
    context.update(grade=9)
    assert archive.exercise_review(uid, token) is None
