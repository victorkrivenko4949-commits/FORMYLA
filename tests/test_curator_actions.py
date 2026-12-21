# -*- coding: utf-8 -*-
"""tests/test_curator_actions.py — куратор знает продукт и умеет действовать.

* справка FORMYLA (data/curator_guide.md) уходит в промпт куратора;
* частотные профили олимпиад: популярные темы первыми, затем остальные,
  только классы, где олимпиада реально есть;
* действия куратора: поднять уровень, поменять дни, сменить олимпиаду;
  неудача → подсказка про иконку поддержки.
Без LLM: _call_deepseek подменяется.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from models import db, User, Subscription, OlympiadPrep, PrepPlan
from models_curator import CuratorState
import services.curator_chat as curator_chat
from services import curator_actions as ca


@pytest.fixture(autouse=True)
def _admins(monkeypatch):
    """Админ в тестах — email на adm_ (пока функции только для админов)."""
    monkeypatch.setattr(User, 'is_admin', property(
        lambda self: (self.email or '').startswith('adm_')))


def _user(email, grade=11, plan='premium_intense'):
    u = User(email=email, nickname=email.split('@')[0])
    db.session.add(u)
    db.session.flush()
    cs = CuratorState(user_id=u.id)
    cs.grade = grade
    cs.prep_state = json.dumps({'intake': {'completed': True, 'grade': grade}})
    db.session.add(cs)
    if plan:
        now = datetime.utcnow()
        db.session.add(Subscription(user_id=u.id, plan=plan, status='active',
                                    is_beta_access=True, started_at=now,
                                    expires_at=now + timedelta(days=30)))
    db.session.commit()
    return u.id


def _olymp(slug, name):
    o = OlympiadPrep.query.filter_by(slug=slug).first()
    if not o:
        o = OlympiadPrep(slug=slug, name=name, short_name=name[:40],
                         grades=json.dumps(list(range(5, 12))))
        db.session.add(o)
        db.session.commit()
    return o


# ─── Справка в промпте ───────────────────────────────────────────────────

def test_guide_in_system_prompt(app):
    msgs = curator_chat._system_messages({'user_id': 1, 'admin_features': True})
    joined = '\n'.join(m['content'] for m in msgs)
    assert 'Справка FORMYLA' in joined
    assert 'доступны бесплатно' in joined and '₽' not in joined
    assert 'иконку поддержки' in joined                  # куда отправлять
    assert 'set_days' in joined and 'raise_level' in joined


# ─── Частотные профили ───────────────────────────────────────────────────

def test_all_eleven_olympiads_have_profiles():
    from services.daily_olympiad import _freq_data
    olymps = _freq_data()['olympiads']
    expected = {'euler', 'formula-unity', 'kurchatov', 'lomonosov', 'matprazdnik',
                'mmo', 'phystech', 'rosatom', 'spbgu', 'vsosh', 'vysshaya-proba'}
    assert expected <= set(olymps)


def test_rosatom_popular_first_then_rest(app):
    from services.daily_olympiad import profile_for, topic_stats
    prof = profile_for('rosatom', 11, freq=True)
    stats = topic_stats('rosatom', 11)
    popular = [t['id'] for t in stats['themes']]
    assert prof['source'] == 'catalog_frequency'
    assert prof['themes'][:len(popular)] == popular           # сначала частые
    counts = [t['count'] for t in stats['themes']]
    assert counts == sorted(counts, reverse=True)
    assert len(prof['themes']) > len(popular) or len(popular) >= 18  # потом остальные
    assert len(prof['themes']) == len(set(prof['themes']))
    assert prof['pinned'] and prof['pinned'][0] == popular[0]


def test_olympiad_only_in_its_grades(app):
    from services.daily_olympiad import profile_for
    assert profile_for('euler', 8, freq=True) is not None
    assert profile_for('euler', 9, freq=True) is None        # «Эйлер» — только 8 класс
    assert profile_for('rosatom', 5, freq=True) is None      # Росатома для 5 класса нет
    assert profile_for('fiztekh', 10, freq=True) is not None  # slug плана → каталог


def test_freq_profiles_use_registry_and_bank():
    from collections import Counter
    from pathlib import Path
    from services.daily_olympiad import profile_for, _freq_data
    from services.theme_registry import themes_of_grade, theme_title
    bank = Counter()
    root = Path(__file__).resolve().parents[1]
    with open(root / 'FORMYLA_BANK.jsonl', encoding='utf-8') as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                bank[(r.get('grade'), r.get('topic'))] += 1
    problems = []
    for slug, grades in _freq_data()['olympiads'].items():
        for g in grades:
            prof = profile_for(slug, int(g), freq=True)
            if not prof:
                continue
            valid = set(themes_of_grade(int(g)))
            for t in prof['themes']:
                if t not in valid or not bank.get((int(g), theme_title(t))):
                    problems.append(f'{slug} {g}: {t}')
    assert not problems, problems


def test_pinned_theme_every_month(app):
    from curator.monthly_cycle import build_or_get_cycle, get_cycle_info, \
        _get_monthly_cycle, _save_monthly_cycle
    from services.daily_olympiad import profile_for
    from datetime import timezone
    uid = _user('adm_pin@test.ru', grade=11, plan=None)
    o = _olymp('rosatom', 'Олимпиада «Росатом»')
    db.session.add(PrepPlan(user_id=uid, olympiad_id=o.id, status='active',
                            start_date=datetime.utcnow().date(),
                            target_date=datetime.utcnow().date() + timedelta(days=90)))
    db.session.commit()
    pinned = profile_for('rosatom', 11, freq=True)['pinned']
    months = [list(build_or_get_cycle(uid, 11)['themes'])]
    for _ in range(3):
        cs = CuratorState.query.filter_by(user_id=uid).first()
        raw = _get_monthly_cycle(cs)
        raw['started_at'] = (datetime.now(timezone.utc) - timedelta(days=32)).isoformat()
        raw['finished_at'] = datetime.now(timezone.utc).isoformat()
        _save_monthly_cycle(cs, raw)
        db.session.commit()
        months.append(list(get_cycle_info(uid)['themes']))
    for m in months:
        assert pinned[0] in m, 'самая частая тема олимпиады должна быть в каждом месяце'


# ─── Действия ────────────────────────────────────────────────────────────

def test_extract_actions_strips_marker():
    text = 'Сделаю.\n[[ACTION {"type": "raise_level"}]]'
    clean, actions = ca.extract_actions(text)
    assert clean == 'Сделаю.'
    assert actions == [{'type': 'raise_level'}]
    assert ca.extract_actions('[[ACTION {битый json}]] ok')[1] == []


def test_raise_level(app):
    from services.level_engine import get_state
    uid = _user('adm_lvl@test.ru')
    cs = CuratorState.query.filter_by(user_id=uid).first()
    cs.level_mu, cs.level_sigma = 2.0, 0.5
    db.session.commit()
    text, res = ca.apply_reply(uid, 'Поднимаю.\n[[ACTION {"type": "raise_level"}]]')
    assert res[0]['ok'] is True
    assert get_state(uid)['level'] == 3
    assert 'ACTION' not in text and 'с 2 до 3' in text
    cs.level_mu = 4.0
    db.session.commit()
    assert ca.change_level(uid, +1)['ok'] is False      # выше 4 некуда


def test_set_days(app):
    from services.schedule_days import get_user_days
    uid = _user('adm_days@test.ru', plan='premium_calm')
    res = ca.set_days(uid, [1, 3, 5])
    assert res['ok'] is True
    assert get_user_days(uid) == [1, 3, 5]
    bad = ca.set_days(uid, [1, 3])                       # «Спокойный» — ровно 3
    assert bad['ok'] is False and get_user_days(uid) == [1, 3, 5]


def test_set_days_without_plan_points_to_support(app):
    uid = _user('adm_nodays@test.ru', plan=None)
    res = ca.set_days(uid, [0, 1, 2])
    assert res['ok'] is False
    assert 'иконку поддержки' in res['message']


def test_set_olympiad_switches_plan(app):
    from services.daily_olympiad import user_olympiad
    uid = _user('adm_ol@test.ru', grade=11)
    vs = _olymp('vsosh', 'ВсОШ')
    _olymp('rosatom', 'Олимпиада «Росатом»')
    db.session.add(PrepPlan(user_id=uid, olympiad_id=vs.id, status='active',
                            start_date=datetime.utcnow().date(),
                            target_date=datetime.utcnow().date() + timedelta(days=90)))
    db.session.commit()
    res = ca.set_olympiad(uid, 'rosatom')
    assert res['ok'] is True, res
    assert user_olympiad(uid)['slug'] == 'rosatom'
    assert 'Росатом' in res['message']


def test_set_olympiad_wrong_grade(app):
    uid = _user('adm_ol5@test.ru', grade=5)
    _olymp('euler', 'Олимпиада им. Эйлера')
    res = ca.set_olympiad(uid, 'euler')
    assert res['ok'] is False


def test_unknown_action_points_to_support(app):
    uid = _user('adm_unk@test.ru')
    _text, res = ca.apply_reply(uid, 'Ок\n[[ACTION {"type": "refund"}]]')
    assert res[0]['ok'] is False and 'иконку поддержки' in res[0]['message']


def test_generate_reply_runs_action(app, monkeypatch):
    from services.level_engine import get_state
    uid = _user('adm_gen@test.ru')
    cs = CuratorState.query.filter_by(user_id=uid).first()
    cs.level_mu, cs.level_sigma = 1.0, 0.5
    db.session.commit()
    seen = {}

    def fake(msgs, thinking=False, max_tokens=1200):
        seen['msgs'] = msgs
        return 'Давай сложнее.\n[[ACTION {"type": "raise_level"}]]'
    monkeypatch.setattr(curator_chat, '_call_deepseek', fake)
    out = curator_chat.generate_reply(uid, 'подними мне уровень')
    assert out['fallback'] is False
    assert get_state(uid)['level'] == 2
    assert '[[ACTION' not in out['content']
    ctx_block = next(m['content'] for m in seen['msgs']
                     if m['content'].startswith('Данные ученика'))
    assert 'уровень задач дня: 1 из 4' in ctx_block
    assert 'дни занятий' in ctx_block


# ─── Бесплатник: куратор такой же, как на платном (CURATOR_ACTIONS_ALL_V1) ──

def test_non_admin_curator_same_as_paid(app, monkeypatch):
    """Действия куратора выполняются и у бесплатника, план-правила и
    подсказка о возможностях — тоже (раньше было только у админов)."""
    from services.level_engine import get_state
    uid = _user('kid2@test.ru')
    cs = CuratorState.query.filter_by(user_id=uid).first()
    cs.level_mu, cs.level_sigma = 1.0, 0.5
    db.session.commit()
    seen = {}

    def fake(msgs, thinking=False, max_tokens=1200):
        seen['msgs'] = msgs
        return 'Ок.\n[[ACTION {"type": "raise_level"}]]'
    monkeypatch.setattr(curator_chat, '_call_deepseek', fake)
    out = curator_chat.generate_reply(uid, 'подними уровень')
    joined = '\n'.join(m['content'] for m in seen['msgs'])
    # план-правила и действия — в промпте у всех
    assert 'ЗАПРЕЩЕНО придумывать' in joined and 'raise_level' in joined
    assert get_state(uid)['level'] == 2                       # действие выполнено
    assert '[[ACTION' not in out['content']
    assert 'Могу сам' in out['content']                       # подсказка о возможностях


def test_free_user_daily_count_capped(app, monkeypatch):
    """Бесплатнику с активными лимитами куратор говорит про 1 задачу
    в день, а не про общую норму 10."""
    uid = _user('free_kid@test.ru', plan=None)
    # включаем лимиты Free для этого пользователя
    monkeypatch.setenv('PAYWALL_MODE', 'experiment')
    monkeypatch.setenv('PAYWALL_START_AT', '2026-10-01T00:00:00Z')
    monkeypatch.setenv('PAYWALL_EXPERIMENT_ID', 'limits_v1')
    monkeypatch.setenv('PAYWALL_AB', '50')
    monkeypatch.setenv('FREE_TASKS_PER_DAY', '1')
    monkeypatch.setenv('FREE_LIMITS_DISABLED', '0')
    import services.ab as ab_mod
    monkeypatch.setattr(ab_mod, 'cohort_for', lambda e, uid_, percent=None: 'limits')

    from services import limits as limits_svc
    from models import User
    u = User.query.get(uid)
    assert limits_svc.limits_active(u)

    n = ca.daily_task_count(uid)
    assert n == 1, f'бесплатнику куратор должен говорить про 1 задачу, got {n}'


def test_paid_user_daily_count_full(app):
    """На платном тарифе — полная норма (не кап Free)."""
    uid = _user('paid_kid@test.ru')  # _user выдаёт premium_intense
    n = ca.daily_task_count(uid)
    assert n and n >= 5, f'на платном должна быть полная норма, got {n}'


def test_student_gets_missing_profiles_and_keeps_editorial_plans(app):
    from services.daily_olympiad import profile_for, PROFILE_VERSION
    uid = _user('kid@test.ru', grade=11, plan=None)
    assert profile_for('rosatom', 11, user_id=uid)['source'] == 'catalog_frequency'
    prof = profile_for('vsosh', 9, user_id=uid)
    assert prof['source'] == 'editorial' and prof['version'] == PROFILE_VERSION
    adm = _user('adm_x@test.ru', grade=11, plan=None)
    assert profile_for('rosatom', 11, user_id=adm)['source'] == 'catalog_frequency'


# ─── Только по плану + всегда предлагать, что умеет ─────────────────────

@pytest.mark.parametrize('text,bad', [
    ('Решай геометрию, алгебру и комбинаторику по 43 задачи в день.', [43]),
    ('Сегодня реши 30 задач по алгебре.', [30]),
    ('Сделай 25 задач сегодня.', [25]),
    ('Нужно 15-20 задач в день.', [15]),
    ('Нужно 5–15 задач в день.', [15]),
    ('За неделю ты решил 43 задачи — отлично!', []),          # статистика — можно
    ('Реши 10 задач дня, это ~40 минут.', []),                 # норма плана
    ('Метод: разбор + 3 задачи на закрепление.', []),
])
def test_off_plan_numbers(text, bad):
    assert ca.off_plan_numbers(text, 10) == bad


def test_curator_respects_the_actual_small_quota():
    assert ca.off_plan_numbers("Реши 5 задач.", 5) == []
    assert ca.off_plan_numbers("Реши 10 задач.", 5) == [10]
    assert ca.off_plan_numbers("Сделай 1 задачу сегодня.", 0) == [1]
    assert ca.off_plan_numbers("За неделю ты решил 10 задач.", 0) == []
    assert ca.off_plan_numbers("Реши 2–10 задач.", 5) == [10]


def test_coach_goal_advice_respects_time_and_remaining_work():
    from services.curator_goals import goal_from_state
    ctx = dict(day_kind="practice", learning_goal=goal_from_state({"learning_goal": "win"}),
               practice_strategy={"phase": "rehearsal", "challenge_count": 1})
    assert "одну задачу повышенной сложности" in curator_chat._context_block(ctx)
    ctx.update(daily_count=1, practice_strategy={"phase": "regular", "challenge_count": 2})
    assert "двух задач" not in curator_chat._context_block(ctx)
    ctx.update(daily_count=5, daily_remaining=2)
    assert "повышенной сложности" not in curator_chat._context_block(ctx)


def _fake_seq(monkeypatch, replies):
    calls = []

    def fake(msgs, thinking=False, max_tokens=1200):
        calls.append(msgs)
        return replies[min(len(calls) - 1, len(replies) - 1)]
    monkeypatch.setattr(curator_chat, '_call_deepseek', fake)
    return calls


def test_off_plan_reply_rewritten(app, monkeypatch):
    uid = _user('adm_plan@test.ru')
    calls = _fake_seq(monkeypatch, [
        'Реши геометрию и алгебру по 43 задачи в день.',
        'Сегодня — задачи дня по плану, около 40 минут.',
    ])
    out = curator_chat.generate_reply(uid, 'что мне делать?')
    assert len(calls) == 2                                     # попросили переписать
    assert '43' not in out['content']
    assert out['content'].startswith('Сегодня — задачи дня по плану')
    assert ca.CAPABILITIES_HINT in out['content']              # всегда предлагает


def test_off_plan_reply_cut_if_still_bad(app, monkeypatch):
    uid = _user('adm_plan2@test.ru')
    _fake_seq(monkeypatch, ['Открой задачи дня. Реши по 43 задачи в день.'])
    out = curator_chat.generate_reply(uid, 'что мне делать?')
    assert '43' not in out['content']
    assert 'Открой задачи дня.' in out['content']


def test_plan_lines_in_context(app, monkeypatch):
    uid = _user('adm_plan3@test.ru')
    calls = _fake_seq(monkeypatch, ['Ок.'])
    out = curator_chat.generate_reply(uid, 'привет')
    # первый вызов — классификатор темы (CURATOR_TOPICS_V1), основной
    # промпт куратора — последний
    joined = '\n'.join(m['content'] for m in calls[-1])
    assert 'ПЛАН: задач дня сегодня —' in joined
    assert 'ЗАПРЕЩЕНО придумывать' in joined
    assert out['content'].endswith(ca.CAPABILITIES_HINT)


def test_hint_not_duplicated():
    t = ca.with_capabilities_hint('Привет')
    assert ca.with_capabilities_hint(t) == t


def _active_goal(uid, olympiad, grade=9):
    plan = PrepPlan(user_id=uid, olympiad_id=olympiad.id, target_grade=grade, status='active',
                    start_date=datetime.utcnow().date(), target_date=datetime.utcnow().date() + timedelta(days=90))
    db.session.add(plan)
    db.session.commit()
    return plan


def test_curator_resolves_conflicting_intake_choice_without_rewriting_plan(app, monkeypatch):
    from services.daily_olympiad import daily_context, set_daily_focus, user_olympiad

    uid = _user('goal@test.local', grade=8, plan=None)
    k = _olymp('kurchatov', 'Курчатов')
    r = _olymp('rosatom', 'Росатом')
    plan = _active_goal(uid, k)
    assert set_daily_focus(uid, r.slug)
    monkeypatch.setattr(curator_chat, 'classify_topic', lambda _: None)
    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda *a, **kw:
                        'Выбираем цель.\n[[ACTION {"type":"set_olympiad","slug":"kurchatov"}]]')
    reply = curator_chat.generate_reply(uid, 'Хочу готовиться к Курчатову, переключи задачи дня.')
    assert reply['actions'][0]['ok']
    assert user_olympiad(uid)['slug'] == 'kurchatov'
    assert daily_context(uid)['status'] == 'applied'
    assert curator_chat.build_context(uid)['grade'] == 9
    assert ca.set_olympiad(uid, 'rosatom')['ok']
    assert user_olympiad(uid)['slug'] == r.slug
    assert db.session.get(PrepPlan, plan.id).olympiad_id == k.id


@pytest.mark.parametrize('weak,level', [('G9_T07', 1), ('G9_T05', 2)])
def test_curator_personalizes_first_assignment_and_keeps_it_on_switch(app, monkeypatch, weak, level):
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from services.daily_olympiad import daily_context
    from services.daily_task_rotation import pick_daily_set
    from services.theme_registry import theme_title

    from datetime import timezone
    from services import daily_task_rotation as rotation

    now = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr("daily_tasks.services.today_in_user_tz", lambda: now.date())
    monkeypatch.setattr(monthly_cycle, "datetime", Clock)
    monkeypatch.setattr(rotation, "datetime", Clock)
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    uid = _user('begin@test.local', grade=9, plan=None)
    _olymp('kurchatov', 'Курчатов')
    _olymp('rosatom', 'Росатом')
    cs = CuratorState.query.filter_by(user_id=uid).one()
    cs.level_by_theme = json.dumps({weak: {'mu': level}})
    db.session.commit()
    result = ca.set_olympiad(uid, 'kurchatov')
    assert result['ok'] and theme_title(weak) in result['message'], result
    assert 'по твоим результатам' in result['message'].lower()
    assert not PrepPlan.query.filter_by(user_id=uid).count()
    assert monthly_cycle.get_cycle_info(uid)['current_theme'] == weak
    assert any('стоит потренировать' in line and theme_title(weak) in line
               for line in ca.state_lines(uid, 9))
    assert daily_context(uid)['status'] == 'applied'
    monthly_cycle.advance_day(uid)
    tasks = pick_daily_set(uid)['tasks']
    assert tasks and all(t['topic'] == theme_title(weak) for t in tasks)
    first = db.session.get(DailyTaskItem, tasks[0]['task_id'])
    assert first.difficulty_level == level
    first.user_answer = '42'
    first.answered_at = datetime.utcnow()
    db.session.commit()
    result = ca.set_olympiad(uid, 'rosatom')
    assert result['ok'] and 'следующ' in result['message']
    assert daily_context(uid)['status'] == 'stale_set'
    assert 'следующ' in ' '.join(ca.state_lines(uid, 9)).lower()
    assert DailyTaskSet.query.filter_by(user_id=uid).count() == 1
    assert db.session.get(DailyTaskItem, first.id).user_answer == '42'
    again = pick_daily_set(uid)['tasks']
    assert [t['task_id'] for t in again] == [t['task_id'] for t in tasks]
    assert 'solution' in again[0] and all('solution' not in t for t in again[1:])
    # Уточнение результата после смены цели тоже влияет на следующее занятие.
    priority = weak if level == 1 else 'G9_T07'
    if priority != weak:
        cs.level_by_theme = json.dumps({weak: {'mu': 4}, priority: {'mu': 1}})
        db.session.commit()
    now += timedelta(days=1 if level == 1 else 3)
    assert daily_context(uid)['status'] == 'pending'
    if level == 1:
        monthly_cycle.apply_olympiad_cycle(uid)
    else:
        # На ещё не проверенной теме нужна диагностика, даже при прямой выдаче.
        probe = pick_daily_set(uid)
        assert probe.get('probe_required') and probe['theme_id'] == priority
        assert DailyTaskSet.query.filter_by(user_id=uid).count() == 1
    assert monthly_cycle.get_cycle_info(uid)['current_theme'] == priority
    monthly_cycle.advance_day(uid)
    new = pick_daily_set(uid)['tasks']
    assert new and all(t['topic'] == theme_title(priority) for t in new)
    context = daily_context(uid)
    assert context['slug'] == 'rosatom' and context['status'] == 'applied'
    assert db.session.get(DailyTaskItem, first.id).user_answer == '42'


def test_curator_does_not_offer_inactive_goals_or_claim_an_unbuilt_cycle(app, monkeypatch):
    from services.daily_olympiad import user_olympiad

    uid = _user('choices@test.local', grade=9, plan=None)
    _olymp('kurchatov', 'Курчатов')
    _olymp('rosatom', 'Росатом').is_active = False
    db.session.commit()
    assert 'rosatom' not in '\n'.join(ca.state_lines(uid, 9))
    assert not ca.set_olympiad(uid, 'rosatom')['ok']
    assert not user_olympiad(uid)
    reply, actions = ca.apply_reply(uid, 'Готово!\n'
                                    '[[ACTION {"type":"set_olympiad","slug":"kurchatov"}]]\n'
                                    '[[ACTION {"type":"set_olympiad","slug":"rosatom"}]]')
    assert not actions[0]['ok'] and 'Готово' not in reply
    assert not user_olympiad(uid)
    monkeypatch.setattr('curator.monthly_cycle.apply_olympiad_cycle',
                        lambda _: {'applied': False, 'reason': 'error'})
    result = ca.set_olympiad(uid, 'kurchatov')
    assert not result['ok'] and 'Готово' not in result['message']


def _logged_in_chat(client, app, uid):
    from routes.curator_chat import curator_chat_bp

    if curator_chat_bp.name not in app.blueprints:
        app.register_blueprint(curator_chat_bp)
    with client.session_transaction() as session:
        session["_user_id"] = str(uid)
        session["_csrf_token"] = "choose"


def test_goal_in_chat_and_dashboard_share_class_selection_and_real_messages(app, client, monkeypatch):
    from services.daily_olympiad import daily_context

    uid = _user('curator-ui@test.local', grade=8, plan=None)
    k = _olymp('kurchatov', 'Курчатов')
    _olymp('rosatom', 'Росатом')
    _active_goal(uid, k, grade=9)
    _logged_in_chat(client, app, uid)
    page = client.get('/curator').get_data(as_text=True)
    assert 'Цель для задач дня · 9 класс' in page
    assert 'value="kurchatov" selected' in page
    assert 'action="/daily_tasks/focus"' in page
    assert client.post('/daily_tasks/focus', data={'slug': 'rosatom'}).status_code == 403
    result = client.post('/daily_tasks/focus', data={'slug': 'rosatom', 'csrf_token': 'choose'})
    assert result.status_code == 303
    assert daily_context(uid)['slug'] == 'rosatom'
    assert 'value="rosatom" selected' in client.get('/curator').get_data(as_text=True)

    monkeypatch.setattr(curator_chat, 'classify_topic', lambda _: None)
    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda *a, **kw:
                        'Меняю цель.\n[[ACTION {"type":"set_olympiad","slug":"kurchatov"}]]')
    response = client.post('/api/curator/chat', json={'text': 'Выбираю Курчатова'})
    assert response.status_code == 200 and response.json['ok']
    assert response.json['daily_goal'] == {'selected': 'kurchatov', 'stale': False}
    assert 'Курчатов' in response.json['messages'][-1]['content']
    assert 'в заданиях прошлых лет' in response.json['messages'][-1]['content']
    assert '[[ACTION' not in response.json['messages'][-1]['content']
    assert daily_context(uid)['slug'] == 'kurchatov'
    assert 'value="kurchatov" selected' in client.get('/curator').get_data(as_text=True)


def test_model_cannot_switch_focus_when_student_asks_for_advice(app, client, monkeypatch):
    from services.daily_olympiad import user_olympiad

    uid = _user('goal-advice@test.local', grade=9, plan=None)
    _olymp('kurchatov', 'Курчатов')
    _active_goal(uid, _olymp('rosatom', 'Росатом'))
    _logged_in_chat(client, app, uid)
    monkeypatch.setattr(curator_chat, 'classify_topic', lambda _: None)
    prompts = []

    def wrong_choice(messages, **kwargs):
        prompts.append(messages)
        return 'Готово!\n[[ACTION {"type":"set_olympiad","slug":"kurchatov"}]]'

    monkeypatch.setattr(curator_chat, '_call_deepseek', wrong_choice)
    question = 'Курчатов или Росатом, что лучше для меня?'
    response = client.post('/api/curator/chat', json={'text': question})
    assert response.status_code == 200 and response.json['ok']
    assert user_olympiad(uid)['slug'] == 'rosatom'
    assert 'daily_goal' not in response.json
    last = response.json['messages'][-1]['content']
    assert 'Готово' not in last and '[[ACTION' not in last and 'над чатом' in last
    assert [m['content'] for m in prompts[-1] if m['role'] == 'user'] == [question]


def test_student_can_set_focus_during_outage_and_failed_reply_is_not_duplicated(app, client, monkeypatch):
    from services.daily_olympiad import user_olympiad

    uid = _user('goal-outage@test.local', grade=9, plan=None)
    _olymp('kurchatov', 'Курчатов')
    _logged_in_chat(client, app, uid)
    calls = []

    def offline(*args, **kwargs):
        calls.append(True)
        raise TimeoutError()

    monkeypatch.setattr(curator_chat, '_call_deepseek', offline)
    msg = 'Выбираю «Курчатов»!'
    response = client.post('/api/curator/chat', json={'text': msg})
    assert response.json['daily_goal'] == {'selected': 'kurchatov', 'stale': False}
    assert not calls
    assert user_olympiad(uid)['slug'] == 'kurchatov'
    question = 'Помоги разобраться с задачами дня'
    response = client.post('/api/curator/chat', json={'text': question})
    assert calls and response.json['ok'] and 'daily_goal' not in response.json
    assert 'над чатом' in response.json['messages'][-1]['content']

    monkeypatch.setattr(curator_chat, 'generate_reply', offline)
    response = client.post('/api/curator/chat', json={'text': 'Как мне продолжить?'})
    assert response.json['ok']
    users = [m['content'] for m in response.json['messages'] if m['role'] == 'user']
    assert users == [msg, question, 'Как мне продолжить?']
    assert user_olympiad(uid)['slug'] == 'kurchatov'


@pytest.mark.parametrize('message, expected', [
    ('Выбираю Курчатова', 'kurchatov'),
    ('Хочу готовиться к Курчатову, переключи задачи дня.', 'kurchatov'),
    ('Пожалуйста, переключи задачи дня на «Росатом»!', 'rosatom'),
    ('Я выбираю Высшую пробу', 'vysshaya-proba'),
    ('Не переключай задачи дня на Курчатова', None),
    ('Что выбрать, Курчатова или Росатом?', None),
    ('Я выбираю Курчатова или Росатом', None),
    ('Хочу готовиться к Курчатову, но цель пока не меняй', None),
    ('Выбираю Курчатова?', None),
    ('Хочу готовиться к Росатому за 10 класс?', None),
    ('Выбираю Курчатова или Росатом за 9 класс', None),
    ('Выбираю Курчатова за 9 класс, но пока не меняй', None),
    ('«Выбираю Курчатова»', None),
    ('да', None),
])
def test_focus_requires_an_unambiguous_command(message, expected):
    assert ca.explicit_goal_slug(message) == expected


def test_key_rejection_shows_current_plan_without_retry_or_mutation(app, monkeypatch):
    from daily_tasks.pipeline.deepseek_client import DeepSeekHTTPError
    from services.daily_olympiad import user_olympiad

    uid = _user('curator-key@test.local', grade=9, plan=None)
    _olymp('kurchatov', 'Курчатов')
    assert ca.set_olympiad(uid, 'kurchatov')['ok']
    requests = []

    def denied(messages, **kwargs):
        requests.append(messages)
        raise DeepSeekHTTPError(401, 'sensitive diagnostic')

    monkeypatch.setattr(curator_chat, '_call_deepseek', denied)
    reply = curator_chat.generate_reply(uid, 'Как мне продолжить?')
    assert reply['fallback'] and len(requests) == 1
    assert 'Курчатов' in reply['content'] and '9 класс' in reply['content']
    assert 'sensitive' not in reply['content']
    assert user_olympiad(uid)['slug'] == 'kurchatov'


@pytest.mark.parametrize("grade,slug,message", [
    (9, "kurchatov", "Выбираю «Курчатов» за 9 класс."),
    (9, "kurchatov", "Начни подготовку к олимпиаде Курчатова, 9-й класс"),
    (10, "rosatom", "Я хочу готовиться к Росатому в 10 классе!"),
    (10, "rosatom", "Переключи задачи дня на «Росатом» для 10-го класса, пожалуйста."),
])
def test_explicit_chat_selection_honours_preparation_grade(app, monkeypatch, grade, slug, message):
    from services.daily_olympiad import daily_context

    uid = _user("goal-grade@test.local", grade=8, plan=None)
    other = "rosatom" if slug == "kurchatov" else "kurchatov"
    _olymp(slug, slug)
    _active_goal(uid, _olymp(other, other), grade=grade)
    monkeypatch.setattr(curator_chat, "classify_topic",
                        lambda *_: pytest.fail("explicit selection must not call a model"))
    reply = curator_chat.generate_reply(uid, message)
    assert reply["actions"][0]["ok"]
    assert daily_context(uid)["slug"] == slug
    assert daily_context(uid)["grade"] == grade


@pytest.mark.parametrize("message", [
    "Выбираю Турнир городов",
    "Хочу готовиться к Тургору",
    "Выбираю ПВГ",
    "Выбираю «Покори Воробьёвы горы!»",
])
def test_retired_chat_goal_preserves_current_goal(app, monkeypatch, message):
    from services.daily_olympiad import daily_context

    uid = _user('goal-retired@test.local', grade=9, plan=None)
    _active_goal(uid, _olymp('kurchatov', 'Курчатов'), grade=9)
    monkeypatch.setattr(curator_chat, 'classify_topic',
                        lambda *_: pytest.fail('explicit refusal must not call a model'))
    reply = curator_chat.generate_reply(uid, message)
    assert reply['actions'][0]['type'] == 'set_olympiad'
    assert not reply['actions'][0]['ok']
    assert 'недоступна' in reply['content']
    assert daily_context(uid)['slug'] == 'kurchatov'


@pytest.mark.parametrize('target', ['Турнир городов', 'pvg'])
def test_retired_target_cannot_start_onboarding_or_create_plan(app, monkeypatch, target):
    from curator import planner, routes

    monkeypatch.setattr(routes, '_get_current_user_id', lambda: 1)
    monkeypatch.setattr(routes, 'start_diagnostic_session',
                        lambda **_: pytest.fail('retired onboarding must not create a session'))
    monkeypatch.setattr(routes, 'create_plan_from_diagnostic',
                        lambda **_: pytest.fail('retired plan must not reach planner'))
    with app.test_request_context(json={'target_olympiad': target, 'diagnostic_id': 1}):
        assert routes.api_onboarding()[1] == 400
        assert routes.api_plans_create()[1] == 400
    assert planner.create_plan_from_diagnostic(1, object(), target_olympiad=target) is None


@pytest.mark.parametrize('archived', ['turnir-gorodov', 'pvg'])
def test_pick_probnik_drops_a_retired_preference(monkeypatch, archived):
    from curator import session_plan
    from services import olympiad_ladder

    seen = []
    variant = {'code': 'real-vsosh-example', 'title': 'ВсОШ'}
    monkeypatch.setattr(session_plan, '_user_grade', lambda _: 9)
    monkeypatch.setattr(olympiad_ladder, 'pick_next',
                        lambda *_, preferred_slug: seen.append(preferred_slug) or variant)
    assert session_plan._pick_probnik(1, archived, set()) is variant
    assert seen == [None]


def test_grade_mismatch_does_not_change_goal_or_plan(app, monkeypatch):
    from services.daily_olympiad import daily_context

    uid = _user("goal-mismatch@test.local", grade=10, plan=None)
    _olymp("rosatom", "Росатом")
    _active_goal(uid, _olymp("kurchatov", "Курчатов"), grade=9)
    monkeypatch.setattr(curator_chat, "classify_topic",
                        lambda *_: pytest.fail("grade conflict must not call a model"))
    reply = curator_chat.generate_reply(uid, "Выбираю Росатом за 10 класс")
    assert not reply["actions"][0]["ok"]
    assert "9 класс" in reply["content"] and "10 класс" in reply["content"]
    assert daily_context(uid)["slug"] == "kurchatov"
    assert daily_context(uid)["grade"] == 9
