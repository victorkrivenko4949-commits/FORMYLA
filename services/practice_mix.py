"""Adapt the end of today's practice to the student's objective."""
from __future__ import annotations

from services.daily_bank_keys import assignment_keys, reviewed_family


def _text(task):
    return (task.get('task_text') or task.get('statement') or '').strip()


def _stage_match(task, slug, grade, theme, stage):
    """Use the same reviewed links as the archive card, including saved TeX."""
    from services.daily_olympiad import _preferred_example, _related_exercise
    card = _related_exercise(slug, grade, theme, _text(task), preferred_round=stage)
    return bool(card and _preferred_example(card, stage))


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
    # there is already a matching exercise, keep the normal neighbour order.
    slots = [i for i in range(len(tasks) - 1, 0, -1)
             if int(tasks[i].get('level', level)) != target][:count]
    if not slots:
        return tasks
    stage = strategy.get('stage')
    if stage in ("qualifying", "final") and olympiad_slug in ("kurchatov", "rosatom"):
        from services.daily_bank_source import theme_id_for
        theme = theme_id_for(grade, topic)
        if not theme or any(_stage_match(t, olympiad_slug, grade, theme, stage)
                            for i, t in enumerate(tasks) if i not in slots):
            stage = None
    else:
        stage = None
    excluded = set(exclude_texts or ()) | {_text(t) for t in tasks}
    seen = {key for text in excluded for key in assignment_keys(text)}
    # A neighbouring level can contain the very same diagram with a different
    # unknown. Prefer a fresh family, retaining exact-level reserves if needed.
    families = {f for t in tasks if (f := reviewed_family(_text(t)))}
    # Dedicated openings can occupy the first two positions. Request spare
    # candidates without assigning them, then take only the original quota.
    reserve = 2 if stage else int(bool(families))
    options = get_tasks(grade, topic, target, count=count + reserve, user_id=user_id,
                        use_plan_grade=True, day_seed=day_seed,
                        exclude_texts=excluded, olympiad_slug=olympiad_slug,
                        preferred_round=stage)
    if stage:
        options = sorted(options, key=lambda row: not _stage_match(
            row, olympiad_slug, grade, theme, stage))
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
