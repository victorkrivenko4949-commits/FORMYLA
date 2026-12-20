# -*- coding: utf-8 -*-
"""
Blueprint: Персональная подготовка к олимпиадам (/prep)

Endpoints:
  GET    /prep/                              — дашборд активных планов
  GET    /prep/new                           — данные для мастера создания
  POST   /prep/new                           — создать план
  GET    /prep/<plan_id>                     — детали плана
  GET    /prep/<plan_id>/today               — задачи на сегодня
  POST   /prep/<plan_id>/today/complete/<id> — отметить задачу решённой
  POST   /prep/<plan_id>/pause               — пауза
  POST   /prep/<plan_id>/resume              — возобновить
  DELETE /prep/<plan_id>                     — удалить план
"""

import io
import json
import hashlib
import random
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from flask import Blueprint, jsonify, request, abort, render_template, current_app, session, redirect, url_for
from flask_login import current_user, login_required

from models import db, AdaptiveTask, AdaptiveTestResult, OlympiadPrep, PrepPlan, PrepDay, TaskSolution, DailyQuest, ChatMessage, SolutionAttempt
from services.prep_planner import generate_prep_plan, RADAR_TOPICS, TOPIC_NAMES_RU
from services.adaptive_topics_registry import ADAPTIVE_TOPICS_BY_GRADE, get_db_topic, get_topic_entry
from daily_tasks.profile import build_profile, ProfileBuildError, score_to_target_level
from daily_tasks.monthly_plan import subtopic_title
from services.olympiads_knowledge import build_olympiads_context, recommend_olympiads_for, get_olympiad_knowledge
from services.user_helpers import display_name_from_email

# Allowed MIME types and size limit now live in services/photo_upload.py.
# Kept for backward-compatible imports; values are read from the shared module.
from services.photo_upload import ALLOWED_PHOTO_MIMES, MAX_PHOTO_SIZE  # noqa: E402

prep_bp = Blueprint('prep', __name__, url_prefix='/prep')


def _is_onboarding_done(user_id):
    """Check old (questionnaire), new (onboarding), and P9 intake completion."""
    from models_curator import CuratorState as _CS2
    try:
        cs = _CS2.query.filter_by(user_id=user_id).first()
        if cs:
            ps = getattr(cs, 'prep_state', None) or {}
            if isinstance(ps, dict):
                # P9 intake (routes/intake.py:finish) — key 'intake'
                if ps.get('intake', {}).get('completed'):
                    return True
                # new onboarding (services/onboarding.py:finish) — key 'onboarding'
                if ps.get('onboarding', {}).get('completed_at'):
                    return True
                # old questionnaire (services/questionnaire_storage.py) — key 'questionnaire'
                q = ps.get('questionnaire', {}) or {}
                if q.get('completed') and q.get('completed_at'):
                    return True
            # fallback: DB flag
            if bool(getattr(cs, 'onboarding_done', False)):
                return True
        # If CuratorState missing or has no valid prep_state — check User.onboarded_at
        from models import User as _U
        user = db.session.get(_U, user_id)
        if user and getattr(user, 'onboarded_at', None):
            return True
        return False
    except Exception:
        return False


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _get_plan_or_404(plan_id):
    """Get plan and verify ownership."""
    plan = db.session.get(PrepPlan, plan_id)
    if not plan:
        abort(404, description='План не найден')
    if plan.user_id != current_user.id:
        abort(403, description='Нет доступа к этому плану')
    return plan


def _get_user_radar():
    """Build radar dict from build_profile() topics_full (7 subtopics).

    Returns dict {topic_key: pct} for the user's class subtopics,
    or falls back to empty dict if profile cannot be built.
    """
    try:
        profile = build_profile(current_user.id)
        topics_full = profile.get('topics_full', []) or []
        radar = {}
        for t in topics_full:
            key = t.get('topic_key') or t.get('topic', '')
        pct = t.get('pct') or 0
        if key:
          radar[key] = min(100, max(0, int(pct)))
        return radar
    except ProfileBuildError:
        return {}
    except Exception:
        current_app.logger.exception('_get_user_radar failed')
        return {}

def _get_user_grade():
    """Return current user's preferred grade or None."""
    return getattr(current_user, 'preferred_grade', None)


def _curator_profile():
    """Build profile dict for curator, or None on failure."""
    try:
        return build_profile(current_user.id)
    except ProfileBuildError:
        return None
    except Exception:
        current_app.logger.exception('_curator_profile failed')
        return None


def _get_radar_from_adaptive_test():
    """Get radar from the latest adaptive test result (last 30 days)."""
    from datetime import timedelta
    cutoff = datetime.utcnow() - timedelta(days=30)

    # Get latest results per topic
    results = (
        AdaptiveTestResult.query
        .filter_by(user_id=current_user.id)
        .filter(AdaptiveTestResult.started_at >= cutoff)
        .order_by(AdaptiveTestResult.started_at.desc())
        .all()
    )

    if not results:
        return None

    radar = {}
    seen_topics = set()
    for r in results:
        topic = r.topic
        if topic and topic not in seen_topics:
            seen_topics.add(topic)
            # Map final_level (1-7) to skill (0-100)
            radar[topic] = min(100, max(0, int(((r.final_level or 1) - 1) / 6 * 100)))

    # Fill missing topics with default
    for t in RADAR_TOPICS:
        if t not in radar:
            radar[t] = 0

    return radar


# ─── Error handlers ──────────────────────────────────────────────────────────

@prep_bp.errorhandler(400)
def bad_request(e):
    return jsonify(error=str(e.description)), 400


@prep_bp.errorhandler(403)
def forbidden(e):
    return jsonify(error=str(e.description)), 403


@prep_bp.errorhandler(404)
def not_found(e):
    return jsonify(error=str(e.description)), 404


@prep_bp.errorhandler(409)
def conflict(e):
    return jsonify(error=str(e.description)), 409


# ─── Routes ──────────────────────────────────────────────────────────────────

MINUTES_PER_TASK = 6  # одна задача ≈ 6 минут: оценка темпа в минутах в день


def plan_pace(plan, days=None):
    """Динамический темп плана: серия, сколько задач/минут нужно сейчас.

    Пересчёт честный: все нерешённые задачи (пропущенные дни включительно)
    равномерно растекаются на оставшиеся до даты дни. Так «пропустил 3 дня»
    мгновенно удорожает завтрашний день, а не растворяется молча.
    """
    if days is None:
        days = (PrepDay.query.filter_by(plan_id=plan.id)
                .order_by(PrepDay.date).all())
    today = date.today()
    total_problems = sum(d.total_problems for d in days)
    solved_problems = sum(d.completed_count for d in days)
    remaining_problems = max(0, total_problems - solved_problems)

    days_left = max(0, (plan.target_date - today).days)
    remaining_days = max(1, days_left + 1)  # включая сегодня
    need_per_day = -(-remaining_problems // remaining_days)  # ceil
    behind = need_per_day > (plan.daily_task_count or 5)

    # Серия: подряд завершённые дни, считая назад от вчера/сегодня.
    by_date = {d.date: d for d in days}
    streak = 0
    cur = today if (today in by_date and by_date[today].status == 'completed') else today - timedelta(days=1)
    while by_date.get(cur) is not None and by_date[cur].status == 'completed':
        streak += 1
        cur -= timedelta(days=1)

    return {
        'streak': streak,
        'days_left': days_left,
        'total_problems': total_problems,
        'solved_problems': solved_problems,
        'remaining_problems': remaining_problems,
        'need_per_day': need_per_day,
        'minutes_per_day': need_per_day * MINUTES_PER_TASK,
        'behind': behind,
        'on_track': (days_left > 0 and not behind) or remaining_problems == 0,
    }


def sync_day_statuses(plan):
    """Лениво поправить статусы дней: прошедшие несделанные → missed,
    сегодняшний upcoming → today. Без этого все старые дни висели
    'upcoming' навсегда — 'missed' нигде не проставлялся."""
    today = date.today()
    days = (PrepDay.query.filter_by(plan_id=plan.id)
            .order_by(PrepDay.date).all())
    changed = False
    for d in days:
        if d.date < today and d.status in ('upcoming', 'today'):
            d.status = 'missed'
            changed = True
        elif d.date == today and d.status == 'upcoming':
            d.status = 'today'
            changed = True
    if changed:
        db.session.commit()
    return days


def _wants_json():
    """Check if client prefers JSON (API) over HTML."""
    return (
        request.accept_mimetypes.best == 'application/json'
        or request.content_type == 'application/json'
        or request.args.get('format') == 'json'
    )


# ──────────────────────────────────────────────────────────────────────
# Раздел «Мои подготовки» удалён (2026-09-14). Старый дашборд планов
# (/prep/, /prep/new, /prep/<id>...) больше недоступен — все такие URL
# редиректим в календарь олимпиад. Актуальный куратор: /prep/coach.
# ──────────────────────────────────────────────────────────────────────

def _legacy_prep_redirect():
    return redirect(url_for('olympiad_prep.calendar'), code=302)


@prep_bp.route('/')
@login_required
def dashboard():
    """Дашборд планов удалён → календарь олимпиад."""
    return _legacy_prep_redirect()


@prep_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new_plan_form_redirect():
    """Создание плана удалено → календарь олимпиад."""
    return _legacy_prep_redirect()


@prep_bp.route('/<int:plan_id>', methods=['GET', 'DELETE'])
@prep_bp.route('/<int:plan_id>/day/<int:day_id>')
@prep_bp.route('/<int:plan_id>/today')
@prep_bp.route('/<int:plan_id>/today/complete/<int:problem_id>', methods=['POST'])
@prep_bp.route('/<int:plan_id>/pause', methods=['POST'])
@prep_bp.route('/<int:plan_id>/resume', methods=['POST'])
@prep_bp.route('/<int:plan_id>/today/upload_photo/<int:problem_id>', methods=['POST'])
@login_required
def legacy_plan_gone(plan_id, day_id=None, problem_id=None):
    """Все операции со старыми планами закрыты → календарь олимпиад."""
    return _legacy_prep_redirect()


if False:  # noqa: E115 — старый дашборд сохранён ниже для справки, не исполняется
    def _old_dashboard():
        active_plans = (
            PrepPlan.query
            .filter_by(user_id=current_user.id)
            .filter(PrepPlan.status.in_(['active', 'paused']))
            .order_by(PrepPlan.created_at.desc())
            .all()
        )
        return active_plans


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def new_plan_form():
    """Мастер создания плана."""
    olympiads = OlympiadPrep.query.filter_by(is_active=True).order_by(OlympiadPrep.sort_order).all()

    # Get user's current radar for step 3
    user_radar = _get_user_radar()
    has_radar = any(v != 50 for v in user_radar.values())

    if _wants_json():
        return jsonify(olympiads=[
            {
                'slug': o.slug,
                'name': o.name,
                'short_name': o.short_name,
                'grades': o.grades_list,
                'stages': o.stages_list,
                'color_hex': o.color_hex,
            }
            for o in olympiads
        ])

    return render_template('prep/new_wizard.html',
                           olympiads=olympiads,
                           user_radar=user_radar,
                           has_radar=has_radar,
                           topic_names=TOPIC_NAMES_RU)


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def create_plan():
    """Создать персональный план подготовки."""
    data = request.get_json(silent=True) or {}

    olympiad_slug = data.get('olympiad_slug', '').strip()
    target_stage = data.get('target_stage', '').strip()
    target_date_str = data.get('target_date', '').strip()
    use_baseline = data.get('use_baseline', 'radar')

    # Validate required fields
    if not olympiad_slug:
        abort(400, description='Укажите олимпиаду (olympiad_slug)')
    if not target_date_str:
        abort(400, description='Укажите дату олимпиады (target_date)')

    # Parse target_date
    try:
        target_dt = date.fromisoformat(target_date_str)
    except (ValueError, TypeError):
        abort(400, description='Некорректный формат даты (YYYY-MM-DD)')

    if target_dt <= date.today():
        abort(400, description='Дата олимпиады должна быть в будущем')

    # Find olympiad
    olympiad = OlympiadPrep.query.filter_by(slug=olympiad_slug, is_active=True).first()
    if not olympiad:
        abort(404, description=f'Олимпиада «{olympiad_slug}» не найдена')

    # Check for duplicate active plan
    existing = PrepPlan.query.filter_by(
        user_id=current_user.id,
        olympiad_id=olympiad.id,
        status='active',
    ).first()
    if existing and existing.target_stage == target_stage:
        abort(409, description='Уже есть активный план для этой олимпиады и этапа')

    # Get baseline radar
    if use_baseline == 'adaptive_test':
        radar = _get_radar_from_adaptive_test()
        if not radar:
            abort(400, description='Сначала пройдите адаптивный тест (результатов за последние 30 дней нет)')
    else:
        radar = _get_user_radar()

    # Determine daily task count: дневная норма из анкеты, если она есть —
    # план тогда не просит больше, чем человек обещал сам себе. Иначе:
    # 7, если олимпиада ближе месяца, 5 по умолчанию.
    days_to_olympiad = (target_dt - date.today()).days
    daily_count = 7 if days_to_olympiad < 30 else 5
    try:
        from models_curator import CuratorState
        _cs = CuratorState.query.filter_by(user_id=current_user.id).first()
        _raw = getattr(_cs, 'prep_state', None) if _cs is not None else None
        if isinstance(_raw, str):
            _raw = json.loads(_raw)
        _intake = ((_raw or {}).get('intake') or {})
        if _intake.get('completed') and _intake.get('daily_tasks'):
            daily_count = max(1, int(_intake['daily_tasks']))
    except Exception:
        pass

    # Generate plan
    plan = generate_prep_plan(
        user=current_user,
        olympiad=olympiad,
        target_stage_name=target_stage,
        target_date=target_dt,
        baseline_radar=radar,
        daily_task_count=daily_count,
    )

    return jsonify(
        plan_id=plan.id,
        days_total=plan.days_total,
        daily_task_count=plan.daily_task_count,
        redirect_url=f'/prep/{plan.id}',
    ), 201


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def plan_detail(plan_id):
    """Детали плана: календарь дней + радар."""
    plan = _get_plan_or_404(plan_id)

    days = sync_day_statuses(plan)
    pace = plan_pace(plan, days)

    days_data = [{
        'id': d.id,
        'date': d.date.isoformat(),
        'day_num': d.date.day,
        'status': d.status,
        'topics': d.target_topics_list,
        'problem_count': d.total_problems,
        'completed_count': d.completed_count,
        'day_score': d.day_score,
        'is_variant': (d.date - plan.start_date).days % 7 == 6 and (d.date - plan.start_date).days > 0,
    } for d in days]

    # Stats
    total_solved = sum(d.completed_count for d in days)
    completed_days = sum(1 for d in days if d.status == 'completed')
    variant_days_total = sum(1 for dd in days_data if dd['is_variant'])
    variant_days_done = sum(1 for dd in days_data if dd['is_variant'] and dd['status'] == 'completed')
    avg_score = round(sum(d.day_score for d in days if d.status == 'completed') / max(completed_days, 1), 1)

    if _wants_json():
        return jsonify(plan=plan.to_dict(), days=days_data)

    return render_template('prep/plan_detail.html',
                           plan=plan,
                           days=days,
                           pace=pace,
                           minutes_per_task=MINUTES_PER_TASK,
                           days_json=json.dumps(days_data, ensure_ascii=False),
                           total_solved=total_solved,
                           completed_days=completed_days,
                           variant_days_total=variant_days_total,
                           variant_days_done=variant_days_done,
                           avg_score=avg_score,
                           topic_names=TOPIC_NAMES_RU)


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def day_detail(plan_id, day_id):
    """JSON: задачи конкретного дня (для modal в календаре)."""
    plan = _get_plan_or_404(plan_id)
    day = db.session.get(PrepDay, day_id)
    if not day or day.plan_id != plan.id:
        abort(404, description='День не найден')

    problems = _fetch_problems_for_day(day)
    return jsonify(
        day=day.to_dict(),
        problems=problems,
    )


def _fetch_problems_for_day(day):
    """Fetch problem dicts for a PrepDay."""
    problem_ids = day.problem_ids_list
    problems = []
    if problem_ids:
        tasks = AdaptiveTask.query.filter(AdaptiveTask.id.in_(problem_ids)).all()
        tasks_map = {t.id: t for t in tasks}
        for pid in problem_ids:
            t = tasks_map.get(pid)
            if t:
                problems.append({
                    'id': t.id,
                    'topic': t.topic,
                    'difficulty': t.difficulty_level,
                    'task_text': t.task_text,
                    'correct_answer': t.correct_answer,
                    'solution': t.solution,
                })
    return problems


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def today_problems(plan_id):
    """Задачи на сегодня."""
    plan = _get_plan_or_404(plan_id)

    today_date = date.today()
    day = PrepDay.query.filter_by(plan_id=plan_id, date=today_date).first()

    if not day:
        abort(404, description='Нет задач на сегодня')

    problems = _fetch_problems_for_day(day)

    if _wants_json():
        return jsonify(
            day_id=day.id,
            date=day.date.isoformat(),
            topics=day.target_topics_list,
            problems=problems,
            completed_ids=day.completed_problem_ids_list,
            day_score=day.day_score,
            total=day.total_problems,
            completed_count=day.completed_count,
        )

    return render_template('prep/today.html',
                           plan=plan,
                           day=day,
                           problems=problems,
                           problems_json=json.dumps(problems, ensure_ascii=False),
                           completed_ids=day.completed_problem_ids_list,
                           topic_names=TOPIC_NAMES_RU)


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def complete_problem(plan_id, problem_id):
    """Отметить задачу решённой + проверить решение через DeepSeek."""
    plan = _get_plan_or_404(plan_id)

    today = date.today()
    day = PrepDay.query.filter_by(plan_id=plan_id, date=today).first()
    if not day:
        abort(404, description='Нет дня на сегодня')

    # Verify problem belongs to this day
    if problem_id not in day.problem_ids_list:
        abort(400, description='Задача не принадлежит этому дню')

    data = request.get_json(silent=True) or {}
    user_answer = data.get('user_answer', '').strip()
    user_solution = data.get('user_solution', '').strip()
    skip = data.get('skip', False)

    task = db.session.get(AdaptiveTask, problem_id)

    # ── Evaluate solution via DeepSeek ──
    is_correct = False
    feedback = {}

    if skip:
        # User skipped — mark as wrong
        is_correct = False
        feedback = {'verdict': 'skipped', 'message': 'Задача пропущена.'}
    elif 'is_correct' in data and not user_solution:
        # Legacy / simple mode: client already determined correctness
        is_correct = bool(data['is_correct'])
        feedback = {'verdict': 'correct' if is_correct else 'wrong',
                    'message': '', 'correct_answer': (task.correct_answer or '') if task else ''}
    elif user_answer or user_solution:
        is_correct, feedback = _evaluate_solution(
            task, user_answer, user_solution
        )
    else:
        is_correct = False
        feedback = {'verdict': 'empty', 'message': 'Введи ответ или решение.'}

    # Add to completed (if not already)
    completed = day.completed_problem_ids_list
    if problem_id not in completed:
        completed.append(problem_id)
        day.completed_problem_ids = json.dumps(completed)

        if is_correct:
            day.day_score = (day.day_score or 0) + 1

    # Check if day is complete
    if day.completed_count >= day.total_problems:
        day.status = 'completed'

    # Update radar: find task topic and adjust skill
    if task:
        radar = plan.current_radar_dict
        from services.adaptive_topic_mapping import get_keywords_for_grade_topic
        task_topic_lower = (task.topic or '').lower()
        grade = getattr(current_user, 'preferred_grade', 9) or 9

        matched_topic = None
        for canonical in RADAR_TOPICS:
            keywords = get_keywords_for_grade_topic(grade, canonical)
            for kw in keywords:
                if kw.lower() in task_topic_lower:
                    matched_topic = canonical
                    break
            if matched_topic:
                break

        if matched_topic:
            current_skill = radar.get(matched_topic, 50)
            if is_correct:
                radar[matched_topic] = min(100, current_skill + 2)
            else:
                radar[matched_topic] = max(0, current_skill - 1)
            plan.current_radar = json.dumps(radar, ensure_ascii=False)

    db.session.commit()

    return jsonify(
        status='ok',
        is_correct=is_correct,
        feedback=feedback,
        day_score=day.day_score,
        day_complete=day.status == 'completed',
        completed_count=day.completed_count,
        total=day.total_problems,
        radar_updated=plan.current_radar_dict,
    )


def _resolve_probe_task(task_id):
    """Разрешить задачу утреннего среза по id (включая отрицательные pseudo-id).

    Задачи из FORMYLA_SREZ.jsonl хранятся в активном состоянии среза
    (CuratorState.probe_json['_srez_tasks']) под отрицательным pseudo-id —
    см. services/theme_probe.py:_select_and_advance. Обычные задачи
    AdaptiveTask имеют положительный id.

    Возвращает объект с полями task_text / correct_answer / solution /
    difficulty_level / has_aux / aux_svg_path / aux_reason, либо None.
    """
    try:
        tid = int(task_id)
    except (TypeError, ValueError):
        return None

    # Отрицательный id → задача среза из FORMYLA_SREZ.jsonl
    if tid < 0:
        from models_curator import CuratorState as _CS
        cs = _CS.query.filter_by(user_id=current_user.id).first()
        if cs:
            from services.theme_probe import _get_probe_state as _gps
            probe = _gps(cs) or {}
            srez_tasks = probe.get('_srez_tasks', {}) or {}
            raw = srez_tasks.get(tid) or srez_tasks.get(str(tid))
            if isinstance(raw, dict):
                # CH: подтянуть SVG-чертёж задачи среза (static/srez_figures/<uid>.svg)
                _srez_svg = None
                try:
                    from services.srez_bank import load_figure_svg
                    _srez_svg = load_figure_svg(str(raw.get('task_uid') or ''))
                except Exception:
                    _srez_svg = None
                def _as_str(val):
                    if isinstance(val, list):
                        return "\n".join(str(x) for x in val if x is not None).strip()
                    return str(val or '').strip()

                return SimpleNamespace(
                    id=tid,
                    task_text=_as_str(raw.get('text') or raw.get('statement')),
                    correct_answer=_as_str(raw.get('answer')),
                    solution=_as_str(raw.get('solution')),
                    difficulty_level=int(raw.get('level', 1) or 1),
                    task_uid=str(raw.get('task_uid') or ''),
                    figure_svg=_srez_svg,
                    has_aux=False,
                    aux_svg_path=None,
                    aux_reason=None,
                )
        return None

    # Положительный id → обычная задача AdaptiveTask
    return db.session.get(AdaptiveTask, tid)


def _is_filler_solution(text: str) -> bool:
    """Определить, что «решение» — пустышка/название метода без содержания.

    Примеры: «от противного», «предположим противное», «не знаю», «решил
    в уме», «по формуле». Такие ответы не показывают ход решения и должны
    оцениваться как −1, даже если краткий ответ совпал с эталоном.
    """
    if not text:
        return True
    s = text.strip().lower()
    # убираем пунктуацию и лишние пробелы
    import re as _re
    s = _re.sub(r"[^\w\s]", " ", s)
    s = _re.sub(r"\s+", " ", s).strip()
    if not s:
        return True

    fillers = {
        "от противного", "предположим противное", "метод от противного",
        "доказательство от противного", "методом от противного",
        "не знаю", "не знал", "не помню", "не понял", "не смог",
        "решил в уме", "решил устно", "посчитал в уме", "по формуле",
        "по определению", "по теореме", "очевидно", "тривиально",
        "подбором", "перебором", "методом подбора", "угадал",
        "противным", "противного",
    }
    # Точное совпадение с фразой-пустышкой
    if s in fillers:
        return True
    # Короткая фраза, состоящая только из названия метода
    if len(s) <= 20 and any(f in s for f in ("от противного", "противном", "не знаю", "в уме", "очевидно", "подбором", "угадал", "по формуле")):
        return True
    return False


def _checking_model_name() -> str:
    """Имя модели, которой проверяется решение."""
    import os as _os
    # FLASH_DOWN: дефолт flash → pro, пока FLASH_DOWN=True в llm_router.
    # ОТКАТ: FLASH_DOWN = False или FIGURE_MODEL=deepseek-v4-flash в .env.
    from services.llm_router import resolve_flash_model as _rfm
    return _rfm((_os.environ.get("FIGURE_MODEL") or "deepseek-v4-flash").strip())


def _normalize_latex(text: str) -> str:
    r"""Привести LaTeX из банка/модели к корректному виду для KaTeX.

    Убирает «чёрточки»-артефакты и делает формулы красивыми:
      - ``\\(`` / ``\\)``  ->  ``\(`` / ``\)``  (одинарные слэши)
      - Unicode-степени ² ³ ⁴ … -> ^{2} ^{3} …
      - ``·`` -> ``\\cdot``, ``√`` -> ``\\sqrt``
    """
    if not text:
        return text
    t = text
    # JSON-экранированные разделители \( \) \[ \]
    t = t.replace("\\\\(", "\\(").replace("\\\\)", "\\)")
    t = t.replace("\\\\[", "\\[").replace("\\\\]", "\\]")
    # Unicode-степени и символы
    for ch, cmd in [
        ("²", "^{2}"), ("³", "^{3}"), ("⁴", "^{4}"), ("⁵", "^{5}"),
        ("⁶", "^{6}"), ("⁷", "^{7}"), ("⁸", "^{8}"), ("⁹", "^{9}"),
        ("−", "-"),
        ("·", "\\cdot "), ("√", "\\sqrt"), ("≤", "\\leq "), ("≥", "\\geq "),
        ("≠", "\\neq "), ("×", "\\times "), ("÷", "\\div "), ("∞", "\\infty "),
        ("π", "\\pi "), ("α", "\\alpha "), ("β", "\\beta "), ("γ", "\\gamma "),
        ("Δ", "\\Delta "), ("θ", "\\theta "), ("°", "^{\\circ}"),
    ]:
        t = t.replace(ch, cmd)

    # Починка частых ошибок DeepSeek в LaTeX: \sqrt x -> \sqrt{x}, \frac a b -> ...
    from utils.math_text_fixer import fix_latex_commands, wrap_bare_math
    t = fix_latex_commands(t)

    # Обернуть «голую» математику (степени x^2, Unicode-², \sqrt и т.п.)
    # в \( ... \), чтобы KaTeX отрендерил. Русский текст и уже обёрнутые
    # блоки \(...\) / \[...\] / $...$ не трогаем.
    t = wrap_bare_math(t)
    return t


def _md_solution(text: str) -> str:
    """Отрендерить решение/разбор красиво: переносы строк, **жирный**, LaTeX.

    Использует общий Markdown-рендер (services.md_render), который сохраняет
    LaTeX-блоки и превращает ``\\n`` в ``<p>``/``<br>``, чтобы решение не
    выглядело сплошной простынёй текста. Падение рендера не должно ломать
    ответ — fallback на обычную LaTeX-нормализацию.
    """
    if not text:
        return ""
    try:
        from services.md_render import md_render
        from utils.math_text_fixer import wrap_bare_math
        return str(md_render(wrap_bare_math(text)))
    except Exception:
        return _normalize_latex(text)


def _evaluate_solution(task, user_answer, user_solution, images_b64=None):
    """
    Evaluate user's solution via the unified pipeline (services.solution_check_pipeline).

    Returns (is_correct: bool, feedback: dict) — обратная совместимость со старым
    форматом вызова. Фото (images_b64) прогоняется через OCR -> normalizer ->
    тот же единый checker.
    """
    if not task:
        return False, {'verdict': 'error', 'message': 'Задача не найдена.'}

    correct_answer = _normalize_latex((task.correct_answer or '').strip())
    reference_solution = _normalize_latex((task.solution or '').strip())
    task_text = _normalize_latex((task.task_text or '').strip())

    solution_text = user_solution or user_answer
    if not solution_text and not images_b64:
        return False, {'verdict': 'empty', 'message': 'Введи ответ или решение.'}

    # ── Правило пустышки: «от противного» и т.п. -> жёсткое −1 ────────
    # Если ученик вместо хода решения написал только название метода/фразу,
    # не показывающую рассуждение — сразу −1, без обращения к ИИ.
    if not images_b64 and _is_filler_solution(user_solution):
        model = _checking_model_name()
        return False, {
            'verdict': 'wrong',
            'score': 0,
            'message': _md_solution(
                "**Оценка тьютора: −1 балл, уровень −1** (нет хода решения — "
                "напиши, как именно ты рассуждал, а не только название метода)."
            ),
            'errors': [],
            'hint': 'Опиши решение по шагам: что предположил, что вычислил, какой вывод сделал.',
            'correct_answer': correct_answer,
            'solution': _md_solution(reference_solution),
            'ai_checked': False,
            'checking_model': model,
            'current_level_note': 'флаг пустышки сработал',
        }

    # ── Step 2: единый pipeline (OCR + checker) ──
    from services.solution_check_pipeline import check_solution

    verdict = check_solution(
        entity_type='srez',
        task_text=task_text,
        correct_answer=correct_answer,
        solution_ref=reference_solution,
        user_answer=user_answer,
        user_solution=user_solution,
        images_b64=list(images_b64 or []),
        difficulty_level=getattr(task, 'difficulty_level', 4) or 4,
    )

    # Не превращаем сбой проверки, ошибки распознавания или битый ответ
    # в математический вердикт. Срез остаётся на прежнем шаге.
    import math
    ocr_failed = isinstance(verdict, dict) and verdict.get("ocr_failed")
    failed = (not isinstance(verdict, dict) or ocr_failed or verdict.get("ai_failure")
              or verdict.get("status", "success") != "success"
              or type(verdict.get("is_correct")) is not bool)
    try:
        score = float(verdict.get("score", 0)) if not failed else 0
    except (ValueError, TypeError, OverflowError):
        failed = True
    if failed or not math.isfinite(score):
        message = ("Не удалось прочитать фото. Прикрепи другое фото или напиши решение."
                   if ocr_failed else "Не удалось проверить решение. Повтори отправку.")
        failure = {"verdict": "partial", "message": message, "ai_checked": False,
                   "retryable": True, "ocr_failed": bool(ocr_failed)}
        if ocr_failed and images_b64:
            # Передаём только текст, полученный с фото. Отзыв о проверке,
            # эталонное решение и метаданные распознавания здесь не нужны.
            ocr = verdict.get("ocr")
            draft = ocr.get("text") if isinstance(ocr, dict) else None
            if isinstance(draft, str) and draft.strip():
                failure["ocr_text"] = draft.strip()
                failure["message"] = "Не всё удалось прочитать. Проверь текст под фото или замени снимок."
        return False, failure

    is_correct = verdict["is_correct"] or score >= 1.0
    category = verdict.get("category", "")
    verdict_label = "correct" if is_correct else (
        "partial" if category in ("wrong_answer_good_method", "correct_no_justification")
        else "wrong"
    )
    message = verdict.get("feedback", "")

    model = _checking_model_name()

    feedback = {
        'verdict': verdict_label,
        'score': 2 if score >= 1.0 else (1 if category == 'wrong_answer_good_method' else 0),
        'message': _md_solution(message),
        'errors': [],
        'hint': '',
        'correct_answer': correct_answer,
        'solution': _md_solution(verdict.get('solution', '') or reference_solution),
        'ai_checked': True,
        'checking_model': model,
    }

    # Низкое доверие OCR — добавляем предупреждение (message уже HTML).
    if verdict.get('ocr') and verdict['ocr'].get('low_confidence'):
        warn = verdict['ocr'].get('warning') or 'Распознавание фото ненадёжно.'
        feedback['message'] = f"⚠️ {warn}<br><br>{feedback['message']}"

    return is_correct, feedback


def _answers_match(user_ans, correct_ans):
    """Compare answers with normalization."""
    import re as _re

    def normalize(s):
        s = s.strip().lower()
        s = _re.sub(r'[\\${}]', '', s)  # strip LaTeX
        s = s.replace(',', '.').replace(' ', '')
        s = _re.sub(r'\.0+$', '', s)  # trailing zeros
        return s

    u = normalize(user_ans)
    c = normalize(correct_ans)
    if u == c:
        return True

    # Try numeric comparison
    try:
        return abs(float(u) - float(c)) < 1e-6
    except (ValueError, TypeError):
        pass

    return False


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def pause_plan(plan_id):
    """Поставить план на паузу."""
    plan = _get_plan_or_404(plan_id)
    if plan.status != 'active':
        abort(400, description='Можно поставить на паузу только активный план')
    plan.status = 'paused'
    db.session.commit()
    return jsonify(status='paused', plan_id=plan.id)


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def resume_plan(plan_id):
    """Возобновить план."""
    plan = _get_plan_or_404(plan_id)
    if plan.status != 'paused':
        abort(400, description='Можно возобновить только план на паузе')
    if plan.target_date and plan.target_date < date.today():
        abort(400, description='Дата олимпиады уже прошла — план нельзя возобновить')
    plan.status = 'active'
    db.session.commit()
    return jsonify(status='active', plan_id=plan.id)


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def delete_plan(plan_id):
    """Удалить план (каскадно удаляет все PrepDay)."""
    plan = _get_plan_or_404(plan_id)
    db.session.delete(plan)
    db.session.commit()
    return '', 204


# РОУТ УДАЛЁН (2026-09-14): раздел «Мои подготовки» закрыт
def upload_solution_photo(plan_id, problem_id):
    """Upload handwritten solution photo with security checks."""
    plan = _get_plan_or_404(plan_id)
    today = date.today()
    day = PrepDay.query.filter_by(plan_id=plan_id, date=today).first()
    if not day:
        abort(404, description='No day for today')
    if problem_id not in day.problem_ids_list:
        abort(400, description='Problem not in today')

    if 'photo' not in request.files:
        return jsonify(error='No photo file'), 400
    photo_file = request.files['photo']
    if not photo_file.filename:
        return jsonify(error='Empty filename'), 400

    photo_bytes = photo_file.read()
    content_type = photo_file.content_type or 'application/octet-stream'

    from services.photo_upload import prepare_photo, PhotoError
    try:
        photo_bytes, content_type = prepare_photo(
            photo_bytes, content_type, photo_file.filename or '',
        )
    except PhotoError as pe:
        return jsonify(error=pe.message), pe.status

    from services.storage import compute_photo_hash, dedupe_check, StorageError
    photo_hash = compute_photo_hash(photo_bytes)
    if dedupe_check(photo_hash):
        return jsonify(error='Duplicate photo', photo_hash=photo_hash), 409

    try:
        url, _ = upload_photo(photo_bytes, current_user.id, content_type)
    except StorageError as se:
        return jsonify(error=str(se)), 500

    consent = getattr(current_user, 'ml_training_consent', False)
    sol = TaskSolution(
        user_id=current_user.id,
        task_id=problem_id,
        original_photo_url=url,
        photo_hash=photo_hash,
        consent_for_training=consent,
        plan_id=plan_id,
        day_id=day.id,
    )
    db.session.add(sol)

    from services.ml_quality import update_quality_score
    update_quality_score(sol, photo_bytes)

    db.session.commit()
    return jsonify(
        status='ok',
        solution_id=sol.id,
        photo_url=url,
        photo_hash=photo_hash,
        quality_score=sol.quality_score,
    )


def _convert_heic_to_jpeg(photo_bytes):
    """Convert HEIC image bytes to JPEG.

    Raises PhotoError if HEIC conversion is unavailable so a HEIC file is
    never silently stored under a .jpg name.
    """
    from services.photo_upload import HEIF_AVAILABLE, PhotoError
    if not HEIF_AVAILABLE:
        raise PhotoError(
            'Загрузка HEIC недоступна: конвертер изображений не установлен.', 415,
        )
    import pillow_heif
    from PIL import Image
    import io
    heif = pillow_heif.read_heif(photo_bytes)
    img = Image.frombytes(heif.mode, heif.size, heif.data, 'raw')
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=90)
    return buf.getvalue(), 'image/jpeg'


# ─── Куратор подготовки: подтемы, приветствие, чат с ИИ ────────────────────

def _build_subtopic_ctx(profile):
    """Build (radar_dict, topic_names_dict, weak_keys, subtopics_to_test)
    from a profile dict containing 'topics_full'.

    Returns dict with keys: radar, topic_names, weak_keys, subtopics_to_test, test_done.
    Returns empty-data dict if profile is None or has no topics_full.
    """
    if not profile:
        return {'radar': {}, 'topic_names': {}, 'weak_keys': [],
                'subtopics_to_test': [], 'test_done': False}

    topics_full = profile.get('topics_full', []) or []
    radar = {}
    topic_names = {}
    subtopics_to_test = []
    for t in topics_full:
        key = t.get('topic_key') or t.get('topic', '')
        pct_raw = t.get('pct')
        pct = pct_raw if pct_raw is not None else 0
        measured = t.get('measured', False)
        name = t.get('topic_name') or t.get('topic', key)
        if key:
          radar[key] = min(100, max(0, int(pct)))
          topic_names[key] = name
          if not measured:
            subtopics_to_test.append({'key': key, 'name': name})
    # Weak = lowest pct among measured topics
    measured_radar = {k: v for k, v in radar.items()
                      if any(t.get('measured') and (t.get('topic_key') or t.get('topic')) == k
                             for t in topics_full)}
    weak_keys = [k for k, _ in sorted(measured_radar.items(), key=lambda kv: kv[1])[:3]]
    test_done = profile.get('measured_topics_count', 0) > 0

    return {
        'radar': radar,
        'topic_names': topic_names,
        'weak_keys': weak_keys,
        'subtopics_to_test': subtopics_to_test,
        'test_done': test_done,
    }


# ─── Content hooks (C6) ────────────────────────────────────────────────────

def get_onboarding_tasks(grade, limit=12):
    """Подобрать задачи для онбординга (первый тест, без профиля).

    Берёт задачи класса на уровне CALIBRATION_START_LEVEL (2) с запасом.
    Если задач уровня 2 недостаточно — падает на уровень 1.
    Возвращает список словарей с ключами: id, task_text, topic, difficulty_level.
    task_text нормализуется через normalize_math_text для KaTeX-совместимости.
    """
    from daily_tasks.profile import CALIBRATION_START_LEVEL
    try:
        grade_int = int(grade)
    except (TypeError, ValueError):
        return []
    try:
        tasks = (
            AdaptiveTask.query
            .filter_by(class_level=grade_int, difficulty_level=CALIBRATION_START_LEVEL)
            .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
            .order_by(db.func.random())
            .limit(limit)
            .all()
        )
        if len(tasks) < limit // 2 and CALIBRATION_START_LEVEL > 1:
            # Fallback: level 1
            tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade_int, difficulty_level=CALIBRATION_START_LEVEL - 1)
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(limit)
                .all()
            )
        if not tasks:
            # Ultimate fallback: any difficulty level
            current_app.logger.warning(
                'get_onboarding_tasks: no tasks found for grade=%s at levels %s-%s, trying any level',
                grade_int, CALIBRATION_START_LEVEL - 1, CALIBRATION_START_LEVEL
            )
            tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade_int)
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(limit)
                .all()
            )
        if not tasks:
            current_app.logger.error(
                'get_onboarding_tasks: completely empty for grade=%s (no AdaptiveTask records at all)',
                grade_int
            )
        from services.math_text_normalizer import normalize_math_text
        return [
            {'id': t.id, 'task_text': normalize_math_text(t.task_text) if t.task_text else t.task_text,
             'topic': t.topic, 'difficulty_level': t.difficulty_level}
            for t in tasks
        ]
    except Exception:
        current_app.logger.exception('get_onboarding_tasks failed')
        return []


def get_subtopic_test(grade, subtopic_key, count=5):
    """Подобрать задачи для теста по подтеме дня.

    Использует registry для маппинга (grade, subtopic_key) -> db_topic.
    Берёт задачи на уровне [CALIBRATION_START_LEVEL, CALIBRATION_START_LEVEL+1].
    Если db_topic не найден — пытается найти LIKE-совпадение по topic.
    """
    from daily_tasks.profile import CALIBRATION_START_LEVEL
    try:
        grade_int = int(grade)
    except (TypeError, ValueError):
        return []
    try:
        db_topic = get_db_topic(grade_int, subtopic_key)
        if not db_topic:
            # Fallback: ищем по ключевому слову в topic
            topic_entry = get_topic_entry(grade_int, subtopic_key)
            keyword = topic_entry['name'] if topic_entry else subtopic_key
            tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade_int)
                .filter(AdaptiveTask.topic.ilike(f'%{keyword}%'))
                .filter(AdaptiveTask.difficulty_level.between(
                    CALIBRATION_START_LEVEL, CALIBRATION_START_LEVEL + 1))
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(count)
                .all()
            )
        else:
            tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade_int, topic=db_topic)
                .filter(AdaptiveTask.difficulty_level.between(
                    CALIBRATION_START_LEVEL, CALIBRATION_START_LEVEL + 1))
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(count)
                .all()
            )
        # Fallback: если не найдено — просто tasks уровня CALIBRATION_START_LEVEL
        if not tasks:
            tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade_int, difficulty_level=CALIBRATION_START_LEVEL)
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(count)
                .all()
            )
        return [
            {'id': t.id, 'task_text': t.task_text,
             'topic': t.topic, 'difficulty_level': t.difficulty_level}
            for t in tasks
        ]
    except Exception:
        current_app.logger.exception('get_subtopic_test failed')
        return []


# ─── Страница куратора ─────────────────────────────────────────────────────

@prep_bp.route('/coach')
@login_required
def coach():
    """Страница Куратора: радар по 7 выбранным куратором подтемам + чат с ИИ-агентом."""
    # FULL_ACCESS_V1 (25.09.2026): учитель и родитель видят Куратора, как
    # ученики (у них всё, что у ученика, + свой раздел в навигации).
    # Раньше их редиректило в /teacher или /parent.

    # ── T3: compute user name for personalized greeting ─────────────────
    _t3_user_name = display_name_from_email(
        getattr(current_user, 'email', '') or ''
    )
    _t3_user_name = _t3_user_name if _t3_user_name and _t3_user_name != 'Игрок' else ''
    profile = _curator_profile()
    ctx = _build_subtopic_ctx(profile)

    # ── Вычислить overall_level из профиля для отображения в шапке ──
    overall_level = None
    level_label = ''
    if profile:
        measured = [t for t in (profile.get('topics_full') or []) if t.get('measured')]
        if measured:
            # Средний target_level по измеренным темам (шкала 1..8)
            avg_target = sum(t.get('target_level') or 0 for t in measured) / len(measured)
            overall_level = round(avg_target)
            # Маппинг в сжатую шкалу 1..4 для отображения
            if avg_target <= 2:
                display_level = 1
            elif avg_target <= 4:
                display_level = 2
            elif avg_target <= 6:
                display_level = 3
            else:
                display_level = 4
            level_labels = {1: ' Начальный', 2: ' Базовый', 3: ' Средний',
                            4: ' Продвинутый'}
            level_label = f'{level_labels.get(display_level, " Средний")} (уровень {display_level}/4)'
        # Также пробуем взять из анкеты (наивысший приоритет)
        if overall_level is None:
            try:
                from services.questionnaire_storage import get_questionnaire_level
                q_level = get_questionnaire_level(current_user.id)
                if q_level is not None:
                    overall_level = q_level
                    level_labels = {1: ' Начальный', 2: ' Базовый', 3: ' Средний',
                                    4: ' Продвинутый'}
                    level_label = f'{level_labels.get(min(q_level, 4), " Средний")} (уровень {min(q_level, 4)}/4)'
            except Exception:
                pass
        # Затем пробуем взять из CuratorState.prep_state.level (monthly cycle)
        if overall_level is None:
            try:
                from models_curator import CuratorState as _CS2
                _cs2 = _CS2.query.filter_by(user_id=current_user.id).first()
                _ps2 = _cs2.prep_state if _cs2 else None
                if isinstance(_ps2, str):
                    import json as _json_p2
                    try:
                        _ps2 = _json_p2.loads(_ps2)
                    except Exception:
                        _ps2 = None
                if isinstance(_ps2, dict) and _ps2.get('level'):
                    prep_lvl = _ps2['level']
                    overall_level = prep_lvl
                    level_labels = {1: ' Начальный', 2: ' Базовый', 3: ' Средний',
                                    4: ' Продвинутый'}
                    level_label = f'{level_labels.get(min(prep_lvl, 4), " Средний")} (уровень {min(prep_lvl, 4)}/4)'
            except Exception:
                pass

    # ── Build mastery_list: PRIMARY = level_by_section (level_engine, canonical 1..4)
    #    FALLBACK = old TopicMastery + ADAPTIVE_TOPICS_BY_GRADE (kept as-is)
    from models import TopicMastery
    from services.adaptive_topics_registry import ADAPTIVE_TOPICS_BY_GRADE
    from models_curator import CuratorState as _CS
    from daily_tasks.monthly_plan import current_month_index as _curr_month_idx
    from services.level_engine import get_state as _get_level_state

    _user_grade = (
        getattr(current_user, 'preferred_grade', None)
        or getattr(current_user, 'class_level', None)
        or getattr(current_user, 'grade', None)
    )
    try:
        _user_grade_int = int(_user_grade) if _user_grade is not None else None
    except (TypeError, ValueError):
        _user_grade_int = None

    _legacy_topic_meta = [
        ('algebra',        'Алгебра'),
        ('geometry',       'Геометрия'),
        ('combinatorics',  'Комбинаторика'),
        ('number_theory',  'Теория чисел'),
        ('kl_movement',    'Задачи на движение'),
        ('knights_liars',  'Рыцари и лжецы'),
    ]

    # ── Section name -> Russian display name mapping ──
    _SECTION_NAMES_RU = {
        'algebra':        'Алгебра',
        'geometry':       'Геометрия',
        'combinatorics':  'Комбинаторика',
        'logic':          'Логика и методы',
        'number_theory':  'Теория чисел',
    }

    mastery_list = []
    _used_level_by_section = False

    # ── PRIMARY: Try level_by_section from level_engine ──
    try:
        _lvl_state = _get_level_state(current_user.id)
        _by_section = _lvl_state.get('by_section', {}) or {}
        if _by_section:
            for _section, _sec_data in _by_section.items():
                _section_str = str(_section)
                _name = _SECTION_NAMES_RU.get(_section_str, _section_str)
                _mu = _sec_data.get('mu', 0) if isinstance(_sec_data, dict) else 0
                mastery_list.append({
                    'name': _name,
                    'value': round(float(_mu), 1),
                })
            _used_level_by_section = True
    except Exception:
        current_app.logger.debug('coach: level_by_section unavailable, using fallback')

    # ── FALLBACK: Old TopicMastery + topics_def (kept as-is) ──
    if not _used_level_by_section:
        # ── Try to get 7 curator-selected subtopics from CuratorState.prep_plan ──
        _selected_db_topics = None
        _cs = _CS.query.filter_by(user_id=current_user.id).first()
        if _cs and _cs.prep_plan:
            _months = _cs.prep_plan.get('months', [])
            if _months:
                _month_idx_1based = _curr_month_idx(_cs.prep_plan)
                _month_idx_0based = max(0, _month_idx_1based - 1)
                if _month_idx_0based < len(_months):
                    _selected_db_topics = _months[_month_idx_0based].get('subtopics', [])
                else:
                    _selected_db_topics = _months[0].get('subtopics', [])

        topics_def = []
        if _selected_db_topics:
            for _db_topic in _selected_db_topics:
                _db_topic_str = str(_db_topic)
                _entry = None
                if _user_grade_int in ADAPTIVE_TOPICS_BY_GRADE:
                    _entry = next(
                        (t for t in ADAPTIVE_TOPICS_BY_GRADE[_user_grade_int]
                         if t.get('db_topic') == _db_topic_str),
                        None
                    )
                if _entry:
                    topics_def.append({
                        'key': _entry['key'],
                        'name_ru': _entry['name'],
                        'match_keys': [_entry['key'], _db_topic_str] + (_entry.get('aliases', []) or []),
                    })
                else:
                    topics_def.append({
                        'key': _db_topic_str,
                        'name_ru': _db_topic_str,
                        'match_keys': [_db_topic_str],
                    })
        elif _user_grade_int in ADAPTIVE_TOPICS_BY_GRADE:
            for t in ADAPTIVE_TOPICS_BY_GRADE[_user_grade_int]:
                match_keys = [t['key']]
                if t.get('db_topic'):
                    match_keys.append(t['db_topic'])
                match_keys.extend(t.get('aliases', []) or [])
                topics_def.append({
                    'key': t['key'],
                    'name_ru': t['name'],
                    'match_keys': match_keys,
                })
        else:
            for key, name_ru in _legacy_topic_meta:
                topics_def.append({
                    'key': key,
                    'name_ru': name_ru,
                    'match_keys': [key],
                })

        mastery_rows = TopicMastery.query.filter_by(user_id=current_user.id).all()
        mastery_by_topic = {row.topic: row for row in mastery_rows}

        for td in topics_def:
            row = None
            for mk in td['match_keys']:
                row = mastery_by_topic.get(mk)
                if row is not None:
                    break
            mastery_val = round(row.mastery, 3) if row is not None else 0.0
            mastery_list.append({
                'name': td['name_ru'],
                'value': mastery_val,
            })

        # Нормализуем mastery_val (0.0-1.0 -> 0-4) для radar chart
        for _m in mastery_list:
            _m['value'] = round(_m['value'] * 4, 1)

    # ── D4: Ensure radar ALWAYS has 5 canonical axes, even at zero ──
    # Applies regardless of PRIMARY or FALLBACK path.
    _canonical_names = set(_SECTION_NAMES_RU.values())
    _existing_names = {m['name'] for m in mastery_list}
    # Remove non-canonical entries (subtopic-level names from fallback)
    mastery_list = [m for m in mastery_list if m['name'] in _canonical_names]
    # Pad missing canonical sections with zero
    for _sec_slug, _sec_name in _SECTION_NAMES_RU.items():
        if _sec_name not in _existing_names:
            mastery_list.append({'name': _sec_name, 'value': 0.0})

    import json as _json_coach
    mastery_list_json = _json_coach.dumps(mastery_list, ensure_ascii=False)

    # ── Monthly cycle info (Screen 3) ──────────────────────────────────
    cycle_info = None
    cycle_themes = []
    cycle_measured_count = 0
    cycle_total = 0
    cycle_probe_url = '/prep/probe'
    cycle_cta_url = '/daily_tasks'
    cycle_cta_text = 'Перейти к задачам дня'

    try:
        from curator.monthly_cycle import get_cycle_info as _get_cycle_info
        from curator.monthly_cycle import build_or_get_cycle
        from daily_tasks.monthly_plan import subtopic_title
        from services.theme_registry import section_of_theme as _section_of
        from services.level_engine import get_level_by_theme as _get_lbt
        import json as _j

        user_grade_int = _user_grade_int  # keep as None if unknown

        ci = _get_cycle_info(current_user.id)
        # ── D2: Validate active cycle — rebuild if max-2 violated ──
        if ci.get('active') and ci.get('themes'):
            try:
                sec_counts = {}
                for tid in ci['themes']:
                    sec = _section_of(tid) or '?'
                    sec_counts[sec] = sec_counts.get(sec, 0) + 1
                if any(cnt > 2 for cnt in sec_counts.values()):
                    current_app.logger.info(
                        'coach: active cycle violates max-2 rule — forcing rebuild. '
                        'Counts: %s  Themes: %s', sec_counts, ci['themes']
                    )
                    build_or_get_cycle(current_user.id, _user_grade_int, force_new=True)
                    ci = _get_cycle_info(current_user.id)
            except Exception:
                pass

        # ── Auto-init cycle only when onboarding is COMPLETE and grade is KNOWN ──
        if not ci.get('active'):
            _cs_onb = _CS.query.filter_by(user_id=current_user.id).first()
            _onboarding_done = (
                _cs_onb is not None
                and bool(getattr(_cs_onb, 'onboarding_done', False))
            )
            if _onboarding_done and _user_grade_int:
                current_app.logger.info(
                    'coach: auto-initializing monthly_cycle for user=%s grade=%s',
                    current_user.id, _user_grade_int
                )
                _built = build_or_get_cycle(current_user.id, _user_grade_int)
                ci = _get_cycle_info(current_user.id)
        if ci.get('active'):
            cycle_info = ci
            cycle_total = len(ci.get('themes', []))
            done_themes = ci.get('done_themes', [])
            cycle_measured_count = len(done_themes)
            current_theme_id = ci.get('current_theme')

            # Build theme list with names, sections (RU), and states
            lbt = _get_lbt(current_user.id)
            for tid in ci.get('themes', []):
                t_name = subtopic_title(tid)
                t_section_raw = _section_of(tid) or ''
                t_section = _SECTION_NAMES_RU.get(t_section_raw, t_section_raw)
                if tid in lbt:
                    mu = lbt[tid].get('mu')
                    state = f'замерена: {mu:.1f}' if mu is not None else 'замерена'
                elif tid == current_theme_id and tid not in done_themes:
                    state = 'сегодняшняя'
                else:
                    state = 'впереди'
                cycle_themes.append({
                    'id': tid,
                    'name': t_name,
                    'section': t_section,
                    'state': state,
                    'mu': lbt.get(tid, {}).get('mu') if tid in lbt else None,
                })

            # Determine CTA
            if ci.get('blocked') and not ci.get('finished'):
                cycle_cta_url = '/daily_tasks'
                cycle_cta_text = 'Перейти к задачам дня'
            elif ci.get('finished'):
                cycle_cta_url = '/daily_tasks'
                cycle_cta_text = 'Перейти к задачам дня'
            else:
                cycle_cta_url = '/daily_tasks'
                cycle_cta_text = 'Перейти к задачам дня'
    except Exception:
        pass

    # ── Subtopics below radar (Screen 4): measured themes sorted by mu ascending ──
    measured_subtopics_list = []
    try:
        from services.level_engine import get_level_by_theme as _get_lbt2
        from daily_tasks.monthly_plan import subtopic_title as _st
        from services.theme_registry import section_of_theme as _sec_of
        lbt = _get_lbt2(current_user.id)
        if lbt and _user_grade_int:
            grade_themes = []
            try:
                from services.theme_registry import themes_of_grade
                grade_themes = themes_of_grade(_user_grade_int)
            except Exception:
                pass
            for tid in lbt:
                mu_val = lbt[tid].get('mu')
                if mu_val is None:
                    continue
                if grade_themes and tid not in grade_themes:
                    continue
                sec_raw = _sec_of(tid) or ''
                measured_subtopics_list.append({
                    'id': tid,
                    'name': _st(tid),
                    'section': _SECTION_NAMES_RU.get(sec_raw, sec_raw),
                    'mu': float(mu_val),
                })
            measured_subtopics_list.sort(key=lambda x: x['mu'])
    except Exception:
        pass

    _grade_val = _user_grade_int if _user_grade_int else ''

    # ── Onboarding gate for template ──
    _onboarding_done = _is_onboarding_done(current_user.id)

    # ── Curator facts card (P10 V2): built from DB only, no external API ──
    curator_card = None
    curator_debt_breakdown = None
    if _onboarding_done:
        try:
            from curator.messenger import get_student_facts, build_curator_message, get_curator_card
            curator_card = get_curator_card(current_user.id)
            if curator_card is None:
                # No triggers — still show neutral state card
                facts = get_student_facts(current_user.id)
                if facts:
                    curator_card = {
                        'message': None,
                        'facts': facts,
                        'neutral': True,
                    }
                    # Build debt breakdown for neutral card
                    if facts.get('debt_size', 0) > 0:
                        curator_debt_breakdown = {
                            'size': facts['debt_size'],
                            'days': facts.get('debt_days_count', 0),
                            'burns_tomorrow': facts.get('debt_burns_tomorrow', 0),
                        }
        except Exception as _cc_err:
            current_app.logger.warning('coach: curator_card failed: %s', _cc_err)

        # ── Build per-section radars (TASK 1 V4): one radar per canonical section ──
        section_radars = []
        if _user_grade_int:
            try:
                from services.theme_registry import themes_of_section, theme_title
                from services.level_engine import get_level_by_theme as _lbt_radar
                _lbt = _lbt_radar(current_user.id)

                _SECTION_ORDER = ['algebra', 'geometry', 'combinatorics', 'logic', 'number_theory']
                _SECTION_RU = {
                    'algebra': 'Алгебра',
                    'geometry': 'Геометрия',
                    'combinatorics': 'Комбинаторика',
                    'logic': 'Логика и методы',
                    'number_theory': 'Теория чисел',
                }

                for _sec in _SECTION_ORDER:
                    _theme_ids = themes_of_section(_user_grade_int, _sec)
                    _subtopics = []
                    for _tid in _theme_ids:
                        _name = theme_title(_tid)
                        _td = _lbt.get(_tid, {})
                        _mu = _td.get('mu')
                        _n = _td.get('n', 0)
                        if _mu is not None and _n > 0:
                            _pct = round((float(_mu) - 1.0) / 4.0 * 100.0, 1)
                            _has_data = True
                        else:
                            _pct = 0.0
                            _has_data = False
                        _subtopics.append({
                            'id': _tid,
                            'name': _name,
                            'pct': _pct,
                            'has_data': _has_data,
                        })
                    _data_count = sum(1 for s in _subtopics if s['has_data'])
                    section_radars.append({
                        'section_slug': _sec,
                        'section_name': _SECTION_RU.get(_sec, _sec),
                        'subtopics': _subtopics,
                        'data_count': _data_count,
                        'total_count': len(_subtopics),
                    })
            except Exception as _radar_err:
                current_app.logger.warning('coach: section_radars build failed: %s', _radar_err)

        import json as _json_coach
        section_radars_json = _json_coach.dumps(section_radars, ensure_ascii=False)

        daily_goal = learning_goal = topic_pair = None
        comparison_error = False
        if current_user.role == 'student':
            try:
                from services.daily_olympiad import daily_context
                daily_goal = daily_context(current_user.id)
            except Exception:
                current_app.logger.exception('coach: could not load daily goal')
            try:
                from services.curator_goals import personal_goal
                from services.daily_activity import topic_progress
                from services.daily_olympiad import user_cycle_grade
                learning_goal = personal_goal(current_user.id)
                topic_pair = topic_progress(current_user.id, user_cycle_grade(current_user.id))
            except Exception:
                current_app.logger.exception('coach: could not load topic comparison')
                comparison_error = True

        return render_template('prep/coach.html',
                               daily_goal=daily_goal, learning_goal=learning_goal,
                               topic_pair=topic_pair, comparison_error=comparison_error,
                               radar=ctx['radar'],
                               topic_names=ctx['topic_names'],
                               test_done=ctx['test_done'],
                               subtopics_to_test=ctx['subtopics_to_test'],
                               mastery_list=mastery_list,
                               mastery_list_json=mastery_list_json,
                               section_radars=section_radars,
                               section_radars_json=section_radars_json,
                               user_grade=_grade_val,
                               overall_level=overall_level,
                               level_label=level_label,
                               cycle_info=cycle_info,
                               cycle_themes=cycle_themes,
                               cycle_measured_count=cycle_measured_count,
                               cycle_total=cycle_total,
                               cycle_probe_url=cycle_probe_url,
                               cycle_cta_url=cycle_cta_url,
                               cycle_cta_text=cycle_cta_text,
                               measured_subtopics_list=measured_subtopics_list,
                               onboarding_done=_onboarding_done,
                               curator_card=curator_card,
                               curator_debt_breakdown=curator_debt_breakdown,
                               user_name=_t3_user_name)

    # Не пройден онбординг — редирект на /about
    return redirect('/about')


# ─── Morning probe (monthly cycle) ─────────────────────────────────────
@prep_bp.route('/probe')
@login_required
def morning_probe():
    # 2026-10-23: тест снова включён (ранее 2026-09-15 был временно отключён
    # и редиректил на задачи дня — получался цикл: задачи дня -> «Пройти тест» -> задачи дня).
    return _morning_probe_impl()


def _check_probe_step(task, answer, solution, photos=None):
    """На временном сбое сохраняем ввод и номер текущего задания."""
    try:
        if photos is None:
            correct, feedback = _evaluate_solution(task, answer, solution)
        else:
            correct, feedback = _evaluate_solution(task, answer, solution, photos)
        if feedback.get('retryable') or feedback.get('verdict') not in ('correct', 'partial', 'wrong'):
            if feedback.get('ocr_failed'):
                return None, (jsonify(error=feedback['message'], retryable=True, ocr_failed=True,
                                      ocr_text=feedback.get('ocr_text', '')), 400)
            return None, _probe_retry()
        return (correct, feedback), None
    except Exception:
        current_app.logger.exception("Probe check unavailable")
        return None, _probe_retry()


def _probe_retry():
    return jsonify(error="Проверка сейчас недоступна. Решение осталось в форме. Повтори отправку.",
                   retryable=True), 503


def _probe_failure():
    message = "Не удалось подобрать задачу для этой темы. Повтори попытку чуть позже или напиши в поддержку."
    if _wants_json():
        return jsonify(error=message, retryable=True), 503
    return render_template("prep/probe.html", error=message, retryable=True), 503


def _public_probe_result(result):
    # Разбор относится только к пройденному шагу. Следующее задание
    # попадает в ответ без эталона и чертежа к решению.
    task = result.get("task")
    if isinstance(task, dict):
        result = dict(result, task={k: v for k, v in task.items()
                                   if k not in ("correct_answer", "solution", "figure_svg")})
    return result


def _probe_task_is_current(task_id):
    from models_curator import CuratorState
    from services.theme_probe import _get_probe_state, _current_probe_task_id
    cs = CuratorState.query.filter_by(user_id=current_user.id).first()
    probe = _get_probe_state(cs) if cs else None
    if _current_probe_task_id(probe) != str(task_id):
        return False
    from curator.session_plan import scheduled_alternative
    if scheduled_alternative(current_user.id):
        return False
    from curator.monthly_cycle import get_cycle_info
    cycle = get_cycle_info(current_user.id)
    return cycle.get("blocked") and cycle.get("current_theme") == probe.get("theme_id")


def _probe_task_status():
    return jsonify(error="Задача уже сменилась. Обнови тест, чтобы продолжить.", reload_probe=True), 409


def _morning_probe_impl():
    """Страница теста подтемы (5 задач, лесенка)."""
    # 2026-11-01 (владелец): тест — функция Premium. Доступен пилотным
    # аккаунтам и пользователям с активной Premium-подпиской (включая
    # бесплатный пробный день на 24 часа). Бесплатных отправляем на
    # витрину тарифов. Раньше здесь был has_access(), но is_trial_active() —
    # заглушка «всегда True» (до подключения оплат), поэтому тест был
    # открыт вообще всем вошедшим.
    from services.pilot import can_take_theme_test
    if not can_take_theme_test(current_user):
        if _wants_json():
            return jsonify(
                error='Тест доступен в Premium. Начните с бесплатного пробного дня.',
                redirect='/subscribe',
            ), 403
        return redirect('/subscribe')
    from curator.monthly_cycle import get_cycle_info, build_or_get_cycle, advance_day
    from services.theme_probe import (
        has_active_probe, get_active_probe_theme, start_probe,
        record_answer as probe_record_answer, resolve_start_level,
    )
    from services.theme_registry import section_of_theme
    from daily_tasks.monthly_plan import subtopic_title
    from models_curator import CuratorState
    import json

    user_id = current_user.id

    # 1. Guard: onboarding must be complete and grade must be known
    onboarding_done = _is_onboarding_done(user_id)
    # Класс подготовки может отличаться от класса в профиле.
    from services.daily_olympiad import user_cycle_grade
    grade = user_cycle_grade(user_id)
    if not onboarding_done or not grade:
        if _wants_json():
            return jsonify(redirect='/intake', message='Сначала пройди анкету.')
        return redirect('/intake')

    # A bookmarked diagnostic must not use a practice turn on a rest day.
    from curator.session_plan import scheduled_alternative
    alternative = scheduled_alternative(user_id)
    if alternative:
        if _wants_json():
            return jsonify(redirect='/daily_tasks/', status=alternative,
                           message='Открой расписание на сегодня.')
        return redirect('/daily_tasks/')

    # 2. Ensure monthly cycle exists
    cycle = get_cycle_info(user_id)
    if not cycle.get('active'):
        # No active cycle -> build one
        cycle_info = build_or_get_cycle(user_id, grade)
        cycle = get_cycle_info(user_id)

    if cycle.get('finished'):
        # Cycle finished -> redirect to daily tasks
        if _wants_json():
            return jsonify(redirect='/daily_tasks', message='Цикл завершён. Переходи к задачам дня.')
        return redirect('/daily_tasks')

    current_theme = cycle.get('current_theme')
    if not current_theme:
        if _wants_json():
            return jsonify(redirect='/daily_tasks', message='Нет активной подтемы.')
        return redirect('/daily_tasks')

    theme_title = subtopic_title(current_theme)
    _section_slug = section_of_theme(current_theme) or ''
    # Русское название раздела для шапки среза (иначе показывается сырой slug).
    section = {
        'algebra': 'Алгебра',
        'geometry': 'Геометрия',
        'combinatorics': 'Комбинаторика',
        'logic': 'Логика и методы',
        'number_theory': 'Теория чисел',
    }.get(_section_slug, _section_slug)

    # 2. Check for existing active probe
    probe_active = has_active_probe(user_id)
    probe_theme = get_active_probe_theme(user_id)

    # Сброс устаревшего среза: если активный срез относится к ДРУГОЙ подтеме
    # (например, к прошлому дню цикла), отменяем его и начинаем заново.
    if probe_active and probe_theme and probe_theme != current_theme:
        from services.theme_probe import cancel_probe
        cancel_probe(user_id)
        probe_active = False
        probe_theme = None

    if not probe_active and cycle.get('blocked'):
        # Need to start the probe
        result = start_probe(user_id, current_theme, grade)
        if result.get('error'):
            return _probe_failure()

    # 3. Get current probe state
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        if _wants_json():
            return jsonify(redirect='/prep/coach', message='Нет состояния.')
        return redirect('/prep/coach')

    from services.theme_probe import _get_probe_state
    probe = _get_probe_state(cs)

    # ── Срез для текущей темы уже завершён? Показываем итог, а НЕ новый круг ──
    # Если тема уже в done_themes (т.е. advance_day был вызван при завершении
    # среза), а активного probe нет и задачи дня разблокированы — значит срез
    # только что закончился. Рендерим итоговую карточку, иначе после 5-й задачи
    # страница запускала бы срез заново с первой задачи.
    if not probe and not cycle.get('blocked'):
        total_tasks = 5
        done_themes = set(cycle.get('done_themes') or [])
        if current_theme in done_themes:
            final_mu = None
            previous_mu = None
            lbt = {}
            try:
                if cs.level_by_theme:
                    lbt = json.loads(cs.level_by_theme) if isinstance(cs.level_by_theme, str) else cs.level_by_theme
                    final_mu = lbt.get(current_theme, {}).get('mu')
            except (json.JSONDecodeError, TypeError):
                lbt = {}
            if final_mu is None:
                final_mu = 1
            final_mu = float(final_mu)
            if _wants_json():
                return jsonify({
                    'done': True,
                    'theme_id': current_theme,
                    'theme_title': theme_title,
                    'section': section,
                    'final_mu': final_mu,
                    'previous_mu': previous_mu,
                    'answers': [],
                    'total': total_tasks,
                })
            return render_template('prep/probe.html',
                                   done=True,
                                   theme_id=current_theme,
                                   theme_title=theme_title,
                                   section=section,
                                   final_mu=final_mu,
                                   previous_mu=previous_mu,
                                   answers=[],
                                   total=total_tasks)

    if not probe:
        # No probe started yet -> start it
        result = start_probe(user_id, current_theme, grade)
        if result.get('error'):
            return _probe_failure()
        probe = _get_probe_state(cs)

    if not probe:
        if _wants_json():
            return jsonify(redirect='/daily_tasks', message='Нет активного среза.')
        return redirect('/daily_tasks')

    # 4. Check if probe is done
    current_index = probe.get('current_index', 0)
    total_tasks = 5

    if current_index >= total_tasks:
        # Probe complete -> get final result
        from services.theme_probe import _finish_probe
        # Actually, probe is already finished. Clean up.
        # Get last answer data
        answers = probe.get('answers', [])
        final_mu = probe.get('current_level', 1)

        # Get previous measurement if any
        previous_mu = None
        lbt = {}
        try:
            if cs.level_by_theme:
                lbt_raw = cs.level_by_theme
                lbt = json.loads(lbt_raw) if isinstance(lbt_raw, str) else lbt_raw
                prev_data = lbt.get(current_theme, {})
                prev_mu_val = prev_data.get('mu')
                if prev_mu_val is not None:
                    previous_mu = float(prev_mu_val)
        except (json.JSONDecodeError, TypeError):
            pass

        # Advance cycle day
        try:
            advance_day(user_id)
        except Exception:
            pass

        if _wants_json():
            return jsonify({
                'done': True,
                'theme_id': current_theme,
                'theme_title': theme_title,
                'section': section,
                'final_mu': float(final_mu),
                'previous_mu': previous_mu,
                'answers': answers,
                'total': total_tasks,
            })

        return render_template('prep/probe.html',
                               done=True,
                               theme_id=current_theme,
                               theme_title=theme_title,
                               section=section,
                               final_mu=float(final_mu),
                               previous_mu=previous_mu,
                               answers=answers,
                               total=total_tasks)

    # 5. Get current task
    current_task = None
    task_level = probe.get('current_level', 1)
    seen_ids = probe.get('seen_task_ids', [])

    from services.theme_probe import _current_probe_task_id
    if current_index > 0 and _current_probe_task_id(probe) is not None:
        # Get the last seen task (the current one).
        # Negative pseudo-id → задача утреннего среза из FORMYLA_SREZ.jsonl;
        # положительный id → обычная AdaptiveTask.
        last_seen_id = seen_ids[-1]
        resolved = _resolve_probe_task(last_seen_id)
        if resolved is not None and int(last_seen_id) > 0:
            # LEGACY-GUARD: положительный id — задача AdaptiveTask, которая
            # могла попасть в срез старым кодом без фильтра темы (например,
            # геометрия внутри среза по комбинаторике). Чужую задачу
            # выбрасываем из seen — ниже сработает start_probe, который
            # подберёт новую задачу строго из банка среза.
            from services.theme_probe import (
                task_matches_theme as _tmt,
                _save_probe_state as _sps,
            )
            if not _tmt(getattr(resolved, 'topic', '') or '', current_theme):
                current_app.logger.warning(
                    'prep/probe: off-theme AdaptiveTask #%s (topic=%r) for '
                    'theme=%s — dropping from probe state',
                    last_seen_id, getattr(resolved, 'topic', None),
                    current_theme,
                )
                probe['seen_task_ids'] = list(seen_ids[:-1])
                _sps(cs, probe)
                db.session.commit()
                resolved = None
                current_task = None
        if resolved is not None:
            current_task = {
                'id': resolved.id,
                'task_text': resolved.task_text,
                'difficulty_level': getattr(resolved, 'difficulty_level', 1) or 1,
                'topic': getattr(resolved, 'topic', '') or '',
                'task_uid': getattr(resolved, 'task_uid', '') or '',
                'figure_svg': getattr(resolved, 'figure_svg', None),
                'has_aux': bool(getattr(resolved, 'has_aux', False)),
            }

    if current_task is None:
        # No task yet — start probe
        result = start_probe(user_id, current_theme, grade)
        if result.get('task'):
            current_task = result['task']
            task_level = result.get('current_level', 1)
        elif result.get('error'):
            return _probe_failure()

    if current_task is None:
        return _probe_failure()

    # Нормализуем LaTeX условия задачи для корректного отображения KaTeX:
    # степени x^2, Unicode-², \sqrt и т.п. оборачиваем в \(...\).
    if isinstance(current_task, dict) and current_task.get('task_text'):
        current_task['task_text'] = _normalize_latex(current_task['task_text'])

    if _wants_json():
        return jsonify({
            'done': False,
            'theme_id': current_theme,
            'theme_title': theme_title,
            'section': section,
            'current_index': current_index,
            'total': total_tasks,
            'current_level': task_level,
            'task': _public_probe_result({'task': current_task})['task'],
        })

    return render_template('prep/probe.html',
                           done=False,
                           theme_id=current_theme,
                           theme_title=theme_title,
                           section=section,
                           current_index=current_index,
                           total=total_tasks,
                           current_level=task_level,
                           task=current_task)


@prep_bp.route('/probe/submit', methods=['POST'])
@login_required
def probe_submit():
    """Submit an answer for the morning probe. AI evaluates correctness."""
    try:
        return _probe_submit_impl()
    except Exception as e:
        current_app.logger.exception('probe_submit failed: %s', e)
        return jsonify(error='Внутренняя ошибка проверки. Попробуй ещё раз.'), 500


def _probe_submit_impl():
    # 2026-11-01 (владелец): тест — Premium (пилот или активная подписка,
    # включая бесплатный пробный день). Бесплатным — отказ.
    from services.pilot import can_take_theme_test
    if not can_take_theme_test(current_user):
        return jsonify(
            error='Тест доступен в Premium. Начните с бесплатного пробного дня.',
            redirect='/subscribe',
        ), 403
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id')
    user_answer = (data.get('answer') or '').strip()
    user_solution = (data.get('solution') or data.get('user_solution', '')).strip()

    if not task_id:
        return jsonify(error='task_id required'), 400
    if not user_answer and not user_solution:
        return jsonify(error='Введи ответ или решение.'), 400

    from services.theme_probe import record_answer as probe_record_answer
    from models import AdaptiveTask as _PTask

    if not _probe_task_is_current(task_id):
        return _probe_task_status()
    # Evaluate via AI — the system decides correct/partial/wrong
    task = _resolve_probe_task(task_id)
    checked, error = _check_probe_step(task, user_answer, user_solution)
    if error is not None:
        return error
    is_correct, feedback = checked
    verdict = feedback["verdict"]

    result = probe_record_answer(
        current_user.id, int(task_id), verdict,
        user_solution or user_answer
    )
    if result.get("error") in ("no_state", "no_active_probe", "stale_probe_task"):
        return _probe_task_status()
    if result.get("error") == "probe_finish_failed":
        return jsonify(error="Не удалось сохранить результат. Повтори отправку пятого ответа."), 503
    result = _public_probe_result(result)

    # «Банк неточностей»: ставим решение в очередь на скрининг (фоновый анализ).
    try:
        from services.insight_queue import enqueue_screen
        _t_text = getattr(task, 'task_text', None) or (task.get('text') if isinstance(task, dict) else '') or ''
        _t_answer = getattr(task, 'correct_answer', None) or (task.get('answer') if isinstance(task, dict) else '') or ''
        _t_solution = getattr(task, 'solution', None) or (task.get('solution') if isinstance(task, dict) else '') or ''
        _t_topic = getattr(task, 'topic', None) or (task.get('theme') if isinstance(task, dict) else '') or ''
        _t_level = getattr(task, 'difficulty_level', None) or (task.get('level') if isinstance(task, dict) else None)
        enqueue_screen(
            user_id=current_user.id,
            task_text=_t_text,
            correct_answer=_t_answer,
            solution_ref=_t_solution,
            user_solution=user_solution or user_answer,
            topic=_t_topic,
            difficulty_level=_t_level,
            source="srez",
            source_task_id=int(task_id),
        )
    except Exception:
        pass  # анализ неточностей никогда не должен ронять основной поток

    # CH8: include aux figure path if available after answer
    if task and task.has_aux:
        result['has_aux'] = True
        result['aux_svg_path'] = task.aux_svg_path
        result['aux_reason'] = task.aux_reason
    else:
        result['has_aux'] = False

    # Include AI feedback in the response
    result['ai_feedback'] = {
        'verdict': verdict,
        'message': feedback.get('message', ''),
        'hint': feedback.get('hint', ''),
        'solution': feedback.get('solution', ''),
        'correct_answer': feedback.get('correct_answer', ''),
        'checking_model': feedback.get('checking_model', ''),
    }
    if feedback.get('ai_checked'):
        result['ai_checked'] = True

    return jsonify(result)


# ─── D9: Submit answer with required solution ────────────────────────────

@prep_bp.route('/api/prep/answer', methods=['POST'])
@prep_bp.route('/answer', methods=['POST'])
@login_required
def prep_answer():
    """Submit an answer for the morning probe WITH required solution method.

    Обёрнут в try/except: любой внутренний сбой возвращает JSON (не HTML 500),
    чтобы фронт не падал с «Unexpected token '<'».
    """
    try:
        return _prep_answer_impl()
    except Exception as e:
        current_app.logger.exception('prep_answer failed: %s', e)
        return jsonify(error='Внутренняя ошибка проверки. Попробуй ещё раз.'), 500


def _prep_answer_impl():
    """Submit an answer for the morning probe WITH required solution method.

    Expects JSON:
      - task_id: int
      - answer: str (short answer)
      - solution_method: 'text' or 'photo'
      - solution_text: str (min 30 chars, if method=text)
      - solution_photo: file upload (if method=photo, jpg/png/heic, max 12MB)

    Returns 400 with clear text if solution is missing.
    """
    data = request.get_json(silent=True) or {}
    # For multipart (photo upload), also read from request.form
    if request.form:
        data = {**data, **request.form.to_dict()}
    task_id = data.get('task_id')
    user_answer = (data.get('answer') or '').strip()
    solution_method = (data.get('solution_method') or '').strip().lower()
    solution_text = (data.get('solution_text') or '').strip()

    if not task_id:
        return jsonify(error='task_id обязателен'), 400

    # Validate solution method presence
    if solution_method not in ('text', 'photo'):
        return jsonify(error='Выберите способ решения: текстом или фотографией. Блок «Как решал» обязателен.'), 400

    # Уровень задачи (для уровня 1 не требуем минимум 30 символов решения).
    _task_level = None
    try:
        _probe_task = _resolve_probe_task(task_id)
        if _probe_task is not None:
            _task_level = getattr(_probe_task, 'difficulty_level', None)
            if _task_level is None and isinstance(_probe_task, dict):
                _task_level = _probe_task.get('level')
            try:
                _task_level = int(_task_level) if _task_level is not None else None
            except (TypeError, ValueError):
                _task_level = None
    except Exception:
        _task_level = None

    if solution_method == 'text':
        if _task_level == 1 and not solution_text:
            return jsonify(error="Опиши ход решения. Можно коротко."), 400
        if _task_level is None or _task_level >= 2:
            if len(solution_text) < 30:
                return jsonify(error='Текстовое решение должно содержать минимум 30 символов. Опишите ход решения подробнее.'), 400
    elif solution_method == 'photo':
        if 'solution_photo' not in request.files:
            return jsonify(error='Прикрепите фотографию решения (jpg, png, heic).'), 400
        photo_file = request.files['solution_photo']
        if not photo_file or not photo_file.filename:
            return jsonify(error='Файл фотографии пуст.'), 400
        if not _probe_task_is_current(task_id):
            return _probe_task_status()
        photo_bytes = photo_file.read()
        content_type = photo_file.content_type or 'application/octet-stream'

        from services.photo_upload import prepare_photo, PhotoError
        try:
            photo_bytes, content_type = prepare_photo(
                photo_bytes, content_type, photo_file.filename or '',
            )
        except PhotoError as pe:
            return jsonify(error=pe.message), pe.status

    # ── Фото для единого OCR-pipeline (base64 без data: префикса) ──
    images_b64 = []
    if solution_method == 'photo':
        try:
            import base64 as _b64
            images_b64 = [_b64.b64encode(photo_bytes).decode("utf-8")]
        except Exception:
            return _probe_retry()

    if solution_method == 'text' and not _probe_task_is_current(task_id):
        return _probe_task_status()
    # Evaluate via AI
    from services.theme_probe import record_answer as probe_record_answer
    from models import AdaptiveTask as _PTask

    task = _resolve_probe_task(task_id)
    if not task:
        return jsonify(error='Задача не найдена'), 404

    checked, error = _check_probe_step(task, user_answer, solution_text, images_b64)
    if error is not None:
        return error
    is_correct, feedback = checked
    verdict = feedback["verdict"]
    if solution_method == 'photo':
        # Store photo in the same unified storage used by TaskSolution.
        from services.storage import upload_photo, StorageError
        try:
            file_path_rel, _ = upload_photo(photo_bytes, current_user.id, content_type)
        except StorageError as se:
            return jsonify(error=str(se)), 500
        file_size = len(photo_bytes)
    else:
        file_path_rel = None
        file_size = None

    # Чертёж к задаче — отдаём вместе с разбором, чтобы показать его
    # ПОСЛЕ отправки решения (в блоке решения), а не в условии.
    _task_figure_svg = None
    try:
        _task_figure_svg = getattr(task, 'figure_svg', None)
        if not _task_figure_svg:
            _uid = getattr(task, 'task_uid', None)
            if _uid:
                from services.srez_bank import load_figure_svg
                _task_figure_svg = load_figure_svg(str(_uid))
    except Exception:
        _task_figure_svg = None

    result = probe_record_answer(
        current_user.id, int(task_id), verdict,
        solution_text or user_answer
    )
    if result.get("error") in ("no_state", "no_active_probe", "stale_probe_task"):
        return _probe_task_status()
    if result.get("error") == "probe_finish_failed":
        return jsonify(error="Не удалось сохранить результат. Повтори отправку пятого ответа."), 503
    result = _public_probe_result(result)

    # Save SolutionAttempt
    # ВАЖНО: для задач среза task_id — отрицательный pseudo-id, которого нет
    # в adaptive_tasks. FK на Postgres ронял весь запрос (500 → фронт показывал
    # «Неверно» без разбора). Сбой записи попытки не должен ломать ответ.
    attempt = None
    try:
        attempt = SolutionAttempt(
            user_id=current_user.id,
            task_id=int(task_id),
            probe_id=result.get('probe_id'),
            attempt_type=solution_method,
            solution_text=solution_text if solution_method == 'text' else None,
            file_path=file_path_rel if solution_method == 'photo' else None,
            file_size=file_size if solution_method == 'photo' else None,
        )
        db.session.add(attempt)
        db.session.commit()
    except Exception as _e_attempt:
        db.session.rollback()
        attempt = None
        current_app.logger.warning('SolutionAttempt save skipped: %s', _e_attempt)

    # «Банк неточностей»: ставим решение в очередь на скрининг (фоновый анализ).
    try:
        from services.insight_queue import enqueue_screen
        _task_text = getattr(task, 'task_text', None) or (task.get('text') if isinstance(task, dict) else '') or ''
        _task_answer = getattr(task, 'correct_answer', None) or (task.get('answer') if isinstance(task, dict) else '') or ''
        _task_solution = getattr(task, 'solution', None) or (task.get('solution') if isinstance(task, dict) else '') or ''
        _task_topic = getattr(task, 'topic', None) or (task.get('theme') if isinstance(task, dict) else '') or ''
        _task_level = getattr(task, 'difficulty_level', None) or (task.get('level') if isinstance(task, dict) else None)
        enqueue_screen(
            user_id=current_user.id,
            task_text=_task_text,
            correct_answer=_task_answer,
            solution_ref=_task_solution,
            user_solution=solution_text or user_answer,
            topic=_task_topic,
            difficulty_level=_task_level,
            source="srez",
            source_task_id=(attempt.id if attempt is not None else None),
            source_attempt_id=(attempt.id if attempt is not None else None),
        )
    except Exception:
        pass  # анализ неточностей никогда не должен ронять основной поток

    # CH10: Kimi review
    kimi_result = None
    try:
        if attempt is not None:
            from services.kimi_review import review_solution as _kimi_review
            kimi_result = _kimi_review(attempt_id=attempt.id, surface='probe')
    except Exception:
        pass  # Kimi failure must never block the main flow

    # Эталонные ответ/решение задачи — всегда подставляем как fallback, чтобы
    # после ответа ученик видел ПОЛНЫЙ разбор (правильный ответ + решение),
    # даже если AI-проверка недоступна (feedback пустой) или srez-задача
    # без эталонного решения.
    def _norm_str(val):
        if isinstance(val, list):
            return "\n".join(str(x) for x in val if x is not None).strip()
        return str(val or '').strip()

    _ref_answer = _norm_str(feedback.get('correct_answer'))
    _ref_solution = _norm_str(feedback.get('solution'))
    if not _ref_answer:
        _ref_answer = _norm_str(getattr(task, 'correct_answer', None))
    if not _ref_solution:
        _ref_solution = _norm_str(getattr(task, 'solution', None))
        if not _ref_solution and isinstance(task, dict):
            _ref_solution = _norm_str(task.get('solution'))

    result['ai_feedback'] = {
        'verdict': verdict,
        'message': feedback.get('message', ''),
        'hint': feedback.get('hint', ''),
        'solution': _ref_solution,
        'correct_answer': _ref_answer,
        'checking_model': feedback.get('checking_model', ''),
    }
    # Чертёж показываем только в разборе (после ответа ученика)
    result['figure_svg'] = _task_figure_svg
    if feedback.get('ai_checked'):
        result['ai_checked'] = True

    # CH10: attach Kimi review to response
    if kimi_result:
        result['kimi_review'] = {
            'label': kimi_result.get('label'),
            'raw_response': kimi_result.get('raw_response', ''),
        }

    return jsonify(result)


# ─── Приветствие / определение сценария (C4 + C7) ─────────────────────────

@prep_bp.route('/coach/greeting')
@login_required
def coach_greeting():
    """JSON-приветствие: 6+4 сценариев по состоянию пользователя.

    Основные сценарии (C7):
      1. need_grade            — класс не выбран
      2. onboarding_test       — класс есть, но профиль пуст (0 измеренных тем)
      3. daily_test            — нет квеста сегодня, профиль есть (предложить тест по подтеме)
      4. daily_tasks_ready     — квест сегодня есть, но не завершён
      5. day_summary           — квест сегодня завершён
      6. recommend_olympiad    — флаг, добавляется к day_summary/daily_test при слабых темах

    Сценарии monthly prep cycle (C8–C11), проверяются перед daily_test:
      7. prep_morning_test     — тестовый день (1-7), тест не пройден
      8. prep_test_taken       — тестовый день, тест уже пройден
      9. prep_tasks_ready      — тренировочный день (8-30), задачи готовы
     10. prep_task_day         — тренировочный день, задачи ещё не готовы
    """
    # ── T3: curator greets by name ─────────────────────────────────────
    user_name = display_name_from_email(
        getattr(current_user, 'email', '') or ''
    )
    name_greeting_fmt = (
        f'Привет, {user_name}!'
        if user_name and user_name != 'Игрок'
        else 'Привет!'
    )
    grade = _get_user_grade()

    # ── Query-param actions ───────────────────────────────────────────
    action = request.args.get('action')
    if action == 'onboarding_tasks':
        limit = request.args.get('limit', 21, type=int)
        tasks = get_onboarding_tasks(grade, limit=limit)
        return jsonify(tasks=tasks)

    if action == 'prep_test_tasks':
        """Вернуть 5 задач для утреннего теста в monthly prep cycle."""
        from curator.monthly_cycle import get_morning_test
        test_data = get_morning_test(current_user.id)
        if test_data.get('is_test_day'):
            return jsonify(
                tasks=test_data.get('tasks', []),
                subtopic=test_data.get('subtopic'),
                subtopic_title=test_data.get('subtopic_title'),
            )
        return jsonify(tasks=[], subtopic=None)

    if action == 'subtopic_test':
        """Вернуть 5 задач для теста по конкретной подтеме (daily_test)."""
        subtopic_key = request.args.get('subtopic_key', '')
        tasks = get_subtopic_test(grade, subtopic_key, count=5)
        return jsonify(tasks=tasks)

    if not grade:
        return jsonify(
            greeting=f'{name_greeting_fmt} Я твой ИИ-куратор FORMYLA.net. Для начала выбери свой класс, '
                     'чтобы я мог построить радар твоих подтем.',
            scenario='need_grade',
            recommended_olympiad=None,
            subtopics_to_test=[],
            cta_url='/profile',
            cta_text=' Выбрать класс',
        )

    # ── NEW (STEP 1): try next_action first ──
    # Returns a single, curator-chosen action. Fallback to legacy 16-branch
    # logic only if next_action raises an exception.
    try:
        from services.next_action import get_next_action
        na = get_next_action(current_user.id)

        greeting = f'{name_greeting_fmt}\n\n<strong>{na["title"]}</strong>\n\n{na["reason"]}'

        # Log next_action success for debugging defect 1
        current_app.logger.info(
            'coach_greeting: next_action succeeded '
            'kind=%s title=%r',
            na.get('kind'), na.get('title')
        )

        return jsonify(
            greeting=greeting,
            scenario='next_action',
            next_action=na,
            cta_url=na.get('url'),
            cta_text=na.get('cta_label'),
            recommended_olympiad=None,
            subtopics_to_test=[],
        )
    except Exception as _next_action_err:
        current_app.logger.warning(
            'coach_greeting: next_action failed (%s), '
            'falling back to legacy 16-branch logic',
            _next_action_err
        )

    # ── coach_greeting SAFETY NET: wrap main logic in try/except ─────
    try:
        profile = _curator_profile()
        ctx = _build_subtopic_ctx(profile)
        test_done = ctx['test_done']
        measured_count = profile.get('measured_topics_count', 0) if profile else 0

        # ── Сценарий 2a: онбординг уже запущен ──────────────────────────────
        existing_test = session.get('coach_test')
        if existing_test and existing_test.get('active'):
            task_ids = existing_test.get('task_ids', [])
            idx = existing_test.get('current_index', 0)
            total = len(task_ids)
            greeting = (
                f' <strong>Диагностика уже запущена!</strong> '
                f'Ты на задаче {idx + 1} из {total}. '
                f'Просто напиши ответ в чат, чтобы продолжить.'
            )
            return jsonify(
                greeting=greeting,
                scenario='test_in_progress',
                recommended_olympiad=None,
                subtopics_to_test=[],
                cta_url=None,
                cta_text=None,
            )

        # ── Проверка анкеты (приоритетнее диагностики) ─────────────────────
        questionnaire_done = False
        questionnaire_level = None
        try:
            from services.questionnaire_storage import get_questionnaire_level
            q_level = get_questionnaire_level(current_user.id)
            if q_level is not None:
                questionnaire_done = True
                questionnaire_level = q_level
        except Exception:
            pass

        # ── Сценарий 2: онбординг ────────────────────────────────────────────
        if measured_count == 0:
            if questionnaire_done:
                # Анкета пройдена — уровень известен, предлагаем тест по темам
                level_labels = {1: ' Начальный', 2: ' Базовый', 3: ' Средний',
                                4: ' Продвинутый'}
                label = level_labels.get(questionnaire_level, ' Средний')
                return jsonify(
                    greeting=f' Анкета пройдена! Твой уровень: <strong>{label} (уровень {questionnaire_level}/4)</strong>.\n\n'
                             f'Теперь пройди адаптивный тест по темам — он настроен под твой уровень.',
                    scenario='open_url',
                    recommended_olympiad=None,
                    subtopics_to_test=[],
                    cta_url='/olympiad-test',
                    cta_text=' Пройти тест по темам',
                )
            else:
                # Анкета не пройдена — предлагаем пройти (не 21 задачу!)
                return jsonify(
                    greeting='Чтобы я мог оценить твой уровень и подобрать задачи, пройди короткий тест по темам! Это займёт 5-10 минут.',
                    scenario='open_url',
                    recommended_olympiad=None,
                    subtopics_to_test=[],
                    cta_url='/olympiad-test',
                    cta_text=' Пройти тест по темам',
                )

        # ── Проверка DailyQuest на сегодня ──────────────────────────────────
        today = date.today()
        daily_quest = DailyQuest.query.filter_by(
            user_id=current_user.id, date=today
        ).first()

        # ── Сценарий 4: задачи дня в процессе ──────────────────────────────
        if daily_quest and daily_quest.completed_at is None:
            remaining = daily_quest.total_count - daily_quest.completed_count
            greeting = (
                f' С возвращением! У тебя осталось **{remaining} из {daily_quest.total_count}** задач '
                f'на сегодня. Продолжай в том же духе! '
            )
            return jsonify(
                greeting=greeting,
                scenario='daily_tasks_ready',
                recommended_olympiad=None,
                subtopics_to_test=[],
                cta_url=None,
                cta_text=' Продолжить задачи дня',
            )

        # ── Сценарий 5: день завершён ──────────────────────────────────────
        if daily_quest and daily_quest.completed_at is not None:
            # Определяем слабые подтемы для рекомендации
            weak_keys = ctx['weak_keys']
            weak_names = ', '.join(ctx['topic_names'].get(k, k) for k in weak_keys[:3]) if weak_keys else ''
            day_result = f'{daily_quest.completed_count}/{daily_quest.total_count}'
            greeting = (
                f' Отлично! Ты завершил день — {day_result}. '
                f'Завтра будет новая подтема. Отдохни и набирайся сил!'
            )
            if weak_names:
                greeting += f'\n\nОбрати внимание на: **{weak_names}** — стоит подтянуть.'

            # Рекомендуем олимпиаду если есть слабые темы
            recommended = None
            try:
                recommended_slugs = recommend_olympiads_for(
                    grade, [t.get('topic_key') or t.get('topic', '') for t in (profile.get('weak_topics') or [])]
                )
                if recommended_slugs:
                    olymp = OlympiadPrep.query.filter_by(
                        slug=recommended_slugs[0], is_active=True
                    ).first()
                    if olymp:
                        recommended = {'slug': olymp.slug, 'name': olymp.name, 'short_name': olymp.short_name}
            except Exception:
                pass

            return jsonify(
                greeting=greeting,
                scenario='day_summary',
                recommended_olympiad=recommended,
                subtopics_to_test=ctx['subtopics_to_test'],
                cta_url='/prep/new' if recommended else None,
                cta_text=' Создать план подготовки' if recommended else None,
                day_result=day_result,
            )

        # ── Сценарий 3a: monthly prep cycle — тестовый день ──────────────────
        # Проверяем, есть ли у пользователя активный monthly prep plan
        try:
            _prep_info = None
            _has_prep = False
            # lazy import to avoid circular dependencies
            from curator.monthly_cycle import get_today_info as _get_prep_info
            _prep_info = _get_prep_info(current_user.id)
            if _prep_info and _prep_info.get("subtopic"):
                _has_prep = True
        except Exception:
            _prep_info = None
            _has_prep = False

        if _has_prep:
            _cycle_day = _prep_info.get("cycle_day", 0)
            _is_test_day = _prep_info.get("is_test_day", False)
            _tested = _prep_info.get("tested", False)
            _has_tasks = _prep_info.get("has_tasks", False)
            _subtopic_title = _prep_info.get("subtopic_title", _prep_info.get("subtopic", ""))
            _level = _prep_info.get("level", 2)
            _remaining_tests = max(0, 7 - len(_prep_info.get("tested_subtopics", [])))
            _cycle_progress = f"День {_cycle_day}/28"

            # Сценарий 3a.0: Месяц завершён — показать следующие подтемы
            _month_completed = _prep_info.get("month_completed", False)
            if _month_completed:
                _next_subs = _prep_info.get("next_month_subtopics", [])
                try:
                    _next_names = ', '.join(
                        subtopic_title(s) for s in _next_subs[:7]
                    ) if _next_subs else 'следующие подтемы'
                except Exception:
                    _next_names = 'следующие подтемы'
                greeting = (
                    f' <strong>Прошёл месяц!</strong> Поздравляю с завершением '
                    f'очередного этапа подготовки!\n\n'
                    f'Вот твои следующие подтемы, над которыми будем работать:\n'
                    f'<strong>{_next_names}</strong>\n\n'
                    f'Готов начать новый месяц? '
                )
                return jsonify(
                    greeting=greeting,
                    scenario='prep_month_complete',
                    recommended_olympiad=None,
                    prep_info={
                        'cycle_day': _cycle_day,
                        'month_completed': True,
                        'next_month_subtopics': _next_subs,
                        'subtopic': _prep_info.get('subtopic'),
                    },
                    cta_url='/coach',
                    cta_text=' Начать новый месяц',
                )

            if False and _is_test_day and not _tested:  # 2026-09-15: срез временно отключён
                # Сценарий 3a.1: Утренний тест — "7 дней чтобы пройти 7 тестов"
                greeting = (
                    f' Доброе утро! У тебя **7 дней, чтобы пройти 7 тестов** — '
                    f'по одному на каждую подтему.\n\n'
                    f'Сегодня **тестовый день** ({_cycle_progress}).\n\n'
                    f'Тема дня: **«{_subtopic_title}»**.\n'
                    f'Пройди тест из 5 задач — это займёт 5–10 минут. '
                    f'По результатам я подберу задачи дня под твой уровень.\n\n'
                    f'Осталось пройти тестов: **{_remaining_tests}**. '
                )
                return jsonify(
                    greeting=greeting,
                    scenario='prep_morning_test',
                    recommended_olympiad=None,
                    prep_info={
                        'cycle_day': _cycle_day,
                        'subtopic': _prep_info.get('subtopic'),
                        'subtopic_title': _subtopic_title,
                        'is_test_day': True,
                        'tested': False,
                        'remaining_tests': _remaining_tests,
                        'level': _level,
                    },
                    cta_url='/coach',
                    cta_text=' Начать тест',
                )

            elif False and _is_test_day and _tested:  # 2026-09-15: срез временно отключён
                # Сценарий 3a.2: Тест пройден, ждём задачи
                greeting = (
                    f'[OK] Отлично! Ты уже прошёл тест по теме **«{_subtopic_title}»** сегодня.\n\n'
    f'Задачи дня уже готовятся под твой уровень (сложность {_level}/4). '
                    f'Они придут вечером — проверь уведомления!\n\n'
                    f'{_cycle_progress}. Осталось тестов: **{_remaining_tests}** из 7. '
                )
                return jsonify(
                    greeting=greeting,
                    scenario='prep_test_taken',
                    recommended_olympiad=None,
                    prep_info={
                        'cycle_day': _cycle_day,
                        'subtopic': _prep_info.get('subtopic'),
                        'subtopic_title': _subtopic_title,
                        'is_test_day': True,
                        'tested': True,
                        'remaining_tests': _remaining_tests,
                        'level': _level,
                    },
                    cta_url='/daily_tasks',
                    cta_text=' Перейти к задачам дня' if _has_tasks else None,
                )

            elif not _is_test_day:
                if _has_tasks:
                    # Сценарий 3a.3: Task-only день, задачи уже готовы
                    greeting = (
                        f' Сегодня **тренировочный день** ({_cycle_progress}).\n\n'
                        f'Тема: **«{_subtopic_title}»**.\n'
                        f'Задачи дня уже готовы — продолжай тренироваться! \n\n'
                        f'Уровень сложности: {_level}/4.'
                    )
                    return jsonify(
                        greeting=greeting,
                        scenario='prep_tasks_ready',
                        recommended_olympiad=None,
                        prep_info={
                            'cycle_day': _cycle_day,
                            'subtopic': _prep_info.get('subtopic'),
                            'subtopic_title': _subtopic_title,
                            'is_test_day': False,
                            'has_tasks': True,
                            'level': _level,
                        },
                        cta_url='/daily_tasks',
                        cta_text=' Перейти к задачам дня',
                    )
                else:
                    # Сценарий 3a.4: Task-only день, задачи ещё не готовы
                    greeting = (
                        f' Доброе утро! Сегодня **тренировочный день** ({_cycle_progress}).\n\n'
                        f'Тема недели: **«{_subtopic_title}»**.\n'
                        f'Задачи придут вечером — настроим их под твой уровень ({_level}/4).\n\n'
                        f'А пока можешь повторить теорию или решить несколько задач для разминки! '
                    )
                    return jsonify(
                        greeting=greeting,
                        scenario='prep_task_day',
                        recommended_olympiad=None,
                        prep_info={
                            'cycle_day': _cycle_day,
                            'subtopic': _prep_info.get('subtopic'),
                            'subtopic_title': _subtopic_title,
                            'is_test_day': False,
                            'has_tasks': False,
                            'level': _level,
                        },
                        cta_url=None,
                        cta_text=' Повторить теорию',
                    )

        # ── Сценарий 3b: daily_test — предложить тест по приоритетной подтеме ─
        # Нет квеста сегодня, но профиль есть
        priority_subtopic = None
        if ctx.get('subtopics_to_test'):
            priority_subtopic = ctx['subtopics_to_test'][0]
        elif ctx['weak_keys']:
            priority_subtopic = {'key': ctx['weak_keys'][0], 'name': ctx['topic_names'].get(ctx['weak_keys'][0], ctx['weak_keys'][0])}

        subtopic_name = priority_subtopic['name'] if priority_subtopic else 'математике'
        greeting = (
            f'{name_greeting_fmt} Ты в {grade}-м классе. Готов позаниматься? '
            f'Предлагаю начать с темы **«{subtopic_name}»** — '
            f'реши несколько задач, и я подберу задачи дня под твой уровень.'
        )

        return jsonify(
            greeting=greeting,
            scenario='daily_test',
            recommended_olympiad=None,
            subtopics_to_test=ctx['subtopics_to_test'],
            priority_subtopic=priority_subtopic,
            cta_url=None,
            cta_text=' Пройти тест по теме',
        )
    except Exception as _greeting_err:
        current_app.logger.exception('coach_greeting safety net caught error')
        return jsonify(
            greeting=f'{name_greeting_fmt} Я твой ИИ-куратор FORMYLA.net. Задай мне вопрос!',
            scenario='fallback',
            recommended_olympiad=None,
            subtopics_to_test=[],
            cta_url=None,
            cta_text=None,
        )

# ─── Онбординг: inline-тест в чате ────────────────────────────────────────


@prep_bp.route('/coach/test/start', methods=['POST'])
@login_required
def coach_test_start():
    """Редирект: старая диагностика (21 задача) -> /intake."""
    return jsonify(
        reply=' Диагностика заменена на новую анкету входа!',
        redirect_url='/intake',
    )


# ─── Онбординг: сохранить результаты (C4) ─────────────────────────────────


@prep_bp.route('/coach/onboarding/submit', methods=['POST'])
@login_required
def coach_onboarding_submit():
    """Сохранить результаты онбординг-теста (первые задачи пользователя).

    Ожидает JSON: {'results': {task_id: score, ...}, 'solutions': {task_id: solution_text, ...}}
    где score = 0 (неверно) или 1 (верно) или 2 (частично).

    Если переданы solutions — использует AI-проверку через _evaluate_solution
    для каждого ответа, вместо простого счёта.

    Создаёт AdaptiveTestResult для каждой темы, пересчитывает профиль.
    Возвращает профиль + слабые темы + рекомендуемую олимпиаду.
    """
    data = request.get_json(silent=True) or {}
    results = data.get('results')
    solutions = data.get('solutions') or {}
    if not results or not isinstance(results, dict):
        return jsonify(error='Передайте results: {task_id: score, ...}'), 400

    grade = _get_user_grade()
    if not grade:
        return jsonify(error='Сначала выберите класс'), 400

    try:
        # Группируем результаты по topic
        topic_results = {}
        task_ids = [int(k) for k in results.keys()]
        tasks_map = {t.id: t for t in AdaptiveTask.query.filter(AdaptiveTask.id.in_(task_ids)).all()}

        # Если есть решения — используем AI-проверку
        use_ai_check = bool(solutions)

        for task_id_str, score in results.items():
            try:
                task_id = int(task_id_str)
                task = tasks_map.get(task_id)
                if not task:
                    continue
                topic = task.topic or 'unknown'
                if topic not in topic_results:
                    topic_results[topic] = {'correct': 0, 'total': 0, 'final_level': 0}
                topic_results[topic]['total'] += 1

                if use_ai_check and task_id_str in solutions:
                    # AI-проверка решения
                    user_solution = solutions.get(task_id_str, '')
                    is_correct, feedback = _evaluate_solution(task, '', user_solution)
                    score_val = 2 if is_correct else (1 if feedback.get('score') == 1 else 0)
                else:
                    try:
                        score_val = int(score)
                    except (ValueError, TypeError):
                        score_val = 0

                if score_val >= 1:
                    topic_results[topic]['correct'] += 1
                topic_results[topic]['final_level'] = max(1, min(4, int(
                    topic_results[topic]['correct'] / max(1, topic_results[topic]['total']) * 4
                )))
            except (ValueError, TypeError):
                continue

        # Сохраняем результаты
        now = datetime.utcnow()
        for topic, tr in topic_results.items():
            result = AdaptiveTestResult(
                user_id=current_user.id,
                topic=topic,
                class_level=grade,
                final_level=tr['final_level'],
                tasks_correct=tr['correct'],
                tasks_total=tr['total'],
                started_at=now,
                completed_at=now,
            )
            db.session.add(result)
        db.session.commit()

        # Перестраиваем профиль
        profile = build_profile(current_user.id)
        ctx = _build_subtopic_ctx(profile)
        weak_keys = ctx['weak_keys']
        weak_names = [ctx['topic_names'].get(k, k) for k in weak_keys]

        # Определяем общий уровень (средний по всем темам)
        all_levels = [tr['final_level'] for tr in topic_results.values()]
        overall_level = round(sum(all_levels) / max(len(all_levels), 1))

        # Рекомендуем олимпиаду
        recommended = None
        try:
            recommended_slugs = recommend_olympiads_for(
                grade, [t.get('topic_key') or t.get('topic', '') for t in (profile.get('weak_topics') or [])]
            )
            if recommended_slugs:
                olymp = OlympiadPrep.query.filter_by(
                    slug=recommended_slugs[0], is_active=True
                ).first()
                if olymp:
                    recommended = {'slug': olymp.slug, 'name': olymp.name, 'short_name': olymp.short_name}
        except Exception:
            pass

        return jsonify(
            status='ok',
            measured_count=profile.get('measured_topics_count', 0),
            weak_topics=weak_names,
            recommended_olympiad=recommended,
            overall_level=overall_level,
            topic_results={t: tr['final_level'] for t, tr in topic_results.items()},
        )
    except Exception:
        db.session.rollback()
        current_app.logger.exception('coach_onboarding_submit failed')
        return jsonify(error='Ошибка при сохранении результатов'), 500


# ─── Daily test: сохранить результат теста по подтеме (C4) ────────────────

@prep_bp.route('/coach/daily/submit', methods=['POST'])
@login_required
def coach_daily_submit():
    """Сохранить результат теста по подтеме дня.

    Ожидает JSON: {'subtopic_key': str, 'results': {task_id: score, ...}}

    Вычисляет уровень ученика по подтеме, создаёт DailyQuest с задачами
    на уровне [level-1, level+1] (окно ±1, clamped 1..4).
    Возвращает: tasks (первые 5 из квеста), level, subtopic_key.
    """
    data = request.get_json(silent=True) or {}
    subtopic_key = (data.get('subtopic_key') or '').strip()
    results = data.get('results')
    if not subtopic_key or not results or not isinstance(results, dict):
        return jsonify(error='Передайте subtopic_key и results: {task_id: score, ...}'), 400

    grade = _get_user_grade()
    if not grade:
        return jsonify(error='Сначала выберите класс'), 400

    try:
        # Оценка правильных ответов
        correct = 0
        total = 0
        for task_id_str, score in results.items():
            try:
                total += 1
                if int(score) >= 1:
                    correct += 1
            except (ValueError, TypeError):
                continue

        # Определение уровня: используем score_to_target_level
        from daily_tasks.profile import CALIBRATION_START_LEVEL
        level = score_to_target_level(correct, total, final_level=CALIBRATION_START_LEVEL)
        level = max(1, min(4, level or CALIBRATION_START_LEVEL))

        # Окно ±1 для задач дня
        min_level = max(1, level - 1)
        max_level = min(4, level + 1)

        # Получаем db_topic для подтемы
        db_topic = get_db_topic(grade, subtopic_key)
        if db_topic:
            # Подбираем задачи из БД на уровне [level-1, level+1]
            quest_tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade, topic=db_topic)
                .filter(AdaptiveTask.difficulty_level.between(min_level, max_level))
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(10)
                .all()
            )
        else:
            quest_tasks = []

        # Fallback: если задач по теме нет — любые задачи класса на уровне level
        if len(quest_tasks) < 5:
            quest_tasks = (
                AdaptiveTask.query
                .filter_by(class_level=grade)
                .filter(AdaptiveTask.difficulty_level.between(min_level, max_level))
                .filter(db.or_(AdaptiveTask.is_flagged.is_(False), AdaptiveTask.is_flagged.is_(None)))
                .order_by(db.func.random())
                .limit(10)
                .all()
            )

        # Создаём DailyQuest
        import json as json_mod
        task_ids = [t.id for t in quest_tasks]
        today = date.today()
        # Удаляем старый незавершённый квест, если есть
        old_quest = DailyQuest.query.filter_by(
            user_id=current_user.id, date=today
        ).first()
        if old_quest:
            db.session.delete(old_quest)
            db.session.flush()

        quest = DailyQuest(
            user_id=current_user.id,
            date=today,
            task_ids=json_mod.dumps(task_ids),
            completed_count=0,
            total_count=len(task_ids),
            ai_comment=f'Подтема: {subtopic_key}, уровень: {level} (окно {min_level}–{max_level})',
        )
        db.session.add(quest)
        db.session.commit()

        # Возвращаем первые 5 задач
        preview_tasks = [
            {'id': t.id, 'task_text': t.task_text, 'difficulty_level': t.difficulty_level}
            for t in quest_tasks[:5]
        ]

        return jsonify(
            status='ok',
            level=level,
            min_level=min_level,
            max_level=max_level,
            subtopic_key=subtopic_key,
            tasks=preview_tasks,
            total_count=len(task_ids),
        )
    except Exception:
        db.session.rollback()
        current_app.logger.exception('coach_daily_submit failed')
        return jsonify(error='Ошибка при обработке теста'), 500


# ─── Отправить результат теста monthly prep cycle ────────────────────────────

@prep_bp.route('/coach/prep/submit_test', methods=['POST'])
@login_required
def coach_prep_submit_test():
    """Принять результаты адаптивного теста в monthly prep cycle.

    Ожидает JSON: {'results': {task_id: 0|1, ...}}  (0=неверно, 1=верно)

    Делегирует curator.monthly_cycle.submit_test_and_generate_tasks(),
    который:
      - определяет подтему дня (pick_day_subtopic)
      - вычисляет уровень (score_to_target_level)
      - отмечает подтему как протестированную
      - ставит в очередь генерацию задач дня (enqueue_daily_generation)
    """
    data = request.get_json(silent=True) or {}
    results_raw = data.get('results')
    if not results_raw or not isinstance(results_raw, dict):
        return jsonify(error='Передайте results: {task_id: 0|1, ...}'), 400

    # Преобразуем в формат, ожидаемый submit_test_and_generate_tasks
    # results: список dict с ключами task_id, is_correct
    results_list = []
    for task_id_str, score in results_raw.items():
        try:
            task_id = int(task_id_str)
            is_correct = bool(int(score))
            results_list.append({'task_id': task_id, 'is_correct': is_correct})
        except (ValueError, TypeError):
            continue

    if not results_list:
        return jsonify(error='Нет валидных результатов'), 400

    try:
        from curator.monthly_cycle import submit_test_and_generate_tasks
        result = submit_test_and_generate_tasks(current_user.id, results_list)
    except Exception:
        current_app.logger.exception('coach_prep_submit_test failed')
        return jsonify(error='Ошибка при обработке теста'), 500

    if result.get('success'):
        return jsonify(
            status='ok',
            level=result.get('level'),
            correct=result.get('correct'),
            total=result.get('total'),
            subtopic=result.get('subtopic'),
            subtopic_title=result.get('subtopic_title'),
            generation_queued=result.get('generation_queued', False),
            message=result.get('message', 'Тест завершён. Задачи дня готовятся.'),
        )
    else:
        return jsonify(error=result.get('message', 'Неизвестная ошибка')), 400


# ─── Завершить день (C4) ──────────────────────────────────────────────────

@prep_bp.route('/coach/day/complete', methods=['POST'])
@login_required
def coach_day_complete():
    """Завершить день: принять X/10 правильных ответов, адаптировать уровень.

    Ожидает JSON: {'correct': int, 'total': int}

    Адаптация уровня (шкала 1..4):
      - correct ≥ 8 -> +1 (вверх)
      - 4 ≤ correct ≤ 7 -> 0 (без изменений)
      - correct ≤ 3 -> -1 (вниз)

    Обновляет completed_at в DailyQuest.
    Возвращает новый уровень и сообщение.
    """
    data = request.get_json(silent=True) or {}
    try:
        correct = int(data.get('correct', 0))
        total = int(data.get('total', 10))
    except (ValueError, TypeError):
        return jsonify(error='Передайте correct и total (целые числа)'), 400

    if total <= 0:
        return jsonify(error='total должен быть > 0'), 400
    if correct < 0 or correct > total:
        return jsonify(error=f'correct должен быть от 0 до {total}'), 400

    today = date.today()
    try:
        # Находим сегодняшний квест
        quest = DailyQuest.query.filter_by(
            user_id=current_user.id, date=today
        ).first()

        if quest:
            quest.completed_count = correct
            quest.total_count = total
            quest.completed_at = datetime.utcnow()
            db.session.commit()

        # Адаптация уровня
        prev_level = 2  # дефолт
        if quest and quest.ai_comment:
            try:
                # Парсим уровень из ai_comment
                for part in quest.ai_comment.split(','):
                    part = part.strip()
                    if 'уровень:' in part:
                        lvl_str = part.split(':')[1].strip().split()[0]
                        prev_level = int(lvl_str)
            except (ValueError, IndexError):
                pass

        if correct >= 8:
            delta = 1
        elif correct <= 3:
            delta = -1
        else:
            delta = 0

        new_level = max(1, min(4, prev_level + delta))
        pct = int(round(correct / total * 100))

        # Сообщение
        if delta > 0:
            msg = f' Отлично! {correct}/{total} правильных. Уровень повышен: {prev_level} -> {new_level}.'
        elif delta < 0:
            msg = f' Ничего страшного! {correct}/{total} правильных. Попробуй уровень {new_level}.'
        else:
            msg = f'[OK] Хорошо! {correct}/{total} правильных. Уровень {new_level} подходит.'

        return jsonify(
            status='ok',
            correct=correct,
            total=total,
            pct=pct,
            prev_level=prev_level,
            new_level=new_level,
            delta=delta,
            message=msg,
        )
    except Exception:
        db.session.rollback()
        current_app.logger.exception('coach_day_complete failed')
        return jsonify(error='Ошибка при завершении дня'), 500


# ─── Coach chat history ────────────────────────────────────────────────────
@prep_bp.route('/coach/history')
@login_required
def coach_history():
    """Вернуть историю чата с куратором (последние 50 сообщений)."""
    messages = (
        ChatMessage.query
        .filter_by(user_id=current_user.id, agent_type='coach')
        .order_by(ChatMessage.timestamp.asc())
        .limit(50)
        .all()
    )
    return jsonify(messages=[m.to_dict() for m in messages])


@prep_bp.route('/coach/history/delete', methods=['POST'])
@login_required
def coach_history_delete():
    """Удалить всю историю чата с куратором для текущего пользователя."""
    try:
        ChatMessage.query.filter_by(
            user_id=current_user.id,
            agent_type='coach'
        ).delete()
        db.session.commit()
        # Также сбрасываем активную диагностику в сессии
        session.pop('coach_test', None)
        return jsonify(status='ok')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to delete coach chat history: {e}")
        return jsonify(status='error', error=str(e)), 500


@prep_bp.route('/coach/set_grade', methods=['POST'])
@login_required
def coach_set_grade():
    """Сохранить выбранный класс (preferred_grade) для текущего пользователя."""
    data = request.get_json(silent=True) or {}
    grade = data.get('grade')
    if not grade:
        return jsonify(error='Укажите grade (5-11)'), 400
    try:
        grade_int = int(grade)
        if grade_int < 5 or grade_int > 11:
            return jsonify(error='Класс должен быть от 5 до 11'), 400
        current_user.preferred_grade = grade_int
        db.session.commit()

        # Инициализируем анкету в БД (не в cookie-сессии)
        from services.diagnostic_questionnaire import QUESTIONNAIRE_FLOW as _QFLOW
        from services.questionnaire_storage import init_questionnaire
        init_questionnaire(len(_QFLOW))

        return jsonify(status='ok', grade=grade_int)
    except (ValueError, TypeError):
        return jsonify(error='Некорректный класс'), 400
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to set grade: {e}")
        return jsonify(error='Ошибка сохранения'), 500


# ─── Helpers: chat persistence and onboarding submission ─────────────────

def _save_chat_message(user_id, role, content):
    """Save a chat message to the ChatMessage table for the coach agent."""
    try:
        db.session.add(ChatMessage(
            user_id=user_id,
            agent_type='coach',
            role=role,
            content=content,
        ))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to save coach chat message: {e}")


def _submit_onboarding_results(solutions_dict, difficulty_ratings=None):
    """Submit onboarding test results from inline chat test mode.

    Builds {results: {task_id: 1, ...}, solutions: {...}} from the solutions
    dict, evaluates each solution via AI, creates AdaptiveTestResult rows,
    rebuilds the profile, and returns a formatted chat bot message with results.

    If difficulty_ratings dict {task_id: 1-8} is provided, includes it in the
    summary.
    """
    if difficulty_ratings is None:
        difficulty_ratings = {}
    # Build results dict — all 1s; AI will evaluate via solutions
    results = {tid: 1 for tid in solutions_dict}

    grade = _get_user_grade()
    if not grade:
        reply = '[!]️ Сначала выберите класс в профиле.'
        _save_chat_message(current_user.id, 'assistant', reply)
        return jsonify(reply=reply)

    try:
        # Group results by topic
        topic_results = {}
        task_ids = [int(k) for k in results.keys()]
        tasks_map = {t.id: t for t in AdaptiveTask.query.filter(AdaptiveTask.id.in_(task_ids)).all()}

        for task_id_str in results:
            try:
                task_id = int(task_id_str)
                task = tasks_map.get(task_id)
                if not task:
                    continue
                topic = task.topic or 'unknown'
                if topic not in topic_results:
                    topic_results[topic] = {'correct': 0, 'total': 0, 'final_level': 0}
                topic_results[topic]['total'] += 1

                # Use AI to evaluate solution
                user_solution = solutions_dict.get(task_id_str, '')
                try:
                    is_correct, feedback = _evaluate_solution(task, '', user_solution)
                    score_val = 2 if is_correct else (1 if feedback.get('score') == 1 else 0)
                except Exception:
                    score_val = 1  # fallback: count as attempted

                if score_val >= 1:
                    topic_results[topic]['correct'] += 1
                topic_results[topic]['final_level'] = max(1, min(4, int(
                    topic_results[topic]['correct'] / max(1, topic_results[topic]['total']) * 5
                )))
            except (ValueError, TypeError):
                continue

        # Save results
        now = datetime.utcnow()
        for topic, tr in topic_results.items():
            db.session.add(AdaptiveTestResult(
                user_id=current_user.id,
                topic=topic,
                class_level=grade,
                final_level=tr['final_level'],
                tasks_correct=tr['correct'],
                tasks_total=tr['total'],
                started_at=now,
                completed_at=now,
            ))
        db.session.commit()

        # Rebuild profile
        profile = build_profile(current_user.id)
        ctx = _build_subtopic_ctx(profile)
        weak_names = [ctx['topic_names'].get(k, k) for k in ctx['weak_keys']]

        all_levels = [tr['final_level'] for tr in topic_results.values()]
        overall_level = round(sum(all_levels) / max(len(all_levels), 1))

        # Recommend olympiad
        recommended = None
        try:
            recommended_slugs = recommend_olympiads_for(
                grade, [t.get('topic_key') or t.get('topic', '')
                        for t in (profile.get('weak_topics') or [])]
            )
            if recommended_slugs:
                olymp = OlympiadPrep.query.filter_by(
                    slug=recommended_slugs[0], is_active=True
                ).first()
                if olymp:
                    recommended = {'slug': olymp.slug, 'name': olymp.name, 'short_name': olymp.short_name}
        except Exception:
            pass

        # Format response as chat bot message
        level_labels = {1: ' Начальный', 2: ' Базовый', 3: ' Средний',
                        4: ' Продвинутый', 5: ' Высокий'}
        level_label = level_labels.get(overall_level, ' Средний')

        reply = (
            f" <strong>Диагностика завершена!</strong>\n\n"
            f" <strong>Твой общий уровень:</strong> {level_label} (уровень {overall_level}/4)\n"
            f" Измерено <strong>{profile.get('measured_topics_count', 0)}</strong> тем.\n"
        )
        if weak_names:
            reply += f"[!]️ <strong>Слабые темы:</strong> {', '.join(weak_names)}.\n"
        reply += "\n Рекомендация: задачи дня будут подобраны под твой уровень."

        if recommended:
            reply += f"\n\n <strong>Рекомендуемая олимпиада:</strong> {recommended['name']}"

        reply += "\n\n <em>Оцени сложность каждой задачи от 1 до 4 в следующем сообщении.</em>"

        _save_chat_message(current_user.id, 'assistant', reply)
        return jsonify(reply=reply)

    except Exception:
        db.session.rollback()
        current_app.logger.exception('_submit_onboarding_results failed')
        reply = '[ERROR] Произошла ошибка при проверке результатов. Попробуй начать тест заново.'
        _save_chat_message(current_user.id, 'assistant', reply)
        return jsonify(reply=reply)


# ─── Чат с ИИ-куратором (C5 + Part B integration) ────────────────────────


@prep_bp.route('/coach/chat', methods=['POST'])
@login_required
def coach_chat():
    """Обработка сообщения чата с ИИ-куратором (DeepSeek + fallback).

    В system_prompt добавляет блок ДОСТУПНЫЕ ОЛИМПИАДЫ И ТРЕБОВАНИЯ
    из build_olympiads_context() (Part B).

    Если в сессии активен онбординг-тест (coach_test), сообщение
    обрабатывается как ответ на текущую задачу диагностики.
    """
    data = request.get_json(silent=True) or {}
    message = (data.get('message') or '').strip()
    if not message:
        return jsonify(reply='Напиши вопрос, и я подскажу, что подтянуть.'), 400

    # ─── Questionnaire in progress (DB-backed) ─────────────────────────
    from services.questionnaire_storage import get_questionnaire_state, save_questionnaire_state
    q_state = get_questionnaire_state()
    current_app.logger.info(f"[questionnaire] coach_chat check: active={q_state.get('active') if q_state else None}, idx={q_state.get('current_index') if q_state else 'N/A'}")
    if q_state and q_state.get('active'):
        from services.diagnostic_questionnaire import get_question, compute_provisional_level, build_summary, get_test_start_level

        idx = q_state['current_index']
        total = q_state['total']
        q = get_question(idx)
        if q:
            q_state['answers'][q['field']] = message
            q_state['current_index'] = idx + 1
            save_questionnaire_state(q_state)

        next_idx = q_state['current_index']
        if next_idx < total:
            next_q = get_question(next_idx)
            if next_q:
                reply = (
                    f"<strong>Вопрос {next_idx + 1} из {total}:</strong><br>"
                    f"{next_q['question']}\n\n"
                    f"<hr>\n"
                    f"️ <em>Напиши свой ответ.</em>"
                )
            else:
                reply = ' Анкета завершена!'
        else:
            q_state['active'] = False
            save_questionnaire_state(q_state)
            try:
                level, full_result = compute_provisional_level(q_state['answers'], return_full=True)
            except Exception as _cpl_err:
                current_app.logger.warning(f"[questionnaire] compute_provisional_level failed: {_cpl_err}")
                level = 3  # безопасный дефолт
                full_result = None
            summary = build_summary(q_state['answers'], level)

            # Сохраняем уровень анкеты в БД (CuratorState)
            try:
                from services.questionnaire_storage import save_questionnaire_result_to_db
                save_questionnaire_result_to_db(current_user.id, level, q_state['answers'])
                current_app.logger.info(f"[questionnaire] saved to DB: user={current_user.id} level={level}")
            except Exception as _e:
                current_app.logger.error(f"[questionnaire] failed to save to DB: {_e}")

            # Записываем уровень в level_engine (чтобы pick_daily_set мог найти)
            try:
                from services.level_engine import set_prior
                set_prior(current_user.id, level, 1.5, source="questionnaire_chat")
                current_app.logger.info(f"[questionnaire] level_engine set_prior: user={current_user.id} level={level}")
            except Exception as _le_err:
                current_app.logger.warning(f"[questionnaire] level_engine set_prior failed: {_le_err}")

            # Записываем полный OnboardingResult в prep_state.onboarding
            # для pick_daily_set и level_engine
            if full_result is not None:
                try:
                    from models_curator import CuratorState
                    from datetime import datetime as _dt
                    cs = CuratorState.query.filter_by(user_id=current_user.id).first()
                    if cs is None:
                        cs = CuratorState(user_id=current_user.id)
                        db.session.add(cs)
                    prep_state = getattr(cs, 'prep_state', None) or {}
                    if not isinstance(prep_state, dict):
                        prep_state = {}
                    prep_state['onboarding'] = {
                        'grade': full_result.grade,
                        'target_level': full_result.target_level,
                        'olymp_reach': full_result.olymp_reach,
                        'daily_tasks': full_result.daily_tasks,
                        'deadline_date': full_result.deadline_date,
                        'days_left': full_result.days_left,
                        'deadline_bucket': full_result.deadline_bucket,
                        'prior_mu': full_result.prior_mu,
                        'prior_sigma': full_result.prior_sigma,
                        'start_level': full_result.start_level,
                        'route_ceiling': full_result.route_ceiling,
                        'conflict': full_result.conflict,
                        'anchors': [],
                        'anchor_fallback_reasons': [],
                        'answers': dict(q_state.get('answers', {})),
                        'completed_at': _dt.utcnow().isoformat(),
                    }
                    cs.prep_state = prep_state
                    cs.onboarding_done = True
                    db.session.commit()
                    current_app.logger.info(
                        f"[questionnaire] full OnboardingResult saved to prep_state.onboarding: "
                        f"user={current_user.id} grade={full_result.grade} "
                        f"daily_tasks={full_result.daily_tasks} mu={full_result.prior_mu}"
                    )
                except Exception as _onb_err:
                    current_app.logger.warning(
                        f"[questionnaire] failed to save OnboardingResult to prep_state: {_onb_err}"
                    )

            # Save the user answer
            _save_chat_message(current_user.id, 'user', message)
            _save_chat_message(current_user.id, 'assistant', summary)

            current_app.logger.info(f"[questionnaire] completed: level={level}")
            # НЕ запускаем автоматически 21-задачный тест — анкета заменила его
            return jsonify(reply=summary, done=True, level=level, questionnaire_done=True)

        _save_chat_message(current_user.id, 'user', message)
        _save_chat_message(current_user.id, 'assistant', reply)
        return jsonify(reply=reply, done=False)

    # ─── Onboarding test in progress ─────────────────────────────────────
    test_state = session.get('coach_test')
    if test_state and test_state.get('active'):
        total = len(test_state['task_ids'])
        current_index = test_state['current_index']

        # ── Case 1: Awaiting difficulty rating for previous answer ─────
        awaiting_task_id = test_state.get('awaiting_difficulty_for')
        if awaiting_task_id is not None:
            difficulty_str = message.strip()
            try:
                difficulty = int(difficulty_str)
                if 1 <= difficulty <= 4:
                    # Save difficulty rating
                    test_state.setdefault('difficulty_ratings', {})[str(awaiting_task_id)] = difficulty
                    test_state['awaiting_difficulty_for'] = None
                    session['coach_test'] = test_state

                    # All tasks answered + difficulty rated -> submit
                    if current_index >= total:
                        session.pop('coach_test', None)
                        return _submit_onboarding_results(
                            test_state['answers'],
                            difficulty_ratings=test_state.get('difficulty_ratings', {})
                        )

                    # Show next task
                    next_task_id = test_state['task_ids'][current_index]
                    task = AdaptiveTask.query.get(next_task_id)
                    if task:
                        from services.math_text_normalizer import normalize_math_text
                        task_text = normalize_math_text(task.task_text) if task.task_text else task.task_text
                        num = current_index + 1
                        reply = (
                            f"[OK] Спасибо! Переходим к следующей задаче.\n\n"
                            f"<hr>\n"
                            f"<strong>Задача {num} из {total}:</strong><br>"
                            f"{task_text}\n\n"
                            f"<hr>\n"
                            f"️ <em>Запиши свой ответ.</em>"
                        )
                    else:
                        reply = "[!]️ Ошибка загрузки задачи. Попробуй начать тест заново."

                    _save_chat_message(current_user.id, 'assistant', reply)
                    return jsonify(reply=reply)
            except (ValueError, TypeError):
                pass
            # Invalid difficulty — ask again
            reply = " Пожалуйста, оцените сложность задачи по шкале от 1 до 4 — именно для вас, с учётом ваших текущих знаний (просто напишите число)."
            _save_chat_message(current_user.id, 'assistant', reply)
            return jsonify(reply=reply)

        # ── Case 2: Student answered a task ────────────────────────────
        if current_index < total:
            task_id = test_state['task_ids'][current_index]
            # Save user answer
            test_state['answers'][str(task_id)] = message
            test_state['current_index'] = current_index + 1
            session['coach_test'] = test_state

            # Save user message to history
            _save_chat_message(current_user.id, 'user', message)

            # Get the task for evaluation
            task = AdaptiveTask.query.get(task_id)
            if not task:
                reply = "[!]️ Ошибка загрузки задачи. Попробуй начать тест заново."
                _save_chat_message(current_user.id, 'assistant', reply)
                return jsonify(reply=reply)

            # Evaluate answer via AI
            try:
                is_correct, feedback = _evaluate_solution(task, '', message)
                verdict = feedback.get('verdict', 'unknown')
                ai_msg = feedback.get('message', '')
                correct_answer = feedback.get('correct_answer', '') or (task.correct_answer or '')
                reference_solution = task.solution or ''
                # Use AI-generated solution as fallback when DB has none
                ai_solution = feedback.get('solution', '') or ''
                display_solution = reference_solution or ai_solution

                # Build evaluation reply
                if verdict == 'correct':
                    eval_part = f"[OK] <strong>Верно!</strong> {ai_msg}"
                elif verdict == 'partial':
                    eval_part = f"[!]️ <strong>Частично верно.</strong> {ai_msg}"
                else:
                    eval_part = f"[ERROR] <strong>Неверно.</strong> {ai_msg}"

                reply = f"{eval_part}\n\n"

                # Show correct answer
                if correct_answer:
                    reply += f" <strong>Правильный ответ:</strong> ${correct_answer}$\n\n"

                # Show full solution (DB reference or AI-generated)
                if display_solution:
                    reply += f" <strong>Полное решение:</strong>\n{display_solution}\n\n"

                # Ask for difficulty rating
                reply += (
                    f"<hr>\n"
                    f" <em>Оцени сложность этой задачи от 1 до 4.</em>"
                )

                # Set awaiting difficulty flag
                test_state['awaiting_difficulty_for'] = task_id
                session['coach_test'] = test_state

            except Exception as e:
                current_app.logger.error(f"coach_chat evaluation error: {e}")
                # Fallback: skip AI evaluation, still ask difficulty
                reference_solution = task.solution or ''
                correct_answer = task.correct_answer or ''

                reply = "[OK] Ответ принят!\n\n"
                if correct_answer:
                    reply += f" <strong>Правильный ответ:</strong> ${correct_answer}$\n\n"
                if reference_solution:
                    reply += f" <strong>Полное решение:</strong>\n{reference_solution}\n\n"
                reply += (
                    f"<hr>\n"
                    f" <em>Оцени сложность этой задачи от 1 до 4.</em>"
                )
                test_state['awaiting_difficulty_for'] = task_id
                session['coach_test'] = test_state

            _save_chat_message(current_user.id, 'assistant', reply)
            return jsonify(reply=reply)

    profile = _curator_profile()
    ctx = _build_subtopic_ctx(profile)
    radar = ctx['radar']
    topic_names = ctx['topic_names']
    weak_keys = ctx['weak_keys']
    test_done = ctx['test_done']
    grade = _get_user_grade()

    # Build subtopic radar lines using only 7 adaptive subtopics
    sorted_topics = sorted(radar.items(), key=lambda kv: kv[1], reverse=True)
    radar_lines = [f"  - {topic_names.get(t, t)}: {s}/100" for t, s in sorted_topics]

    # Plans
    plans = PrepPlan.query.filter_by(user_id=current_user.id).order_by(PrepPlan.created_at.desc()).all()
    plan_lines = []
    for p in plans:
        done = PrepDay.query.filter_by(plan_id=p.id, completed=True).count()
        total = PrepDay.query.filter_by(plan_id=p.id).count()
        plan_lines.append(f"  - {p.title} (цель: {p.target_olympiad or '—'}, статус: {p.status}, прогресс: {done}/{total} дней)")

    # Weak names
    weak_names_str = ', '.join(topic_names.get(k, k) for k in weak_keys) if weak_keys else 'нет данных'

    # Build olympiads context (Part B)
    olympiad_block = ''
    if grade and test_done:
        try:
            weak_subtopic_keys = [t.get('topic_key') or t.get('topic', '') for t in (profile.get('weak_topics') or [])]
            olympiad_block = (
                '\n\nДОСТУПНЫЕ ОЛИМПИАДЫ И ТРЕБОВАНИЯ:\n'
                + build_olympiads_context(grade, weak_subtopic_keys)
            )
        except Exception:
            pass

    # ── Build student card from onboarding + level_engine ────────────
    try:
        from services.daily_task_rotation import build_student_card, format_student_card_for_prompt
        student_card = build_student_card(current_user.id)
        card_text = format_student_card_for_prompt(student_card)
        current_app.logger.info("coach_chat: student_card built for user=%d", current_user.id)
    except Exception as _card_err:
        current_app.logger.warning("coach_chat: build_student_card failed: %s", _card_err)
        card_text = "(карточка ученика недоступна — используй данные ниже)"

    # ── Get daily_tasks count from prep_state.onboarding ───────────────
    _onboarding = {}
    try:
        cs = CuratorState.query.filter_by(user_id=current_user.id).first()
        if cs and getattr(cs, 'prep_state', None):
            _raw_ps = cs.prep_state
            if isinstance(_raw_ps, dict):
                _ps = _raw_ps
            elif isinstance(_raw_ps, str):
                import json as _json_ps
                try:
                    _ps = _json_ps.loads(_raw_ps)
                except Exception:
                    _ps = {}
            else:
                _ps = {}
            _onboarding = _ps.get('onboarding', {}) or {}
    except Exception:
        pass
    _daily_count = _onboarding.get('daily_tasks', student_card.get('daily_tasks', 3) if student_card else 3)
    _daily_count = max(1, int(_daily_count))

    # ── T3: get user name for curator greeting ──────────────────────────
    _coach_user_name = display_name_from_email(
        getattr(current_user, 'email', '') or ''
    )
    _coach_user_name = _coach_user_name if _coach_user_name and _coach_user_name != 'Игрок' else 'ученик'

    # ── Полная справка о сайте FORMYLA.net (единый источник правды) ────────────
    try:
        from services.site_concierge import build_site_context_for_llm
        _site_context = build_site_context_for_llm()
    except Exception:
        _site_context = ""

    # Build rich system prompt
    system_prompt = (
        "Ты — персональный ИИ-куратор FORMYLA.net для подготовки к математическим олимпиадам. "
        f"Обращайся к ученику по имени: {_coach_user_name}. "
        "Ты работаешь ТОЛЬКО внутри платформы FORMYLA.net. "
        "Ты не советуешь внешние учебники, сайты, задачники (Атанасян, problems.ru и т.п.) — "
        "все материалы для подготовки уже есть в FORMYLA.net. "
        "Ты не выдумываешь кнопки и действия, которых нет на странице. "
        "Ты не назначаешь число задач в день и разделы/подтемы — это уже определено системой. "
        "Отвечай кратко, на русском, давай конкретные шаги на ближайшие дни. "
        "НИКОГДА не вставляй английские слова и фразы в ответ — всё ТОЛЬКО по-русски. "
        "Используй эмодзи для наглядности.\n\n"
        + _site_context
        + "\n\n"
        "ЖЁСТКОЕ ПРАВИЛО: НЕ ВЫДУМЫВАЙ ДАННЫХ, которых нет в карточке ученика. "
        "Все числа (уровень, mu, sigma, количество задач) бери ТОЛЬКО из карточки. "
        "Если данных нет — честно скажи об этом. "
        "Называй конкретные числа: «твой уровень mu=2.7», «в разделе Геометрия у тебя mu=1.5», "
        "«ты решил 12 задач за неделю».\n\n"
        f"КОЛИЧЕСТВО ЗАДАЧ В ДЕНЬ: ученику назначено {_daily_count} задач в день "
        "анкетой онбординга. НЕ меняй это число и не предлагай другое — "
        "оно уже подобрано под нагрузку ученика.\n\n"
        "ПОДТЕМЫ ЦИКЛА: они уже выбраны системой и видны в блоке «Цикл месяца». "
        "Ты не можешь назначать или менять подтемы — только объяснять, как решать ту, "
        "которая сейчас активна.\n\n"
        "ДОСТУПНЫЕ КНОПКИ И СТРАНИЦЫ В FORMYLA.net (ссылайся только на них):\n"
        "  • /prep/coach — страница куратора (ты здесь)\n"
        "  • /daily_tasks — \"Перейти к задачам дня\" ({_daily_count} задач из текущей подтемы)\n"
        "  • /adaptive-test — \"Пройти адаптивный тест\" (диагностика по всем темам)\n"
        "  • /intake — \"Пройти анкету\" (анкета входа, если не пройдена)\n"
        "  • /profile — профиль ученика\n"
        "  • /prep/today — задачи на сегодня\n"
        "\n"
        "ЕСЛИ АНКЕТА НЕ ПРОЙДЕНА: скажи только одно — пройди анкету на /intake. "
        "Никаких планов, советов по темам, числа задач.\n\n"
        "Если ученик спрашивает про незнакомую тему — честно скажи, что данных нет."
        + olympiad_block
    )

    plan_block = "\n".join(plan_lines) or "  (планов нет)"

    # Q3 (2026-07-28): if level_by_section exists, card_text already has mu 1..4;
    # remove old radar (0-100) to avoid two conflicting scales in one prompt.
    _has_by_section = bool(student_card.get("level_by_section")) if student_card else False
    if _has_by_section:
        prompt = (
            f"{card_text}\n\n"
            f"Слабые подтемы: {weak_names_str}\n\n"
            f"Планы подготовки:\n{plan_block}\n\n"
            f"ВОПРОС УЧЕНИКА: {message}"
        )
    else:
        # Fallback for users without level_by_section data
        radar_block = "\n".join(radar_lines) or "  (нет данных)"
        prompt = (
            f"{card_text}\n\n"
            f"ДАННЫЕ ОБ УЧЕНИКЕ (из профиля):\n"
            f"Радар подтем (навык 0-100):\n{radar_block}\n\n"
            f"Слабые подтемы: {weak_names_str}\n\n"
            f"Планы подготовки:\n{plan_block}\n\n"
            f"ВОПРОС УЧЕНИКА: {message}"
        )

    reply = None
    try:
        from ai.deepseek_client import DeepSeekClient, DeepSeekAPIError
        import os as _os
        _api_key = _os.environ.get('DEEPSEEK_API_KEY', '').strip()
        if not _api_key:
            current_app.logger.warning(
                "COACH_CHAT_EXTERNAL_FAIL reason=no_key "
                "detail=DEEPSEEK_API_KEY_not_set user=%d", current_user.id
            )
        else:
            client = DeepSeekClient()
            reply = client.generate_with_reasoning(
                prompt, system_prompt=system_prompt, max_tokens=2000
            )
    except DeepSeekAPIError as e:
        current_app.logger.error(
            "COACH_CHAT_EXTERNAL_FAIL reason=deepseek_api "
            "status=error detail=%r user=%d",
            str(e)[:300], current_user.id
        )
    except Exception as e:
        error_type = type(e).__name__
        error_msg = str(e)[:300]
        current_app.logger.error(
            "COACH_CHAT_EXTERNAL_FAIL reason=exception "
            "type=%s detail=%r user=%d",
            error_type, error_msg, current_user.id
        )
    if reply is None:
        reply = (
            f"Привет, {_coach_user_name}! ИИ-куратор сейчас недоступен — сервис не отвечает. "
            "Это не влияет на задачи дня и твой прогресс. "
            "Попробуй позже или задай вопрос в чате в другое время."
        )

    # Save user message and bot reply to chat history
    _save_chat_message(current_user.id, 'user', message)
    _save_chat_message(current_user.id, 'assistant', reply)

    return jsonify(reply=reply)


# ─── FAQ endpoint (TASK 2 V4): local answers without external service ────

@prep_bp.route('/coach/faq', methods=['POST'])
@login_required
def coach_faq():
    """Ответить на частый вопрос по данным из curator_faq.json.

    Не использует внешний сервис — ответы локальные.
    Работает даже при недоступном DeepSeek API.
    """
    import json as _json_
    import os as _os_
    import re as _re_

    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    if not question:
        return jsonify(answer='Задайте вопрос о сайте FORMYLA.net.')

    # Load FAQ data
    faq_path = _os_.path.join(_os_.path.dirname(__file__), '..', 'data', 'curator_faq.json')
    faq_entries = []
    try:
        with open(faq_path, 'r', encoding='utf-8') as f:
            faq_data = _json_.load(f)
            faq_entries = faq_data.get('faq', [])
    except Exception:
        current_app.logger.warning('coach_faq: cannot load curator_faq.json')

    # Simple keyword matching
    q_lower = question.lower()
    q_tokens = _re_.findall(r'[\w\-]+', q_lower, _re_.UNICODE)

    best_entry = None
    best_score = 0
    for entry in faq_entries:
        keywords = (entry.get('keywords', '')).lower()
        score = 0
        for tok in q_tokens:
            if tok in keywords or tok in entry.get('question', '').lower():
                score += 1
        # Bonus for exact question match
        if q_lower == entry.get('question', '').lower():
            score += 10
        if score > best_score:
            best_score = score
            best_entry = entry

    if best_entry and best_score > 0:
        # Save to chat history
        _save_chat_message(current_user.id, 'user', question)
        _save_chat_message(current_user.id, 'assistant', best_entry['answer'])
        return jsonify(answer=best_entry['answer'])

    # Fallback: generic response
    fallback = (
        'Пока у меня нет точной информации по этому вопросу. '
        'Попробуйте спросить иначе или напишите в поддержку через раздел «О сайте».'
    )
    _save_chat_message(current_user.id, 'user', question)
    _save_chat_message(current_user.id, 'assistant', fallback)
    return jsonify(answer=fallback)


# ─── Новая анкета онбординга (onboarding_tree + onboarding.py) ──────────────

@prep_bp.route('/onboarding')
@login_required
def onboarding_page():
    """GET /prep/onboarding — страница ветвящейся анкеты онбординга.

    Если анкета уже пройдена — редирект на /prep/coach, повторно не пускаем.
    """
    # /prep/onboarding now redirects to /intake
    return redirect('/intake')


@prep_bp.route('/onboarding/answer', methods=['POST'])
@login_required
def onboarding_answer():
    """POST /prep/onboarding/answer — ответ на вопрос анкеты.

    Принимает JSON: {qid: str, key: str}
    Специальные значения qid:
      '_start'  — инициализировать поток, вернуть первый вопрос
      '_finish' — завершить поток, вызвать finish()
    """
    from services.onboarding import start, answer, finish
    data = request.get_json(silent=True) or {}
    qid = (data.get('qid') or '').strip()
    key = (data.get('key') or '').strip()

    if qid == '_start':
        return jsonify(start(current_user.id))

    if qid == '_finish':
        return jsonify(finish(current_user.id))

    if not qid or not key:
        return jsonify(error='qid и key обязательны'), 400

    return jsonify(answer(current_user.id, qid, key))


@prep_bp.route('/onboarding/anchor', methods=['POST'])
@login_required
def onboarding_anchor():
    """POST /prep/onboarding/anchor — ответ на якорную задачу.

    Принимает JSON: {task_id: int, answer: str}
    Любой текстовый ответ допустим (включая пустую строку) —
    неверный ответ не ошибка, а просто correct=false.
    """
    from services.onboarding import submit_anchor, finish
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id')
    user_answer = (data.get('answer') or '').strip()

    if task_id is None:
        return jsonify(error='task_id обязателен'), 400

    try:
        task_id = int(task_id)
    except (ValueError, TypeError):
        return jsonify(error='task_id должен быть числом'), 400

    return jsonify(submit_anchor(current_user.id, task_id, user_answer))


# ─── Старые маршруты анкеты — редиректят на новую ──────────────────────────

@prep_bp.route('/coach/questionnaire/start', methods=['POST'])
@login_required
def coach_questionnaire_start_redirect():
    """Редирект: старая анкета -> новая ветвящаяся анкета."""
    return jsonify(
        reply=' Переходим на новую анкету!',
        redirect_url='/intake',
    )


@prep_bp.route('/coach/questionnaire/answer', methods=['POST'])
@login_required
def coach_questionnaire_answer_redirect():
    """Редирект: старый endpoint ответа -> новая анкета."""
    return jsonify(
        reply='Используй новую анкету: /intake',
        redirect_url='/intake',
    )
