"""An olympiad profile alone must never create a method link."""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_bank_keys import grade_of_theme, section_of_theme
from services.daily_bank_skills import applies_to
from services.daily_math_normalize import normalize_math_full
from services.practice_strategy import stage_for
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def cases():
    links = json.loads((ROOT / "data/daily_archive_links.json").read_bytes())
    result = defaultdict(set)
    for slug, group in sorted(links.items()):
        for cell in group.values():
            theme, level = cell["theme_id"], cell["level"]
            grade = grade_of_theme(theme)
            # Dedicated sequences have their own tests for first and repeat lessons.
            if (slug == "kurchatov" and grade >= 8) or (slug == "rosatom" and grade == 10):
                continue
            for ref in cell["options"]:
                _, card = daily._reviewed_by_uid(slug, grade)[ref["uid"]]
                result[slug, theme, level].add(stage_for(card["label"]))
    return result


def test_all_profiles_with_reviewed_originals_have_a_method():
    links = json.loads((ROOT / "data/daily_archive_links.json").read_bytes())
    profiles = set(daily.OLYMPIAD_PROFILES) | set(daily._freq_data()["olympiads"])
    profiles.update(daily._PREP_TO_CATALOG)
    for name in sorted(profiles):
        slug = daily.catalog_slug(name)
        for grade in range(1, 12):
            if not daily.profile_for(name, grade):
                continue
            pool = daily._reviewed_by_uid(name, grade)
            matches = [ref for cell in links.get(slug, {}).values()
                       if grade_of_theme(cell["theme_id"]) == grade for ref in cell["options"]]
            assert bool(matches) == bool(pool), (name, grade)
            assert all(ref["uid"] in pool for ref in matches)


def selection(slug, theme, level, stage, user):
    grade = grade_of_theme(theme)
    profile = daily.profile_for(slug, grade)
    assert profile and applies_to(slug, grade, theme, level)
    chosen = bank.get_tasks(grade, theme_title(theme), level, count=5, user_id=user,
                            day_seed=7, use_plan_grade=True, olympiad_slug=slug,
                            preferred_round=stage)
    assert len(chosen) == 5
    assert all(t["grade"] == grade and t["topic"] == theme_title(theme)
               and t["level"] == level for t in chosen)
    items = [dict(id=i, topic=t["topic"], text=normalize_math_full(t["task_text"]))
             for i, t in enumerate(chosen, 1)]
    ctx = dict(status="applied", slug=slug, grade=grade, preferred_round=stage,
               practice_examples=len(daily._extra_examples(daily.catalog_slug(slug), grade)),
               reviewed_tasks=(daily.topic_stats(slug, grade) or {}).get("n_reviewed"))
    card = daily.archive_example(ctx, items, set_grade=grade)
    assert card and card.get("skill"), (slug, theme, level, stage)
    if stage:
        assert stage_for(card["label"]) == stage
    assert not {"source", "solution", "answer"}.intersection(card)
    originals = daily._reviewed_by_uid(daily.catalog_slug(slug), grade)
    assert daily._exercise_id(card) in {daily._exercise_id(c) for _, c in originals.values()}
    assert daily.archive_example(ctx, items, set_grade=grade+1) is None
    return chosen, card


def test_available_method_links_and_catalogue_names(monkeypatch, cases):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *a, **kw: [])
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
    for (slug, theme, level), stages in cases.items():
        for stage in stages:
            chosen, card = selection(slug, theme, level, stage, 31)
            for alias, canonical in daily._PREP_TO_CATALOG.items():
                if canonical == slug:
                    assert selection(alias, theme, level, stage, 31) == (chosen, card)


def test_no_cross_olympiad_priority(monkeypatch):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *a, **kw: [])
    opts = dict(grade=10, topic=theme_title("G10_T07"), level=2, user_id=31,
                day_seed=7, use_plan_grade=True, preferred_round="final")
    assert not applies_to("no-such-event", 10, "G10_T07", 2)
    assert bank.get_tasks(**opts, olympiad_slug="no-such-event") == bank.get_tasks(**opts)
    # No link to a different class can make an ineligible card appear.
    assert daily.archive_example(dict(status="applied", slug="no-such-event", grade=10,
                                       practice_examples=1), bank.get_tasks(**opts)) is None


def test_table_only_and_aliases(app, monkeypatch, cases):
    from models import BankIssue, DailyTaskBank, User, db
    from services.daily_bank_source import theme_id_for

    monkeypatch.setenv("DAILY_BANK_PRIORITY", "1")
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: True)
    user = User(email="catalogue-methods@example.invalid", nickname="catalogue-methods",
                role="student")
    db.session.add(user)
    pick = {}
    for (slug, topic, level), stages in cases.items():
        pick.setdefault(slug, (topic, level, min(stages, key=str)))
    cells = {(topic, level) for topic, level, _ in pick.values()}
    for n, line in enumerate((ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines(), 1):
        row = json.loads(line)
        th = theme_id_for(row["grade"], row["topic"])
        if (th, row["level"]) in cells:
            db.session.add(DailyTaskBank(subtopic=th, section=section_of_theme(th) or "math",
                                         level=row["level"], statement=row["task_text"],
                                         answer=row["correct_answer"], solution=row["solution"],
                                         position=n, source_model="test"))
    db.session.commit()
    assert set(pick) == {"euler", "phystech", "mmo", "formula-unity", "vsosh", "spbgu",
                         "vysshaya-proba", "matprazdnik", "rosatom", "kurchatov", "lomonosov",
                         "turnir-gorodov", "pokori-vorobievy-gory"}
    for slug, (theme, level, stage) in pick.items():
        name = next((alias for alias, key in daily._PREP_TO_CATALOG.items()
                     if key == slug), slug)
        chosen, card = selection(name, theme, level, stage, user.id)
        assert all(t["source"] == "daily_task_bank" and t["bank_task_id"] for t in chosen)
        ctx = dict(olympiad_slug=name, grade=grade_of_theme(theme), preferred_round=stage)
        daily.record_archive_choice(ctx, chosen, date(2026, 12, 21), set())
        assert tuple(ctx["archive_choice"]) == daily._exercise_id(card)
    assert not BankIssue.query.count()
