"""A complete older SQL bank must not hide a new reviewed technique."""
from datetime import date
import json
from pathlib import Path


def test_missing_method_with_full_sql_bank(app, monkeypatch):
    from daily_tasks import formyla_bank as bank
    from models import BankIssue, DailyTaskBank, User, db
    from services.daily_bank_link import item_spec, linked_task_id
    from services.daily_olympiad import _exercise_id, _related_exercise, practice_options
    from services.practice_mix import avoid_recent_example
    from services.theme_registry import section_of_theme, theme_title

    cases = {"G7_T16": "mmo", "G8_T06": "vysshaya-proba", "G9_T16": "rosatom",
             "G10_T05": "phystech", "G11_T18": "spbgu", "G6_T17": "matprazdnik"}
    mapping = {(int(th[1:th.index("_")]), theme_title(th)): th for th in cases}
    monkeypatch.setenv("DAILY_BANK_PRIORITY", "1")
    user = User(email="older-catalogue@example.invalid", nickname="older-catalogue",
                role="student")
    db.session.add(user)
    lines = (Path(__file__).resolve().parents[2] / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
    for pos, line in enumerate(lines[:18891], 1):
        row = json.loads(line)
        th = mapping.get((row["grade"], row["topic"]))
        if th and row["level"] == 2:
            db.session.add(DailyTaskBank(subtopic=th, section=section_of_theme(th),
                                         level=2, statement=row["task_text"],
                                         answer=row["correct_answer"], solution=row["solution"],
                                         position=pos, source_model="test"))
    db.session.commit()
    for (grade, topic), th in mapping.items():
        slug = cases[th]
        ctx = dict(grade=grade, olympiad_slug=slug, preferred_round="final")
        opts = dict(grade=grade, topic=topic, user_id=user.id, day_seed=7, level=2)
        monkeypatch.setattr(bank, "_fallback_disabled", lambda: False)
        tasks = bank.get_tasks(**opts, count=3, olympiad_slug=slug, use_plan_grade=True)
        assert len(tasks) == 3 and all(t.get("bank_task_id") for t in tasks)

        def pick(recent=(), excluded=()):
            return avoid_recent_example(tasks, ctx, **opts, on_date=date(2026, 12, 21),
                                        recent=set(recent), exclude_texts=set(excluded))

        result = pick()
        assert result[:2] == tasks[:2] and len(result) == len(tasks)
        added = result[-1]
        assert (added["grade"], added["topic"], added["level"]) == (grade, topic, 2)
        assert linked_task_id(item_spec(added)) is None
        card = _related_exercise(slug, grade, th, added["task_text"])
        codes = {entry["code"] for entry in practice_options(slug, grade)}
        assert card and card["skill"] and (card.get("individual") or card["code"] in codes)
        # A second method is now available for some classes. Exercise every
        # reserve before asserting that the unchanged SQL set is returned.
        used, seen = set(), set()
        while result != tasks:
            candidate = result[-1]
            assert result[:2] == tasks[:2]
            assert candidate["level"] == 2 and candidate["task_text"] not in used
            other = _related_exercise(slug, grade, th, candidate["task_text"])
            assert other and other["skill"] and (other.get("individual") or other["code"] in codes)
            used.add(candidate["task_text"])
            seen.add(_exercise_id(other))
            result = pick(excluded=used)
        assert pick(recent=seen) == tasks
        assert pick(excluded=used) == tasks
        monkeypatch.setattr(bank, "_fallback_disabled", lambda: True)
        assert pick() == tasks
    assert not BankIssue.query.count()
