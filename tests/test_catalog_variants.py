"""Проверки автоматической и ручной выдачи реальных комплектов."""
import pytest
from services import real_probnik as rp
from services.probnik_assign import candidate_variants


@pytest.mark.parametrize('bad', [
    {'status': 'needs_review'}, {'garbled': True}, {'solution': '  '},
    {'text': ''}, {'answer': 'Критерии'}, {'num': '5'},
    {'text': 'Задача. Ответ: 8.'}, {'text': 'Условие.\nРешение. Разбор.'},
    {'solution': 'Вместо дроби \x00 в формуле'}, {'text': 'Искажённый знак \uf0d0ABC'},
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

    checked = set()
    for slug in ['rosatom', 'kurchatov', 'mmo', 'vsosh', 'euler']:
        rows = [t for t in rp._load_catalog(slug) if t.get('statement_image')]
        assert rows
        for grade in {int(t['grade']) for t in rows}:
            pairs = rp.variant_codes(slug, grade)
            codes = {task['uid']: (code, n) for code, v in pairs
                     for n, task in rp._variant_task_numbers(v['tasks'])}
            snapshots = {task['uid']: task for v in candidate_variants(slug, grade, stage=None)
                         for task in v['tasks']}
            for t in (t for t in rows if int(t['grade']) == grade):
                uid = t['uid']
                url = rp.statement_image_url(t)
                assert url and Path(url.lstrip('/')).read_bytes().startswith(b'\x89PNG')
                assert t['text'] and t['solution'] and t['status'] != 'needs_review'
                # Карточка в каталоге может относиться к неполному комплекту.
                if uid in codes:
                    code, num = codes[uid]
                    assert rp.figures_for_task(code, num)['statement_image'] == url
                if uid in snapshots:
                    assert snapshots[uid]['statement_image'] == url
                    assert snapshots[uid]['text'] and snapshots[uid]['solution']
                if uid in snapshots and uid in codes:
                    checked.add(uid)
    for prefix in ('cd44a10808', '8246d6dbf', 'ecb416a2e0', 'e2c94cdb2a',
                   '2d2e07cb56', '59eae15205'):
        assert any(uid.startswith(prefix) for uid in checked), prefix
    assert not rp.statement_image_url({'statement_image': '../x.png'})
    assert not rp.statement_image_url({'statement_image': 'v6/' + '0' * 24 + '.png'})
    # Сходство с OCR не должно автоматически связывать карточки.
    changed = {'text': 'Число в вершине равно 19', 'uid': 'a'}
    match = next(candidates(['x.png\tЧисло в вершине равно 10'], [changed]))
    assert match['same_text'] == 0 and not rp.statement_image_url(changed)


def test_no_answer_leaks_or_broken_glyphs_in_practice():
    from scripts.audit_daily_content import catalog_report
    result = catalog_report()
    assert result['tasks'] == result['unique_ids']
    assert result['statement_images'] >= 80
    assert not result['missing_statement_images']
    assert not result['leaked_answers']
    assert not result['damaged_outside_review']
    for entry in result['competitions'].values():
        assert not entry['sets_with_review_flag'] and not entry['duplicate_codes']


def test_repaired_kurchatov_decimal_and_systems():
    rows = rp._load_catalog('kurchatov')

    def find(prefix):
        return next(t for t in rows if t['uid'].startswith(prefix))

    assert '100' in find('73c3d60b')['answer'] and '57' in find('73c3d60b')['answer']
    assert '20=18' in find('923b7622')['solution']
    assert '24=15' in find('923b7622')['solution']
    assert '(0,0,0)' not in find('76d1ace5')['answer']
    assert '(0,0,0)' in find('73cd266a')['answer']
    assert find('53bf8e6a')['answer'] != 'Критерии'
