"""The selected year's paper is complete and the link points to the exact exercise."""
import hashlib
import json
from pathlib import Path

import pytest

from services import daily_olympiad as daily
from services.daily_archive import _review
from services.daily_bank_keys import statement_key
from services.daily_bank_skills import applies_to
from services.daily_bank_source import theme_id_for
from services.practice_strategy import stage_for

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_bytes())


@pytest.mark.parametrize("slug,grade,count", [
    ("kurchatov", 9, 27), ("kurchatov", 10, 27), ("rosatom", 10, 79),
])
def test_reviewed_papers_with_and_without_images(slug, grade, count):
    options = daily.practice_options(slug, grade)
    assert len({o["code"] for o in options}) == len({o["label"] for o in options}) == count
    # В варианте СтатГрада 2017 года по четыре задачи.
    assert all(o["count"] >= (4 if o["year"] == 2017 else 5) and str(o["year"]) in o["label"] for o in options)
    assert any(o["images"] for o in options)
    assert any(not o["images"] for o in options)
    for paper in daily.practice_variants(slug, grade):
        for task in paper["variant"]["tasks"]:
            assert task["answer"] and task["source"] and task["solution"]
            assert str(task["grade"]) == str(grade) and task["status"] != "needs_review"


def test_recommended_exercise_uses_trained_method_and_stays_within_chosen_paper():
    from daily_tasks.math_normalize import normalize_math_full
    from utils.math_text_fixer import wrap_bare_math

    links = read("data/daily_archive_links.json")
    methods = read("data/G10_METHOD_LINKS.json") | read("data/G11_METHOD_LINKS.json")
    expected = set(methods) | set().union(*(group.keys() for group in links.values()))
    by_key = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        key = hashlib.sha256(statement_key(task["task_text"]).encode()).hexdigest()
        if key in expected:
            assert key not in by_key
            by_key[key] = task
    assert by_key.keys() == expected
    for slug, group in links.items():
        for key, entry in methods.items():
            refs = [ref for ref in entry["archive"] if ref["slug"] == slug]
            if refs:
                group[key] = dict(theme_id=entry["theme_id"], level=entry["level"], options=refs)
        for key, rule in group.items():
            task = by_key[key]
            grade = task["grade"]
            assert rule["level"] == task["level"]
            assert rule["theme_id"] == theme_id_for(grade, task["topic"])
            assert applies_to(slug, grade, rule["theme_id"], task["level"])
            context = dict(status="applied", slug=slug, grade=grade, reviewed_tasks=1)
            item = dict(topic=task["topic"], id=454, text=wrap_bare_math(task["task_text"]))
            result = daily.archive_example(context, [dict(topic=task["topic"], id=3), item])
            assert result and result["practice_id"] == 454 and result["skill"], rule
            saved = normalize_math_full(task["task_text"])
            saved_key = hashlib.sha256(statement_key(saved).encode()).hexdigest()
            assert rule.get("saved_key", key) == saved_key
            rendered = dict(item, text=wrap_bare_math(saved))
            assert daily.archive_example(context, [rendered]) == result
            assert not {"solution", "answer", "source"} & result.keys()
            index = daily._reviewed_by_uid(slug, grade)
            for ref in rule["options"]:
                assert ref["uid"] in index, (grade, slug, rule)
                stage = stage_for(index[ref["uid"]][1]["label"])
                if stage:
                    same_stage = daily.archive_example(dict(context, preferred_round=stage), [item])
                    assert same_stage["skill"] and stage_for(same_stage["label"]) == stage
            actual = index[rule["options"][0]["uid"]][1]
            assert all(result[field] == actual[field] for field in ("number", "text", "code", "image"))
            other_topic = "G%d_T03" % grade
            if rule["theme_id"] == other_topic:
                other_topic = "G%d_T02" % grade
            assert not (daily.archive_example(context, [dict(item, topic=other_topic)]) or {}).get("skill")


def test_reviewable_sources_are_direct_and_proofs_complete():
    for slug, grade in (("kurchatov", 9), ("kurchatov", 10), ("kurchatov", 11), ("rosatom", 10)):
        approved = daily._reviewed_by_uid(slug, grade)
        for option in daily.practice_variants(slug, grade):
            for task in option["variant"]["tasks"]:
                if task["uid"] in approved:
                    solution = _review(task)
                    assert solution and solution["source"] and solution["solution"], task["uid"]
