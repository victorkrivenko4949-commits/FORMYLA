from collections import Counter

import pytest

from daily_tasks import formyla_bank as bank
from services.daily_bank_skills import _entry
from services.theme_registry import theme_title


def choose(level, student, **kwargs):
    return bank.get_tasks(9, theme_title('G9_T07'), level, count=5, user_id=student,
                          day_seed=1, use_plan_grade=True, **kwargs)


@pytest.fixture(autouse=True)
def local_source(monkeypatch):
    monkeypatch.setattr(bank, '_from_main_bank', lambda *args, **kwargs: [])
    monkeypatch.setattr(bank, '_fallback_disabled', lambda: False)


@pytest.mark.parametrize('level', [1, 2, 3])
def test_reviewed_skills_in_first_practice_and_no_early_repeats(level):
    for student in range(1, 25):
        first = choose(level, student, olympiad_slug='kurchatov')
        assert len(first) == 5
        assert {(r['level'], r['grade'], r['topic']) for r in first} == {(level, 9, theme_title('G9_T07'))}
        entries = [_entry(row) for row in first]
        assert 'geometry_bound' in entries[0]['skills']
        assert 'construction' in entries[1]['skills']
        families = Counter(i['family'] for i in entries if i)
        assert max(families.values()) == 1
        assert choose(level, student, olympiad_slug='kurchatov') == first
        seen = {r['task_text'] for r in first}
        second = choose(level, student, olympiad_slug='kurchatov', exclude_texts=seen)
        assert len(second) == 5 and not seen.intersection(r['task_text'] for r in second)
        assert choose(level, student) == choose(level, student, olympiad_slug='rosatom')


def test_mixed_set_preserves_first_table_task(monkeypatch):
    row = choose(2, 11, olympiad_slug='kurchatov')[0]
    table = dict(row, bank_task_id=7, source='daily_task_bank')
    monkeypatch.setattr(bank, '_from_main_bank', lambda *args, **kwargs: [table])
    chosen = choose(2, 11, olympiad_slug='kurchatov')
    assert len({r['task_text'] for r in chosen}) == 5
    assert chosen[0] == table
    assert 'construction' in _entry(chosen[1])['skills']


def test_no_priority_for_other_topics_or_levels():
    for topic, level in [('G9_T16', 3), ('G9_T07', 4)]:
        def pick(slug):
            return bank.get_tasks(9, theme_title(topic), level, count=5, user_id=14,
                                  day_seed=1, use_plan_grade=True, olympiad_slug=slug)
        assert pick(None) == pick('kurchatov')
