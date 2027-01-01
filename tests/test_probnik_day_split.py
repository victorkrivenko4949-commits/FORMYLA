"""Двухдневные туры с одинаковыми номерами (ММО, 11 класс) делятся по дням."""
from services import real_probnik as rp


def _task(num, day, src='one.pdf'):
    return {'uid': f'{day}-{num}', 'num': num, 'day': day, 'source': src}


def test_repeated_numbers_split_by_day():
    tasks = [_task(str(n), d) for d in (1, 2) for n in range(1, 6)]
    split = rp._split_by_day(tasks, {'one.pdf': tasks})
    assert list(split) == ['день 1', 'день 2']
    assert [len(v) for v in split.values()] == [5, 5]


def test_days_in_separate_documents_keep_the_document_split():
    first = [_task('1', 1, 'a.pdf'), _task('2', 1, 'a.pdf')]
    second = [_task('1', 2, 'b.pdf'), _task('2', 2, 'b.pdf')]
    assert rp._split_by_day(first + second, {'a.pdf': first, 'b.pdf': second}) == {}


def test_missing_day_or_repeat_inside_a_day_is_not_split():
    unknown = [_task('1', 1), _task('1', None)]
    assert rp._split_by_day(unknown, {'one.pdf': unknown}) == {}
    parallel = [_task('1', 1), _task('1', 1), _task('1', 2)]
    assert rp._split_by_day(parallel, {'one.pdf': parallel}) == {}


def test_mmo_grade_11_days_are_separate_sets():
    sets = [v for v in rp.ordered_variants('mmo', 11) if v['year'] == 2021]
    assert len(sets) >= 2
    for item in sets:
        nums = [str(t['num']) for t in item['tasks']]
        assert len(nums) == len(set(nums))


def test_parallel_variants_of_one_document_are_separate():
    old = [dict(_task(str(n), 0), year=2022, round='Тур', grade='11') for n in range(1, 6)]
    second = [dict(t, uid='v2' + t['uid'], variant='2') for t in old]
    groups = rp._grouped_variants(old + second, 'spbgu')
    assert {k[2]: len(v[11]) for k, v in groups.items()} == {'': 5, 'вариант 2': 5}


def test_spbgu_parallel_variants_reach_both_grades():
    for grade in (10, 11):
        labels = {v['label'] for v in rp.ordered_variants('spbgu', grade) if v['year'] == 2022}
        assert 'вариант 2' in labels


def test_named_variant_keeps_its_own_set():
    main = [_task(str(n), 0) for n in range(1, 7)]
    site = [dict(_task(str(n), 0), uid=f's{n}', variant='СтатГрад') for n in range(1, 5)]
    assert {k: len(v) for k, v in rp._split_by_variant(main + site).items()} == {'': 6, 'вариант СтатГрад': 4}
