# -*- coding: utf-8 -*-
"""tests/test_daily_olympiad.py — OLYMPIAD_DAILY_V1: задачи дня под выбранную
олимпиаду (пункты 5-8).

Проверки детерминированные, без LLM:
* профили — точные theme_id из theme_registry (неизвестный ID — ошибка
  теста, а не молчаливый пропуск);
* каждая тема профиля обеспечена задачами в FORMYLA_BANK.jsonl для этого
  класса (иначе «Задач пока нет»);
* месячный цикл пользователя с олимпиадой строится из профиля, с
  приоритетом слабости ученика; без олимпиады — прежнее поведение,
  строго без изменений;
* неподдерживаемая олимпиада не подменяется молча общим пулом
  (статус no_profile, цикл не трогается);
* rollover (31 день) продолжает профиль, а не уходит в общий пул;
* apply идемпотентен и не ломает текущую тему дня;
* выданный сет несёт контекст: смена олимпиады без ответов → перевыпуск,
  с ответами — история сохраняется;
* страница задач дня честно помечает олимпиаду.

Run: pytest tests/test_daily_olympiad.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest


@pytest.fixture(autouse=True)
def _no_admins(monkeypatch):
    """Обычный ученик, даже если его ID в чистой базе равен 1."""
    from models import User
    monkeypatch.setattr(User, 'is_admin', property(lambda self: False))


# ─── Хелперы ─────────────────────────────────────────────────────────────


def _moscow_today():
    from daily_tasks.services import today_in_user_tz
    return today_in_user_tz()


def test_cycle_respects_moscow_midnight(app, monkeypatch):
    from datetime import date
    from curator.monthly_cycle import _compute_day_index

    monkeypatch.setattr('daily_tasks.services.today_in_user_tz', lambda: date(2026, 12, 18))
    assert _compute_day_index('2026-12-17T20:59:59+00:00') == 2
    assert _compute_day_index('2026-12-17T21:00:00+00:00') == 1
    assert _compute_day_index('2026-12-18') == 1

    from services import daily_task_rotation as rotation
    cycle = {'active': True, 'blocked': False, 'last_probe_date': '2026-12-18'}
    monkeypatch.setattr('curator.monthly_cycle.get_cycle_info', lambda uid: cycle)
    assert rotation.get_daily_task_count(123) == max(
        rotation.DAILY_TASKS_PER_DAY - 5, rotation.MIN_DAILY_TASKS)
    cycle['last_probe_date'] = '2026-12-17'
    assert rotation.get_daily_task_count(123) == rotation.DAILY_TASKS_PER_DAY


def _mk_user(app, email: str, grade: int = 9):
    from models import db, User
    from models_curator import CuratorState
    with app.app_context():
        u = User.query.filter_by(email=email).first()
        if not u:
            u = User(email=email, nickname=email.split('@')[0])
            db.session.add(u)
            db.session.flush()
        cs = CuratorState.query.filter_by(user_id=u.id).first()
        if cs is None:
            cs = CuratorState(user_id=u.id)
            db.session.add(cs)
        cs.grade = grade
        cs.prep_state = json.dumps({
            'intake': {'completed': True, 'grade': grade},
        })
        db.session.commit()
        return u.id


def _mk_olympiad(app, slug: str, name: str):
    from models import db, OlympiadPrep
    with app.app_context():
        o = OlympiadPrep.query.filter_by(slug=slug).first()
        if not o:
            o = OlympiadPrep(slug=slug, name=name, short_name=name[:40],
                            grades=json.dumps([5, 6, 7, 8, 9, 10, 11]))
            db.session.add(o)
            db.session.flush()
        db.session.commit()
        return o.id


def _mk_plan(app, user_id: int, olympiad_id: int):
    from models import db, PrepPlan
    with app.app_context():
        plan = PrepPlan.query.filter_by(user_id=user_id).first()
        if plan:
            plan.olympiad_id = olympiad_id
            plan.status = 'active'
        else:
            plan = PrepPlan(user_id=user_id, olympiad_id=olympiad_id,
                            status='active',
                            start_date=_moscow_today(),
                            target_date=_moscow_today() + timedelta(days=90))
            db.session.add(plan)
        db.session.commit()
        return plan.id


def _get_mc(app, user_id: int):
    from models_curator import CuratorState
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if not cs or not cs.prep_state:
            return {}
        raw = cs.prep_state
        prep = raw if isinstance(raw, dict) else json.loads(raw)
        return prep.get('monthly_cycle') or {}


def _set_probe_done_today(app, user_id: int):
    """Снять утренний срез: probe_last_date = сегодня И тема дня закрыта
    в done_themes (иначе get_cycle_info/pick_daily_set считают цикл
    blocked и задачи дня не выдаются — рендерится ветка «Сначала тест»)."""
    from models import db
    from models_curator import CuratorState
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        prep = cs.prep_state
        if isinstance(prep, str):
            prep = json.loads(prep)
        mc = prep.get('monthly_cycle') or {}
        mc['last_probe_date'] = _moscow_today().isoformat()
        # тема дня считается протестированной
        from curator.monthly_cycle import get_cycle_info
        cur = get_cycle_info(user_id).get('current_theme')
        if cur:
            done = list(mc.get('done_themes') or [])
            if cur not in done:
                done.append(cur)
            mc['done_themes'] = done
        prep['monthly_cycle'] = mc
        cs.prep_state = json.dumps(prep, ensure_ascii=False)
        db.session.commit()


# ─── Валидность профилей ────────────────────────────────────────────────


def test_profiles_reference_real_registry(app):
    from services.daily_olympiad import OLYMPIAD_PROFILES
    from services.theme_registry import themes_of_grade
    problems = []
    for slug, prof in OLYMPIAD_PROFILES.items():
        for grade, themes in prof['grade_plans'].items():
            valid = set(themes_of_grade(grade))
            for t in themes:
                if t not in valid:
                    problems.append(f'{slug} класс {grade}: неизвестная тема {t}')
    assert not problems, 'Профили ссылаются на темы вне реестра: ' + '; '.join(problems)


def test_profiles_have_bank_tasks():
    """Каждая тема профиля должна иметь задачи в банке для этого класса."""
    from collections import Counter
    from services.daily_olympiad import OLYMPIAD_PROFILES
    from services.theme_registry import theme_title
    bank = Counter()
    with open(_ROOT / 'FORMYLA_BANK.jsonl', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                r = json.loads(line)
                bank[(r.get('grade'), r.get('topic'))] += 1
    problems = []
    for slug, prof in OLYMPIAD_PROFILES.items():
        for grade, themes in prof['grade_plans'].items():
            for t in themes:
                if bank.get((grade, theme_title(t)), 0) == 0:
                    problems.append(f'{slug} класс {grade}: тема {t} без задач в банке')
    assert not problems, 'Темы профилей без покрытия банком: ' + '; '.join(problems)


def test_profile_for_boundaries(app):
    from services.daily_olympiad import profile_for
    assert profile_for('vsosh', 9) is not None
    assert profile_for('no-such-olympiad', 9) is None
    assert profile_for('vsosh', 12) is None   # класс не покрывается профилем
    assert profile_for('vsosh', None) is None


# ─── Контекст и цикл ────────────────────────────────────────────────────


def test_daily_context_applied(app):
    from services.daily_olympiad import daily_context
    from curator.monthly_cycle import build_or_get_cycle
    uid = _mk_user(app, 'odo1@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    build_or_get_cycle(uid, 9)  # цикл из профиля — только тогда applied
    ctx = daily_context(uid)
    assert ctx['status'] == 'applied'
    assert ctx['slug'] == 'vsosh'
    assert ctx['grade'] == 9


def test_daily_context_pending_until_cycle_applied(app):
    """Профиль выбран, но цикл ещё не применён — честный pending."""
    from services.daily_olympiad import daily_context
    uid = _mk_user(app, 'odo12@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    assert daily_context(uid)['status'] == 'pending'


def test_daily_context_no_olympiad(app):
    from services.daily_olympiad import daily_context
    uid = _mk_user(app, 'odo2@test.local', grade=9)
    assert daily_context(uid) == {'status': 'no_olympiad'}


def test_cycle_built_from_profile(app):
    from curator.monthly_cycle import build_or_get_cycle
    from services.daily_olympiad import profile_for
    uid = _mk_user(app, 'odo3@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    mc = build_or_get_cycle(uid, 9)
    prof = profile_for('vsosh', 9)
    assert len(mc['themes']) == 7
    assert set(mc['themes']) <= set(prof['themes'])
    assert mc['olympiad_slug'] == 'vsosh'
    assert mc['olympiad_grade'] == 9


def test_cycle_without_olympiad_unchanged(app):
    """Без олимпиады — прежнее поведение, строго без изменений."""
    from curator.monthly_cycle import build_or_get_cycle
    uid = _mk_user(app, 'odo4@test.local', grade=9)
    mc = build_or_get_cycle(uid, 9)
    assert len(mc['themes']) == 7
    assert 'olympiad_slug' not in mc
    assert 'olympiad_unsupported' not in mc


def test_unsupported_slug_no_silent_generic(app):
    """Неподдерживаемая олимпиада: статус no_profile, цикл НЕ подменяется."""
    from curator.monthly_cycle import build_or_get_cycle, apply_olympiad_cycle
    from services.daily_olympiad import daily_context
    uid = _mk_user(app, 'odo5@test.local', grade=9)
    oid = _mk_olympiad(app, 'unknown-slug', 'Неизвестная олимпиада')
    _mk_plan(app, uid, oid)
    mc_before = build_or_get_cycle(uid, 9)
    ctx = daily_context(uid)
    assert ctx['status'] == 'no_profile'
    assert ctx['slug'] == 'unknown-slug'
    res = apply_olympiad_cycle(uid)
    assert res['applied'] is False
    assert res['reason'] == 'no_profile'
    mc_after = _get_mc(app, uid)
    assert mc_after['themes'] == mc_before['themes']       # цикл не тронут
    assert mc_after.get('olympiad_unsupported') is True     # пометка честная


def test_weakness_orders_selection(app):
    """Слабость ученика первична: измеренные темы идут раньше."""
    from curator.monthly_cycle import build_or_get_cycle
    from models import db
    from models_curator import CuratorState
    uid = _mk_user(app, 'odo6@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)

    # без измерений — порядок профиля: самая частая тема олимпиады первая
    from services.daily_olympiad import profile_for
    mc = build_or_get_cycle(uid, 9)
    first = profile_for('vsosh', 9)['themes'][0]
    assert mc['themes'][0] == first
    weak = mc['themes'][-1]          # тема из конца окна

    # слабость в теме окна → она первая
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=uid).first()
        cs.level_by_theme = json.dumps({
            weak: {'mu': 1.0},    # очень слаб
            first: {'mu': 4.0},   # силён
        })
        db.session.commit()
    from curator.monthly_cycle import _get_monthly_cycle, _save_monthly_cycle
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=uid).first()
        raw = _get_monthly_cycle(cs)
        raw.pop('themes', None)      # заставить пересобрать темы
        _save_monthly_cycle(cs, raw)
        db.session.commit()
    mc2 = build_or_get_cycle(uid, 9)
    assert mc2['themes'][0] == weak, 'слабейшая тема должна идти первой'


def test_by_section_fallback_orders_selection(app):
    """level_by_theme пуст, но by_section заполнен (анкета): темы слабого
    раздела идут раньше — случай, который просило проверить ревью."""
    from curator.monthly_cycle import build_or_get_cycle
    from models import db
    from models_curator import CuratorState
    uid = _mk_user(app, 'odo13@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    # слабый раздел — геометрия (в окне есть G9_T16)
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=uid).first()
        cs.level_mu = 3.0
        cs.level_sigma = 0.5
        cs.level_by_section = json.dumps({
            'algebra': {'mu': 4.0, 'sigma': 0.5, 'n': 3},
            'geometry': {'mu': 1.2, 'sigma': 0.5, 'n': 3},
            'number_theory': {'mu': 3.5, 'sigma': 0.5, 'n': 3},
            'combinatorics': {'mu': 3.0, 'sigma': 0.5, 'n': 3},
            'logic': {'mu': 3.0, 'sigma': 0.5, 'n': 3},
        })
        db.session.commit()
    mc = build_or_get_cycle(uid, 9)
    from services.theme_registry import section_of_theme
    assert section_of_theme(mc['themes'][0]) == 'geometry', (
        'тема слабого раздела (геометрия) должна идти первой при пустом level_by_theme'
    )


def test_section_cap_strict(app):
    """MAX_PER_SECTION действует строго: не более 2 тем на секцию."""
    from curator.monthly_cycle import build_or_get_cycle
    from services.theme_registry import section_of_theme
    from collections import Counter
    uid = _mk_user(app, 'odo14@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    mc = build_or_get_cycle(uid, 9)
    counts = Counter(section_of_theme(t) or '?' for t in mc['themes'])
    assert all(c <= 2 for c in counts.values()), f'нарушен лимит секций: {counts}'


def test_rotation_across_months_no_stuck_seven(app):
    """Ротация оффсетом: хвост профиля ротируется между месяцами —
    «залипшей» семёрки нет (4 последовательных месяца, пул из 12 тем)."""
    from curator.monthly_cycle import build_or_get_cycle, get_cycle_info, _save_monthly_cycle, _get_monthly_cycle
    from models import db
    from models_curator import CuratorState
    from services.daily_olympiad import profile_for
    uid = _mk_user(app, 'odo15@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    prof = profile_for('vsosh', 9)
    assert len(prof['themes']) >= 12

    months = []
    mc = build_or_get_cycle(uid, 9)
    months.append(list(mc['themes']))
    # пул частотного профиля — 18 тем: хватает 6 месяцев
    for _ in range(5):
        # «месяц прошёл»: 32 дня назад + finished
        with app.app_context():
            cs = CuratorState.query.filter_by(user_id=uid).first()
            raw = _get_monthly_cycle(cs)
            raw['started_at'] = (
                datetime.now(timezone.utc) - timedelta(days=32)
            ).isoformat()
            raw['finished_at'] = datetime.now(timezone.utc).isoformat()
            _save_monthly_cycle(cs, raw)
            db.session.commit()
        info = get_cycle_info(uid)
        months.append(list(info['themes']))
    # все темы профиля прошли за 6 месяцев
    union = set()
    for m in months:
        union |= set(m)
    assert union == set(prof['themes']), (
        f'за 6 месяцев должны ротироваться все темы профиля, прошло: {sorted(union)}'
    )
    # месяц 3 не повторяет месяц 1 (нет «залипания»)
    assert set(months[2]) != set(months[0]) or sorted(months[2]) != sorted(months[0]), (
        'третий месяц не должен быть копией первого'
    )


def test_rollover_continues_olympiad(app):
    """После 31 дня цикл продолжается из профиля, а не из общего пула."""
    from curator.monthly_cycle import build_or_get_cycle, get_cycle_info, _save_monthly_cycle
    from models import db
    from models_curator import CuratorState
    from services.daily_olympiad import profile_for
    uid = _mk_user(app, 'odo7@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    build_or_get_cycle(uid, 9)
    prof = profile_for('vsosh', 9)

    # «месяц прошёл»: started_at 32 дня назад
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=uid).first()
        raw = cs.prep_state
        prep = raw if isinstance(raw, dict) else json.loads(raw)
        prep['monthly_cycle']['started_at'] = (
            datetime.now(timezone.utc) - timedelta(days=32)
        ).isoformat()
        _save_monthly_cycle(cs, prep['monthly_cycle'])
        db.session.commit()

    info = get_cycle_info(uid)
    assert info.get('themes')
    assert set(info['themes']) <= set(prof['themes']), (
        'rollover должен продолжать профиль олимпиады, а не общий пул'
    )
    mc_now = _get_mc(app, uid)
    assert mc_now.get('olympiad_slug') == 'vsosh'


def test_apply_idempotent_preserves_current_day(app, monkeypatch):
    """Смена олимпиады: цикл пересобран, тема дня сохранена; идемпотентно."""
    # Calendar-based plans advance without attendance. Lesson plans have
    # a separate cursor covered by test_scheduled_practice.
    monkeypatch.setattr("curator.session_plan._pilot", lambda uid: False)
    from curator.monthly_cycle import apply_olympiad_cycle, build_or_get_cycle
    from services.daily_olympiad import profile_for
    uid = _mk_user(app, 'odo8@test.local', grade=9)
    oid_vsosh = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    oid_lomonosov = _mk_olympiad(app, 'lomonosov', 'Олимпиада «Ломоносов»')
    _mk_plan(app, uid, oid_vsosh)
    mc = build_or_get_cycle(uid, 9)
    # «сегодня 10-й день цикла» — сдвигаем started_at на 9 дней назад
    from curator.monthly_cycle import _save_monthly_cycle, _get_monthly_cycle
    from models import db
    from models_curator import CuratorState
    with app.app_context():
        cs = CuratorState.query.filter_by(user_id=uid).first()
        raw = _get_monthly_cycle(cs)
        raw['started_at'] = (
            datetime.now(timezone.utc) - timedelta(days=9)
        ).isoformat()
        _save_monthly_cycle(cs, raw)
        db.session.commit()
    day_idx = 10
    cur = mc['themes'][(day_idx - 1) % len(mc['themes'])]
    # смена олимпиады → цикл пересобирается под новый профиль
    _mk_plan(app, uid, oid_lomonosov)
    res = apply_olympiad_cycle(uid)
    assert res['applied'] is True
    assert res['reason'] == 'rebuilt'
    new_mc = _get_mc(app, uid)
    # текущая тема дня сохранена на своей позиции
    assert new_mc['themes'][(day_idx - 1) % len(new_mc['themes'])] == cur
    assert set(new_mc['themes']) <= set(profile_for('lomonosov', 9)['themes'])
    # идемпотентность
    res2 = apply_olympiad_cycle(uid)
    assert res2['reason'] == 'already'
    assert _get_mc(app, uid)['themes'] == new_mc['themes']


def test_apply_second_circle_on_exhaustion(app):
    """Исчерпание тем профиля — второй круг профиля, НЕ общий пул."""
    from curator.monthly_cycle import _olympiad_cycle_themes
    from services.daily_olympiad import profile_for
    uid = _mk_user(app, 'odo9@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)
    prof = profile_for('vsosh', 9)
    covered = set(prof['themes'])  # всё покрыто
    res = _olympiad_cycle_themes(uid, 9, covered)
    assert res is not None
    assert set(res[0]) <= set(prof['themes']), (
        'при исчерпании профиль должен начаться вторым кругом'
    )


# ─── Контекст сета и перевыпуск ─────────────────────────────────────────


def test_pick_daily_set_context_nondestructive(app):
    """Смена олимпиады: сегодняшний сет СОХРАНЯЕТСЯ (даже без ответов) —
    история не удаляется; честная пометка stale_context; новый профиль
    действует со следующей выдачи (ревью раунда 4: удаление не одобрено)."""
    uid = _mk_user(app, 'odo10@test.local', grade=9)
    oid_vsosh = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    oid_lomonosov = _mk_olympiad(app, 'lomonosov', 'Олимпиада «Ломоносов»')
    _mk_plan(app, uid, oid_vsosh)

    from curator.monthly_cycle import build_or_get_cycle
    build_or_get_cycle(uid, 9)
    _set_probe_done_today(app, uid)

    from services.daily_task_rotation import pick_daily_set
    from daily_tasks.models import DailyTaskSet, DailyTaskItem
    r1 = pick_daily_set(uid)
    assert r1.get('count', 0) > 0, 'банк должен выдать задачи по теме профиля'
    assert not r1.get('stale_context')
    with app.app_context():
        s = DailyTaskSet.query.filter_by(user_id=uid).first()
        assert s is not None
        set_id = s.id
        n_items = DailyTaskItem.query.filter_by(daily_set_id=s.id).count()
        assert s.olympiad_context and json.loads(s.olympiad_context)['olympiad_slug'] == 'vsosh'

    # смена олимпиады: сет сохраняется, отдаётся с пометкой прежнего контекста
    _mk_plan(app, uid, oid_lomonosov)
    from curator.monthly_cycle import apply_olympiad_cycle
    apply_olympiad_cycle(uid)
    _set_probe_done_today(app, uid)
    r2 = pick_daily_set(uid)
    assert r2.get('stale_context') is True, 'сет под прежний контекст — честная пометка'
    assert r2.get('count') == r1.get('count')
    with app.app_context():
        s2 = DailyTaskSet.query.filter_by(user_id=uid).first()
        assert s2.id == set_id, 'сет не должен удаляться/пересоздаваться'
        assert DailyTaskItem.query.filter_by(daily_set_id=s2.id).count() == n_items
        # контекст сета НЕ перезаписывается — он остаётся фактом истории
        assert json.loads(s2.olympiad_context)['olympiad_slug'] == 'vsosh'

    # daily_context честно помечает прежнюю выдачу
    from services.daily_olympiad import daily_context
    ctx = daily_context(uid)
    assert ctx['status'] == 'stale_set'
    assert ctx['former_name'] == 'Всероссийская олимпиада школьников'


def test_http_regression_switch_shows_stale_marking(app, client):
    """HTTP-регрессия (ревью раунда 4, п.1): существующий сегодняшний сет →
    смена олимпиады → GET /daily_tasks/ показывает ПРЕЖНИЙ набор с честной
    пометкой, а не бейдж новой олимпиады."""
    # uid=1 — пилотный аккаунт (victor): для пилотов /daily_tasks уходит
    # в «день метода» и задачи не выдаются. Юзер-заглушка -> наш id=2, не пилот.
    _mk_user(app, 'odo15filler@test.local', grade=9)
    uid = _mk_user(app, 'odo16@test.local', grade=9)
    oid_vsosh = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    oid_lomonosov = _mk_olympiad(app, 'lomonosov', 'Олимпиада «Ломоносов»')
    _mk_plan(app, uid, oid_vsosh)

    from curator.monthly_cycle import build_or_get_cycle
    build_or_get_cycle(uid, 9)
    _set_probe_done_today(app, uid)

    with client.session_transaction() as sess:
        sess['_user_id'] = str(uid)

    # первый заход — БЕЗ предварительного сета: сет создаётся самим
    # маршрутом через pick_daily_set (или банком с штампом контекста в
    # bank_issues), контекст олимпиады фиксируется при выдаче.
    rv = client.get('/daily_tasks/')
    assert rv.status_code == 200
    body = rv.get_data(as_text=True)
    assert 'подготовка к олимпиаде «Всероссийская олимпиада школьников»' not in body, (
        'бейдж «подготовка к олимпиаде …» удалён с дашборда задач дня'
    )
    assert '⚠️' not in body, 'первая выдача — без пометки stale'

    # ТЕСТ-ИНФРА: фикстура держит постоянный app-контекст, поэтому teardown
    # запроса не выполняется (Flask гонит teardown только у ВНЕШНЕГО контекста)
    # и сессия маршрута остаётся с открытой read-транзакцией — она блокирует
    # запись в file-based SQLite. В проде запрос всегда внешний контекст и
    # teardown срабатывает. Явно снимаем сессию после GET.
    from models import db as _db_mod
    _db_mod.session.remove()
    # смена олимпиады
    # сначала зафиксируем прежний сет (ревью раунда 5: неизменность)
    from daily_tasks.models import DailyTaskSet as _DTS
    from daily_tasks.models import DailyTaskItem as _DTI
    _today = _moscow_today()
    _set_before = _DTS.query.filter_by(user_id=uid, target_date=_today).first()
    assert _set_before is not None, 'сет должен был быть создан первым GET'
    _ctx_before = _set_before.olympiad_context
    _items_before = sorted(
        r[0] for r in _DTI.query.with_entities(_DTI.id)
        .filter_by(daily_set_id=_set_before.id).all()
    )
    assert _items_before, 'в выданном сете должны быть задачи'
    _mk_plan(app, uid, oid_lomonosov)

    rv2 = client.get('/daily_tasks/')
    assert rv2.status_code == 200
    body2 = rv2.get_data(as_text=True)
    # прежний набор остаётся (не «Задач пока нет»), с честной пометкой
    assert 'выдан под олимпиаду «Всероссийская олимпиада школьников»' in body2, (
        'прежняя выдача должна быть честно помечена, а не подписана новой олимпиадой'
    )
    assert 'подготовка к олимпиаде «Олимпиада «Ломоносов»»' not in body2, (
        'новый профиль не подписывает прежний сет'
    )
    # сет не пересоздаётся: тот же ID, те же задачи, прежний контекст
    _set_after = _DTS.query.filter_by(user_id=uid, target_date=_today).first()
    assert _set_after.id == _set_before.id, 'сет не должен пересоздаваться при смене олимпиады'
    assert _set_after.olympiad_context == _ctx_before, 'контекст выданного сета не перезаписывается'
    _items_after = sorted(
        r[0] for r in _DTI.query.with_entities(_DTI.id)
        .filter_by(daily_set_id=_set_after.id).all()
    )
    assert _items_after == _items_before, 'задачи сета не меняются'


def test_grade_switch_marks_stale_set(app, client):
    """Ревью раунда 5: смена КЛАССА при той же олимпиаде
    (ВсОШ-9 → ВсОШ-11) — прежний сет не получает applied:
    сравнивается полный ключ контекста (слаг+класс+версия), а не только слаг."""
    from models import db
    from models import PrepPlan
    from daily_tasks.models import DailyTaskSet
    from services.daily_olympiad import daily_context, context_key
    from services.daily_task_rotation import _context_json
    import json as _json
    uid = _mk_user(app, 'odo18@test.local', grade=9)
    oid_vsosh = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid_vsosh)
    from curator.monthly_cycle import build_or_get_cycle
    build_or_get_cycle(uid, 9)
    _set_probe_done_today(app, uid)

    with app.app_context():
        # сет «выдан» сегодня под ВсОШ-9: контекст зафиксирован
        set_row = DailyTaskSet(
            user_id=uid, target_date=_moscow_today(),
            status='ready', triggered_by='formyla_bank',
            generated_at=datetime.now(timezone.utc), class_level=9,
            olympiad_context=_context_json(uid),
        )
        db.session.add(set_row)
        db.session.commit()
        assert daily_context(uid)['status'] == 'applied', (
            'сет под текущий контекст (ВсОШ-9) — applied'
        )

        # смена класса: тот же слаг, target_grade=11
        plan = PrepPlan.query.filter_by(user_id=uid).first()
        plan.target_grade = 11
        db.session.commit()

        ctx = daily_context(uid)
        assert ctx['status'] == 'stale_set', (
            'смена класса должна честно помечаться stale_set, а не applied'
        )
        assert ctx['former_name'] == 'Всероссийская олимпиада школьников'
        # сет не тронут: контекст прежний (класс 9)
        db.session.refresh(set_row)
        assert _json.loads(set_row.olympiad_context)['grade'] == 9
        # текущий ключ — уже 11 класс
        assert context_key(uid)['grade'] == 11


def test_lifecycle_transitions(app):
    """Полный жизненный цикл (ревью раунда 4, п.4):
    нет цикла → профиль; профиль → нет олимпиады (общий восстановлен);
    профиль → неподдерживаемая (общий восстановлен)."""
    from curator.monthly_cycle import apply_olympiad_cycle, build_or_get_cycle
    from services.daily_olympiad import daily_context, profile_for
    uid = _mk_user(app, 'odo17@test.local', grade=9)
    oid_vsosh = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    oid_unknown = _mk_olympiad(app, 'unknown-slug', 'Неизвестная олимпиада')

    # 1) нет цикла → штатное создание с профилем
    _mk_plan(app, uid, oid_vsosh)
    res = apply_olympiad_cycle(uid)
    assert res['reason'] == 'created'
    mc = _get_mc(app, uid)
    assert mc.get('themes') and mc.get('started_at') and mc.get('day_index') == 1
    assert set(mc['themes']) <= set(profile_for('vsosh', 9)['themes'])
    assert daily_context(uid)['status'] == 'applied'

    # 2) профильный цикл → олимпиада удалена: общий цикл восстановлен
    from models import db
    from models import PrepPlan
    with app.app_context():
        PrepPlan.query.filter_by(user_id=uid).delete()
        db.session.commit()
    res2 = apply_olympiad_cycle(uid)
    assert res2['applied'] is False
    assert res2.get('restored_generic') is True
    mc2 = _get_mc(app, uid)
    assert not mc2.get('olympiad_slug'), 'метки профиля должны быть сняты'
    prof_themes = set(profile_for('vsosh', 9)['themes'])
    # общий цикл — не обязан быть подмножеством профиля
    from services.theme_registry import themes_of_grade
    assert set(mc2['themes']) <= set(themes_of_grade(9))

    # 3) общий цикл → неподдерживаемая олимпиада: пометка, цикл не трогается
    _mk_plan(app, uid, oid_unknown)
    res3 = apply_olympiad_cycle(uid)
    assert res3['reason'] == 'no_profile'
    mc3 = _get_mc(app, uid)
    assert mc3['themes'] == mc2['themes']
    assert mc3.get('olympiad_unsupported') is True

    # 4) профильный цикл → неподдерживаемая: общий восстановлен
    _mk_plan(app, uid, oid_vsosh)
    apply_olympiad_cycle(uid)   # снова профильный
    _mk_plan(app, uid, oid_unknown)
    res4 = apply_olympiad_cycle(uid)
    assert res4.get('restored_generic') is True
    mc4 = _get_mc(app, uid)
    assert not mc4.get('olympiad_slug')


def test_effective_grade_target_grade(app):
    """PrepPlan.target_grade (подготовка за другой класс) учитывается."""
    from models import db, PrepPlan
    from services.daily_olympiad import user_cycle_grade
    uid = _mk_user(app, 'odo18@test.local', grade=9)   # куратор: 9
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    plan_id = _mk_plan(app, uid, oid)
    with app.app_context():
        plan = db.session.get(PrepPlan, plan_id)
        plan.target_grade = 11
        db.session.commit()
    assert user_cycle_grade(uid) == 11
    # профиль 11 класса доступен
    from services.daily_olympiad import profile_for
    assert profile_for('vsosh', 11) is not None


# ─── Маршрут ─────────────────────────────────────────────────────────────


def test_route_hides_olympiad_badge(app, client):
    uid = _mk_user(app, 'odo11@test.local', grade=9)
    oid = _mk_olympiad(app, 'vsosh', 'Всероссийская олимпиада школьников')
    _mk_plan(app, uid, oid)

    with client.session_transaction() as sess:
        sess['_user_id'] = str(uid)

    rv = client.get('/daily_tasks/')
    assert rv.status_code == 200
    body = rv.get_data(as_text=True)
    assert 'подготовка к олимпиаде' not in body, (
        'бейдж «подготовка к олимпиаде …» удалён с дашборда задач дня'
    )


def test_student_selects_kurchatov_and_keeps_today(app, client, monkeypatch):
    """Путь без старого PrepPlan, от выбора до задач и смены цели."""
    from curator import session_plan
    from curator.monthly_cycle import build_or_get_cycle, get_cycle_info
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import db, BankIssue, DailyTaskBank
    from services import bank_daily
    from services.daily_olympiad import daily_context, topic_stats, user_olympiad
    from services.theme_registry import theme_title

    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    _mk_user(app, 'reserved@test.local')
    uid = _mk_user(app, 'student-focus@test.local')
    _mk_olympiad(app, 'kurchatov', 'Курчатов')
    _mk_olympiad(app, 'euler', 'Эйлер')
    _mk_olympiad(app, 'rosatom', 'Росатом')
    _mk_olympiad(app, 'turnir-gorodov', 'Турнир городов')
    _mk_olympiad(app, 'pokori-vorobievy-gory', 'Покори Воробьёвы горы')
    # В реальном приложении из анкеты уже пришёл общий цикл.
    build_or_get_cycle(uid, 9)
    with client.session_transaction() as sess:
        sess['_user_id'] = str(uid)
        sess['_csrf_token'] = 'test-token'

    def choose(slug, token='test-token'):
        return client.post('/daily_tasks/focus', data={'slug': slug, 'csrf_token': token})

    assert choose('kurchatov', '').status_code == 403
    assert choose('euler').status_code == 400
    assert choose('bad').status_code == 400
    assert not user_olympiad(uid)
    assert choose('kurchatov').status_code == 303
    for slug in ('turnir-gorodov', 'turgor', 'pokori-vorobievy-gory', 'pvg'):
        assert choose(slug).status_code == 400
    assert session_plan._user_olympiad(uid) == 'kurchatov'
    assert daily_context(uid)['status'] == 'applied'
    top = topic_stats('kurchatov', 9)['themes'][0]['id']
    assert get_cycle_info(uid)['current_theme'] == top
    stats = topic_stats('kurchatov', 9)
    if stats.get('n_reviewed'):
        assert daily_context(uid)['reviewed_tasks'] == stats['n_reviewed']
        assert daily_context(uid)['sample_size'] == stats['n_classified']
        assert top == 'G9_T07'  # 2026-12-18, проверено по решениям
    db.session.rollback()
    _set_probe_done_today(app, uid)
    # Наличие недельного плана и таблицы не должно перебить тему олимпиады.
    called = []
    monkeypatch.setattr(bank_daily, 'build_daily_set', lambda *a, **k: called.append(1))
    from services.theme_registry import section_of_theme
    db.session.add(DailyTaskBank(subtopic=top, section=section_of_theme(top), level=3,
        statement='Контрольная задача из таблицы', answer='1', solution='Один',
        position=1, source_model='test'))
    db.session.commit()
    rv = client.get('/daily_tasks/')
    assert rv.status_code == 200 and 'Курчатов' in rv.get_data(as_text=True)
    from services.daily_olympiad import practice_variants
    variants = practice_variants('kurchatov', 9)
    code = next(v['code'] for v in variants if v['images'] and v['variant']['year'] == 2024)
    assert code in rv.get_data(as_text=True)
    url = '/daily_tasks/focus/variant'
    assert client.post(url, data={'code': code}).status_code == 403
    assert client.post(url, data={'code': code.replace('g9', 'g8'), 'csrf_token': 'test-token'}).status_code == 400
    preview = client.post(url, data={'code': code, 'csrf_token': 'test-token'})
    assert preview.status_code == 303 and preview.location.endswith(code)
    assert client.get(preview.location).status_code == 200
    daily = DailyTaskSet.query.filter_by(user_id=uid).one()
    items = DailyTaskItem.query.filter_by(daily_set_id=daily.id).all()
    assert items and {i.topic for i in items} == {theme_title(top)}
    assert any('из таблицы' in i.task_text for i in items)
    # Выданная в составе набора задача имеет только одну попытку.
    from services.daily_bank_link import linked_task_id
    original_task = DailyTaskBank.query.filter_by(statement='Контрольная задача из таблицы').one()
    linked = [i for i in items if linked_task_id(i.gemini_spec_json) == original_task.id]
    assert len(linked) == 1 and 'из таблицы' in linked[0].task_text
    assert BankIssue.query.filter_by(user_id=uid).count() == 0
    original = {i.id for i in items}
    items[0].user_answer = '42'
    first_id = items[0].id
    db.session.commit()
    assert choose('rosatom').status_code == 303
    assert daily_context(uid)['status'] == 'stale_set'
    again = client.get('/daily_tasks/')
    assert 'со следующей выдачи' in again.get_data(as_text=True)
    assert not called
    assert DailyTaskSet.query.filter_by(user_id=uid).count() == 1
    assert {i.id for i in DailyTaskItem.query.filter_by(daily_set_id=daily.id)} == original
    assert db.session.get(DailyTaskItem, first_id).user_answer == '42'
    assert choose('').status_code == 303 and not user_olympiad(uid)


def test_target_grade_reaches_bank_and_monthly_cycle(app):
    from models import db, PrepPlan
    from curator.monthly_cycle import build_or_get_cycle
    from services.daily_task_rotation import pick_daily_set
    from daily_tasks.models import DailyTaskSet, DailyTaskItem
    uid = _mk_user(app, 'focus-higher@test.local', grade=8)
    oid = _mk_olympiad(app, 'kurchatov', 'Курчатов')
    plan_id = _mk_plan(app, uid, oid)
    db.session.get(PrepPlan, plan_id).target_grade = 9
    db.session.commit()
    cycle = build_or_get_cycle(uid, 8)
    assert cycle['olympiad_grade'] == 9
    assert all(t.startswith('G9_') for t in cycle['themes'])
    db.session.rollback()
    _set_probe_done_today(app, uid)
    assert pick_daily_set(uid)['count'] > 0
    daily = DailyTaskSet.query.filter_by(user_id=uid).one()
    assert daily.class_level == 9
    bank9 = {r['task_text'] for r in _bank_for_grade(9)}
    assert all(t.task_text in bank9 for t in DailyTaskItem.query.filter_by(daily_set_id=daily.id))


def _bank_for_grade(grade):
    from pathlib import Path
    with (Path(__file__).parents[1] / 'FORMYLA_BANK.jsonl').open(encoding='utf-8') as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                if row['grade'] == grade:
                    yield row


def test_rows_without_position_rotate():
    from daily_tasks.formyla_bank import _shuffle
    tasks = [{'task_text': str(i)} for i in range(20)]
    first = _shuffle(tasks, 4, 8, 1)
    assert first == _shuffle(tasks, 4, 8, 1)
    assert first != _shuffle(tasks, 4, 8, 8)
    assert first != _shuffle(tasks, 4, 9, 1)

def test_intake_last_step_offers_focus_before_assignment(app, client, monkeypatch):
    from models import BankIssue
    from daily_tasks.models import DailyTaskSet
    from routes.intake import intake_bp
    from services import intake_service
    from services.daily_olympiad import user_olympiad
    if intake_bp.name not in app.blueprints:
        app.register_blueprint(intake_bp)
    uid = _mk_user(app, 'before-first-set@test.local')
    _mk_olympiad(app, 'kurchatov', 'Курчатов')
    _mk_olympiad(app, 'euler', 'Эйлер')
    with client.session_transaction() as sess:
        sess['_user_id'] = str(uid)
        sess['_csrf_token'] = 'intake-focus-check'

    def finished(*args):
        return {'done': True, 'result': {'class_level': 9}}
    for method, url, data in [
        ('start', 'start', {}),
        ('answer', 'answer', {'qid': 'commitment', 'key': 'yes'}),
        ('submit_anchor', 'anchor', {'task_id': 1, 'answer': '3'}),
    ]:
        monkeypatch.setattr(intake_service, method, finished)
        response = client.post('/intake/' + url, json=data)
        assert response.status_code == 200
        picker = response.get_json()['result']['daily_focus_picker']
        assert picker['grade'] == 9
        assert picker['selected'] is None
        names = {choice['slug'] for choice in picker['choices']}
        assert 'kurchatov' in names and 'euler' not in names

    assert not DailyTaskSet.query.filter_by(user_id=uid).count()
    assert not BankIssue.query.filter_by(user_id=uid).count()
    response = client.post('/daily_tasks/focus', data={
        'slug': 'kurchatov', 'csrf_token': picker['csrf_token']})
    assert response.status_code == 303
    assert user_olympiad(uid)['slug'] == 'kurchatov'
    assert not DailyTaskSet.query.filter_by(user_id=uid).count()
    again = client.post('/intake/start', json={})
    assert again.get_json()['result']['daily_focus_picker']['selected'] == 'kurchatov'
    monkeypatch.setattr(intake_service, 'start', lambda uid: {'done': False, 'step': 'q1'})
    assert client.post('/intake/start', json={}).get_json() == {'done': False, 'step': 'q1'}


@pytest.mark.parametrize("grade,slug,expected", [
    (9, "kurchatov", "G9_T07"),
    (10, "rosatom", "G10_T07"),
    (10, "kurchatov", "G10_T07"),
    (11, "kurchatov", "G11_T07"),
    (9, "unlisted-olympiad", None),
])
def test_new_student_intake_to_graded_attempt(app, client, monkeypatch, grade, slug, expected):
    """Use actual intake persistence, rotation, bank and HTTP form handling."""
    from curator.monthly_cycle import get_cycle_info
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from daily_tasks.services import today_in_user_tz
    from models import BankIssue, User, db
    from routes.intake import intake_bp
    from services.daily_olympiad import daily_context, user_olympiad
    from services.theme_registry import theme_title
    from scripts.daily_funnel import MSK, report
    from services import funnel

    if intake_bp.name not in app.blueprints:
        app.register_blueprint(intake_bp)
    monkeypatch.setattr(funnel, "_tables_ready", False)
    monkeypatch.setattr(funnel, "ENABLED", True)
    funnel.install(app)
    monkeypatch.setenv('FORMYLA_FREE_ACCESS', '1')
    monkeypatch.setattr('services.insight_queue.enqueue_screen', lambda **kw: None)
    monkeypatch.setattr('services.probnik_daily.maybe_finish_probnik_day', lambda uid: None)
    _mk_user(app, 'reserved-for-admin@test.local')
    student = User(email="first-day@test.local", role="student", nickname="first-day")
    db.session.add(student)
    db.session.flush()
    registered = student.created_at
    student.last_login = registered
    db.session.commit()
    uid = student.id

    def snapshot():
        day = (registered + MSK).date()
        with db.engine.connect() as conn:
            return report(conn, day, day, as_of=registered + timedelta(days=2))

    def click(name):
        response = client.post("/api/ev", json={"event": name, "props": {"after_view": True}})
        assert response.status_code == 200 and response.json["ok"]

    _mk_olympiad(app, 'kurchatov', 'Курчатов')
    _mk_olympiad(app, 'rosatom', 'Росатом')
    _mk_olympiad(app, 'unlisted-olympiad', 'Без профиля')
    # Resume a student who already started the full questionnaire before quick start.
    reference = {row["section"]: row for line in (_ROOT / "data/anchors.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip() and (row := json.loads(line))["grade"] == grade}
    assert len(reference) == 5
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_fresh"] = True
        sess["_csrf_token"] = "student-start"

    def post(endpoint, **values):
        res = client.post("/intake/" + endpoint, json=values)
        assert res.status_code == 200 and not res.json.get("error"), res.get_data(as_text=True)[:350]
        return res.json

    result = post("start")
    for bad in [True, [], "a", -1, 0, 3.4, "1"*50]:
        assert client.post("/intake/anchor", json={"task_id": bad, "answer": "4"}).status_code == 400
    assert client.post("/intake/answer", json={"qid": "class", "key": "4"}).status_code == 400
    assert result["question"]["id"] == "class" and result["total_questions"] == 1
    from models_curator import CuratorState
    from services.intake_service import _prep_state_dict
    cs = CuratorState.query.filter_by(user_id=uid).one()
    state = _prep_state_dict(cs)
    state["_intake_session"].update(step="q2", answers={"class": str(grade)})
    cs.prep_state = state
    db.session.commit()
    result = post("start")
    assert result["quick_grade"] == str(grade)
    for question, key in [("goal", "region"), ("experience", "participated"),
                          ("weak_sections", "geometry")]:
        assert result["question"]["id"] == question
        result = post("answer", qid=question, key=key)
        if question == "goal":
            assert post("answer", qid="goal", key="just_grow") == result
            assert post("back", step="q3")["saved_answer"] == "region"
            assert post("answer", qid="goal", key="region") == result
            assert post("skip")["done"]
            assert post("start") == result
    initial_xp = db.session.get(User, uid).experience_points or 0
    assert post("anchor", task_id=999999, answer="2") == result
    seen_sections = set()
    for i in range(5):
        task = result["anchor"]
        task_id = task["task_id"]
        assert not {"solution", "answer"}.intersection(task)
        assert task["anchor_idx"] == i + 1 and task["section"] not in seen_sections
        seen_sections.add(task["section"])
        original = reference[task["section"]]
        assert task["statement"] == original["statement"]
        typed = original["answer"]
        if grade == 9 and slug == "kurchatov" and i == 0:
            assert typed == "28"
            bad = client.post("/intake/anchor", json={"task_id": task_id, "answer": "2 8"})
            assert bad.status_code == 422 and bad.json["invalid_answer"]
            assert "одно число" in bad.json["error"]
            for invalid in [True, ["28"], {"answer": "28"}]:
                bad = client.post("/intake/anchor", json={"task_id": task_id, "answer": invalid})
                assert bad.status_code == 400
            assert post("start") == result
            typed = "28,0"
        result = post("anchor", task_id=task_id, answer=typed)
    assert result["done"] and result["result"]["anchors_correct"] == 5
    solutions = result["result"]["anchor_solutions"]
    assert len(solutions) == 5 and all(row["solution"] for row in solutions)
    figure = f"/static/figures/anchors/A_G{grade}_GEO.svg"
    assert [row["figure_url"] for row in solutions if row["figure_url"]] == [figure]
    assert post("anchor", task_id=task_id, answer=typed)["result"]["anchors_correct"] == 5
    assert post("skip")["done"]
    assert post("start")["result"]["anchors_correct"] == 5
    assert db.session.get(User, uid).experience_points == initial_xp + 20
    picker = result["result"]["daily_focus_picker"]
    assert picker["grade"] == grade and picker["selected"] is None
    assert {row["slug"] for row in picker["choices"]} == {"kurchatov", "rosatom"}
    assert post("start")["result"]["daily_focus_picker"]["grade"] == grade

    def unissued():
        assert not DailyTaskSet.query.filter_by(user_id=uid).count()
        assert not BankIssue.query.filter_by(user_id=uid).count()

    unissued()
    click("daily_tasks_start_yes")
    answer = client.post("/daily_tasks/focus", data={"slug": slug, "csrf_token": picker["csrf_token"]})
    unissued()
    if expected is None:
        assert answer.status_code == 400
        assert snapshot()["optional_steps_24h_v1"] is None
        assert user_olympiad(uid) is None
        assert daily_context(uid)["status"] == "no_olympiad"
        assert get_cycle_info(uid)["active"]
        return
    assert answer.status_code == 303
    assert post("start")["result"]["daily_focus_picker"]["selected"] == slug
    assert get_cycle_info(uid)["current_theme"] == expected
    assert daily_context(uid)["status"] == "applied"
    # Enter the same thematic test the child sees. Read the actual SREZ archive
    # and persist all five responses. Only the external verdict is synthetic.
    monkeypatch.setattr("services.kimi_review.review_solution", lambda **kw: None)
    monkeypatch.setattr("services.solution_check_pipeline.check_solution", lambda **kw: {
        "is_correct": True, "score": 1, "feedback": "Верно",
    })
    landing = client.get("/daily_tasks/")
    assert landing.status_code == 200 and b'href="/prep/probe"' in landing.data
    unissued()
    seen = set()
    for i in range(5):
        probe = client.get("/prep/probe?format=json")
        assert probe.status_code == 200 and probe.json.get("theme_id") == expected, probe.json
        page = probe.json
        assert page["current_index"] == i and page["total"] == 5
        task = page["task"]
        assert not {"correct_answer", "solution", "figure_svg"}.intersection(task)
        assert task["id"] < 0 and task["task_text"] and task["task_text"] not in seen
        seen.add(task["task_text"])
        answer = client.post("/prep/answer", json={
            "task_id": task["id"], "answer": "2", "solution_method": "text",
            "solution_text": "Проверяем все возможные значения и оставляем второй случай.",
        })
        assert answer.status_code == 200 and not answer.json.get("error"), answer.json
        assert bool(answer.json.get("done")) == (i == 4)
    db.session.expire_all()
    assert expected in get_cycle_info(uid)["done_themes"]
    assert db.session.get(User, uid).experience_points == initial_xp + 40
    response = client.get("/daily_tasks/")
    assert response.status_code == 200
    import re
    page = response.get_data(as_text=True)
    assert theme_title(expected) in page
    ticket, = re.findall(r'data-ticket="([^"]+)"', page)
    proof = {"ticket": ticket, "csrf_token": picker["csrf_token"]}
    review_url = "/daily_tasks/focus/review"
    assert client.post(review_url, data=proof).status_code == 409
    daily = DailyTaskSet.query.filter_by(user_id=uid).one()
    assert daily.target_date == today_in_user_tz()
    rows = DailyTaskItem.query.filter_by(daily_set_id=daily.id).order_by(DailyTaskItem.position).all()
    assert rows and {r.topic for r in rows} == {theme_title(expected)}
    first = rows[0]
    saved_id, text = first.id, first.task_text
    payload = {"user_answer": first.correct_answer, "user_solution": first.solution}
    attempts = iter([None, {"is_correct": True, "score": 1, "feedback": "Верно"}])
    monkeypatch.setattr("services.solution_check_pipeline.check_solution", lambda **kw: next(attempts))
    submit = f"/daily_tasks/{saved_id}/submit_ai?source=set"
    click("daily_next_v1_open")
    retry = client.post(submit, json=payload)
    assert retry.status_code == 503 and retry.json["retryable"]
    db.session.expire_all()
    assert not db.session.get(DailyTaskItem, saved_id).user_answer
    assert snapshot()["activation_24h"]["answered"]["n"] == 0
    accepted = client.post(submit, json=payload)
    assert accepted.status_code == 200 and accepted.json["is_correct"]
    assert client.post(submit, json=payload).status_code == 409
    assert client.get("/daily_tasks/").status_code == 200
    db.session.expire_all()
    saved = db.session.get(DailyTaskItem, saved_id)
    assert saved.task_text == text and saved.user_answer == payload["user_answer"]

    measured = snapshot()
    activation = measured["activation_24h"]
    assert activation["intake_done"]["n"] == 1
    assert activation["answered"]["n"] == activation["solved"]["n"] == 1
    assert activation["daily_controls_v1"]["next"]["answered_after_open"]["n"] == 1
    assert activation["cta_path_24h_v1"]["solved_among_path_answerers"]["n"] == 1
    assert measured["optional_steps_24h_v1"]["first_answers_by_steps"]["both"]["n"] == 1

    # New cookie jar and ORM session. No intake state carried over from the browser.
    set_id = daily.id
    xp = db.session.get(User, uid).experience_points
    db.session.remove()
    with app.app_context():
        returning = app.test_client()
        with returning.session_transaction() as sess:
            sess["_user_id"] = str(uid)
            sess["_fresh"] = True
        resumed = returning.post("/intake/start", json={}).get_json()
        assert resumed["done"] and resumed["result"]["anchors_correct"] == 5
        assert resumed["result"]["daily_focus_picker"]["selected"] == slug
        assert resumed["result"]["anchor_solutions"] == solutions
        assert returning.get("/daily_tasks/").status_code == 200
        assert db.session.get(DailyTaskItem, saved_id).user_answer == payload["user_answer"]
        assert db.session.get(User, uid).experience_points == xp
    assert snapshot() == measured
    rows = DailyTaskItem.query.filter_by(daily_set_id=set_id).order_by(DailyTaskItem.position).all()
    assert DailyTaskSet.query.filter_by(user_id=uid).count() == 1
    from datetime import datetime
    for other in rows[1:]:
        other.user_answer = "1"
        other.answered_at = datetime.utcnow()
    db.session.commit()
    result = client.post(review_url, data=proof)
    assert result.status_code == 200
    assert result.json["solution"] and result.json["solution"] not in page
    assert result.json["source"].startswith("https://")


@pytest.mark.parametrize("grade,slug,weak", [
    (9, "kurchatov", None), (10, "kurchatov", None), (11, "kurchatov", None),
    (10, "rosatom", None), (9, "kurchatov", "G9_T07"), (9, "kurchatov", "G9_T05"),
])
def test_two_weeks_return_to_the_same_themes_with_fresh_tasks(app, monkeypatch, grade, slug, weak):
    """Use actual bank rows and persisted history through two turns of the weekly cycle."""
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import db
    from services import daily_task_rotation as rotation
    from services.daily_bank_keys import statement_key
    from services.daily_olympiad import archive_example, daily_context, profile_for
    from services.theme_registry import theme_title

    now = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr("daily_tasks.services.today_in_user_tz", lambda: now.date())
    monkeypatch.setattr(monthly_cycle, "datetime", Clock)
    monkeypatch.setattr(rotation, "datetime", Clock)
    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    uid = _mk_user(app, "two-weeks@test.local", grade=grade)
    _mk_plan(app, uid, _mk_olympiad(app, slug, slug))
    if weak:
        from models_curator import CuratorState
        # The two pupils swap strengths in inequalities and polynomials.
        state = CuratorState.query.filter_by(user_id=uid).one()
        state.level_by_theme = json.dumps({
            theme: {"mu": 1.0 if theme == weak else 4.0}
            for theme in ("G9_T07", "G9_T05")
        })
        db.session.commit()
    cycle = monthly_cycle.build_or_get_cycle(uid, grade)
    themes = cycle["themes"]
    if weak:
        assert themes[0] == weak
    assert len(set(themes)) == len(themes) == 7
    assert set(themes) <= set(profile_for(slug, grade)["themes"])

    seen = set()
    seen_archive = set()
    for day in range(14):
        info = monthly_cycle.get_cycle_info(uid)
        theme = themes[day % 7]
        assert info["current_theme"] == theme
        assert info["day_index"] == day + 1
        if day < 7:
            # The probe itself has a separate HTTP test. Here we record its completion.
            assert info["blocked"]
            monthly_cycle.advance_day(uid)
        else:
            assert not info["blocked"]
        result = rotation.pick_daily_set(uid)
        tasks = result["tasks"]
        assert len(tasks) == (5 if day < 7 else 10)
        assert result["shown_date"] == now.date().isoformat()
        assert {t["topic"] for t in tasks} == {theme_title(theme)}
        assert rotation.pick_daily_set(uid)["tasks"] == tasks
        context = daily_context(uid)
        items = [dict(t, id=t["task_id"]) for t in tasks]
        example = archive_example(context, items, on_date=now.date(), user_id=uid)
        assert example and example["practice_id"] in {t["id"] for t in items}
        assert example == archive_example(context, items, on_date=now.date(), user_id=uid)
        archive_key = statement_key(example["text"])
        assert archive_key and archive_key not in seen_archive, (day + 1, theme, example["code"])
        seen_archive.add(archive_key)
        for task in tasks:
            key = statement_key(task["task_text"])
            assert key and key not in seen, (day + 1, theme, task["task_text"][:120])
            seen.add(key)
            item = db.session.get(DailyTaskItem, task["task_id"])
            assert item.correct_answer and item.solution
            assert not {"correct_answer", "solution"}.intersection(task)
        now += timedelta(days=1)
    assert DailyTaskSet.query.filter_by(user_id=uid).count() == 14
    assert len(seen) == 105
    assert len(seen_archive) == 14


def test_general_cycle_tracks_grade_change_even_without_an_olympiad(app):
    from curator import monthly_cycle
    from models import db
    from models_curator import CuratorState
    from services.theme_registry import themes_of_grade

    uid = _mk_user(app, "general-grade@test.local", grade=9)
    old = monthly_cycle.build_or_get_cycle(uid, 9)
    assert set(old["themes"]) <= set(themes_of_grade(9))
    state = CuratorState.query.filter_by(user_id=uid).one()
    state.grade = 10
    db.session.commit()
    monthly_cycle.apply_olympiad_cycle(uid)
    current = monthly_cycle.get_cycle_info(uid)
    assert current["current_theme"] in themes_of_grade(10)
    assert set(current["themes"]) <= set(themes_of_grade(10))
    assert monthly_cycle.build_or_get_cycle(uid, 10)["themes"] == current["themes"]


def test_generic_rollover_honours_active_target_grade(app):
    from curator import monthly_cycle
    from models import db, PrepPlan
    from models_curator import CuratorState
    from services.daily_olympiad import configure_daily_focus
    from services.theme_registry import themes_of_grade

    uid = _mk_user(app, "general-rollover@test.local", grade=9)
    oid = _mk_olympiad(app, "rosatom", "Росатом")
    pid = _mk_plan(app, uid, oid)
    db.session.get(PrepPlan, pid).target_grade = 10
    db.session.commit()
    # Choosing general training leaves the underlying grade-10 plan in place.
    configure_daily_focus(uid, "")
    state = CuratorState.query.filter_by(user_id=uid).one()
    mc = monthly_cycle._get_monthly_cycle(state)
    assert set(mc["themes"]) <= set(themes_of_grade(10))
    mc["started_at"] = (datetime.now(timezone.utc) - timedelta(days=32)).isoformat()
    monthly_cycle._save_monthly_cycle(state, mc)
    db.session.commit()
    rolled = monthly_cycle.get_cycle_info(uid)
    assert rolled["day_index"] == 1
    assert set(rolled["themes"]) <= set(themes_of_grade(10))


def _year_end_clock(monkeypatch):
    from curator import monthly_cycle
    from services import daily_task_rotation as rotation

    class Clock(datetime):
        instant = datetime(2026, 12, 31, 20, 59, 59, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(monthly_cycle, "datetime", Clock)
    monkeypatch.setattr(rotation, "datetime", Clock)
    monkeypatch.setattr("daily_tasks.services.today_in_user_tz",
                        lambda: (Clock.instant + timedelta(hours=3)).date())
    return Clock


@pytest.mark.parametrize("remaining", [1, 6, 7])
def test_new_goal_gets_a_full_first_rotation_before_rollover(app, monkeypatch, remaining):
    monkeypatch.setattr("curator.session_plan._pilot", lambda uid: False)
    from curator import monthly_cycle
    from models import db
    from models_curator import CuratorState
    from services.daily_olympiad import configure_daily_focus

    clock = _year_end_clock(monkeypatch)
    uid = _mk_user(app, "late-switch@test.local", grade=10)
    _mk_olympiad(app, "kurchatov", "Курчатов")
    _mk_olympiad(app, "rosatom", "Росатом")
    configure_daily_focus(uid, "kurchatov")
    state = CuratorState.query.filter_by(user_id=uid).one()
    cycle = monthly_cycle._get_monthly_cycle(state)
    elapsed = monthly_cycle.MONTH_DAYS - remaining
    cycle["started_at"] = (clock.instant - timedelta(days=elapsed)).isoformat()
    monthly_cycle._save_monthly_cycle(state, cycle)
    db.session.commit()
    monthly_cycle.advance_day(uid)
    previous = monthly_cycle.get_cycle_info(uid)
    assert configure_daily_focus(uid, "kurchatov")["reason"] == "already"
    assert monthly_cycle.get_cycle_info(uid) == previous

    configure_daily_focus(uid, "rosatom")
    expected = monthly_cycle._olympiad_cycle_themes(uid, 10, set())[0]
    first = monthly_cycle.get_cycle_info(uid)
    assert first["day_index"] == (1 if remaining < len(expected) else elapsed + 1)
    assert first["done_themes"] == previous["done_themes"]
    assert first["last_probe_date"] == previous["last_probe_date"] == "2026-12-31"
    for index, theme in enumerate(expected):
        assert monthly_cycle.get_cycle_info(uid)["current_theme"] == theme
        clock.instant += timedelta(seconds=1) if index == 0 else timedelta(days=1)


def test_scheduler_refreshes_changed_grade_without_replacing_open_set(app, monkeypatch):
    from curator import monthly_cycle
    from models import db
    from models_curator import CuratorState
    from services import daily_task_rotation as rotation
    from services.theme_registry import themes_of_grade

    clock = _year_end_clock(monkeypatch)
    monkeypatch.setattr("services.pilot.can_take_theme_test", lambda *_: True)
    uid = _mk_user(app, "scheduler-grade@test.local", grade=9)
    monthly_cycle.build_or_get_cycle(uid, 9)
    monthly_cycle.advance_day(uid)
    original = rotation.pick_daily_set(uid)["tasks"]
    assert original
    state = CuratorState.query.filter_by(user_id=uid).one()
    state.grade = 10
    db.session.commit()
    assert rotation.pick_daily_set(uid)["tasks"] == original
    assert rotation.pick_daily_set(uid, force_regenerate=True)["tasks"] == original

    clock.instant += timedelta(seconds=1)
    probe = rotation.pick_daily_set(uid)
    assert probe["probe_required"] and probe["grade"] == 10
    assert probe["theme_id"] in themes_of_grade(10)
    assert probe["shown_date"] == "2027-01-01"
    assert set(monthly_cycle.get_cycle_info(uid)["themes"]) <= set(themes_of_grade(10))


def test_new_profile_at_month_boundary_starts_with_first_window(app):
    from curator import monthly_cycle
    from models import db
    from models_curator import CuratorState
    from services.daily_olympiad import configure_daily_focus, daily_context

    uid = _mk_user(app, "switch-at-rollover@test.local", grade=10)
    _mk_olympiad(app, "kurchatov", "Курчатов")
    _mk_olympiad(app, "rosatom", "Росатом")
    configure_daily_focus(uid, "kurchatov")
    state = CuratorState.query.filter_by(user_id=uid).one()
    mc = monthly_cycle._get_monthly_cycle(state)
    mc["started_at"] = (datetime.now(timezone.utc) - timedelta(days=32)).isoformat()
    monthly_cycle._save_monthly_cycle(state, mc)
    db.session.commit()
    configure_daily_focus(uid, "rosatom")
    current = monthly_cycle.get_cycle_info(uid)
    assert daily_context(uid)["slug"] == "rosatom"
    assert current["day_index"] == 1
    assert current["current_theme"] == "G10_T07"
    assert current["themes"] == monthly_cycle._olympiad_cycle_themes(uid, 10, set())[0]


def test_active_probe_does_not_issue_the_set_early(app, monkeypatch):
    from curator import monthly_cycle
    from daily_tasks.models import DailyTaskSet
    from services import theme_probe
    from services.daily_task_rotation import pick_daily_set
    from services.theme_registry import theme_title

    uid = _mk_user(app, "active-probe@test.local", grade=9)
    _mk_plan(app, uid, _mk_olympiad(app, "kurchatov", "Курчатов"))
    cycle = monthly_cycle.build_or_get_cycle(uid, 9)
    theme = cycle["themes"][0]
    monkeypatch.setattr("services.pilot.can_take_theme_test", lambda *_: True)
    monkeypatch.setattr(theme_probe, "has_active_probe", lambda *_: True)
    monkeypatch.setattr(theme_probe, "get_active_probe_theme", lambda *_: theme)

    pending = pick_daily_set(uid)
    assert pending.get("probe_required") and pending["theme_id"] == theme
    assert DailyTaskSet.query.filter_by(user_id=uid).count() == 0
    monthly_cycle.advance_day(uid)
    ready = pick_daily_set(uid)
    assert len(ready["tasks"]) == 5
    assert {t["topic"] for t in ready["tasks"]} == {theme_title(theme)}


def test_previous_goal_returns_to_general_practice_but_keeps_plan(app):
    from curator import monthly_cycle
    from models import db, PrepPlan
    from models_curator import CuratorState
    from services import daily_olympiad as daily
    from services.theme_registry import themes_of_grade

    uid = _mk_user(app, "previous-goal@test.local", grade=9)
    _mk_olympiad(app, "kurchatov", "Курчатов")
    oid = _mk_olympiad(app, "turnir-gorodov", "Турнир городов")
    plan_id = _mk_plan(app, uid, oid)
    old = monthly_cycle.build_or_get_cycle(uid, 9)
    state = CuratorState.query.filter_by(user_id=uid).one()
    monthly_cycle._save_monthly_cycle(state, dict(old, olympiad_slug="turnir-gorodov",
                                                 olympiad_grade=9, olympiad_profile_version=1))
    db.session.commit()
    assert daily.daily_context(uid) == {"status": "no_olympiad"}
    assert monthly_cycle.apply_olympiad_cycle(uid)["restored_generic"]
    current = _get_mc(app, uid)
    assert not current.get("olympiad_slug")
    assert set(current["themes"]) <= set(themes_of_grade(9))
    assert not daily.configure_daily_focus(uid, "turnir-gorodov")
    assert daily.configure_daily_focus(uid, "kurchatov")["applied"]
    assert daily.daily_context(uid)["slug"] == "kurchatov"
    plan = db.session.get(PrepPlan, plan_id)
    assert plan.olympiad_id == oid and plan.status == "active"
