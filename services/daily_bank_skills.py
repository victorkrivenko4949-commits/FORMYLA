"""Reviewed exercise types for the grade-nine Kurchatov inequalities pilot."""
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
    if olympiad_slug != 'kurchatov' or grade != 9 or level not in (1, 2, 3):
        return False
    from services.daily_bank_source import theme_id_for
    return theme_id_for(grade, topic) == PILOT


def _entry(row):
    # JSONL tasks use task_text. SQL candidates have not been serialized yet.
    if isinstance(row, dict):
        text = statement_key(row.get("task_text") or row.get("statement"))
        level = row.get("level")
    else:
        text = statement_key(row.statement)
        level = row.level
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    info = _load().get(key)
    return info if info and info["level"] == level else {}


def order_practice(fresh, assigned):
    """Only rank fresh candidates at the requested level. Keep all reserves.

    Prepare for the two-circle problem in the 2024 final: estimate an upper
    bound and construct a case of equality. Do not promise that every bank
    contains both skills.
    """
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
