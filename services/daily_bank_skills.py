"""Reviewed methods and first exercises for the olympiad inequalities pilots."""
import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path

from services.daily_bank_keys import statement_key

SKILLS = Path(__file__).resolve().parents[1] / "data/daily_bank_skills.json"
PILOT = "G9_T07"


@lru_cache(maxsize=1)
def _load():
    try:
        return json.loads(SKILLS.read_text(encoding="utf-8"))[PILOT]
    except (OSError, ValueError, KeyError, TypeError):
        logging.getLogger(__name__).exception("Reviewed skills unavailable")
        return {}


def applies_to(olympiad_slug, grade, topic, level):
    if level not in (1, 2, 3):
        return False
    from services.daily_bank_source import theme_id_for
    if grade == 10 and olympiad_slug in ("kurchatov", "rosatom"):
        return theme_id_for(grade, topic) == "G10_T07"
    return grade == 9 and olympiad_slug == "kurchatov" and theme_id_for(grade, topic) == PILOT


@lru_cache(maxsize=1)
def _grade_ten_first():
    try:
        by_slug = json.loads(SKILLS.with_name("G10_T07_FIRST.json").read_bytes())
        return {(slug, step["level"]): statement_key(step["text"])
                for slug, group in by_slug.items() for step in group["steps"]}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        logging.getLogger(__name__).exception("Reviewed grade ten exercises unavailable")
        return {}


def _statement(task):
    return statement_key((task.get("task_text") or task.get("statement"))
                         if isinstance(task, dict) else task.statement)


def _entry(row):
    text = _statement(row)
    level = row.get("level") if isinstance(row, dict) else row.level
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    info = _load().get(key)
    return info if info and info["level"] == level else {}


def order_practice(fresh, assigned, *, olympiad_slug=None, grade=9, level=None):
    """Only rank fresh candidates at the requested level. Keep all reserves.

    Prepare for the two-circle problem in the 2024 final: estimate an upper
    bound and construct a case of equality. Do not promise that every bank
    contains both skills.
    """
    if grade == 10:
        # Keep the shuffled order and level. Never reintroduce a seen statement.
        target = _grade_ten_first().get((olympiad_slug, level))
        if not target or any(_statement(task) == target for task in assigned):
            return fresh
        return sorted(fresh, key=lambda task: _statement(task) != target)

    used = set()
    covered = set()
    for task in assigned:
        info = _entry(task)
        if info.get("family"):
            used.add(info["family"])
        covered.update(info.get("skills", ()))

    pool = [(row, _entry(row)) for row in fresh]
    selected = []
    for skill in ("geometry_bound", "construction"):
        if skill in covered:
            continue
        for i, (row, info) in enumerate(pool):
            if skill in info.get("skills", ()) and info["family"] not in used:
                selected.append(row)
                used.add(info["family"])
                covered.update(info["skills"])
                pool.pop(i)
                break

    reserve = []
    for row, info in pool:
        family = info.get("family")
        if family and family in used:
            reserve.append(row)
        else:
            selected.append(row)
            if family:
                used.add(family)
    return selected + reserve
