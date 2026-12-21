"""Rank fresh exercises with a reviewed method in the selected olympiad."""
import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path

from services.daily_bank_keys import PILOT_THEME, reviewed_pilot_skills, statement_key

SKILLS = Path(__file__).resolve().parents[1] / "data/daily_bank_skills.json"


@lru_cache(maxsize=1)
def method_links():
    """Same statement index for bank priority and the optional archive card."""
    try:
        links = json.loads(SKILLS.with_name("daily_archive_links.json").read_bytes())
        # DailyTaskItem renders some radicals and degree signs as TeX. Match
        # the exact reviewed spelling before and after that conversion.
        for group in links.values():
            for rule in list(group.values()):
                if rule.get("saved_key"):
                    group.setdefault(rule["saved_key"], rule)
        return links
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("Reviewed exercise links unavailable")
        return {}


@lru_cache(maxsize=1)
def qualifying_links():
    """Verified links to qualifying papers for students aiming to reach the final."""
    try:
        return json.loads(SKILLS.with_name("daily_qualifying_links.json").read_bytes())
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("Reviewed qualifying links unavailable")
        return {}


@lru_cache(maxsize=32)
def _linked_exercises(slug, grade, level):
    return {
        key: row["theme_id"] for key, row in method_links().get(slug, {}).items()
        if row.get("level") == level and row["theme_id"].startswith(f"G{grade}_T")
    }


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
    if level not in (1, 2, 3, 4):
        return False
    if olympiad_slug not in ("kurchatov", "rosatom"):
        return False
    from services.daily_bank_source import theme_id_for
    theme = theme_id_for(grade, topic)
    if theme in _linked_exercises(olympiad_slug, grade, level).values():
        return True
    if level == 4:
        return False
    if grade in (10, 11):
        if theme == "G10_T07":
            return True
        return any(note["theme_id"] == theme and note["level"] == level
                   and any(ref["slug"] == olympiad_slug for ref in note["archive"])
                   for note in _grade_methods(grade).values())
    return grade == 9 and olympiad_slug == "kurchatov" and theme == PILOT_THEME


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
    info = reviewed_pilot_skills().get(key)
    return info if info and info["level"] == level else {}


def order_practice(fresh, assigned, *, olympiad_slug=None, grade=9, level=None,
                   preferred_round=None):
    from services.daily_bank_source import theme_id_for
    if not fresh:
        return []
    first = fresh[0]
    if isinstance(first, dict):
        theme = (theme_id_for(grade, first.get("subtopic"))
                 or theme_id_for(grade, first.get("topic")))
    else:
        theme = theme_id_for(grade, first.subtopic)
    ranked = _rank_practice(fresh, assigned, theme, olympiad_slug, grade, level)
    if preferred_round != "qualifying":
        return ranked
    # Keep the opening exercise (the pair in the two-circle lesson). Only
    # move an available, fresh exercise at the original level and topic.
    keys = {k for k, rule in qualifying_links().get(olympiad_slug, {}).items()
            if rule["level"] == level and rule["theme_id"] == theme}
    if not keys:
        return ranked
    position = 2 if theme == PILOT_THEME and level in (1, 2, 3) else 1
    for i, row in enumerate(ranked):
        if hashlib.sha256(_statement(row).encode()).hexdigest() in keys:
            if i <= position:
                return ranked
            return ranked[:position] + [row] + ranked[position:i] + ranked[i + 1:]
    return ranked


def _rank_practice(fresh, assigned, theme, olympiad_slug, grade, level):
    """Only rank fresh candidates at the requested level. Keep all reserves.

    Keep the dedicated grade 9 two-circle sequence and the grade 10–11
    sequences. Elsewhere, promote one reviewed match per selection.
    """
    # The grade-nine pilot sequence covers levels 1–3. Level 4 uses
    # explicit pairs like the other grades and stays unranked without one.
    if grade != 9 or theme != PILOT_THEME or level == 4:
        # Only rank the already filtered, fresh rows. A different paper, class
        # or level cannot become a priority through a substring match.
        target = (_grade_ten_first().get((olympiad_slug, level))
                  if theme == "G10_T07" else None)
        priority = {
            key for key, note in _grade_methods(grade).items()
            if note["theme_id"] == theme and note["level"] == level
            and any(ref["slug"] == olympiad_slug for ref in note["archive"])
        }

        linked = _linked_exercises(olympiad_slug, grade, level)

        def rank(task):
            text = _statement(task)
            if text == target:
                return 0
            key = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if key in priority:
                return 1
            if linked.get(key) == theme and theme:
                return 2
            return 3

        # Promote one new link, leaving the rest of the shuffled exercise
        # families in place. Do not spend all examples of one technique at once.
        ranks = [rank(task) for task in fresh]
        best = min(ranks)
        if best < 2:
            return [task for _, task in sorted(zip(ranks, fresh), key=lambda pair: pair[0])]
        if best == 2:
            i = ranks.index(2)
            return [fresh[i]] + fresh[:i] + fresh[i + 1:]
        return fresh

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
