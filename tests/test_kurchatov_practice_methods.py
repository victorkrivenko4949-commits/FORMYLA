"""First practice on real bank data. These tests do not require any network service."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from daily_tasks import formyla_bank as bank
from services import daily_olympiad as daily
from services.daily_archive import _review
from services.daily_bank_keys import reviewed_family, statement_key
from services.daily_bank_source import _proof_corrections, table_answer, table_solution
from services.practice_mix import adapt_practice
from services.practice_strategy import stage_for
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("grade,slug,levels", [
    (8, "kurchatov", (1, 2, 3, 4)),
    (9, "kurchatov", (4,)),
    (10, "kurchatov", (4,)),
    (11, "kurchatov", (4,)),
    (10, "rosatom", (4,)),
])
def test_reviewed_first_does_not_repeat_or_reveal_a_solution(monkeypatch, grade, slug, levels):
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    theme = "G8_T17" if grade == 8 else f"G{grade}_T07"
    title = theme_title(theme)
    context = dict(status="applied", slug=slug, grade=grade, practice_examples=1)
    for level in levels:
        for uid in (1, 12, 21, 86):
            opts = dict(grade=grade, topic=title, user_id=uid, level=level,
                        olympiad_slug=slug, day_seed=1)
            tasks = bank.get_tasks(**opts, use_plan_grade=True, count=5)
            assert {t["level"] for t in tasks} == {level}
            assert len({t["task_text"] for t in tasks}) == 5
            item = dict(tasks[0], id=999)
            card = daily.archive_example(context, [item])
            assert card["skill"] and card["practice_id"] == 999
            assert not {"solution", "answer", "source"}.intersection(card)
            assert not daily.archive_example(dict(context, grade=7), [item])
            first = {t["task_text"] for t in tasks}
            fresh = bank.get_tasks(**opts, use_plan_grade=True, count=5, exclude_texts=first)
            assert len(fresh) == 5 and not first.intersection(t["task_text"] for t in fresh)
            if grade != 8:
                continue
            for stage in ("qualifying", "final"):
                choice = daily.archive_example(dict(context, preferred_round=stage), [item])
                assert choice["skill"] and stage_for(choice["label"]) == stage
                assert choice["title"] == title
            for strategy in (dict(challenge_count=2), dict(review_count=2)):
                mixed = adapt_practice(tasks, strategy, exclude_texts=set(), **opts)
                assert mixed[0] == tasks[0] and len(mixed) == 5
                families = [reviewed_family(t["task_text"]) for t in mixed]
                assert families.count("bisector_8_12_15") <= 1


def test_shared_title_does_not_override_set_item_or_theme_grade():
    context = dict(status="applied", slug="kurchatov", grade=8, practice_examples=1)
    item = dict(topic=theme_title("G8_T17"), id=32)
    assert daily.archive_example(context, [item], set_grade="8")
    assert not daily.archive_example(context, [item], set_grade=7)
    for metadata in (dict(grade="7"), dict(class_level=7), dict(subtopic="G7_T17"),
                     dict(subtopic=item["topic"], topic="G7_T17")):
        wrong = dict(item, **metadata, id=31)
        assert not daily.archive_example(context, [wrong])
        assert daily.archive_example(context, [wrong, item])["practice_id"] == 32


def test_shared_paper_has_independent_grade_codes_and_requires_the_entire_source():
    from services.real_probnik import _include_shared_papers

    def paper(grade):
        return next(v for v in daily.practice_variants("kurchatov", grade)
                    if v["year"] == 2024 and stage_for(v["label"]) == "qualifying")

    ten, eleven = paper(10), paper(11)
    assert ten["code"] != eleven["code"]
    assert ten["count"] == eleven["count"] == 6
    rows = ten["variant"]["tasks"]
    assert [t["uid"] for t in rows] == [t["uid"] for t in eleven["variant"]["tasks"]]
    assert all(t["grade"] == "10" for t in rows)
    assert all(t["grade"] == "11" and _review(t) for t in eleven["variant"]["tasks"])
    for bad in [rows[:-1], rows[:-1] + [dict(rows[-1], source="another.pdf")],
                rows[:-1] + [rows[0]]]:
        group = {10: bad}
        _include_shared_papers("kurchatov", {(2024, "Отборочный этап", ""): group})
        assert 11 not in group


@pytest.mark.parametrize("slug,grade", [
    ("kurchatov", 8), ("kurchatov", 9), ("kurchatov", 10), ("kurchatov", 11), ("rosatom", 10)
])
def test_qualifying_exercise_survives_review_and_formatting(monkeypatch, slug, grade):
    from daily_tasks.math_normalize import normalize_math_full
    from services.daily_bank_skills import qualifying_links
    monkeypatch.setattr(bank, "_from_main_bank", lambda *args, **kwargs: [])
    theme = "G8_T17" if grade == 8 else f"G{grade}_T07"
    title = theme_title(theme)
    context = dict(status="applied", slug=slug, grade=grade,
                   practice_examples=1, preferred_round="qualifying")
    for level in range(1, 5):
        opts = dict(grade=grade, topic=title, user_id=42, level=level,
                    olympiad_slug=slug, day_seed=1)
        base = bank.get_tasks(**opts, use_plan_grade=True, count=5)
        selected = bank.get_tasks(**opts, use_plan_grade=True, count=5, preferred_round="qualifying")
        assert selected[0] == base[0]
        assert all(t["level"] == level for t in selected)
        assert len({t["task_text"] for t in selected}) == 5
        mixed = adapt_practice(selected, dict(review_count=2), exclude_texts=set(), **opts)
        def display(rows):
            return [dict(id=i, topic=title, text=normalize_math_full(row["task_text"]))
                    for i, row in enumerate(rows, 1)]
        for rows in (selected, mixed):
            card = daily.archive_example(context, display(rows))
            assert card.get("skill") and stage_for(card["label"]) == "qualifying"
        for key, rule in qualifying_links().get(slug, {}).items():
            if rule["theme_id"] != theme or rule["level"] != level:
                continue
            row = next(t for t in selected
                       if hashlib.sha256(statement_key(t["task_text"]).encode()).hexdigest() == key)
            card = daily.archive_example(context, display([row]))
            assert card["skill"] == rule["skill"]
            assert card["text"] == daily._reviewed_by_uid(slug, grade)[rule["uid"]][1]["text"]
            more = bank.get_tasks(**opts, use_plan_grade=True, count=5, preferred_round="qualifying",
                                  exclude_texts={row["task_text"]})
            assert row["task_text"] not in {t["task_text"] for t in more}


def test_originals_have_readable_exponents_page_references_and_working_hints():
    cards = {}
    for variant in daily.practice_variants("kurchatov", 8, include_individual=True):
        for row in variant["variant"]["tasks"]:
            cards[row["uid"][:8]] = row
    expected = {"c0da2925": 3, "f55a60af": 2, "b055189c": 4}
    for uid, page in expected.items():
        review = _review(cards[uid])
        assert review["origin"] == "Редакционный разбор"
        assert review["source"].endswith(f"#page={page}")
        assert daily._reviewed_by_uid("kurchatov", 8)[cards[uid]["uid"]][1]["hint"]
    proof = _review(cards["f55a60af"])["solution"]
    assert r"\frac{y}{x}=\frac{x}{2024}" in proof and "506k^2" in proof
    assert r"X\ne E" in cards["b055189c"]["text"]
    assert "195" in _review(cards["b055189c"])["solution"]


def test_proof_corrections_use_the_same_source_and_preserve_manual_edits(monkeypatch):
    corrections = _proof_corrections()
    seen = set()
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        row = json.loads(raw)
        key = hashlib.sha256(statement_key(row["task_text"]).encode()).hexdigest()
        if key not in corrections:
            continue
        assert key not in seen
        seen.add(key)
        assert row["solution"] == corrections[key]["solution"]
        assert row["level"] == corrections[key]["level"]
        record = SimpleNamespace(level=row["level"], statement=row["task_text"], solution="old\r\nproof",
                                 answer=corrections[key].get("previous_answer", row["correct_answer"]))
        prev = hashlib.sha256(b"old\nproof").hexdigest()
        with monkeypatch.context() as m:
            m.setitem(corrections[key], "previous", prev)
            assert table_solution(record) == row["solution"]
            assert table_answer(record) == row["correct_answer"]
            if "previous_answer" in corrections[key]:
                assert record.answer != table_answer(record)
                if record.answer == "144":
                    assert table_answer(record) == "36 и 144"
                record.answer = "teacher answer"
                assert table_answer(record) == "teacher answer"
                assert table_solution(record) == record.solution
                record.answer = corrections[key]["previous_answer"]
            record.level = 1
            assert table_solution(record) == record.solution
            record.level = row["level"]
            assert record.solution == "old\r\nproof"
            record.statement += " changed"
            assert table_solution(record) == "old\r\nproof"
            record.statement = row["task_text"]
            record.solution = "teacher revision"
            assert table_solution(record) == "teacher revision"
    assert len(seen) == 121 and seen == set(corrections)
    assert sum("previous_answer" in c for c in corrections.values()) == 30
    assert any(c.get("previous_answer") == "144" and c["answer"] == "36 и 144"
               for c in corrections.values())
