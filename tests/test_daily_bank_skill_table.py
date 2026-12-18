"""An imported SQL bank must preserve the same preparation priorities as JSONL."""
import json
from pathlib import Path


def test_full_table_preserves_pilot_skills_and_history(app, monkeypatch):
    from models import BankIssue, DailyTaskBank, User, db
    from daily_tasks import formyla_bank as bank
    from services.daily_bank_skills import _entry
    from services.theme_registry import theme_title

    monkeypatch.setenv('DAILY_BANK_PRIORITY', '1')
    monkeypatch.setattr(bank, '_fallback_disabled', lambda: True)
    user = User(email='pilot-table@example.invalid', nickname='pilot-table', role='student')
    db.session.add(user)
    title = theme_title('G9_T07')
    tasks = []
    with (Path(__file__).resolve().parents[1] / 'FORMYLA_BANK.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row['grade'] == 9 and row['topic'] == title:
                tasks.append(DailyTaskBank(subtopic='G9_T07', section='algebra', level=row['level'],
                                           statement=row['task_text'], answer=row['correct_answer'],
                                           solution=row['solution'], position=len(tasks) + 1,
                                           source_model='test'))
    db.session.add_all(tasks)
    db.session.commit()

    def choose(slug, exclude=None):
        return bank.get_tasks(9, title, level, count=5, user_id=user.id, day_seed=1,
                              use_plan_grade=True, exclude_texts=exclude, olympiad_slug=slug)

    for level in (1, 2, 3, 4):
        initial = choose(None)
        assert choose('rosatom') == initial
        picked = choose('kurchatov')
        assert len(picked) == 5
        assert all(t['source'] == 'daily_task_bank' and t['level'] == level for t in picked)
        if level == 4:
            assert picked == initial
            continue
        assert 'geometry_bound' in _entry(picked[0]).get('skills', [])
        assert 'construction' in _entry(picked[1]).get('skills', [])
        seen = {t['task_text'] for t in picked}
        fresh = choose('kurchatov', seen)
        assert len(fresh) == 5 and not seen.intersection(t['task_text'] for t in fresh)
    assert not BankIssue.query.count()


def test_tenth_grade_olympiads_use_different_first_exercises(app, monkeypatch):
    from models import BankIssue, DailyTaskBank, User, db
    from daily_tasks import formyla_bank as bank

    monkeypatch.setenv("DAILY_BANK_PRIORITY", "1")
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: True)
    user = User(email="g10-table@example.invalid", nickname="g10-table", role="student")
    db.session.add(user)
    catalog = json.loads((Path(__file__).resolve().parents[1] / "data/G10_T07_FIRST.json").read_bytes())
    for i, group in enumerate(catalog.values(), 1):
        for step in group["steps"]:
            db.session.add(DailyTaskBank(subtopic="G10_T07", section="algebra", level=step["level"],
                           statement=step["text"], answer=step["expected"], solution="test",
                           position=i, source_model="test"))
    db.session.commit()
    for slug, group in catalog.items():
        for step in group["steps"]:
            def choose(exclude=None):
                return bank.get_tasks(10, "G10_T07", step["level"], count=1, user_id=user.id,
                                      use_plan_grade=True, exclude_texts=exclude, olympiad_slug=slug)
            assert choose()[0]["task_text"] == step["text"]
            assert choose({step["text"]})[0]["task_text"] != step["text"]
    assert not BankIssue.query.count()
