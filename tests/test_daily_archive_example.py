"""Optional past-paper exercise after daily training. No solution is embedded."""
from datetime import date, timedelta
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
        assert set(example) - {'diagram'} == {'title', 'code', 'label', 'number', 'text', 'image'}
        variant = options[example['code']]['variant']
        task, = [t for t in variant['tasks'] if t['num'] == example['number']]
        assert task['text'] == example['text']
        assert mapping['kurchatov']['9'][task['uid']]['theme_id'] == theme
        assert str(task['grade']) == '9'
        assert task['source'] and solution_status(task) in {'official_found', 'official', 'editorial'}
        if example['image']:
            assert (ROOT / example['image'].lstrip('/')).is_file()
        elif task.get('fig_statement'):
            assert example['diagram'] == '/static/olymp_figures/' + task['fig_statement'][0]


@pytest.mark.parametrize('status', ['stale_set', 'pending', 'no_profile', 'no_olympiad'])
def test_no_example_for_an_unapplied_goal(status):
    context = dict(CONTEXT, status=status)
    theme = next(iter(daily_olympiad._reviewed_examples('kurchatov', 9)))
    assert not daily_olympiad.archive_example(context, [{'topic': theme}])


def test_no_example_for_different_grade_or_unreviewed_topics():
    assert not daily_olympiad.archive_example(CONTEXT, [{'topic': 'G8_T07'}])
    assert not daily_olympiad.archive_example(CONTEXT, [{'topic': 'Неизвестная тема'}])
    assert not daily_olympiad.archive_example(dict(CONTEXT, reviewed_tasks=0), [{'topic': 'G9_T02'}])


@pytest.mark.parametrize('grade,count,diagrams', [(9, 67, 1), (10, 71, 1), (11, 84, 2)])
def test_reviewed_kurchatov_pool_keeps_required_diagrams(grade, count, diagrams):
    from services.daily_archive import _review

    tasks = {t['uid']: t for paper in daily_olympiad.practice_variants('kurchatov', grade)
             for t in paper['variant']['tasks']}
    pool = daily_olympiad._reviewed_by_uid('kurchatov', grade)
    assert len(pool) == count
    if grade == 11:
        # All 66 reviewed finals and the complete shared qualifiers for grades 10–11.
        finals = {uid for uid, t in tasks.items() if t['round'] == 'Заключительный этап'
                  and 2015 <= t['year'] <= 2025}
        shared = {uid for uid, t in tasks.items() if t['round'] == 'Отборочный этап'}
        assert len(finals) == 66
        assert len(shared) == 18
        assert set(pool) == finals | shared
        assert {tasks[uid]['year'] for uid in shared} == {2022, 2024, 2025}
    assert sum('diagram' in example for _, example in pool.values()) == diagrams
    for uid, (_, example) in pool.items():
        task = tasks[uid]
        proof = _review(task)
        assert proof and proof['source'] and proof['solution']
        assert 'solution' not in example and 'answer' not in example
        if task.get('fig_statement') and not example['image']:
            assert task['fig_statement'] == [f'FINAL_FIGURES/{uid}_statement.png']
            assert example['diagram'] == '/static/olymp_figures/' + task['fig_statement'][0]
            assert (ROOT / example['diagram'].lstrip('/')).is_file()
        else:
            assert 'diagram' not in example


def test_archive_rejects_unrelated_or_incomplete_illustrations(monkeypatch, tmp_path):
    from services import daily_archive

    task = next(t for paper in daily_olympiad.practice_variants('kurchatov', 9)
                for t in paper['variant']['tasks'] if t['uid'].startswith('197c8f65c681'))
    path, = task['fig_statement']
    assert daily_archive.statement_diagram(task)
    assert not daily_archive.statement_diagram(dict(task, uid='0' * 64))
    for paths in ([path, path], [path.replace('_statement', '_solution')], ['../' + path]):
        assert not daily_archive.statement_diagram(dict(task, fig_statement=paths))
    monkeypatch.setattr(daily_archive, '_FIGURES', tmp_path)
    assert not daily_archive.statement_diagram(task)
    assert not daily_archive._review(dict(task, fig_solution=['figures_all/missing.png']))


@pytest.mark.parametrize('grade', [9, 10, 11])
def test_topic_rotation_reaches_every_reviewed_statement_within_its_grade(grade):
    context = dict(CONTEXT, grade=grade)
    pool = daily_olympiad._reviewed_by_uid('kurchatov', grade)
    by_theme = {}
    for theme, example in pool.values():
        by_theme.setdefault(theme, []).append(example)
    for theme, choices in by_theme.items():
        observed = []
        for week in range(len(choices)):
            today = date(2026, 12, 19) + timedelta(weeks=week)
            result = daily_olympiad.archive_example(context, [{'subtopic': theme}], on_date=today)
            assert result in choices
            observed.append((result['code'], result['number']))
        assert len(set(observed)) == len(choices)


def test_previous_bank_exercise_is_specific_to_pupil_goal_and_week(app):
    from models import BankIssue, DailyTaskBank, User, db

    student = User(email="archive@test.local", role="student", nickname="archive")
    other = User(email="classmate@test.local", role="student", nickname="classmate")
    task = DailyTaskBank(subtopic="G9_T07", section="algebra", level=1, statement="3 + 3")
    db.session.add_all([student, other, task])
    db.session.flush()
    today = date(2026, 12, 19)
    context = dict(CONTEXT, profile_version=4)
    items = [dict(subtopic=task.subtopic, text=task.statement, id=task.id)]
    stamp = dict(olympiad_slug="kurchatov", grade=9, profile_version=4)
    issue = BankIssue(task_id=task.id, user_id=student.id, subtopic=task.subtopic, level=1,
                      issued_date=today - timedelta(days=1), olympiad_context=json.dumps(stamp))
    db.session.add(issue)
    db.session.flush()

    def recommend(user):
        return daily_olympiad.archive_example(context, items, on_date=today, user_id=user.id)

    first = daily_olympiad.archive_example(context, items, on_date=today)
    second = recommend(student)
    assert second and second["text"] != first["text"]
    assert recommend(student) == second
    assert recommend(other) == first
    for invalid in ("broken", json.dumps(dict(stamp, grade=10)),
                    json.dumps(dict(stamp, olympiad_slug="rosatom")),
                    json.dumps(dict(stamp, profile_version=3))):
        issue.olympiad_context = invalid
        db.session.flush()
        assert recommend(student) == first
    issue.olympiad_context = json.dumps(stamp)
    for days in (0, 8):
        issue.issued_date = today - timedelta(days=days)
        db.session.flush()
        assert recommend(student) == first
