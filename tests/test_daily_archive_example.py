"""Optional past-paper exercise after daily training. No solution is embedded."""
from pathlib import Path

from services.olymp_solution_origin import solution_status
import json

import pytest

from services import daily_olympiad
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = dict(status='applied', slug='kurchatov', grade=9, reviewed_tasks=57)


def test_archive_examples_are_traceable_and_do_not_leak_the_solution():
    options = {row['code']: row for row in daily_olympiad.practice_variants('kurchatov', 9)}
    mapping = json.loads((ROOT / 'data/olympiad_topic_overrides.json').read_text(encoding='utf-8'))
    examples = daily_olympiad._reviewed_examples('kurchatov', 9)
    assert examples and any(example['image'] for example in examples.values())
    for theme, example in examples.items():
        assert daily_olympiad.archive_example(CONTEXT, [{'topic': theme_title(theme)}]) == example
        assert daily_olympiad.archive_example(CONTEXT, [{'subtopic': theme}]) == example
        assert set(example) == {'title', 'code', 'label', 'number', 'text', 'image'}
        variant = options[example['code']]['variant']
        task, = [t for t in variant['tasks'] if t['num'] == example['number']]
        assert task['text'] == example['text']
        assert mapping['kurchatov']['9'][task['uid']]['theme_id'] == theme
        assert str(task['grade']) == '9'
        assert task['source'] and solution_status(task) in {'official_found', 'official', 'editorial'}
        if example['image']:
            assert (ROOT / example['image'].lstrip('/')).is_file()
        else:
            assert not task.get('fig_statement')


@pytest.mark.parametrize('status', ['stale_set', 'pending', 'no_profile', 'no_olympiad'])
def test_no_example_for_an_unapplied_goal(status):
    context = dict(CONTEXT, status=status)
    theme = next(iter(daily_olympiad._reviewed_examples('kurchatov', 9)))
    assert not daily_olympiad.archive_example(context, [{'topic': theme}])


def test_no_example_for_different_grade_or_unreviewed_topics():
    assert not daily_olympiad.archive_example(CONTEXT, [{'topic': 'G8_T07'}])
    assert not daily_olympiad.archive_example(CONTEXT, [{'topic': 'Неизвестная тема'}])
    assert not daily_olympiad.archive_example(dict(CONTEXT, reviewed_tasks=0), [{'topic': 'G9_T02'}])
