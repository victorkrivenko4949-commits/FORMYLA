"""Проверки автоматической и ручной выдачи реальных комплектов."""
import pytest
from services import real_probnik as rp
from services.probnik_assign import candidate_variants


@pytest.mark.parametrize('bad', [
    {'status': 'needs_review'}, {'garbled': True}, {'solution': '  '},
    {'text': ''}, {'answer': 'Критерии'}, {'num': '5'},
])
def test_bad_row_invalidates_whole_variant(monkeypatch, bad):
    rows = [dict(year=2024, grade=9, round='Финал', num=str(i),
                 text='Задача', solution='Разбор') for i in range(1, 5)]
    monkeypatch.setattr(rp, '_load_catalog', lambda _: rows)
    assert len(rp.ordered_variants('synthetic', 9)) == 1
    assert len(candidate_variants('synthetic', 9)) == 1
    rows[-1].update(bad)
    assert not rp.ordered_variants('synthetic', 9)
    assert not candidate_variants('synthetic', 9)


def test_parallel_rosatom_variants_are_separate():
    for grade in range(7, 12):
        pairs = rp.variant_codes('rosatom', grade)
        assert pairs and len({code for code, _ in pairs}) == len(pairs)
        finals = {frozenset(t['uid'] for t in v['tasks']) for _, v in pairs
                  if 'Заключительный' in v['round']}
        manual = candidate_variants('rosatom', grade)
        assert manual
        for v in manual:
            assert frozenset(t['uid'] for t in v['tasks']) in finals
        for _, v in pairs:
            assert len(v['tasks']) <= 13
            assert not any(t.get('status') == 'needs_review' for t in v['tasks'])


def test_quarantine_cannot_be_a_competition():
    assert not rp.ordered_variants('quarantine', 9)
    assert not candidate_variants('quarantine', 9)


def test_kurchatov_short_final_not_served(monkeypatch):
    rows = [dict(year=2025, grade='9', round='Заключительный этап',
                 num=str(i), text='Задача', solution='Разбор') for i in range(1, 5)]
    monkeypatch.setattr(rp, '_load_catalog', lambda _: rows)
    assert not rp.ordered_variants('kurchatov', 9)
    assert not candidate_variants('kurchatov', 9)


def test_verified_statement_images_reach_automatic_and_manual_sets():
    from pathlib import Path
    from scripts.review_v6_images import candidates

    total = 0
    for slug in ['rosatom', 'kurchatov']:
        rows = [t for t in rp._load_catalog(slug) if t.get('statement_image')]
        assert rows
        for t in rows:
            total += 1
            url = rp.statement_image_url(t)
            assert url and Path(url.lstrip('/')).read_bytes().startswith(b'\x89PNG')
            grade = int(t['grade'])
            code, num = next((code, n) for code, v in rp.variant_codes(slug, grade)
                             for n, task in rp._variant_task_numbers(v['tasks'])
                             if task['uid'] == t['uid'])
            assert rp.figures_for_task(code, num)['statement_image'] == url
            snapshot = next(task for v in candidate_variants(slug, grade)
                            for task in v['tasks'] if task['uid'] == t['uid'])
            assert snapshot['statement_image'] == url
            assert snapshot['text'] and snapshot['solution']
    assert total >= 6
    assert not rp.statement_image_url({'statement_image': '../x.png'})
    assert not rp.statement_image_url({'statement_image': 'v6/' + '0' * 24 + '.png'})
    # Сходство с OCR не должно автоматически связывать карточки.
    changed = {'text': 'Число в вершине равно 19', 'uid': 'a'}
    match = next(candidates(['x.png\tЧисло в вершине равно 10'], [changed]))
    assert match['same_text'] == 0 and not rp.statement_image_url(changed)
