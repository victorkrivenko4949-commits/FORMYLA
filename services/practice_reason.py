"""Student-facing evidence for the actual set. No solutions or hidden answers."""
from __future__ import annotations

from services.daily_bank_source import theme_id_for
from services.daily_olympiad import topic_stats
from services.theme_registry import theme_title


def describe_practice(data, current, example=None):
    context = data.get('daily_context') or {}
    if context.get('status') != 'applied' or data.get('status') not in ('ready', 'partial', 'blocked'):
        return None
    grade = context['grade']
    items = data.get('items') or []
    blocked = data['status'] == 'blocked'
    if blocked:
        theme = data.get('blocked_theme')
    else:
        actual = {theme_id_for(grade, item.get('subtopic')) or theme_id_for(grade, item.get('topic'))
                  for item in items}
        if len(actual) != 1:
            return None
        theme = actual.pop()
    if not theme or (context.get('theme_id') and context['theme_id'] != theme):
        return None
    strategy = current if blocked else context.get('strategy') or {}
    result = dict(name=context['name'], grade=grade, topic=theme_title(theme), theme_id=theme,
                  goal=strategy.get('title'), days_left=strategy.get('days_left'),
                  advice=strategy.get('advice'), changed=not blocked and any(
                      strategy.get(k) != current.get(k) for k in ('goal', 'deadline')),
                  skill=(example or {}).get('skill'), has_archive=bool(example))
    if context.get('source') == 'catalog_frequency':
        stats = topic_stats(context['slug'], grade) or {}
        row = next((t for t in stats.get('themes', []) if t['id'] == theme), None)
        if row and row.get('count') and stats.get('n_classified'):
            result.update(count=row['count'], total=stats['n_classified'])
    base = context.get('base_level')
    if not blocked and base in (1, 2, 3, 4):
        result['level'] = base
        levels = [item.get('difficulty', item.get('difficulty_level')) for item in items]
        if strategy.get('challenge_count') and base < 4 and levels and levels[-1] == base + 1:
            result['last_step'] = ('Последние две задачи на уровень сложнее.'
                                   if levels[-2:] == [base + 1] * 2
                                   else 'Последняя задача на уровень сложнее.')
        elif strategy.get('review_count') and base > 1 and levels and levels[-1] == base - 1:
            result['last_step'] = ('Последние две задачи на уровень легче для повторения.'
                                   if levels[-2:] == [base - 1] * 2
                                   else 'В конце — задача полегче, чтобы закрепить приём.')
    return result
