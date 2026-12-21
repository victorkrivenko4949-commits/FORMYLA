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
        initial = choose(level, student)
        # Matprazdnik has no grade-nine programme. The Tournament now has
        # its own reviewed inequalities in this cell.
        assert choose(level, student, olympiad_slug='matprazdnik') == initial
        rosatom = choose(level, student, olympiad_slug='rosatom')
        if level == 2:
            # Rosatom now has two exercises on completing the square.
            from services import daily_olympiad as daily
            card = daily._related_exercise('rosatom', 9, 'G9_T07', rosatom[0]['task_text'])
            assert card and card.get('skill')
            expected = daily._reviewed_by_uid('rosatom', 9)[
                '8ce926a32d05348c54a544280941ff1162e05f138690f683eb9c5877fdc759ba'][1]
            assert daily._exercise_id(card) == daily._exercise_id(expected)
            assert len(rosatom) == 5 and all(t['level'] == level for t in rosatom)
        else:
            assert rosatom == initial


def test_mixed_set_preserves_first_table_task(monkeypatch):
    row = choose(2, 11, olympiad_slug='kurchatov')[0]
    table = dict(row, bank_task_id=7, source='daily_task_bank')
    monkeypatch.setattr(bank, '_from_main_bank', lambda *args, **kwargs: [table])
    chosen = choose(2, 11, olympiad_slug='kurchatov')
    assert len({r['task_text'] for r in chosen}) == 5
    assert chosen[0] == table
    assert 'construction' in _entry(chosen[1])['skills']


def test_no_priority_for_other_topics_or_levels(monkeypatch):
    for topic, level in [('G9_T08', 3), ('G9_T08', 4), ('G9_T07', 4)]:
        if topic == 'G9_T07':
            # Also simulate an installation without the reviewed level-four pair.
            monkeypatch.setattr("services.daily_bank_skills._linked_exercises", lambda *args: {})
        def pick(slug):
            return bank.get_tasks(9, theme_title(topic), level, count=5, user_id=14,
                                  day_seed=1, use_plan_grade=True, olympiad_slug=slug)
        assert pick(None) == pick('kurchatov')


@pytest.mark.parametrize("slug", ["kurchatov", "rosatom"])
def test_tenth_grade_first_choice_preserves_level_and_history(slug):
    from pathlib import Path
    import json

    path = Path(__file__).resolve().parents[1] / "data/G10_T07_FIRST.json"
    initial = json.loads(path.read_bytes())[slug]
    for step in initial["steps"]:
        level = step["level"]
        for student in (1, 23, 100):
            def get(previous=None):
                return bank.get_tasks(10, "G10_T07", level, count=5, user_id=student,
                                      use_plan_grade=True, day_seed=1, olympiad_slug=slug,
                                      exclude_texts=previous)
            group = get()
            assert len(group) == 5 and group[0]["task_text"] == step["text"]
            assert all(t["grade"] == 10 and t["level"] == level for t in group)
            history = {t["task_text"] for t in group}
            assert not history.intersection(t["task_text"] for t in get(history))


def test_grade_ten_followup_by_paper_level_and_method():
    from pathlib import Path
    from hashlib import sha256
    import json
    from services.daily_bank_keys import statement_key

    root = Path(__file__).resolve().parents[1]
    links = json.loads((root / "data/G10_METHOD_LINKS.json").read_bytes())
    first = json.loads((root / "data/G10_T07_FIRST.json").read_bytes())
    for slug, group in first.items():
        for theme in ("G10_T07", "G10_T09", "G10_T16", "G10_T17"):
            for level in (1, 2, 3):
                pool = {key for key, entry in links.items()
                        if entry["theme_id"] == theme and entry["level"] == level
                        and any(ref["slug"] == slug for ref in entry["archive"])}
                if not pool:
                    continue
                seen = {step["text"] for step in group["steps"] if step["level"] == level}
                for _ in range(len(pool)):
                    task, = bank.get_tasks(10, theme, level, count=1, user_id=73,
                                           day_seed=7, use_plan_grade=True,
                                           olympiad_slug=slug, exclude_texts=seen)
                    text = task["task_text"]
                    assert task["level"] == level and text not in seen
                    key = sha256(statement_key(text).encode()).hexdigest()
                    assert key in pool
                    pool.remove(key)
                    seen.add(text)
                assert not pool
