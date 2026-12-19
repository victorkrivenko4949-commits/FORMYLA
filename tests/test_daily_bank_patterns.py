"""Number-only variants stay available but should not crowd out different methods."""
from types import SimpleNamespace

import pytest

from services.daily_bank_keys import prefer_different_patterns, unique_fresh_tasks


def test_prefer_distinct_statements_without_changing_text_or_count():
    pool = ['Найдите $x+3$', r'Найдите \(x+8\)', 'Найдите x-5', 'Задача про делители']
    assert prefer_different_patterns(pool, str) == [pool[0], pool[2], pool[3], pool[1]]
    assert prefer_different_patterns(pool, str, previous=['Найдите x+7']) == [
        pool[2], pool[3], pool[0], pool[1]]
    assert prefer_different_patterns(pool, str, assigned=['Найдите x+7']) == [
        pool[2], pool[3], pool[0], pool[1]]


def test_table_sorts_before_reserving_the_selected_ids():
    rows = [SimpleNamespace(id=i, statement=txt) for i, txt in enumerate(
        ['A 1', 'A 2', 'B 3', 'B 4', 'C', 'A 1', 'D'])]
    ordered = unique_fresh_tasks(rows, {0}, ['D'])
    assert [t.id for t in ordered] == [2, 4, 1, 3]


@pytest.mark.parametrize('day', [0, 1, 10])
def test_mixed_stores_keep_the_requested_level_and_size(day, monkeypatch):
    from daily_tasks import formyla_bank as bank

    monkeypatch.setattr(bank, '_loaded', True)
    monkeypatch.setattr(bank, '_fallback_disabled', lambda: False)
    first = dict(task_text='A 5', level=2)
    monkeypatch.setattr(bank, '_from_main_bank', lambda *args, **kwargs: [first])
    rows = [dict(task_text=txt, level=2) for txt in ['A 1', 'A 2', 'B 3', 'B 4', 'C 1', 'D']]
    monkeypatch.setattr(bank, '_index', {(9, 'example', 2): rows, (9, 'example', 3): [dict(task_text='E')]})

    def choose(n):
        return bank.get_tasks(9, 'example', 2, count=n, user_id=41, day_seed=day,
                              use_plan_grade=True, exclude_texts={'A 1', 'C 9'})

    picked = choose(4)
    assert [row['task_text'][0] for row in picked][0] == 'A'
    assert {row['task_text'][0] for row in picked} == {'A', 'B', 'C', 'D'}
    assert choose(4) == picked
    all_picked = choose(6)
    assert len(all_picked) == 6 and all(item['level'] == 2 for item in all_picked)
    assert 'A 1' not in {row['task_text'] for row in all_picked}


@pytest.mark.parametrize("old, other", [
    ("k ≥ 3", "k ≤ 3"), ("k ≥ 3", "k ≥ 4"), ("Вычислите 1/2", "Вычислите 1/3"),
    ("x² + √5", "x³ + √5"),
])
def test_saved_math_matches_the_source_in_both_banks(old, other, monkeypatch):
    from daily_tasks import formyla_bank as bank
    from daily_tasks.models import DailyTaskItem

    saved = DailyTaskItem(task_text=old).task_text
    assert saved != old
    tasks = [SimpleNamespace(id=i, statement=txt) for i, txt in enumerate([old, other])]
    assert unique_fresh_tasks(tasks, set(), [saved]) == [tasks[1]]
    monkeypatch.setattr(bank, '_loaded', True)
    monkeypatch.setattr(bank, '_fallback_disabled', lambda: False)
    monkeypatch.setattr(bank, '_from_main_bank', lambda *args, **kwargs: [])
    rows = [dict(task_text=t.statement, level=4, position=t.id) for t in tasks]
    monkeypatch.setattr(bank, '_index', {(9, 'example', 4): rows})
    assert bank.get_tasks(9, 'example', 4, count=1, use_plan_grade=True,
                          exclude_texts={saved}) == [rows[1]]

    # Even if the table has only the formatted version, never fill another
    # slot with the same statement from the file.
    first = dict(task_text=saved, level=4)
    monkeypatch.setattr(bank, '_from_main_bank', lambda *args, **kwargs: [first])
    assert bank.get_tasks(9, 'example', 4, count=2, use_plan_grade=True) == [first, rows[1]]
