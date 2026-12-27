"""Recommendations are about observed answers. Level, quota and grade stay authoritative."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from curator import session_plan
from daily_tasks import services
from daily_tasks.models import DailyTaskSet, DailyTaskItem
from models import BankIssue, DailyTaskBank, db
from services import logic_practice as practice, logic_start as logic
from services.daily_activity import lesson_progress
from services.daily_bank_keys import title_of_theme
from services.logic_bank import BANK

Q = {q.key: q for q in (*BANK, *practice.FOLLOWUPS.values())}
TODAY = date(2026, 12, 23)


def previous(key, correct=True, retried=False, days=2, bonus=False):
    return practice.Outcome(TODAY - timedelta(days=days), 1, key, Q[key].level, correct, retried, bonus)


def test_labels_are_exclusive_and_in_the_bank():
    assert set(practice.AREA) == Q.keys()
    assert sum(len(group.split()) for group in practice._AREAS.values()) == len(BANK)
    assert len(Q) == len(BANK) + len(practice.FOLLOWUPS)
    assert len(practice.METHOD) == sum(map(len, practice.METHODS.values()))
    assert all(len(group) >= 2 for group in practice.METHODS.values())
    assert set(practice.METHOD) <= Q.keys()


@pytest.mark.parametrize('source,answer', [
    ('race', 4), ('boxes', 1 + 4 + 4 * 3), ('twins', 30 - 3 * 2), ('lights', 10 // 2)])
def test_reserved_variants(source, answer):
    plan = [Q[x] for x in ('cake', 'match', 'snow')]
    prev = [previous(source, False, True)]
    target = practice.FOLLOWUPS[source]
    assert target not in BANK and target.answer == answer and target.solution and target.hint
    assert practice.recommend(plan, BANK, {source}, 5, prev, TODAY)[1] == target
    assert target not in practice.recommend(plan, BANK, {source,target.key}, 5, prev, TODAY)
    assert target not in practice.recommend(plan, plan, {source}, 5, prev, TODAY)
    assert target not in practice.recommend(plan, BANK, {source}, 5, [previous(source)], TODAY)
    assert practice.recap(prev + [previous(target.key, days=0)],TODAY)[0] == practice.METHOD[source]


def test_first_day_and_plan_integrity():
    plan = [Q['stairs'], Q['bench'], Q['tower']]
    assert practice.recommend(plan, BANK, set(), 9, [], TODAY) == plan
    assert practice.recommend(plan, BANK, set(), 9, [previous('shelf', False, True, 29)], TODAY) == plan
    for grade in range(5, 12):
        for key, old in Q.items():
            if old.grade > grade:
                continue
            used = {key}
            for levels in ((1,1,1), (1,2,1), (2,3,2,3,2)):
                stock = [q for q in BANK if q.key not in used and q.grade <= grade]
                original = [stock.pop(next(i for i,q in enumerate(stock) if q.level == level))
                            for level in levels]
                result = practice.recommend(original, BANK, used, grade, [previous(key, False, True)], TODAY)
                assert tuple(q.level for q in result) == levels
                assert len({q.key for q in result}) == len(original)
                assert all(q.key not in used and q.grade <= grade for q in result)
                assert result == practice.recommend(original, BANK, used, grade,
                                                     [previous(key, False, True)], TODAY)


def test_review_prioritizes_unsolved_misses_and_respects_the_pool():
    plan = [Q[x] for x in ('match','snow','cake')]
    wrong = [previous('queue', True, True), previous('stairs', False, True)]
    result = practice.recommend(plan, BANK, {'queue','stairs'}, 5, wrong, TODAY)
    assert result[1].key == 'lantern'
    assert sum(practice.METHOD.get(q.key) == practice.METHOD['stairs'] for q in result) == 1
    assert practice.recommend(plan, BANK, {'queue','stairs','lantern'}, 5, wrong, TODAY)[1].key == 'clock'
    assert practice.recommend(plan, plan, {'queue','stairs'}, 5, wrong, TODAY)
    small = [Q['books'],Q['lock']]
    grade5 = practice.recommend(small, BANK, {'hands'}, 5, [previous('hands',False,True)], TODAY)
    assert not any(t.key == 'net' for t in grade5)
    assert practice.recommend(small, BANK, {'hands'}, 7, [previous('hands',False,True)], TODAY)[1].key == 'net'
    assert practice.recommend(plan, BANK, {'stairs'}, 5, [previous('stairs', days=7)], TODAY)[1].key == 'lantern'


def test_same_profile_different_feedback_and_intake():
    keys = [Q['apple'], Q['lights'], Q['bench']]
    used = {'stairs','cuts','lever'}
    a = [previous('stairs', True, True), previous('cuts'), previous('lever')]
    b = [previous('stairs'), previous('cuts', True, True), previous('lever')]
    assert practice.recommend(keys, BANK, used, 8, a, TODAY)[1].key == 'lantern'
    assert practice.recommend(keys, BANK, used, 8, b, TODAY)[1].key == 'chocolate'
    areas = [practice.AREA[p.key] for p in practice.recommend(keys, BANK, used, 8, a, TODAY, ['geometry'])]
    assert len(set(areas)) == 3 and 'geometry' in areas


def test_no_claim_without_comparable_evidence():
    now = previous('lantern', days=0)
    for story in [
        [], [now], [previous('stairs',False,True)], [previous('stairs',False,True,29), now],
        [previous('stairs',False,True), previous('lantern', days=0, bonus=True)],
        [previous('stairs',False,True), previous('lantern', days=0, correct=False, retried=True)],
        [previous('stairs',False,True), previous('shelf',days=1,bonus=True), now],
        [previous('stairs',False,True), previous('path',days=0)],
        [previous('lantern',False,True), now], [previous('apple',False,True), now],
        [previous('stairs',False,True), previous('clock',days=0), now],
    ]:
        assert practice.recap(story, TODAY) is None, story
    old = previous('stairs', True, True)
    title, text = practice.recap([old,now], TODAY)
    assert title == 'Счёт промежутков' and 'со второй' in text and 'с первой' in text
    assert not any(t in text for t in ['самостоятельно','без подсказки','освоил'])
    assert 'Оба раза' in practice.recap([previous('stairs',days=7),now], TODAY)[1]
    assert 'исправить' in practice.recap([previous('lantern',retried=True,days=0)], TODAY)[1]


def test_actual_lesson_across_weekend(auth_client, test_user, monkeypatch):
    uid = test_user.id
    test_user.preferred_grade, test_user.role = 9, 'student'
    db.session.commit()
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    monkeypatch.setattr(session_plan,'_chosen_days',lambda *_:list(range(7)))
    path = '/daily_tasks/'
    def move(day):
        monkeypatch.setattr(services,'today_in_user_tz',lambda:day)
        monkeypatch.setattr('daily_tasks.routes.today_in_user_tz',lambda:day)
        monkeypatch.setattr(session_plan,'_today',lambda:day)
    def page(url=path):
        response = auth_client.get(url)
        assert response.status_code == 200
        return response.get_data(as_text=True)
    def answer(item, number, retry=0):
        with auth_client.session_transaction() as sess:
            token = sess['_csrf_token']
        r = auth_client.post(path+'logic', data=dict(csrf_token=token,action='answer',
                             item=item.id,answer=number,retry=retry))
        assert r.status_code == 303
        return r.location
    start = date(2026,12,18)
    move(start)
    with monkeypatch.context() as m:
        m.setattr(logic, 'BANK', (Q['stairs'],Q['cake'],Q['brothers']))
        assert 'ls-progress-note' not in page()
    one,two,three = logic.history(uid)
    assert one.reason == 'stairs'
    answer(one,48)
    assert 'ls-progress-note' not in page()
    answer(one,36,1)
    answer(two,two.correct_answer)
    answer(three,999998)
    answer(three,999999,1)
    assert 'удалось исправить' in page()
    move(start + timedelta(days=3))
    assert 'ls-progress-note' not in page()
    current = logic.history(uid)[3:]
    assert len(current) == 3 and current[1].reason == 'lantern'
    assert [r.reason for r in current].count('lantern') == 1
    assert 'ls-progress-note' not in page(answer(current[1],20))
    assert 'ls-progress-note' not in page(answer(current[0],current[0].correct_answer))
    last = answer(current[2],current[2].correct_answer)
    html = page(last)
    assert 'Счёт промежутков' in html and '18.12' in html and 'про ступеньки' in html and 'про фонари — с первой' in html
    assert 'Верно 3 из 3' in html
    answer(current[2],999999)
    assert 'Счёт промежутков' in page()
    assert len(logic.history(uid)) == 6 and test_user.experience_points == 25


@pytest.mark.parametrize('wrong_field', ['is_flagged','is_calibration','status','grade','user_answer'])
def test_invalid_history_is_not_feedback(wrong_field):
    row = SimpleNamespace(daily_set=SimpleNamespace(class_level=9,target_date=TODAY),
        is_flagged=False,is_calibration=False,status='answered',user_answer='36',
        slot_kind=logic.CORE,reason='stairs',difficulty_level=1,answered_at=datetime.now(),is_correct=True)
    if wrong_field == 'grade':
        row.daily_set.class_level = 8
    else:
        setattr(row,wrong_field,{'status':'skipped','user_answer':None}.get(wrong_field,True))
    assert logic._outcomes([row],9,TODAY) == []


def record_set(uid, stamp, answers, level=2, topic='G9_T07', **kwargs):
    day = (stamp + timedelta(hours=3)).date()
    daily = DailyTaskSet(user_id=uid,target_date=day,class_level=9,status='ready')
    db.session.add(daily)
    db.session.flush()
    for i,(text,correct) in enumerate(answers):
        db.session.add(DailyTaskItem(daily_set_id=daily.id,position=i+1,slot_kind='formyla_bank',
            task_text=text,difficulty_level=level,topic=title_of_theme(topic),user_answer='5',
            answered_at=stamp,is_correct=correct,status='answered',**kwargs))
    db.session.commit()


def record_bank(uid, stamp, answers, level=2, topic='G9_T07', late=False):
    for i,(text,correct) in enumerate(answers):
        task = DailyTaskBank(section='algebra',subtopic=topic,level=level,statement=text,
                             answer='5',solution='example',position=1+i,source_model='test')
        db.session.add(task)
        db.session.flush()
        db.session.add(BankIssue(user_id=uid,task_id=task.id,subtopic=topic,level=level,
                      issued_date=(stamp+timedelta(hours=3,days=-int(late))).date(),
                      user_answer='5',answered_at=stamp,is_correct=correct))
    db.session.commit()


def test_active_day_comparison_and_owner(auth_client, test_user, monkeypatch):
    from services import daily_activity
    test_user.preferred_grade, test_user.role = 9, 'student'
    db.session.commit()
    now = datetime(2026,12,22,21,15)
    uid = test_user.id
    record_set(uid, now-timedelta(days=8), [('А', True),('Поезд 12',False),('Б',False)])
    record_bank(uid, now-timedelta(minutes=3), [('В',True),('Поезд 57',False),('Г',True)])
    result = lesson_progress(uid,9,now=now)
    assert result['date']=='2026-12-23' and '1 из 3' in result['text'] and '2 из 2' in result['text']
    assert not lesson_progress(uid,8,now=now)
    assert not lesson_progress(uid,9,now=now+timedelta(days=1))
    assert not lesson_progress(uid+1,9,now=now)
    monkeypatch.setattr(daily_activity, 'lesson_progress', lambda who, grade: lesson_progress(who,grade,now=now))
    endpoint = '/daily_tasks/lesson-progress?user_id=12345'
    r = auth_client.get(endpoint)
    assert r.json == result and 'no-store' in r.headers['Cache-Control']
    assert set(r.json) == {'date','text'}
    test_user.role='teacher'
    db.session.commit()
    assert auth_client.get(endpoint).status_code==403


@pytest.mark.parametrize('case', ['flagged','calibration','single','level','topic','late','old','decline'])
def test_comparison_bounds(test_user,case):
    now = datetime(2026,12,22,13,15)
    uid = test_user.id
    record_set(uid,now - timedelta(days=28 if case=='old' else 3), [('А',True),('Б',True)],
               is_flagged=case=='flagged',is_calibration=case=='calibration')
    record_bank(uid,now-timedelta(seconds=5),[('В',False),('Г',True)][:1 if case=='single' else 2],
                level=3 if case=='level' else 2,topic='G9_T06' if case=='topic' else 'G9_T07',late=case=='late')
    note = lesson_progress(uid,9,now=now)
    if case == 'decline':
        assert '2 из 2' in note['text'] and '1 из 2' in note['text']
    else:
        assert note is None


def test_no_difficulty_inflation_on_transfer():
    harder = [Q['books'], Q['net'], Q['walk']]
    fixed = [previous('coins', True, True)]
    target = practice.recommend(harder, BANK, {'coins'}, 9, fixed, TODAY)
    assert target[1].key == 'wheel'
    assert 'сложнее' in practice.recap(fixed + [previous('wheel',days=0)], TODAY)[1]
    missed = [previous('coins', False, True)]
    assert 'wheel' not in {q.key for q in practice.recommend(harder, BANK, {'coins'}, 9, missed, TODAY)}
    assert practice.recap(missed + [previous('wheel',days=0)], TODAY) is None
    assert practice.recap([previous('wheel',True,True),previous('coins',days=0)],TODAY) is None


def test_same_total_different_next_assignment():
    # The only change across these cases is where a first mistake was recorded.
    uid, used = 70, set()
    first = []
    for i in range(3):
        question = logic.choose(uid, 9, used, 1, first=not i)
        first.append(question)
        used.add(question.key)
    assert [q.key for q in first] == ['stairs','cuts','flower']
    ordered = sorted(BANK, key=lambda q: logic._seed(uid, q.key))
    default = [q for q in ordered if q.level==1 and q.key not in used][:3]
    for error, expected in [('stairs','lantern'), ('cuts','chocolate'), (None,'birds')]:
        history = [previous(q.key, True, q.key==error) for q in first]
        result = practice.recommend(default, ordered, used, 9, history, TODAY)
        assert [q.key for q in result] == ['date',expected,'domino']


def test_two_full_samples_survive_an_intervening_single_item(test_user):
    now = datetime(2026,12,22,13,15)
    uid = test_user.id
    record_set(uid, now-timedelta(days=6), [('А',False),('Б',False)])
    record_set(uid, now-timedelta(days=3), [('В',True)])
    record_bank(uid, now-timedelta(minutes=1), [('Г',False),('Д',True)])
    note = lesson_progress(uid,9,now=now)
    assert '16.12' in note['text'] and '0 из 2' in note['text'] and '1 из 2' in note['text']


def test_focus_uses_only_current_explicit_answers(monkeypatch):
    intake = {'completed':True, 'class_level':8, 'weak_sections':['geometry','logic'], 'weak_priority':True}
    monkeypatch.setattr('services.daily_task_rotation._get_onboarding',lambda uid:intake)
    assert logic._focus(77,8) == ('geometry','logic')
    assert logic._focus(77,9) == ()
    intake['weak_priority'] = False
    assert logic._focus(77,8) == ()
    intake.update(weak_priority=True,weak_sections=['dont_know','logic'])
    assert logic._focus(77,8) == ()


def test_non_object_legacy_intake_does_not_block_practice(test_user):
    from models_curator import CuratorState
    db.session.add(CuratorState(user_id=test_user.id, grade=9, prep_state='[]'))
    db.session.commit()
    assert logic._focus(test_user.id, 9) == ()
