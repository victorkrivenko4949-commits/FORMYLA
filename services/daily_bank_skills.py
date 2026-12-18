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


@lru_cache(maxsize=2)
def _grade_methods(grade):
    """Only links from an independently checked training statement to a real paper."""
    try:
        if grade not in (10, 11):
            return {}
        return json.loads(SKILLS.with_name(f"G{grade}_METHOD_LINKS.json").read_bytes())
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("Reviewed grade %s methods unavailable", grade)
        return {}


def archive_method(slug, grade, topic, text):
    key = hashlib.sha256(statement_key(text).encode("utf-8")).hexdigest()
    note = _grade_methods(grade).get(key)
    if note and note["theme_id"] == topic and any(ref["slug"] == slug for ref in note["archive"]):
        return note
    return None


def applies_to(olympiad_slug, grade, topic, level):
    if level not in (1, 2, 3):
        return False
    from services.daily_bank_source import theme_id_for
    if grade in (10, 11) and olympiad_slug in ("kurchatov", "rosatom"):
        theme = theme_id_for(grade, topic)
        if theme == "G10_T07":
            return True
        return any(note["theme_id"] == theme and note["level"] == level
                   and any(ref["slug"] == olympiad_slug for ref in note["archive"])
                   for note in _grade_methods(grade).values())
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
    if grade in (10, 11):
        # Only rank the already filtered, fresh rows. A different paper, class
        # or level cannot become a priority through a substring match.
        target = _grade_ten_first().get((olympiad_slug, level)) if grade == 10 else None
        priority = {
            key for key, note in _grade_methods(grade).items()
            if note["level"] == level and any(ref["slug"] == olympiad_slug for ref in note["archive"])
        }

        def rank(task):
            text = _statement(task)
            if text == target:
                return 0
            return 1 if hashlib.sha256(text.encode("utf-8")).hexdigest() in priority else 2

        return sorted(fresh, key=rank)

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
