"""Rank fresh exercises with a reviewed method in the selected olympiad."""
import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path

from services.daily_bank_keys import (PILOT_THEME, prefer_different_patterns, reviewed_family,
                                      reviewed_pilot_skills, statement_key)

SKILLS = Path(__file__).resolve().parents[1] / "data/daily_bank_skills.json"


@lru_cache(maxsize=1)
def method_links():
    """Same statement index for bank priority and the optional archive card."""
    try:
        links = json.loads(SKILLS.with_name("daily_archive_links.json").read_bytes())
        # Storing TeX and displaying raw bank text can yield different
        # spellings. Only accept the exact renderings reviewed for this row.
        for group in links.values():
            for rule in list(group.values()):
                for alias in ("saved_key", "rendered_key"):
                    if rule.get(alias):
                        group.setdefault(rule[alias], rule)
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


@lru_cache(maxsize=64)
def _linked_exercises(slug, grade, level, include_stage_only=True):
    return {
        key: row["theme_id"] for key, row in method_links().get(slug, {}).items()
        if row.get("level") == level and row["theme_id"].startswith(f"G{grade}_T")
        and (include_stage_only or not row.get("stage_only"))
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
    from services.daily_olympiad import catalog_slug
    olympiad_slug = catalog_slug(olympiad_slug)
    if not olympiad_slug or level not in (1, 2, 3, 4):
        return False
    from services.daily_bank_source import theme_id_for
    theme = theme_id_for(grade, topic)
    if theme in _linked_exercises(olympiad_slug, grade, level).values():
        return True
    if level == 4:
        return False
    if grade in (10, 11):
        if theme == "G10_T07" and (olympiad_slug, level) in _grade_ten_first():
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
                   preferred_round=None, previous=()):
    ranked = _order_for_round(fresh, assigned, olympiad_slug, grade, level,
                              preferred_round, previous)
    # A stage match can move a second copy of a diagram ahead of unseen
    # methods. Keep that copy as a reserve at the same difficulty.
    if level == 4 and any(reviewed_family(_statement(row)) for row in ranked):
        return prefer_different_patterns(ranked, _statement, previous=previous,
                                         assigned=map(_statement, assigned))
    return ranked


def _order_for_round(fresh, assigned, olympiad_slug, grade, level, preferred_round, previous):
    from services.daily_bank_source import theme_id_for
    from services.daily_olympiad import catalog_slug
    if not fresh:
        return []
    olympiad_slug = catalog_slug(olympiad_slug)
    first = fresh[0]
    if isinstance(first, dict):
        theme = (theme_id_for(grade, first.get("subtopic"))
                 or theme_id_for(grade, first.get("topic")))
    else:
        theme = theme_id_for(grade, first.subtopic)
    keys = set()
    if preferred_round == "qualifying":
        keys = {k for k, rule in qualifying_links().get(olympiad_slug, {}).items()
                if rule["level"] == level and rule["theme_id"] == theme}
    ranked = _rank_practice(fresh, assigned, theme, olympiad_slug, grade, level,
                            preferred_round, previous, keys)
    if preferred_round not in ("qualifying", "final"):
        return ranked
    # Keep the opening exercise (the pair in the two-circle lesson). Only
    # move an available, fresh exercise at the original level and topic.
    position = 2 if (theme == PILOT_THEME and olympiad_slug == "kurchatov"
                     and level in (1, 2, 3)) else 1
    # A dedicated opening or pilot exercise can take precedence over the
    # ordinary stage ranking. Keep it, then use a fresh match if possible.
    # After the first lesson the dedicated link may already have been used.
    choices = method_links().get(olympiad_slug, {})
    grade_links = _grade_methods(grade)
    # A match for a familiar diagram will be kept in reserve. Continue
    # searching for a fresh match even when that reserve is a primary link.
    familiar = set()
    if level == 4:
        familiar.update(map(reviewed_family, previous))
        familiar.update(reviewed_family(_statement(row)) for row in assigned)
        familiar.discard(None)
    available = None
    pick = reserve = None
    for i, row in enumerate(ranked):
        if familiar and reviewed_family(_statement(row)) in familiar:
            continue
        digest = hashlib.sha256(_statement(row).encode()).hexdigest()
        if digest in keys:
            pick = i
            break
        if pick is not None:
            continue
        rule = choices.get(digest)
        # The grade-specific sequence can already supply a stage match.
        # Respect the same link precedence as _related_exercise before
        # moving a different exercise ahead of it.
        if not rule or rule["theme_id"] != theme:
            note = grade_links.get(digest)
            if note and note["theme_id"] == theme and note["level"] == level:
                rule = dict(note, options=[ref for ref in note["archive"]
                                           if ref["slug"] == olympiad_slug])
        if not rule or rule["theme_id"] != theme or rule["level"] != level:
            continue
        if available is None:
            from services.daily_olympiad import _reviewed_by_uid
            from services.practice_strategy import stage_for
            available = {uid for uid, (_, card) in _reviewed_by_uid(olympiad_slug, grade).items()
                         if stage_for(card["label"]) == preferred_round}
        if any(ref["uid"] in available for ref in rule["options"]):
            if not rule.get("follow_up"):
                pick = i
            elif reserve is None:
                reserve = i
    if pick is None:
        pick = reserve
    if pick is None or pick <= position:
        return ranked
    return ranked[:position] + [ranked[pick]] + ranked[position:pick] + ranked[pick + 1:]


def _spread_links(fresh, ranks, assigned, slug, grade, preferred_round, previous):
    """Keep the other reviewed exercises for a later lesson when the pool allows."""
    from services.practice_strategy import stage_for

    linked = [i for i, rank in enumerate(ranks) if rank == 2]
    rules = method_links().get(slug, {})
    if len(linked) == 1:
        i = linked[0]
        return [fresh[i]] + fresh[:i] + fresh[i + 1:]
    pool = {}
    if preferred_round in ("qualifying", "final"):
        from services.daily_olympiad import _reviewed_by_uid
        pool = _reviewed_by_uid(slug, grade)

    def priority(index):
        digest = hashlib.sha256(_statement(fresh[index]).encode()).hexdigest()
        rule = rules[digest]
        matches = not pool or any(
            ref["uid"] in pool and stage_for(pool[ref["uid"]][1]["label"]) == preferred_round
            for ref in rule["options"]
        )
        return not matches, bool(rule.get("follow_up"))

    first = min(linked, key=priority)
    ordinary = [row for row, rank in zip(fresh, ranks) if rank != 2]
    ordered = [fresh[first]] + ordinary + [fresh[i] for i in linked if i != first]
    # A thin topic may have fewer distinct patterns than the daily quota.
    # Fill it with another reviewed method before repeating a diagram.
    return prefer_different_patterns(ordered, _statement, previous=previous,
                                     assigned=map(_statement, assigned))


def _rank_practice(fresh, assigned, theme, olympiad_slug, grade, level,
                   preferred_round, previous, qualifying_keys):
    """Only rank fresh candidates at the requested level. Keep all reserves.

    Keep the dedicated grade 9 two-circle sequence and the grade 10–11
    sequences. Elsewhere, promote one reviewed match per selection.
    """
    # The grade-nine pilot sequence covers levels 1–3. Level 4 uses
    # explicit pairs like the other grades and stays unranked without one.
    if grade != 9 or theme != PILOT_THEME or level == 4 or olympiad_slug != "kurchatov":
        # Only rank the already filtered, fresh rows. A different paper, class
        # or level cannot become a priority through a substring match.
        target = (_grade_ten_first().get((olympiad_slug, level))
                  if theme == "G10_T07" else None)
        priority = {
            key for key, note in _grade_methods(grade).items()
            if note["theme_id"] == theme and note["level"] == level
            and any(ref["slug"] == olympiad_slug for ref in note["archive"])
        }

        # A separate qualifier is already promoted by order_practice. Keep
        # the standard opener and save other stage-specific exercises for
        # a later session. Without a target stage, keep the default order.
        opening_round = preferred_round
        if qualifying_keys and any(
            hashlib.sha256(_statement(row).encode()).hexdigest() in qualifying_keys
            for row in fresh
        ):
            opening_round = None
        linked = _linked_exercises(olympiad_slug, grade, level,
                                   opening_round in ("qualifying", "final"))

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
            if preferred_round in ("qualifying", "final") and 2 in ranks:
                # The opening exercise and the grade-specific sequence are
                # already covered. Keep the remaining links for the return
                # visit. order_practice brings one matching example forward.
                order = (0, 1, 3, 2)
                ordered = [t for n in order for r, t in zip(ranks, fresh) if r == n]
                return prefer_different_patterns(ordered, _statement, previous=previous,
                                                 assigned=map(_statement, assigned))
            return [task for _, task in sorted(zip(ranks, fresh), key=lambda pair: pair[0])]
        if best == 2:
            return _spread_links(fresh, ranks, assigned, olympiad_slug, grade,
                                 opening_round, previous)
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
