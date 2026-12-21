"""An imported SQL bank must preserve the same preparation priorities as JSONL."""
import json
import pytest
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
        assert choose('matprazdnik') == initial
        tournament = choose('turnir-gorodov')
        if tournament != initial:
            from services.daily_olympiad import _related_exercise
            assert len(tournament) == len(initial)
            assert all(t['level'] == level and t['grade'] == 9 for t in tournament)
            assert _related_exercise('turnir-gorodov', 9, 'G9_T07', tournament[0]['task_text'])
        rosatom = choose('rosatom')
        if level == 2:
            from services.daily_olympiad import archive_example
            ctx = dict(status='applied', slug='rosatom', grade=9, practice_examples=1)
            card = archive_example(ctx, [rosatom[0]])
            assert card and card['skill'] and card['number'] == '4' and '2022' in card['label']
            assert len(rosatom) == 5 and all(t['level'] == level and t['source'] == 'daily_task_bank'
                                            for t in rosatom)
            old = {t['task_text'] for t in rosatom}
            later = choose('rosatom', old)
            assert len(later) == 5 and old.isdisjoint(t['task_text'] for t in later)
        else:
            assert rosatom == initial
        picked = choose('kurchatov')
        assert len(picked) == 5
        assert all(t['grade'] == 9 for t in picked)
        assert all(t['source'] == 'daily_task_bank' and t['level'] == level for t in picked)
        if level == 4:
            from services.daily_olympiad import archive_example
            ctx = dict(status='applied', slug='kurchatov', grade=9, reviewed_tasks=1)
            card = archive_example(ctx, [picked[0]])
            assert card['skill'] and card['number'] == '5' and '2024' in card['label']
            assert choose('kurchatov', {picked[0]['task_text']}) == choose(None, {picked[0]['task_text']})
        else:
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


@pytest.mark.parametrize("grade", (10, 11))
def test_imported_followups_keep_competition_and_level(app, monkeypatch, grade):
    from models import BankIssue, DailyTaskBank, User, db
    from daily_tasks import formyla_bank as bank
    from services.daily_bank_keys import statement_key
    from hashlib import sha256

    monkeypatch.setenv("DAILY_BANK_PRIORITY", "1")
    monkeypatch.setattr(bank, "_fallback_disabled", lambda: True)
    user = User(email=f"g{grade}-method@example.invalid", nickname=f"methods-{grade}", role="student")
    db.session.add(user)
    root = Path(__file__).resolve().parents[1]
    links = json.loads((root / f"data/G{grade}_METHOD_LINKS.json").read_bytes())
    for i, raw in enumerate((root / "FORMYLA_BANK.jsonl").read_bytes().splitlines(), 1):
        task = json.loads(raw)
        if task["grade"] != grade:
            continue
        key = sha256(statement_key(task["task_text"]).encode()).hexdigest()
        if key in links:
            db.session.add(DailyTaskBank(subtopic=links[key]["theme_id"], section="algebra",
                           level=task["level"], statement=task["task_text"], answer=task["correct_answer"],
                           solution=task["solution"], position=i, source_model="test"))
    db.session.commit()
    first = json.loads((root / "data/G10_T07_FIRST.json").read_bytes()) if grade == 10 else {}
    assert links and {v["theme_id"].split("_")[0] for v in links.values()} == {f"G{grade}"}
    for slug in sorted({ref["slug"] for entry in links.values() for ref in entry["archive"]}):
        steps = first.get(slug, {}).get("steps", [])
        for theme in sorted({v["theme_id"] for v in links.values()}):
            for level in (1, 2, 3):
                pool = {key for key, entry in links.items()
                        if entry["theme_id"] == theme and entry["level"] == level
                        and any(ref["slug"] == slug for ref in entry["archive"])}
                if not pool:
                    continue
                seen = {step["text"] for step in steps if step["level"] == level}
                for _ in range(len(pool)):
                    task, = bank.get_tasks(grade, theme, level, count=1, user_id=user.id,
                                           day_seed=7, use_plan_grade=True,
                                           olympiad_slug=slug, exclude_texts=seen)
                    text = task["task_text"]
                    assert task["level"] == level and text not in seen
                    key = sha256(statement_key(text).encode()).hexdigest()
                    assert key in pool
                    pool.remove(key)
                    seen.add(text)
                assert not pool
    assert not BankIssue.query.count()
