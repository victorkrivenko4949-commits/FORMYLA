"""Adapt the end of today's practice to the student's objective."""
from __future__ import annotations

from services.daily_bank_keys import assignment_keys, reviewed_family


def _text(task):
    return (task.get('task_text') or task.get('statement') or '').strip()


def _stage_card(task, slug, grade, theme, stage, recent=()):
    """Use the same reviewed links as the archive card, including saved TeX."""
    from services.daily_olympiad import _preferred_example, _related_exercise
    card = _related_exercise(slug, grade, theme, _text(task), exclude=recent, preferred_round=stage)
    return card if card and _preferred_example(card, stage) else None


def _stage_match(task, slug, grade, theme, stage):
    return bool(_stage_card(task, slug, grade, theme, stage))


def adapt_practice(tasks, strategy, *, grade, topic, level, user_id, olympiad_slug,
                   exclude_texts, day_seed):
    """Keep the first exercise and the quota. Only use fresh, exact neighbours.

    The regular picker can return reserves at other levels or recycle exercises
    once the bank is exhausted. Neither is an acceptable goal substitution.
    No issues are inserted here. Only the final list becomes a DailyTaskSet.
    """
    from daily_tasks.formyla_bank import get_tasks

    if not strategy or len(tasks) < 2:
        return tasks
    review = strategy.get('review_count') or 0
    count = min(len(tasks) - 1, review or strategy.get('challenge_count') or 0)
    target = level - 1 if review else level + 1
    if not count or not 1 <= target <= 4:
        return tasks
    # A shortage in the original cell can already have covered the quota.
    count -= sum(int(t.get('level', level)) == target for t in tasks)
    if count <= 0:
        return tasks
    # Check only the part that will remain after the substitutions. When
    # there is already a matching exercise, save another match for a return
    # to this topic when an equally suitable neighbour is available.
    slots = [i for i in range(len(tasks) - 1, 0, -1)
             if int(tasks[i].get('level', level)) != target][:count]
    if not slots:
        return tasks
    stage = strategy.get('stage')
    covered = None
    from services.daily_bank_skills import method_links
    from services.daily_olympiad import catalog_slug
    olympiad_slug = catalog_slug(olympiad_slug)
    if stage in ("qualifying", "final") and olympiad_slug in method_links():
        from services.daily_bank_source import theme_id_for
        theme = theme_id_for(grade, topic)
        if not theme:
            stage = None
        elif any(_stage_match(t, olympiad_slug, grade, theme, stage)
                 for i, t in enumerate(tasks) if i not in slots):
            covered, stage = stage, None
    else:
        stage = None
    excluded = set(exclude_texts or ()) | {_text(t) for t in tasks}
    seen = {key for text in excluded for key in assignment_keys(text)}
    # A neighbouring level can contain the very same diagram with a different
    # unknown. Prefer a fresh family, retaining exact-level reserves if needed.
    families = {f for t in tasks if (f := reviewed_family(_text(t)))}
    # Dedicated openings can occupy the first two positions. Request spare
    # candidates without assigning them, then take only the original quota.
    reserve = 2 if stage or covered else int(bool(families))
    options = get_tasks(grade, topic, target, count=count + reserve, user_id=user_id,
                        use_plan_grade=True, day_seed=day_seed,
                        exclude_texts=excluded, olympiad_slug=olympiad_slug,
                        preferred_round=stage)
    if stage:
        options = sorted(options, key=lambda row: not _stage_match(
            row, olympiad_slug, grade, theme, stage))
    elif covered:
        options = sorted(options, key=lambda row: _stage_match(
            row, olympiad_slug, grade, theme, covered))
    if families:
        options = sorted(options, key=lambda row: reviewed_family(_text(row)) in families)
    fresh = []
    for candidate in options:
        text = _text(candidate)
        keys = assignment_keys(text)
        if (not text or int(candidate.get('level') or 0) != target
                or not seen.isdisjoint(keys)):
            continue
        fresh.append(candidate)
        seen.update(keys)
        if len(fresh) == count:
            break
    if not fresh:
        return tasks
    # Preserve the already chosen neighbour if the base set was mixed.
    result = list(tasks)
    for index in slots:
        result[index] = fresh.pop()
        if not fresh:
            break
    return result


def avoid_recent_example(tasks, context, *, grade, topic, level, user_id, on_date,
                         exclude_texts, day_seed, recent=None):
    """Keep the opening and levels when history or an older SQL bank hides a match."""
    from daily_tasks.formyla_bank import _fallback_disabled, fresh_level_candidates
    from services.daily_bank_keys import PILOT_THEME, WARMUP_FAMILIES
    from services.daily_bank_skills import applies_to, archive_method, method_links
    from services.daily_bank_source import theme_id_for
    from services.daily_olympiad import _preferred_example, _related_exercise, catalog_slug, recent_archive_ids
    from services.theme_registry import theme_title

    focus = context.get("olympiad_slug")
    slug = catalog_slug(focus)
    stage = context.get("preferred_round")
    if slug not in method_links() or context.get("grade") != grade or len(tasks) < 2:
        return tasks
    theme = theme_id_for(grade, topic)
    if not theme:
        return tasks
    cards = [_related_exercise(slug, grade, theme, _text(t), preferred_round=stage)
             for t in tasks]
    preferred = [i for i, card in enumerate(cards) if card and _preferred_example(card, stage)]
    linked = preferred or [i for i, card in enumerate(cards) if card]
    if linked and stage not in ("qualifying", "final") and (context.get("strategy") or {}).get("goal") != "score":
        return tasks
    if not linked:
        # A full SQL cell may predate the reviewed exercise. Only look in the
        # file when enabled, and never displace a method already in the set.
        if not any(t.get("bank_task_id") for t in tasks) or _fallback_disabled():
            return tasks
    # Saved lessons retain the student's prep slug, while the link index
    # uses the catalogue slug (for example fiztekh and phystech).
    if recent is None:
        recent = recent_archive_ids(dict(context, slug=focus), user_id, on_date)
    if linked and not recent:
        return tasks
    # A previous lesson can have used the same example under a different
    # topic. The score goal has no preferred round, but still needs a fresh
    # example. Keep the ordinary no-goal lesson unchanged.
    # When the preferred example was used recently, first try to restore
    # that stage, even if another task already has a regional example.
    # Only replace it with a different stage if no fresh method remains.
    available = [_related_exercise(slug, grade, theme, _text(t), recent, stage)
                 for t, card in zip(tasks, cards) if card]
    if any(card and _preferred_example(card, stage) for card in available):
        return tasks
    has_alternative = any(available)
    if not preferred and has_alternative:
        return tasks

    # Save the exercise whose paper is blocked for the next lesson. Retain
    # dedicated opening sequences and never touch the curator's level mix.
    first = 0 if linked else 1
    if theme == PILOT_THEME and slug == "kurchatov" and level in (1, 2, 3):
        first = 2
    elif theme == "G10_T07" or archive_method(slug, grade, theme, _text(tasks[0])):
        first = 1
    # Search the original cell first. When every link there is blocked,
    # an existing challenge or review slot may still have a fresh match.
    # Never introduce another level or change the number of tasks at it.
    eligible = range(len(tasks) - 1, first - 1, -1)
    levels = [level] + [n for n in (level + 1, level - 1) if 1 <= n <= 4]
    excluded = set(exclude_texts or ()) | {_text(t) for t in tasks}
    seen = {key for text in excluded for key in assignment_keys(text)}
    avoid = WARMUP_FAMILIES.union(f for t in tasks if (f := reviewed_family(_text(t))))
    fallback = None
    for target in levels:
        slots = [i for i in eligible if tasks[i].get("level") == target
                 and (linked or tasks[i].get("bank_task_id"))]
        if not linked and not applies_to(slug, grade, theme, target):
            continue
        if not slots:
            continue
        slot = next((i for i in slots if i in linked), slots[0])
        options = fresh_level_candidates(grade, theme_title(theme), target, user_id=user_id,
                                         day_seed=day_seed, exclude_texts=excluded)
        best = None
        for row in options:
            text = _text(row)
            if (row.get("grade") != grade or row.get("level") != target
                    or theme_id_for(grade, row.get("topic")) != theme
                    or not text or not seen.isdisjoint(assignment_keys(text))
                    or reviewed_family(text) in avoid):
                continue
            card = _related_exercise(slug, grade, theme, text, recent, stage)
            if card and not _preferred_example(card, stage):
                # School and seasonal papers have no qualifying/final tag.
                if not has_alternative and fallback is None:
                    fallback = tasks[:slot] + [row] + tasks[slot + 1:]
                continue
            if card:
                # A cross-topic example may be the only option in another lesson.
                if card["title"] == theme_title(theme):
                    best = row
                    break
                if best is None:
                    best = row
        if best is not None:
            return tasks[:slot] + [best] + tasks[slot + 1:]
    return fallback or tasks
