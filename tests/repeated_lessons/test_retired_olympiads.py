"""An issued exercise is history, never a new training target or an open catalogue."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path

import pytest

from services import daily_archive as archive, daily_olympiad as daily, real_probnik
from services.olympiad_history import issued_card
from services.olympiad_scope import is_retired_olympiad


ROOT = Path(__file__).resolve().parents[2] / "data"
REMOVED = [
    ("pvg", "pokori-vorobievy-gory", "Покори Воробьёвы горы!", (5, 4, 5, 4, 14, 3, 3)),
    ("turgor", "turnir-gorodov", "Турнир городов", (0, 0, 0, 2, 13, 3, 3)),
]


def rows(key):
    return json.loads((ROOT / "olympiad_history" / f"{key}.json").read_bytes())


def stamp(slug, task):
    return dict(olympiad_slug=slug, grade=int(task["grade"]), profile_version=1,
                archive_choice=["archive-" + task["uid"], task["num"]])


@pytest.mark.parametrize("key,slug,name,counts", REMOVED)
def test_preserved_cards_never_participate_in_new_work(monkeypatch, key, slug, name, counts):
    from routes import olymp_catalog
    from services.daily_bank_skills import method_links

    cards = rows(key)
    assert Counter(int(t["grade"]) for t in cards) == Counter(
        {grade: n for grade, n in enumerate(counts, 5) if n})
    assert len(cards) == len({t["uid"] for t in cards}) == sum(counts)
    index = json.loads((ROOT / "olymp_catalog/_index.json").read_bytes())
    assert key not in {e["slug"] for e in index}
    assert not (ROOT / "olymp_catalog" / f"{key}.json").exists()
    monkeypatch.setitem(olymp_catalog._cache, "_index", [*index, {"slug": key}, {"slug": slug}])
    for alias in (key, slug, name):
        assert is_retired_olympiad(alias)
        monkeypatch.setitem(olymp_catalog._cache, alias, cards)
        assert not olymp_catalog._slug_ok(alias)
        assert not olymp_catalog._load(alias)
        assert not real_probnik._load_catalog(alias)
        assert alias not in method_links()
        for grade in range(5, 12):
            assert daily.profile_for(alias, grade, freq=True) is None
            assert daily.profile_for(alias, grade, freq=False) is None
            assert daily.topic_stats(alias, grade) is None
            assert not daily._reviewed_by_uid(alias, grade)
            assert not daily.practice_variants(alias, grade, include_individual=True)
            ctx = dict(slug=alias, status="applied", grade=grade, practice_examples=1)
            assert daily.archive_example(ctx, [{"grade": grade}]) is None
    for task in cards:
        original = stamp(slug, task)
        saved, meta = issued_card(original)
        assert saved == task and meta["method"] and meta["olympiad"] == key
        assert "#page=" in archive._review(saved)["source"]
        assert not issued_card(dict(original, grade=12))
        assert not issued_card(dict(original, olympiad_slug="kurchatov"))
        assert not issued_card(dict(original, archive_choice=[original["archive_choice"][0], "-1"]))
        assert not issued_card(dict(original, archive_choice=[]))


@pytest.mark.parametrize("key,slug,name,counts", REMOVED)
@pytest.mark.parametrize("mode", ["set", "bank"])
def test_continue_only_the_saved_exercise(app, key, slug, name, counts, mode):
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from daily_tasks.services import today_in_user_tz
    from models import BankIssue, DailyTaskBank, User, db

    task = next((t for t in rows(key) if t.get("source_note")), rows(key)[0])
    original = stamp(slug, task)
    student = User(email="issued@example.invalid", role="student", nickname="issued")
    db.session.add(student)
    db.session.flush()
    uid = student.id
    date = today_in_user_tz()
    grade = original["grade"]
    saved = json.dumps(original)
    if mode == "set":
        day = DailyTaskSet(user_id=uid, target_date=date, status="ready", olympiad_context=saved)
        db.session.add(day)
        db.session.flush()
        item = DailyTaskItem(daily_set_id=day.id, position=1, task_text="2 + 2",
                             correct_answer="4", solution="Дважды два", status="approved")
        db.session.add(item)
        db.session.flush()
        owner, ref = day, item.id
    else:
        bank = DailyTaskBank(subtopic=f"G{grade}_T07", section="algebra", level=1,
                             statement="3 + 3", answer="6", solution="Дважды три",
                             position=1, source_model="test")
        db.session.add(bank)
        db.session.flush()
        item = BankIssue(task_id=bank.id, user_id=uid, issued_date=date,
                         subtopic=bank.subtopic, level=bank.level, olympiad_context=saved)
        db.session.add(item)
        owner, ref = item, bank.id
    db.session.commit()
    ctx = dict(status="applied", slug=slug, grade=grade, practice_examples=1, profile_version=1)
    data = dict(daily_context=ctx, class_level=grade, items=[dict(id=ref)],
                daily_set_id=day.id if mode == "set" else None)
    card = dict(code=original["archive_choice"][0], number=task["num"], text=task["text"])
    before = archive.sign_exercise(uid, data, card)
    data["daily_context"] = daily.daily_context(uid)
    assert data["daily_context"]["status"] == "no_olympiad"
    assert not archive.saved_exercise(uid + 1, data)
    assert not archive.saved_exercise(uid, dict(data, class_level=12))
    example, token = archive.saved_exercise(uid, data)
    assert example["saved_name"] == name and example["text"] == task["text"]
    if task.get("source_note"):
        assert "MathUs" in example["label"]
    assert token == before and not archive._completed_exercise(uid, token)
    item.user_answer = "1"
    item.answered_at = datetime.utcnow()
    db.session.commit()
    assert archive._completed_exercise(uid, token)[1] == task
    assert not archive._completed_exercise(uid + 1, token)
    assert owner.olympiad_context == saved
    owner.olympiad_context = json.dumps(dict(original, archive_choice=[]))
    db.session.commit()
    assert not archive.saved_exercise(uid, data)
    assert not archive._completed_exercise(uid, token)
