# -*- coding: utf-8 -*-
"""
daily_tasks/routes.py — Flask endpoints для раздела «Задачи дня».

Endpoints
---------
* ``GET    /daily_tasks``           — главная страница / данные сета
* ``POST   /daily_tasks/<item_id>/submit`` — отправить ответ
* ``GET    /daily_tasks/<item_id>/hint``    — получить подсказку
* ``POST   /daily_tasks/<item_id>/explain`` — объяснить открытый разбор проще
* ``POST   /daily_tasks/regenerate``        — перегенерировать сегодняшний сет
* ``GET    /daily_tasks/job_status``        — polling статуса генерации

TZ Section 5 (document lines 479–571).
"""

from __future__ import annotations

import logging
from datetime import datetime, date, timedelta
from calendar import monthrange
from typing import Any, Dict, Optional

from flask import jsonify, render_template, request, current_app, abort, redirect, url_for
from flask_login import current_user, login_required
from models import db
from models_curator import CuratorState
from services.daily_bank_source import table_answer, table_solution, table_statement
from . import daily_tasks_bp
from .models import DailyTaskSet, DailyTaskItem, DailyGenerationJob, TaskPool
from . import services
from .services import today_in_user_tz
from services.pilot import can_take_theme_test
from .monthly_plan import get_or_build_plan, current_month_index, pick_day_subtopic, subtopic_title
from utils.math_text_fixer import wrap_bare_math
from services.streak_service import (
    get_or_create_streak, check_streak_on_open, complete_day,
    credit_streak_day,
    take_day_off, set_is_fully_answered, compute_all_correct,
)

# 24h TTL для сета «Задач дня»: после истечения сет автоматически
# помечается как expired при следующем GET /daily_tasks, и пользователю
# показывается чистое empty-state с кнопкой «Сгенерировать».
DAILY_SET_TTL = timedelta(hours=24)

# Российские темы для поля «Тема дня» — ротация по дню и классу.
_RU_THEMES = [
    "Теория чисел",
    "Геометрия",
    "Алгебра",
    "Комбинаторика",
    "Логика и игры",
]


def _session_plan_ctx(user_id: int) -> dict:
    """SESSION_PLAN_V1: текущее занятие ротации 1-из-6 для дашборда.

    Возвращает {'active': False} для не-пилотов — интерфейс не меняется.
    """
    try:
        from curator.session_plan import session_info
        return session_info(user_id)
    except Exception:
        logger.exception("session_plan ctx failed")
        return {"active": False}


def _theme_for_day(target_date, class_level=None) -> str:
    """Детерминированная тема дня: меняется ежедневно и зависит от класса."""
    try:
        doy = target_date.timetuple().tm_yday
    except Exception:
        doy = 0
    cls = int(class_level) if class_level else 0
    return _RU_THEMES[(doy + cls) % len(_RU_THEMES)]


def _set_expires_at(daily_set: DailyTaskSet) -> datetime | None:
    """Момент истечения 24h-окна сета (UTC). None — если ещё не готов."""
    anchor = daily_set.generated_at
    if anchor is None:
        return None
    return anchor + DAILY_SET_TTL


def _is_expired(daily_set: DailyTaskSet) -> bool:
    """True, если сет старше 24 часов и должен быть помечен expired."""
    exp = _set_expires_at(daily_set)
    if exp is None:
        return False
    return datetime.utcnow() >= exp

# Единый сервис AI-проверки (общий с /api/check_adaptive_answer).
# Опциональный импорт — файла может не быть на проде.
try:
    from services.ai_tutor_review import review_attempt, solve_task
except ModuleNotFoundError:
    review_attempt = None
    solve_task = None

# DeepSeek-клиент берём опционально — если AI недоступен, review_attempt
# вернёт fallback с эталонным ответом из БД.
try:  # pragma: no cover — best-effort import
    from ai.deepseek_client import DeepSeekClient  # type: ignore
    _DEEPSEEK_AVAILABLE = True
except ImportError:
    DeepSeekClient = None  # type: ignore[assignment]
    _DEEPSEEK_AVAILABLE = False

logger = logging.getLogger(__name__)


def _save_solution_photos(user_id: int, images_b64: list) -> list:
    """USERS_STATS_V2: сохраняет фото решений в хранилище и возвращает список URL.
    Никогда не бросает — при любой ошибке возвращает то, что успело сохраниться."""
    urls = []
    if not images_b64:
        return urls
    try:
        import base64
        from services.storage import upload_photo, StorageError
        for b in images_b64[:3]:
            try:
                photo_bytes = base64.b64decode(b)
                url, _ = upload_photo(photo_bytes, user_id, 'image/jpeg')
                if url:
                    urls.append(url)
            except Exception as e:
                logger.warning('_save_solution_photos: image failed: %s', e)
    except Exception as e:
        logger.warning('_save_solution_photos: storage unavailable: %s', e)
    return urls


_DAILY_CHECK_TIMEOUT = 60


def _daily_check(**kwargs):
    """Keep outages out of student grades for both daily-task stores."""
    import concurrent.futures
    import math
    try:
        from services.solution_check_pipeline import check_solution
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            job = executor.submit(check_solution, entity_type='daily_task', **kwargs)
            verdict = job.result(timeout=_DAILY_CHECK_TIMEOUT)
        finally:
            # A context manager would wait for the worker even after a timeout.
            executor.shutdown(wait=False)
        if isinstance(verdict, dict) and verdict.get('ocr_failed'):
            return verdict
        if (not isinstance(verdict, dict) or verdict.get('ai_failure')
                or verdict.get('status', 'success') != 'success'
                or type(verdict.get('is_correct')) is not bool):
            logger.warning('No valid daily-task verdict')
            return None
        score = float(verdict.get('score', 0.0))
        if not math.isfinite(score):
            return None
        return dict(verdict, score=score)
    except concurrent.futures.TimeoutError:
        logger.warning('Daily-task check timed out')
    except Exception:
        logger.exception('Daily-task check failed')
    return None


def _retry_daily_check(*, saving=False):
    message = ('Не удалось сохранить результат.' if saving
               else 'Сейчас не получилось проверить решение.')
    return jsonify({
        'status': 'error', 'retryable': True,
        'message': message + ' Попробуй ещё раз. Не закрывай окно, чтобы сохранить введённое.',
    }), 503


def _daily_ocr_retry(verdict):
    """Offer the partial transcription, never a verdict or the reference solution."""
    ocr = verdict.get("ocr")
    draft = ocr.get("text") if isinstance(ocr, dict) else None
    data = {
        "status": "error",
        "ocr_failed": True,
        "message": verdict.get("feedback") or (
            "Не удалось разобрать, что написано на фото. "
            "Сфотографируй решение чётче или опиши шаги текстом."
        ),
    }
    if isinstance(draft, str) and draft.strip():
        data["ocr_text"] = draft.strip()
    response = jsonify(data)
    response.cache_control.no_store = True
    return response, 422


def _submit_bank_answer(task_id: int, issue):
    """AI-проверка и сохранение ответа на задачу из банка (DailyTaskBank).

    2026-09-14: раньше ответы на банковские задачи не сохранялись —
    после перезахода на страницу задачу можно было ответить заново.
    Сохраняем в BankIssue (user_answer/is_correct/answered_at).
    """
    from models import DailyTaskBank
    from services.probnik_daily import bank_task_media
    task = db.session.get(DailyTaskBank, task_id)
    if not task:
        return jsonify({"status": "error", "message": "Задача не найдена"}), 404

    if issue.user_answer is not None:
        # Уже отвечено — отдаём ранее сохранённые ответ и разбор, чтобы
        # фронт показал то же самое, что после ответа (а не пустую форму).
        from utils.math_text_fixer import wrap_bare_math as _wbm
        return jsonify({
            "status": "already_answered",
            "message": "На эту задачу уже отвечено.",
            "already_answered": True,
            "is_correct": bool(issue.is_correct),
            "user_answer": issue.user_answer or "",
            "feedback": issue.ai_feedback or "",
            "correct_answer": table_answer(task),
            # LATEX_FIX_V2: сырой текст решения (без md_render) — фронт
            # экранирует HTML и рендерит LaTeX через KaTeX. Раньше отдавали
            # готовый HTML, который экранировался фронтом и показывался
            # как видимый текст <p>/<br>.
            "solution": _wbm(table_solution(task)),
            **bank_task_media(task, answered=True),
        }), 409

    data = request.get_json(silent=True) or {}
    user_answer = (data.get("user_answer") or data.get("answer") or "").strip()
    user_solution = (data.get("user_solution") or "").strip()
    if not user_answer:
        return jsonify({"status": "error", "message": "Не указан ответ"}), 400

    raw_images = []
    single = data.get("solution_image_b64", "") or ""
    if single:
        raw_images.append(single)
    multi = data.get("solution_images_b64") or []
    if isinstance(multi, list):
        for it in multi:
            if isinstance(it, str) and it.strip():
                raw_images.append(it)
    images_b64 = [
        (b.split(",", 1)[-1] if b.startswith("data:") else b)
        for b in raw_images if b
    ]

    if not user_solution and not images_b64:
        return jsonify({
            "status": "error",
            "error": "Опиши решение или прикрепи фото.",
        }), 400

    _verdict = _daily_check(
        task_text=table_statement(task), correct_answer=table_answer(task),
        solution_ref=table_solution(task), user_answer=user_answer,
        user_solution=user_solution, images_b64=images_b64,
        difficulty_level=task.level or 1,
    )
    if _verdict is None:
        return _retry_daily_check()

    # 2026-09-15: фото не распозналось — не пишем «неверно», просим
    # переслать. Ответ не сохраняем, чтобы можно было попробовать ещё раз.
    if _verdict and _verdict.get("ocr_failed"):
        return _daily_ocr_retry(_verdict)

    is_correct = _verdict['is_correct']
    score = _verdict['score']
    feedback = _verdict.get('feedback') or ('Верно!' if is_correct else 'Посмотри разбор решения.')

    # ── Сохраняем в BankIssue ────────────────────────────────────────
    # ОДНА транзакция: ответ и +5 XP коммитятся вместе. Раньше было два
    # commit подряд — если между ними что-то падало, ответ сохранялся,
    # а XP терялся молча (баг 15.09: верный ответ без +5 в лидерборде).
    from datetime import datetime as _dt
    try:
        from services.daily_bank_link import claim_bank_answer, credit_answer
        if not claim_bank_answer(issue, user_answer[:4000]):
            db.session.rollback()
            return jsonify({"status": "conflict",
                            "message": "Ответ уже изменился. Обновите страницу."}), 409
        issue.user_answer = user_answer[:4000]
        issue.is_correct = is_correct
        issue.answered_at = _dt.utcnow()
        issue.ai_feedback = (feedback or "")[:8000]
        # USERS_STATS_V2: сохраняем фото решений, чтобы админ видел их
        if images_b64:
            _photo_urls = _save_solution_photos(current_user.id, images_b64)
            if _photo_urls:
                import json as _json_ph
                issue.solution_photos_json = _json_ph.dumps(_photo_urls)
        try:
            issue.time_spent_seconds = int(data.get("time_spent_seconds") or 0)
        except (TypeError, ValueError):
            issue.time_spent_seconds = 0

        if is_correct:
            credit_answer(issue, current_user.id)
        db.session.commit()
        _saved_ok = True
    except Exception as e:  # pragma: no cover
        db.session.rollback()
        _saved_ok = False
        # ГРОМКИЙ лог: потеря XP критична — должна сразу падать в мониторинг.
        logger.exception(
            "_submit_bank_answer: db commit failed — ответ и/или XP ПОТЕРЯНЫ task=%d user=%s: %s",
            task_id, getattr(current_user, "id", None), e,
        )

    if not _saved_ok:
        return _retry_daily_check(saving=True)

    # После commit ответа и XP, только для первой проверенной попытки.
    from services.probnik_daily import PROBNIK_BANK_PREFIX
    practice = not any((t or '').startswith(PROBNIK_BANK_PREFIX)
                       for t in (issue.subtopic, task.subtopic))
    if practice:
        try:
            from services.level_engine import record_result
            from services.daily_bank_keys import section_of_theme
            section = section_of_theme(issue.subtopic) or task.section
            record_result(current_user.id, section, issue.level, is_correct, daily=True)
        except Exception:
            db.session.rollback()
            logger.exception('Bank answer level update failed')

    # STREAK_V2: верный ответ на задачу из банка тоже засчитывает день —
    # только если ответ реально сохранён (не после rollback).
    try:
        if _saved_ok and is_correct:
            credit_streak_day(current_user.id, today_in_user_tz(), source="task")
            db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception("streak credit failed (bank answer)")

    # Текущая практика и старый долг закрывают только занятие своей даты.
    try:
        if practice and issue.issued_date:
            from curator import session_plan
            today = session_plan._today()
            if issue.issued_date == today:
                session_plan.maybe_complete_bank_practice(current_user.id, issue.id)
            elif issue.issued_date < today:
                session_plan.resolve_skipped_practice_for_date(current_user.id, issue.issued_date)
    except Exception:
        db.session.rollback()
        logger.exception("session_plan practice/debt completion failed (bank answer)")

    # LATEX_FIX_V2: сырой текст решения (без md_render) — фронт экранирует
    # и рендерит LaTeX через KaTeX сам, как для сгенерированных задач.
    return jsonify({
        "status": "success",
        "score": score,
        "feedback": feedback,
        "is_correct": is_correct,
        "correct_answer": table_answer(task),
        "user_answer": issue.user_answer or "",
        "solution": wrap_bare_math(table_solution(task)),
        **bank_task_media(task, answered=True),
    })


def _bank_progress(user_id: int, bank_items) -> dict:
    """Прогресс по банковским задачам дня: сколько уже отвечено."""
    from models import BankIssue
    total = len(bank_items)
    if not total:
        return {"completed": 0, "total": 0}
    task_ids = [t.id for t in bank_items]
    completed = BankIssue.query.filter(
        BankIssue.user_id == user_id,
        BankIssue.task_id.in_(task_ids),
        BankIssue.user_answer.isnot(None),
    ).count()
    return {"completed": completed, "total": total}


def _serialize_bank_items(user_id: int, bank_items) -> list:
    """Сериализует задачи банка для шаблона, подтягивая ответы ученика
    из bank_issues (2026-09-14: раньше всегда отдавали user_answer=None)."""
    from models import BankIssue
    task_ids = [t.id for t in bank_items]
    issues = {}
    if task_ids:
        rows = BankIssue.query.filter(
            BankIssue.user_id == user_id,
            BankIssue.task_id.in_(task_ids),
        ).all()
        issues = {r.task_id: r for r in rows}
    out = []
    for i, t in enumerate(bank_items):
        iss = issues.get(t.id)
        out.append({
            "id": t.id,
            "position": getattr(t, "position", None) or (i + 1),
            "task_text": wrap_bare_math(table_statement(t)),
            "text": wrap_bare_math(table_statement(t)),
            "correct_answer": table_answer(t),
            "solution": wrap_bare_math(table_solution(t)),
            "subtopic": t.subtopic or "",
            "topic": t.section or "",
            "difficulty": t.level or 1,
            "difficulty_level": t.level or 1,
            "user_answer": (iss.user_answer if iss else None),
            "is_correct": (iss.is_correct if iss else None),
            "is_answered": bool(iss and iss.user_answer),
            # 2026-09-15: ИИ-разбор сохраняем в БД — не теряем после выхода.
            "ai_feedback": (iss.ai_feedback if iss else None),
            "answered_at": (iss.answered_at.isoformat() if iss and iss.answered_at else None),
            "is_flagged": False,
            "is_calibration": False,
            "figure_url": None,
        })
    return out


def _attach_debt(data: dict, user_id: int) -> None:
    """P4 DEBT: положить блок долга в data дашборда задач дня.

    Без data['debt'] шаблон не отрисует «Открыть долги: N задач».
    Обновляет долги (миграция просроченных + выдача задач за пропуски)
    на ЛЮБОЙ ветке дашборда (включая выходной, день метода, blocked, no_set).
    Ошибки не роняют страницу: debt=None означает «долга нет».
    """
    try:
        from services.daily_debt import refresh_debt_for_user
        refresh_debt_for_user(user_id)
    except Exception as _ref_err:
        logger.warning("refresh_debt_for_user failed in _attach_debt: %s", _ref_err)
    try:
        # пропущенные занятия-практики → задачи из банка датой того дня,
        # чтобы долг можно было открыть (владелец, 05.11)
        from services.daily_debt import issue_tasks_for_skipped_lessons
        issue_tasks_for_skipped_lessons(user_id)
    except Exception as _skip_err:
        logger.warning("issue_tasks_for_skipped_lessons failed: %s", _skip_err)
    try:
        from services.daily_debt import get_debt_items
        debt_items = get_debt_items(user_id)
        if debt_items:
            # Группируем по дате выдачи
            from collections import defaultdict
            by_date: dict = defaultdict(list)
            for di in debt_items:
                by_date[di['issued_date'] or '?'].append(di)
            data['debt'] = {
                'total': len(debt_items),
                'by_date': [
                    {'date': d, 'count': len(tasks), 'tasks': tasks}
                    for d, tasks in sorted(by_date.items(), reverse=True)
                ],
            }
        # debt=None означает «долга нет» — в JSON останется None
    except Exception as _debt_err:
        logger.warning("get_debt_items failed: %s", _debt_err)


# ──────────────────────────────────────────────────────────────────────
# GET /daily_tasks
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/focus/variant", methods=["POST"])
@login_required
def open_focus_variant():
    """Открыть доступный вариант своей олимпиады без замены задач дня."""
    from services.security import validate_csrf
    from services.free_access import free_access_for
    from services.daily_olympiad import catalog_slug, practice_variants, user_olympiad
    from services.real_probnik import ensure_real_probnik
    from models import db

    if (current_user.role != 'student' or not free_access_for(current_user)
            or not validate_csrf(request.form.get('csrf_token'))):
        abort(403)
    focus = user_olympiad(current_user.id)
    if not focus:
        abort(400)
    code = request.form.get('code')
    selected = next((v for v in practice_variants(focus['slug'], focus['grade'])
                     if v['code'] == code), None)
    if not selected:
        abort(400)
    if not ensure_real_probnik(code, selected['variant'], catalog_slug(focus['slug'])):
        db.session.rollback()
        abort(503)
    db.session.commit()
    return redirect(url_for('olympiad.probnik', code=code), code=303)


@daily_tasks_bp.get("/lesson-progress")
@login_required
def lesson_progress():
    """Return only this learner's comparable results. No task text or peer data."""
    from services.daily_activity import lesson_progress as summarize
    from services.daily_olympiad import user_cycle_grade

    if current_user.role != 'student' or current_user.is_guest:
        abort(403)
    uid = current_user.id
    response = jsonify(summarize(uid, user_cycle_grade(uid)) or {})
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@daily_tasks_bp.route("/activity", methods=["POST"])
@login_required
def record_daily_activity():
    """Only store facts reconstructed from the signed exercise or owned assignment."""
    from services.daily_help import ARCHIVE_EVENTS, TASK_EVENTS, task_props
    from services.free_access import free_access_for
    from services.funnel import track
    from services.security import validate_csrf

    if current_user.role != "student" or not validate_csrf(request.form.get("csrf_token")):
        return jsonify(ok=False), 403
    event = request.form.get("event")
    if event in TASK_EVENTS:
        props = task_props(current_user.id, event, request.form.get("source"),
                           request.form.get("task_id", type=int))
    elif event in ARCHIVE_EVENTS and free_access_for(current_user):
        from services.daily_archive import exercise_props
        props = exercise_props(current_user.id, request.form.get("ticket"))
    else:
        return jsonify(ok=False), 400
    if props is None:
        return jsonify(ok=False), 409
    return jsonify(ok=track(event, props, user_id=current_user.id))


@daily_tasks_bp.route("/focus/review", methods=["POST"])
@login_required
def review_focus_exercise():
    """Самопроверка одной архивной задачи после ежедневной тренировки."""
    from flask import abort
    from services.daily_archive import exercise_review
    from services.free_access import free_access_for
    from services.security import validate_csrf

    if (current_user.role != "student" or not free_access_for(current_user)
            or not validate_csrf(request.form.get("csrf_token"))):
        abort(403)
    result = exercise_review(current_user.id, request.form.get("ticket"))
    if not result:
        return jsonify(error="unavailable"), 409
    response = jsonify(result)
    response.cache_control.no_store = True
    return response


@daily_tasks_bp.route("/focus", methods=["POST"])
@login_required
def choose_focus():
    """Выбор темы подготовки не выдаёт новый набор взамен начатого."""
    from services.security import validate_csrf
    from services.daily_olympiad import configure_daily_focus
    if current_user.role != 'student' or not validate_csrf(request.form.get('csrf_token')):
        abort(403)
    slug = request.form.get('slug')
    if slug is None or configure_daily_focus(current_user.id, slug) is None:
        abort(400, description='Для этого класса пока нет такого плана.')
    return redirect(url_for('daily_tasks.get_daily_tasks'), code=303)


def _hide_unanswered_solutions(data):
    """Do not put the reference answer in the initial dashboard or its JSON."""
    from services.daily_help import practice_hint

    def protect(row):
        hints = row.pop("hints", None)
        if row.get("is_answered"):
            return
        hint = practice_hint(row.get("task_text") or row.get("text"), hints)
        if hint:
            row["practice_hint"] = hint
        for key in ("correct_answer", "solution", "ai_feedback", "solution_figures",
                    "aux_reason", "aux_svg_path"):
            row.pop(key, None)
        # Legacy static diagrams can contain steps and even numerical answers.
        # Only explicit statement illustrations belong in the unanswered card.
        if row.get("figure_url") not in (row.get("condition_figures") or []):
            row.pop("figure_url", None)

    for row in data.get("items") or []:
        protect(row)
    for group in (data.get("debt") or {}).get("by_date") or []:
        for row in group.get("tasks") or []:
            protect(row)


@daily_tasks_bp.route("/", methods=["GET"])
@login_required
def get_daily_tasks():
    """Получить сегодняшний набор задач или статус генерации.

    * Если занятие не удалось подготовить, ученику показываем
      штатную ошибку с безопасным обновлением страницы.
    * Генерация -> 202 ``{"status": "generating", "progress_pct": ..., ...}``
    * Готов / частично -> 200 с полным набором задач
    """
    # 2026-11-01 (владелец): гейт «has_access() → 402 trial_expired» убран.
    # Пробный день — это премиум на 1 день; после истечения аккаунт
    # становится обычным бесплатником: задачи дня открыты по правилам
    # Free (лимиты — services.limits), а не «доступ закончился».
    user_id = current_user.id
    today = today_in_user_tz()

    # P4 DEBT: кнопка «Открыть долг» — на ЛЮБОМ варианте дашборда
    # (выходной, день метода, пробник, лимит и т.д.), а не только когда
    # готовы задачи дня (владелец, 05.11). Локальная обёртка докладывает
    # долг во все ранние возвраты ниже.
    from flask import render_template as _flask_render

    def render_template(tpl, **kw):  # noqa: F811
        _d = kw.get("data")
        if (tpl == "daily_tasks/daily_tasks_dashboard.html"
                and isinstance(_d, dict)
                and _d.get("status") != "teacher"
                and not _d.get("debt")):
            _attach_debt(_d, user_id)
        if tpl == "daily_tasks/daily_tasks_dashboard.html" and current_user.role == "student":
            # The review of an earlier assignment can also open on a mock-exam day.
            from services.security import get_csrf_token
            kw['focus_csrf'] = get_csrf_token()
        if (tpl == "daily_tasks/daily_tasks_dashboard.html"
                and current_user.role == "student" and isinstance(_d, dict)
                and not _d.get("probnik_code") and _d.get("status") != "probnik_assignment"):
            from services.daily_olympiad import user_cycle_grade, focus_choices
            grade = user_cycle_grade(user_id)
            kw['focus_grade'] = grade
            if _d.get('status') in ('ready', 'partial'):
                from services.daily_activity import recent_daily_activity
                kw['daily_activity'] = recent_daily_activity(user_id)
                # The set may have been created during this request. Use the
                # stored goal, stage and level even on the first rendering.
                from services.daily_olympiad import daily_context as issued_context
                _d['daily_context'] = issued_context(user_id)
            kw['focus_choices'] = focus_choices(grade, user_id)
            from services.daily_olympiad import practice_options
            from services.free_access import free_access_for
            slug = (_d.get('daily_context') or {}).get('slug')
            if slug and free_access_for(current_user):
                from services.practice_strategy import practice_strategy, prefer_stage
                from services.practice_reason import describe_practice
                strategy = practice_strategy(user_id, today)
                kw['practice_variants'] = prefer_stage(practice_options(slug, grade), strategy['stage'])
                kw['recommend_mock'] = strategy['recommend_mock']
                if _d.get('status') in ('ready', 'partial') and _d.get('items') and not _d.get('assignment') and not _d.get('parent_children'):
                    try:
                        from services.daily_olympiad import archive_example
                        from services.daily_archive import sign_exercise
                        kw['archive_example'] = archive_example(
                            _d['daily_context'], _d['items'], on_date=today, user_id=user_id,
                            set_grade=_d.get('class_level'),
                        )
                        kw['archive_ticket'] = sign_exercise(user_id, _d, kw['archive_example'])
                    except (OSError, ValueError, KeyError, TypeError):
                        logger.exception('Could not match an optional archive example')
                if not _d.get('parent_children'):
                    kw['practice_reason'] = describe_practice(_d, strategy, kw.get('archive_example'))
            if (not kw.get('archive_example') and _d.get('status') in ('ready', 'partial')
                    and _d.get('items') and not _d.get('assignment') and not _d.get('parent_children')
                    and free_access_for(current_user)):
                from services.daily_archive import saved_exercise
                saved = saved_exercise(user_id, _d)
                if saved:
                    kw['archive_example'], kw['archive_ticket'] = saved
        if tpl == "daily_tasks/daily_tasks_dashboard.html" and isinstance(_d, dict):
            _hide_unanswered_solutions(_d)
        return _flask_render(tpl, **kw)

    # ── SESSION_PLAN_V1: план 6 занятий и долги — на ЛЮБОМ варианте
    # дашборда (ранние возвраты ниже тоже рендерят этот шаблон).
    # Не-пилотам — {'active': False}, карточка не показывается.
    _teacher = getattr(current_user, "role", "student") == "teacher"
    _session_ctx = {"active": False} if _teacher else _session_plan_ctx(user_id)

    # День метода по плану 6 занятий (пилоты): срез-тест не требуется,
    # задачи дня не блокируем «Сначала — тест» (владелец, 26.10).
    _method_day = False
    try:
        from curator.session_plan import is_method_day as _ismd
        _method_day = not _teacher and bool(_ismd(user_id))
    except Exception:
        logger.exception("is_method_day failed")

    # ── OLYMPIAD_DAILY_V1: задачи дня — под выбранную олимпиаду. Контекст
    # (только чтение) собираем рано — он нужен всем веткам рендера, включая
    # учителя. МУТАЦИЯ (применение профиля к циклу) — строго после
    # teacher-guard ниже: цикл куратора учителя не трогаем.
    _daily_ctx = {'status': 'no_olympiad'}
    try:
        from services.daily_olympiad import daily_context as _dc
        _daily_ctx = _dc(user_id)
    except Exception:
        logger.exception("daily_tasks: olympiad daily context failed")

    # ── PARENT_CHILDREN_DAILY_V1: кнопка «К задачам дня ребёнка» на
    # дашборде. Показываем только для подтверждённых ParentChildLink —
    # та же политика приватности, что и в /parent (pending не считается).
    # Контекст нужен ВСЕМ веткам рендера (включая teacher-guard выше).
    _parent_children: list = []
    try:
        if current_user.is_authenticated:
            from models import ParentChildLink
            _plinks = ParentChildLink.query.filter_by(
                parent_id=current_user.id, status='accepted',
            ).all()
            _parent_children = [{'id': lnk.child_id} for lnk in _plinks]
    except Exception:
        logger.exception("daily_tasks: parent children ctx failed")

    # ── TEACHER: задачи дня — практика учеников; учителю набор не выдаётся,
    # лимиты и цикл куратора для роли teacher не трогаем вообще. ──────────
    if _teacher:
        data = {
            "status": "teacher",
            "daily_set_id": None,
            "target_date": today.isoformat(),
            "message": (
                "Задачи дня выдаются ученикам — в аккаунте учителя "
                "задач дня нет."
            ),
            "class_level": None,
            "summary": None,
            "generated_at": None,
            "total_cost_usd": None,
            "progress": {"completed": 0, "total": 0},
            "items": [],
        }
        return render_template(
            "daily_tasks/daily_tasks_dashboard.html",
            data={**data, "session": data.get("session") or _session_ctx, "theme_today": _theme_for_day(today, None), "daily_context": _daily_ctx, "parent_children": _parent_children},
        )

    # ── OLYMPIAD_DAILY_V1 (мутация): применяем профиль олимпиады к циклу
    # лениво — идемпотентно, после teacher-guard. Ошибка применения не
    # ломает страницу: статус честно отразится как pending/no_profile.
    try:
        from curator.monthly_cycle import apply_olympiad_cycle as _aoc
        _aoc(current_user.id)
        # контекст мог измениться (профиль применился) — перечитываем
        from services.daily_olympiad import daily_context as _dc2
        _daily_ctx = _dc2(current_user.id)
    except Exception:
        logger.exception("daily_tasks: apply_olympiad_cycle failed")

    # ── LIMITS_V1: мягкие лимиты Free (3 задачи / 1 ИИ-разбор в день, МСК) ──
    # Лимит действует только при resolve_access=free И apply_limits=True;
    # PAYWALL_MODE=off выключает немедленно. Списание — атомарный try_consume.
    # Повторное открытие того же набора и задачи из долга лимит НЕ расходуют.
    from services import limits as _limits_svc
    _lctx = _limits_svc.daily_context(current_user)

    def _render_limit_reached():
        """HTML-отказ: partial, текущая задача не теряется, редиректа нет."""
        from services.ab import log_limit_shown
        try:
            log_limit_shown(current_user)
        except Exception:
            pass
        _ntasks = _limits_svc.free_tasks_per_day()
        _nai = _limits_svc.free_ai_per_day()
        _resets_human = "00:00 по Москве"
        try:
            from datetime import datetime as _dt_l
            _lctx["resets_human"] = _dt_l.fromisoformat(
                _lctx.get("resets_at") or ""
            ).strftime("%d.%m.%Y в %H:%M") + " МСК"
        except Exception:
            _lctx["resets_human"] = _resets_human
        _tasks_word = 'задача' if _ntasks == 1 else 'задачи'
        data = {
            "status": "limit_reached",
            "daily_set_id": None,
            "target_date": today.isoformat(),
            "message": (
                f"Бесплатный план: {_ntasks} {_tasks_word} и {_nai} ИИ-разбор в день. "
                "Доступ восстановится в 00:00 по Москве."
            ),
            "class_level": None,
            "summary": None,
            "generated_at": None,
            "total_cost_usd": None,
            "progress": {"completed": 0, "total": 0},
            "items": [],
            "limit_reached": True,
            "limit_ctx": _lctx,
        }
        return render_template(
            "daily_tasks/daily_tasks_dashboard.html",
            data={**data, "session": data.get("session") or _session_ctx, "theme_today": _theme_for_day(today, None), "daily_context": _daily_ctx, "parent_children": _parent_children},
        ), 402

    def _limit_cap_for_new_set():
        """Атомарно резервировать задачи нового набора. Возвращает:
        None — лимит не активен / набор уже есть (без списания);
        int>=0 — сколько задач можно выдать (списано); -1 — лимит исчерпан."""
        if not _lctx.get("active"):
            return None
        from models import BankIssue
        from daily_tasks.models import DailyTaskSet as _DTS
        already = (
            _DTS.query.filter_by(user_id=user_id, target_date=today).first() is not None
            or BankIssue.query.filter_by(user_id=user_id, issued_date=today).first() is not None
        )
        if already:
            return None  # повторное открытие не списывает
        if _lctx["tasks_remaining"] <= 0:
            # Самовосстановление (LIMITS_V1): бюджет задач уже списан, но
            # набора дня нет — выдача потерялась (сет удалён очисткой и т.п.).
            # Бесплатник не должен видеть окно лимита ВМЕСТО своей задачи
            # дня: возвращаем одну задачу и выдаём её (списание повторится).
            try:
                _limits_svc.refund(user_id, "free_tasks", 1, day=_lctx.get("usage_date"))
                _lctx["tasks_remaining"] = 1
            except Exception:
                return -1
        cap = _lctx["tasks_remaining"]
        if not _limits_svc.try_consume(user_id, "free_tasks", _lctx["tasks_limit"],
                                       n=cap, day=_lctx.get("usage_date")):
            # конкурентный запрос списал одновременно: возможно, набор уже создан
            if (_DTS.query.filter_by(user_id=user_id, target_date=today).first() is not None
                    or BankIssue.query.filter_by(user_id=user_id, issued_date=today).first() is not None):
                return None
            return -1
        return cap

    def _refund_unused(cap, issued):
        """Выдали меньше резерва — вернуть разницу (день не теряем)."""
        if cap and issued is not None and issued < cap:
            try:
                _limits_svc.refund(user_id, "free_tasks", cap - issued, day=_lctx.get("usage_date"))
            except Exception:
                pass

    # ── T8 streak: check on open ────────────────────────────────────
    streak = check_streak_on_open(user_id, today)

    # ── Lazy-init цикла: если анкета пройдена, но месячного цикла ещё нет ──
    # (например, пользователь прошёл анкету до деплоя этих фиксов), создаём
    # цикл здесь, чтобы /daily_tasks показал «Сначала пройди утренний срез»,
    # а не «Задач пока нет».
    try:
        from curator.monthly_cycle import get_cycle_info, build_or_get_cycle
        _cycle_probe = get_cycle_info(user_id)
        if not _cycle_probe.get('active'):
            from models_curator import CuratorState
            _cs = CuratorState.query.filter_by(user_id=user_id).first()
            _intake_done = False
            _grade = None
            if _cs is not None:
                import json as _json_li
                _raw = getattr(_cs, 'prep_state', None)
                _ps = None
                if isinstance(_raw, dict):
                    _ps = _raw
                elif isinstance(_raw, str):
                    try:
                        _ps = _json_li.loads(_raw)
                    except Exception:
                        _ps = None
                if isinstance(_ps, dict):
                    _intake_done = bool((_ps.get('intake') or {}).get('completed'))
                _grade = getattr(_cs, 'grade', None)
            if _intake_done:
                if _grade is None:
                    from models import User
                    _u = User.query.get(user_id)
                    _grade = getattr(_u, 'preferred_grade', None) or getattr(_u, 'class_level', None) if _u else None
                if _grade:
                    try:
                        build_or_get_cycle(user_id, int(_grade))
                    except Exception:
                        pass
    except Exception:
        pass

    # ── Цикл месяца: реальная тема дня + блокировка срезом ──────────
    # 2026-11-01 (владелец): тест — функция Premium. Пользователям, которым
    # тест недоступен (не пилот, без активной Premium-подписки/пробного дня),
    # задачи дня тестом НЕ блокируем — выдаём задачи как обычно.
    _test_required = can_take_theme_test(current_user)
    from services.free_access import free_access_enabled
    keep_practice = False
    if (free_access_enabled() or _daily_ctx.get('status') == 'stale_set') and (
            _test_required or _method_day or _session_ctx.get('today_rest')):
        # При переходе на новый план не прячем уже выданный набор за тестом.
        from models import BankIssue
        if (DailyTaskSet.query.filter_by(user_id=user_id, target_date=today)
                .filter(DailyTaskSet.status.in_(('ready', 'partial'))).first()
                or BankIssue.query.filter_by(user_id=user_id, issued_date=today).first()):
            _test_required = False
            _method_day = False
            keep_practice = True
    cycle_info = {}
    blocked = False
    blocked_theme_title = None
    try:
        from curator.monthly_cycle import get_cycle_info
        cycle_info = get_cycle_info(user_id)
        if cycle_info.get('active') and cycle_info.get('blocked') and not cycle_info.get('finished'):
            blocked = True
            _ct = cycle_info.get('current_theme', '')
            from daily_tasks.monthly_plan import subtopic_title as _stt
            blocked_theme_title = _stt(_ct) if _ct else 'тема дня'
    except Exception:
        pass

    # ── Реальная тема дня из цикла (fallback на ротацию) ────────────
    real_theme_title = None
    if cycle_info.get('current_theme'):
        try:
            from daily_tasks.monthly_plan import subtopic_title as _stt2
            real_theme_title = _stt2(cycle_info['current_theme'])
        except Exception:
            pass
    if not real_theme_title:
        real_theme_title = _theme_for_day(today, None)

    # ── PROBNIK_ASSIGN_V1 (07.11.2026, владелец): назначенный на сегодня
    # пробник (services/probnik_assign) приоритетнее всего — занятия,
    # выходного по расписанию, среза: вместо «Сегодня выходной» ученик
    # видит карточку пробника со «Старт» и «Сменить пробник».
    try:
        from services import probnik_assign as _pa_svc
        _pa = _pa_svc.for_date(user_id, today)
        if _pa is not None:
            _pa_svc.refresh(_pa)
            _pa_data = {
                "status": "probnik_assignment",
                "daily_set_id": None,
                "target_date": today.isoformat(),
                "message": None,
                "class_level": _pa.grade,
                "summary": None,
                "generated_at": None,
                "total_cost_usd": None,
                "progress": {"completed": 0, "total": 0},
                "items": [],
                "assignment": {
                    "id": _pa.id,
                    "title": _pa.title,
                    "status": _pa.status,
                    "intro": _pa_svc.intro_for(_pa),
                    "hours": _pa_svc.hours_text(_pa.duration_minutes),
                    "task_count": len(_pa_svc.tasks_of(_pa)),
                    "total_score": _pa.total_score,
                    "max_score": _pa.max_score,
                    "url": f"/probnik-assign/{_pa.id}",
                    "can_swap": _pa_svc.variant_nav(_pa)["can_next"],
                    "can_prev": _pa_svc.variant_nav(_pa)["can_prev"],
                },
            }
            return render_template(
                "daily_tasks/daily_tasks_dashboard.html",
                data={**_pa_data, "session": _session_ctx,
                      "theme_today": _theme_for_day(today, None),
                      "daily_context": _daily_ctx},
            )
    except Exception:
        logger.exception("daily_tasks: probnik assignment failed")

    # ── PROBNIK_DAILY_V1 (02.11.2026, владелец): занятие-пробник выдаёт
    # задачи НАЗНАЧЕННОГО варианта прямо в задачах дня — из каталога
    # олимпиад, с условием, ответом и решением; сверху в сводке — что за
    # пробник: олимпиада, год, класс. Ответы идут через конвейер банка
    # (bank_issues). Занятие засчитывается, когда отвечены все задачи
    # варианта. Не день пробника / вариант не назначен — обычная выдача.
    # ВАЖНО: проверяем ДО блокировки «Сначала — тест» (владелец, 02.11):
    # в день пробника срез-тест по теме дня не блокирует выдачу —
    # ученик пишет олимпиаду, а не проходит тест.
    try:
        from services.probnik_daily import get_probnik_day_data
        _probnik_day = get_probnik_day_data(user_id, today)
    except Exception:
        logger.exception("daily_tasks: probnik day failed")
        _probnik_day = None
    if _probnik_day:
        return render_template(
            "daily_tasks/daily_tasks_dashboard.html",
            data={**_probnik_day, "session": _session_ctx,
                  "theme_today": _theme_for_day(today, None),
                  "daily_context": _daily_ctx},
        )

    # ── PILOT_SCHEDULE_DAYS_V1: сегодня выходной — на дашборде НИЧЕГО
    # (владелец, 03.11): ни карточки «Сначала — тест», ни метода, ни задач
    # дня. Баннер плана сверху сам показывает «Сегодня выходной — отдыхай».
    # Пробник выше по коду приоритетнее расписания: назначение куратора
    # не прячется за выходным.
    if _session_ctx.get('today_rest') and not keep_practice:
        data = {
            "status": "rest_day",
            "daily_set_id": None,
            "target_date": today.isoformat(),
            "message": "Сегодня выходной по твоему расписанию.",
            "class_level": None,
            "summary": None,
            "generated_at": None,
            "total_cost_usd": None,
            "progress": {"completed": 0, "total": 0},
            "items": [],
        }
        return render_template(
            "daily_tasks/daily_tasks_dashboard.html",
            data={**data, "session": _session_ctx, "theme_today": real_theme_title, "daily_context": _daily_ctx},
        )

    if _session_ctx.get("active") and not _method_day and not _parent_children:
        from .logic_routes import start_page
        intro = start_page(today, _session_ctx, blocked and _test_required)
        if intro is not None:
            return intro
        if current_user.role == 'student' and free_access_enabled():
            from services.logic_start import enrollment
            starter = enrollment(user_id)
            if starter and starter.finished:
                _session_ctx["intro_passed"] = starter.promoted
                _session_ctx["intro_transition"] = starter.finished == today

    # ── BLOCKED: если в первую неделю срез не пройден — блокируем
    # выдачу задач дня ДО обращения к банку (иначе банк вернёт
    # plan_missing/empty и пользователь не увидит требование среза). ──
    if blocked and not _method_day and _test_required:
        data = {
            "status": "blocked",
            "daily_set_id": None,
            "target_date": today.isoformat(),
            "message": (
                f"До получения задач дня нужно пройти тест: "
                f"«{blocked_theme_title}». 5 задач, примерно 15 минут."
            ),
            "class_level": None,
            "summary": None,
            "generated_at": None,
            "total_cost_usd": None,
            "progress": {"completed": 0, "total": 0},
            "items": [],
            "blocked": True,
            "blocked_theme": cycle_info.get('current_theme'),
            "blocked_theme_title": blocked_theme_title,
            "probe_url": "/prep/probe",
        }
        return render_template(
            "daily_tasks/daily_tasks_dashboard.html",
            data={**data, "session": data.get("session") or _session_ctx, "theme_today": real_theme_title, "daily_context": _daily_ctx, "parent_children": _parent_children},
        )

    # ── День метода (пилоты): задачи дня НЕ выдаются и не генерируются —
    # занятие дня = разбор метода + 3 дипсиковые задачи на странице
    # метода, куда ведёт кнопка «Изучить метод» (владелец, 26.10).
    # Ветку держим ДО блока банка и pick_daily_set, чтобы сет не создавался.
    if _method_day:
        data = {
            "status": "method_day",
            "daily_set_id": None,
            "target_date": today.isoformat(),
            "message": "Сегодня — день метода: разбор и 3 задачи по методу.",
            "class_level": None,
            "summary": None,
            "generated_at": None,
            "total_cost_usd": None,
            "progress": {"completed": 0, "total": 0},
            "items": [],
        }
        # wants_html захардкожен True выше по файлу (браузеры шлют Accept: */*)
        return render_template(
            "daily_tasks/daily_tasks_dashboard.html",
            data={**data, "session": _session_ctx,
                  "theme_today": _theme_for_day(today, None), "daily_context": _daily_ctx, "parent_children": _parent_children},
        )

    # ── BANK: задачи дня выдаются из предзаполненного банка ─────────
    # build_daily_set сам пишет выданное в bank_issues и идемпотентен
    # по (user_id, issued_date). Флаги plan_missing/bank_exhausted/
    # bank_empty дают код 200 с русским текстом.
    # ── BANK: предзаполненный daily_task_bank (заливает человек). ──────
    # Если банк пуст (bank_empty) или план месяца не задан в
    # UserSubtopicAssignment (plan_missing), НЕ показываем empty-state:
    # проваливаемся ниже к pick_daily_set — ротации по monthly_cycle +
    # FORMYLA_BANK.jsonl, которая умеет выдать задачи дня.
    def _unavailable(reason, *, probe=False):
        # Только служебный код причины из приложения, без текста задачи,
        # ошибок внешних систем и идентификатора ученика.
        logger.warning("daily_tasks: no_set reason=%s", reason)
        student = current_user.role == "student"
        probe = bool(student and probe and _test_required)
        data = {
            "status": "blocked" if probe else ("failed" if student else "no_set"),
            "daily_set_id": None, "target_date": today.isoformat(),
            "message": ("Пройди тест по теме дня. 5 задач, примерно 15 минут."
                        if probe else "Не удалось подготовить занятие."),
            "class_level": None, "summary": None, "generated_at": None,
            "total_cost_usd": None, "progress": {"completed": 0, "total": 0},
            "items": [], "session": _session_ctx, "theme_today": real_theme_title,
            "daily_context": _daily_ctx, "parent_children": _parent_children,
        }
        if probe:
            data.update(blocked=True, probe_url="/prep/probe")
        return render_template("daily_tasks/daily_tasks_dashboard.html", data=data)

    # Один резерв на оба источника. До окончательного выбора не возвращаем
    # его в лимит, иначе второй запрос может занять те же места.
    _cap = _limit_cap_for_new_set()
    if _cap == -1:
        return _render_limit_reached()
    _reserved = _cap

    def _settle(issued):
        nonlocal _reserved
        if _reserved is not None:
            _refund_unused(_reserved, issued)
            _reserved = None

    try:
        from services.bank_daily import dashboard_practice
        _bank = dashboard_practice(user_id, today, _daily_ctx, max_items=_cap)
        if _bank.get("items"):
            _settle(len(_bank["items"]))
        if _bank.get("bank_empty"):
            logger.info(
                "daily_tasks: bank_empty для user=%d — fallback на pick_daily_set",
                user_id,
            )
        elif _bank.get("plan_missing"):
            logger.info(
                "daily_tasks: plan_missing для user=%d — fallback на pick_daily_set",
                user_id,
            )
        else:
            if _bank.get("bank_exhausted"):
                logger.warning(
                    "daily_tasks: bank_exhausted для user=%d date=%s, выдано %d задач",
                    user_id, today, len(_bank.get("items", [])),
                )
            _bank_items = _bank.get("items", [])
            if _bank_items:
                _bank_data = {
                    "status": "ready" if _bank_items else "partial",
                    "daily_set_id": None,
                    "target_date": today.isoformat(),
                    "class_level": None,
                    "summary": None,
                    "generated_at": None,
                    "total_cost_usd": None,
                    "bank_exhausted": bool(_bank.get("bank_exhausted")),
                    "progress": _bank_progress(user_id, _bank_items),
                    "items": _serialize_bank_items(user_id, _bank_items),
                }
                # P4 DEBT: банк — тоже дашборд; без refresh+data['debt'] блок
                # «Открыть долг» пропадал у всех, кто на банке (03.11 — вернуть).
                try:
                    from services.daily_debt import refresh_debt_for_user
                    refresh_debt_for_user(user_id)
                except Exception as _debt_err:
                    logger.warning("daily_debt refresh failed for user=%d: %s", user_id, _debt_err)
                _attach_debt(_bank_data, user_id)
                return render_template(
                    "daily_tasks/daily_tasks_dashboard.html",
                    data={**_bank_data, "session": _session_ctx, "theme_today": real_theme_title, "daily_context": _daily_ctx, "parent_children": _parent_children},
                )
    except Exception as _bank_err:
        db.session.rollback()
        logger.exception("daily_tasks: build_daily_set failed for user=%d: %s", user_id, _bank_err)

    # ── всегда отдаём HTML (страница, а не API) ──────────────────────
    # Браузеры шлют Accept: */*, что совпадает с application/json,
    # поэтому accept_json ложно срабатывает. Фикс: всегда HTML.
    wants_html = True

    daily_set: DailyTaskSet | None = DailyTaskSet.query.filter_by(
        user_id=user_id,
        target_date=today,
    ).first()

    if daily_set is not None:
        _settle(0)  # набор уже существовал или появился в другом запросе

    # ── P4 DEBT: при первом заходе ученика обновляем долг ────────────────
    try:
        from services.daily_debt import refresh_debt_for_user
        refresh_debt_for_user(user_id)
    except Exception as _debt_err:
        logger.warning("daily_debt refresh failed for user=%d: %s", user_id, _debt_err)

    # ── 24h-TTL: если сет старше 24 часов от generated_at — помечаем
    # expired «лениво» прямо в этом запросе.
    # P4: ПЕРЕД expire мигрируем нерешённые задачи в долг.
    if (
        daily_set
        and daily_set.status not in ("expired", "generating")
        and _is_expired(daily_set)
    ):
        # Мигрируем нерешённое этого сета в долг перед expire
        try:
            from services.daily_debt import migrate_to_debt
            migrate_to_debt(user_id, daily_set.target_date + __import__('datetime').timedelta(days=1))
        except Exception:
            pass
        try:
            daily_set.status = "expired"
            db.session.commit()
            logger.info(
                "DailyTaskSet #%s expired (>24h since generated_at=%s)",
                daily_set.id, daily_set.generated_at,
            )
        except Exception:  # pragma: no cover
            db.session.rollback()
        daily_set = None

    # ── Пробный день / Premium: сет выдан по капу Free (1 задача),
    #    после активации платного доступа досдаём недостающие задачи.
    #    Ответы/прогресс не трогаем (прод-инцидент 2026-11-19: весь
    #    пробный день ученик видел «ВЫПОЛНЕНО 1/1» вместо нормы).
    if daily_set is not None and _daily_ctx.get('status') != 'stale_set':
        try:
            _added = services.top_up_undersized_set_for_paid(current_user)
            if _added:
                logger.info(
                    "daily_tasks: top-up +%d задач для user=%d (paid/trial)",
                    _added, user_id)
                daily_set = DailyTaskSet.query.filter_by(
                    user_id=user_id, target_date=today).first()
        except Exception as _topup_err:
            logger.warning("daily_tasks: top-up failed user=%d: %s",
                           user_id, _topup_err)

    # ── BLOCKED: morning probe not done ─────────────────────────────────
    # Проверяем monthly cycle: если probe ещё не пройден — блокируем задачи дня
    blocked = False
    blocked_theme = None
    blocked_theme_title = None
    try:
        from curator.monthly_cycle import get_cycle_info
        cycle = get_cycle_info(user_id)
        if cycle.get('active') and cycle.get('blocked') and not cycle.get('finished'):
            blocked = True
            blocked_theme = cycle.get('current_theme', '')
            from daily_tasks.monthly_plan import subtopic_title
            blocked_theme_title = subtopic_title(blocked_theme) if blocked_theme else 'тема дня'
    except Exception:
        pass

    if blocked and not _method_day and _test_required:
        _settle(0)
        data = {
            "status": "blocked",
            "daily_set_id": None,
            "target_date": today.isoformat(),
            "message": (
                f"Сначала тест: «{blocked_theme_title}». "
                f"5 задач, примерно 15 минут."
            ),
            "class_level": None,
            "summary": None,
            "generated_at": None,
            "total_cost_usd": None,
            "progress": {"completed": 0, "total": 0},
            "items": [],
            "blocked": True,
            "blocked_theme": blocked_theme,
            "blocked_theme_title": blocked_theme_title,
            "probe_url": "/prep/probe",
        }
        if wants_html:
            return render_template("daily_tasks/daily_tasks_dashboard.html", data={**data, "session": data.get("session") or _session_ctx, "theme_today": _theme_for_day(today, data.get("class_level")), "daily_context": _daily_ctx, "parent_children": _parent_children})
        return jsonify({
            "status": "blocked",
            "message": data["message"],
            "probe_url": "/prep/probe",
        }), 200

    if not daily_set:
        from models import BankIssue
        # Пустой ответ банка ещё не означает, что ничего не выдано.
        # Например, сохранение прошло, а сериализация сорвалась.
        issued = BankIssue.query.filter_by(user_id=user_id, issued_date=today).count()
        if issued:
            _settle(issued)
            return _unavailable("bank_already_issued")
        if today_in_user_tz() != today:
            _settle(0)
            return _unavailable("date_changed")
        if _lctx.get("active") and not _cap:
            return _unavailable("existing_source_changed")

        try:
            from services.daily_task_rotation import pick_daily_set
            selection = pick_daily_set(user_id, force_regenerate=False, max_tasks=_cap) or {}
        except Exception:
            db.session.rollback()
            logger.exception("daily_tasks: pick_daily_set failed")
            selection = {"empty_reason": "rotation_exception"}

        # Даже после сбоя записи другой запрос мог уже сохранить набор.
        daily_set = DailyTaskSet.query.filter_by(user_id=user_id, target_date=today).first()
        if not daily_set:
            _settle(0)
            if selection.get("probe_required"):
                return _unavailable("probe_required", probe=True)
            reason = selection.get("empty_reason") or "missing_after_selection"
            return _unavailable(reason)
        if _reserved is not None:
            _settle(DailyTaskItem.query.filter_by(daily_set_id=daily_set.id).count())

    # ── генерация в процессе ─────────────────────────────────────────
    if daily_set.status == "generating":
        job = DailyGenerationJob.query.filter_by(
            user_id=user_id,
            target_date=today,
        ).first()

        # FIX: сет застрял в 'generating', но активного джоба нет.
        # Бывает после рестарта gunicorn: поток умер, сет остался generating,
        # фронт делает job_status -> 404 -> location.reload() = бесконечный
        # рефреш. Размораживаем сет в failed и СРАЗУ проваливаемся в ветку
        # failed/ready ниже (не отдаём status=generating, иначе фронт снова
        # пойдёт в polling -> 404 -> reload).
        if job is None:
            try:
                daily_set.status = "failed"
                daily_set.reason_summary = (
                    "[ERROR] Генерация прервана - попробуйте ещё раз"
                )
                daily_set.generated_at = datetime.utcnow()
                db.session.commit()
                logger.warning(
                    "daily_tasks: un-stuck generating set #%s (no job) -> failed",
                    daily_set.id,
                )
            except Exception as _unstuck_err:
                db.session.rollback()
                logger.warning("daily_tasks: un-stuck failed: %s", _unstuck_err)
        if job is not None:
            # считаем примерное ETA (если знаем, когда начали)
            eta_seconds = None
            elapsed_seconds = None
            started_at_iso = None
            if job and job.started_at:
                elapsed = (datetime.utcnow() - job.started_at).total_seconds()
                eta_seconds = max(0, int(90 - elapsed))  # ~90 секунд в среднем
                elapsed_seconds = max(0, int(elapsed))
                # started_at в БД хранится как datetime.utcnow() (naive UTC).
                # Отдаём ISO-строку с явным суффиксом 'Z', чтобы JS
                # Date.parse(...) корректно интерпретировал её как UTC.
                started_at_iso = job.started_at.isoformat() + "Z"

            data = {
                "status": "generating",
                "daily_set_id": daily_set.id,
                "target_date": today.isoformat(),
                "progress_pct": job.progress_pct if job else 0,
                "current_step": job.current_step if job else None,
                "eta_seconds": eta_seconds,
                # Fix «прошло X:XX» сбрасывается при F5: отдаём серверное
                # время старта (UTC, ISO с 'Z') + уже посчитанное elapsed,
                # чтобы JS-таймер мог восстановиться с правильной отметки.
                "started_at": started_at_iso,
                "elapsed_seconds": elapsed_seconds,
                "class_level": None,
                "summary": None,
                "generated_at": None,
                "total_cost_usd": None,
                "progress": {"completed": 0, "total": 0},
                "items": [],
            }
            if wants_html:
                return render_template("daily_tasks/daily_tasks_dashboard.html", data={**data, "session": data.get("session") or _session_ctx, "theme_today": _theme_for_day(today, data.get("class_level")), "daily_context": _daily_ctx, "parent_children": _parent_children})
            return jsonify({
                "status": "generating",
                "daily_set_id": daily_set.id,
                "progress_pct": job.progress_pct if job else 0,
                "current_step": job.current_step if job else None,
                "eta_seconds": eta_seconds,
                "started_at": started_at_iso,
                "elapsed_seconds": elapsed_seconds,
            }), 202

    # ── failed / ready / partial ─────────────────────────────────────
    # пользуемся сервисной функцией, которая уже умеет сериализовать
    svc_data = services.get_daily_tasks(user_id)
    if svc_data.get("status") == "no_set":
        return _unavailable("missing_on_read")

    # добавляем вычисляемое поле progress
    items = svc_data.get("items", [])
    completed = sum(
        1 for it in items if it.get("user_answer") is not None
    )

    # Для failed-сета подтягиваем error_message из джоба — фронт покажет его
    # в understandable виде, плюс кнопку «Попробовать снова».
    error_message = None
    if svc_data.get("status") == "failed":
        job = DailyGenerationJob.query.filter_by(
            user_id=user_id, target_date=today,
        ).first()
        if job and job.error_message:
            error_message = job.error_message

    # ── Completeness-баннер: считаем сколько задач калибровочные ─────
    # (для UI достаточно: число калибровочных / общее число задач).
    calibration_items_count = sum(
        1 for it in items if it.get("is_calibration")
    )
    has_calibration = calibration_items_count > 0

    expires_at_dt = _set_expires_at(daily_set)
    data = {
        "date": today.isoformat(),
        "status": svc_data["status"],
        "daily_set_id": svc_data["daily_set_id"],
        "target_date": svc_data.get("target_date"),
        "class_level": daily_set.class_level,
        "summary": svc_data.get("reason_summary"),
        "generated_at": svc_data.get("generated_at"),
        # 24h-окно: ISO-строка момента, когда задачи протухнут.
        # Фронт использует это значение для обратного отсчёта вверху страницы.
        "expires_at": expires_at_dt.isoformat() + "Z" if expires_at_dt else None,
        "ttl_seconds": int(DAILY_SET_TTL.total_seconds()),
        "total_cost_usd": svc_data.get("total_cost_usd"),
        "error_message": error_message,
        "progress": {
            "completed": completed,
            "total": len(items),
        },
        "items": items,
        # PR percent_to_level + calibration
        "calibration_items_count": calibration_items_count,
        "has_calibration": has_calibration,
        # подсказка на которой страницу идти за тестами (для баннера)
        "adaptive_tests_url": "/adaptive_test_simple",
    }

    # ── P4 DEBT: добавляем долг в data ──────────────────────────────────
    _attach_debt(data, user_id)

    # ──   Monthly plan (prep_plan from CuratorState) ────────────
    plan_data = _build_monthly_plan_data(user_id, today)
    if plan_data:
        data["plan_data"] = plan_data

    # ── T8 streak data for template ──────────────────────────────────
    streak_rec = get_or_create_streak(user_id)
    data["streak"] = {
        "current_streak": streak_rec.current_streak or 0,
        "max_streak": streak_rec.max_streak or 0,
        "days_off_available": streak_rec.days_off_available or 0,
    }

    # ── SESSION_PLAN_V1 (26.10.2026): текущее занятие ротации 1-из-6
    # (пилоты: метод → 4 практики → пробник). Неактивно для остальных.
    data["session"] = _session_ctx

    if wants_html:
        return render_template("daily_tasks/daily_tasks_dashboard.html", data={**data, "theme_today": real_theme_title, "daily_context": _daily_ctx, "parent_children": _parent_children})
    _hide_unanswered_solutions(data)
    return jsonify(data), 200


def _build_monthly_plan_data(user_id: int, today: date) -> Optional[Dict[str, Any]]:
    """Построить plan_data для календаря подтем из CuratorState.prep_plan.

    Возвращает dict с ключами:
        current_month (int) — 1-based номер текущего месяца
        today_subtopic (str) — русское название подтемы дня
        today_subtopic_slug (str) — slug подтемы дня
        months (list) — список месяцев с подтемами
        anchor_date (str) — дата якоря
        grade (int) — класс
    или None, если у пользователя нет curator_state или плана.
    """
    from models_curator import CuratorState as _CS
    try:
        cs: Optional[_CS] = _CS.query.filter_by(user_id=user_id).first()
        if not cs or not cs.grade:
            return None
        grade = cs.grade
        plan = get_or_build_plan(cs, grade, today)
        if not plan or not plan.get("months"):
            return None

        current_month = current_month_index(plan, today)
        today_subtopic_slug = pick_day_subtopic(plan, today)
        today_subtopic_title = subtopic_title(today_subtopic_slug) if today_subtopic_slug else None

        months_data = []
        for m in plan.get("months", []):
            subs = []
            for slug in m.get("subtopics", []):
                subs.append({
                    "slug": str(slug),
                    "title": subtopic_title(str(slug)),
                })
            months_data.append({
                "index": m["index"],
                "subtopics": subs,
            })

        return {
            "current_month": current_month,
            "today_subtopic": today_subtopic_title,
            "today_subtopic_slug": today_subtopic_slug,
            "months": months_data,
            "anchor_date": plan.get("anchor_date"),
            "grade": grade,
        }
    except Exception as exc:
        logger.warning("[monthly_plan] _build_monthly_plan_data failed: %s", exc, exc_info=True)
        return None


# ──────────────────────────────────────────────────────────────────────
# POST /daily_tasks/<item_id>/submit
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/<int:item_id>/submit", methods=["POST"])
@login_required
def submit_answer(item_id: int):
    """Отправить ответ на задачу.

    Request JSON:
        ``{"answer": "...", "solution_method": "text"|"photo",
          "solution_text": "...", "time_spent_seconds": 320}``
    Or multipart form with ``solution_photo`` file.

    D1: решение необязательно. Если решение прислано (текст или файл) -
    сохраняется в solution_attempts с attempt_type='daily'.
    """
    # ── загружаем задачу ─────────────────────────────────────────────
    item: DailyTaskItem | None = DailyTaskItem.query.get(item_id)
    if not item:
        return jsonify({"success": False, "message": "Задача не найдена"}), 404

    # ── проверяем принадлежность current_user ───────────────────────
    daily_set = DailyTaskSet.query.get(item.daily_set_id)
    if not daily_set or daily_set.user_id != current_user.id:
        return jsonify({"success": False, "message": "Задача не принадлежит текущему пользователю"}), 403

    if daily_set.triggered_by == 'logic_start':
        return jsonify(success=False, message='Открой задачу в разминке.'), 409

    # ── проверяем, что задача ещё не отвечена ───────────────────────
    if item.user_answer is not None:
        return jsonify({
            "success": False,
            "message": "Ответ на эту задачу уже был отправлен",
            "is_correct": item.is_correct,
            "correct_answer": item.correct_answer,
            "solution": item.solution,
            "figure_url": services._get_item_figure_url(item),
        }), 409

    # ── парсим тело запроса (JSON или multipart) ────────────────────
    data: Dict[str, Any] = request.get_json(silent=True) or {}
    if request.form:
        data = {**data, **request.form.to_dict()}
    answer: str = data.get("answer", "")
    time_spent: int | None = data.get("time_spent_seconds")
    solution_method: str = (data.get("solution_method") or "").strip().lower()
    solution_text: str = (data.get("solution_text") or "").strip()

    if not answer:
        return jsonify({"success": False, "message": "Поле 'answer' обязательно"}), 400

    # ── D1: сохраняем SolutionAttempt если решение прислано ─────────
    file_path_rel = None
    file_size = None
    if solution_method == 'photo' and 'solution_photo' in request.files:
        photo_file = request.files['solution_photo']
        if photo_file and photo_file.filename:
            photo_bytes = photo_file.read()
            content_type = photo_file.content_type or 'application/octet-stream'

            from services.photo_upload import prepare_photo, PhotoError
            try:
                photo_bytes, content_type = prepare_photo(
                    photo_bytes, content_type, photo_file.filename or '',
                )
            except PhotoError as pe:
                return jsonify(error=pe.message), pe.status

            from services.storage import upload_photo, StorageError
            try:
                file_path_rel, _ = upload_photo(photo_bytes, current_user.id, content_type)
            except StorageError as se:
                return jsonify(error=str(se)), 500
            file_size = len(photo_bytes)

    # ── сохраняем ответ через сервис ────────────────────────────────
    result = services.submit_answer(
        item_id=item_id,
        answer=answer,
        time_spent=time_spent,
    )

    if not result.get("success"):
        if result.get("retryable"):
            return jsonify(result), 503
        return jsonify(result), (409 if result.get("conflict") else 400)

    # D1: запись в solution_attempts только если решение присутствует
    if solution_method in ('text', 'photo'):
        has_solution = (solution_method == 'text' and len(solution_text) > 0) or \
                       (solution_method == 'photo' and file_path_rel is not None)
        if has_solution:
            try:
                from models import SolutionAttempt
                # DailyTaskItem has no FK to adaptive_tasks, use item.id as task_id
                attempt = SolutionAttempt(
                    user_id=current_user.id,
                    task_id=item_id,
                    probe_id=None,
                    attempt_type='daily',
                    solution_text=solution_text if solution_method == 'text' else None,
                    file_path=file_path_rel if solution_method == 'photo' else None,
                    file_size=file_size if solution_method == 'photo' else None,
                )
                db.session.add(attempt)
                db.session.commit()
            except Exception:
                db.session.rollback()
                logger.exception('Не удалось сохранить приложение к ответу #%s', item_id)

    # ── считаем прогресс сета ────────────────────────────────────────
    all_items = DailyTaskItem.query.filter_by(daily_set_id=item.daily_set_id).all()
    completed = sum(1 for it in all_items if it.user_answer is not None)
    total = len(all_items)

    # ── формируем пояснение ─────────────────────────────────────────
    is_correct = result.get("is_correct", False)
    explanation = (
        "Молодец, верно!"
        if is_correct
        else "Проверь ход решения и сравни с разбором."
    )

    # ── weakness_update (заглушка — в MVP обновляем через адаптивный тест) ─
    weakness_update = {
        "topic": item.topic,
        "new_score": None,
        "delta": None,
    }

    response = {
        "is_correct": is_correct,
        "correct_answer": result.get("correct_answer"),
        "solution": item.solution,
        "figure_url": services._get_item_figure_url(item),
        "explanation": explanation,
        "set_progress": {
            "completed": completed,
            "total": total,
        },
        "weakness_update": weakness_update,
        "has_aux": bool(item.has_aux),
        "aux_svg_path": item.aux_svg_path if item.has_aux else None,
        "aux_reason": item.aux_reason if item.has_aux else None,
    }

    # CH10: Kimi review
    try:
        from services.kimi_review import review_text as _kimi_text
        kimi = _kimi_text(
            task_text=(item.question or ""),
            correct_answer=(item.correct_answer or ""),
            solution_text=answer,
            surface="daily_task",
        )
        if kimi and not kimi.get("error"):
            response["kimi_review"] = {
                "label": kimi.get("label"),
                "raw_response": kimi.get("raw_response", ""),
            }
    except Exception:
        pass

    # ── STREAK_V2: первый верный ответ на задачу дня = день засчитан ───
    # (идемпотентно: максимум +1 за день, ошибки серию не сбрасывают).
    # Старый блок «сет полностью отвечен» удалён: зачёт дня теперь
    # происходит на ПЕРВОМ верном ответе, правило 2/3 из LIMITS_V1
    # избыточно — один верный ответ уже засчитывает день.
    if is_correct:
        try:
            credit_streak_day(current_user.id, today_in_user_tz(), source="task")
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception("streak credit failed (submit)")

    # ── SESSION_PLAN_V1 (26.10.2026): практика считается завершённой,
    # когда все задачи сегодняшнего сета отвечены (идемпотентно, пилоты).
    try:
        from curator.session_plan import maybe_complete_practice
        maybe_complete_practice(current_user.id, daily_set.id)
    except Exception:
        logger.exception("session_plan practice hook failed")

    return jsonify(response), 200


# ──────────────────────────────────────────────────────────────────────
# GET /daily_tasks/<item_id>/hint
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/<int:item_id>/hint", methods=["GET"])
@login_required
def get_hint(item_id: int):
    """Получить подсказку для задачи.

    Query params:
        ``?index=0`` — индекс подсказки (по умолчанию 0)

    Возвращает:
        ``hint``, ``total_hints``, ``hint_index``
    """
    # ── проверяем, что задача принадлежит current_user ──────────────
    item: DailyTaskItem | None = DailyTaskItem.query.get(item_id)
    if not item:
        return jsonify({"success": False, "message": "Задача не найдена"}), 404

    daily_set = DailyTaskSet.query.get(item.daily_set_id)
    if not daily_set or daily_set.user_id != current_user.id:
        return jsonify({"success": False, "message": "Задача не принадлежит текущему пользователю"}), 403

    hint_index = request.args.get("index", 0, type=int)

    result = services.get_hint(item_id=item_id, hint_index=hint_index)

    if not result.get("success"):
        return jsonify(result), 404

    return jsonify(result), 200


# ──────────────────────────────────────────────────────────────────────
# POST /daily_tasks/take-day-off — T8 streak
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/take-day-off", methods=["POST"])
@login_required
def take_day_off_route():
    """Взять выходной: сохранить серию, не менять mu/sigma."""
    user_id = current_user.id
    today = today_in_user_tz()
    ok = take_day_off(user_id, today)
    if not ok:
        return jsonify({"success": False, "message": "Нет доступных выходных"}), 400
    return jsonify({"success": True}), 200


# ──────────────────────────────────────────────────────────────────────
# POST /daily_tasks/pledge — нажатие чекбокса «Согласен» (DT_PLEDGE_V1)
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/pledge", methods=["POST"])
@login_required
def pledge_route():
    """DT_PLEDGE_V1: фиксируем каждое нажатие (отметку) чекбокса
    «Согласен: постараюсь заходить как можно чаще» на странице задач дня.
    Событие пишется в site_events (kind='dt_pledge') и попадает
    в админ-статистику /admin/users (блок «Обещание регулярности»).
    Снятие галочки не считается нажатием.
    """
    try:
        from routes.admin_support import log_site_event
        log_site_event(current_user.id, "dt_pledge")
    except Exception as _pe:
        current_app.logger.warning("dt_pledge log failed: %r", _pe)
        return jsonify({"success": False}), 200
    return jsonify({"success": True}), 200


# ──────────────────────────────────────────────────────────────────────
# POST /daily_tasks/regenerate
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/regenerate", methods=["POST"])
@login_required
def regenerate():
    """Перегенерировать сегодняшний набор задач.

    AI-генерация «Задач дня» отключена (см. AI_GENERATION_ENABLED в
    daily_tasks/services.py). Выдача задач дня идёт только из банка
    daily_task_bank, поэтому ручная перегенерация LLM недоступна.
    """
    return jsonify({
        "status": "disabled",
        "message": "AI-генерация задач дня отключена. Задачи выдаются из банка.",
    }), 200


# ──────────────────────────────────────────────────────────────────────
# GET /daily_tasks/job_status
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/job_status", methods=["GET"])
@login_required
def job_status():
    """Polling-эндпоинт для фронта во время генерации.

    Возвращает состояние ``DailyGenerationJob`` для сегодняшней даты.
    """
    result = services.get_job_status(current_user.id)

    if result.get("state") == "no_job":
        return jsonify({"state": "no_job", "message": "Нет активной генерации"}), 404

    return jsonify(result), 200


# ──────────────────────────────────────────────────────────────────────
# Fix 6: GET /daily-tasks/status — статус пула для фронта (polling 2 с)
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/status", methods=["GET"])
@login_required
def daily_tasks_pool_status():
    """Вернуть статус ``task_pool``'а (предгенерация после адаптивного теста).

    Фронт делает GET /daily-tasks/status каждые 2 с, пока status = ``generating``.
    Как только статус сменится на ``ready`` / ``partial`` — фронт переходит к
    GET /daily_tasks.
    """
    from daily_tasks.profile import build_profile
    from daily_tasks.services import compute_cache_key

    profile = build_profile(current_user.id)
    cache_key = compute_cache_key(profile)

    pool = TaskPool.query.filter_by(cache_key=cache_key).first()
    if not pool:
        return jsonify({
            "status": "no_pool",
            "pool_id": None,
            "message": "Пул ещё не создан",
            # OLYMPIAD_DAILY_V1: контекст олимпиады задач дня (для клиентов API)
            "daily_context": _daily_tasks_context(current_user.id),
        }), 404

    return jsonify({
        "status": pool.status,
        "pool_id": pool.id,
        "expires_at": pool.expires_at.isoformat() if pool.expires_at else None,
        "message": {
            "generating": "Задачи генерируются",
            "ready": "Пул готов",
            "partial": "Пул готов (частично)",
            "failed": "Генерация не удалась",
        }.get(pool.status, "Неизвестный статус"),
        "valid_count": pool.valid_count,
        # OLYMPIAD_DAILY_V1: контекст олимпиады задач дня (для клиентов API)
        "daily_context": _daily_tasks_context(current_user.id),
    }), 200


def _daily_tasks_context(user_id: int):
    """Контекст олимпиады задач дня (никогда не бросает)."""
    try:
        from services.daily_olympiad import daily_context
        return daily_context(user_id)
    except Exception:
        return {"status": "no_olympiad"}


# ──────────────────────────────────────────────────────────────────────
# POST /daily_tasks/<item_id>/submit_ai
# ──────────────────────────────────────────────────────────────────────
#
# 1-в-1 с /api/check_adaptive_answer (раздел «Адаптивный тест»):
# принимает {user_answer, user_solution, solution_image_b64?,
# solution_images_b64?}, прогоняет через services.ai_tutor_review.
# Сохраняет в DailyTaskItem (user_answer, is_correct, answered_at).
# ──────────────────────────────────────────────────────────────────────


def _review_locked():
    return jsonify(status="error", message="Разбор откроется после отправки ответа."), 409


@daily_tasks_bp.route("/<int:item_id>/solve", methods=["POST"])
@login_required
def solve_task_preview(item_id: int):
    """Compatibility endpoint for a review requested after a saved attempt."""
    item = DailyTaskItem.query.get(item_id)
    if not item:
        return jsonify({"status": "error", "message": "Задача не найдена"}), 404

    daily_set = DailyTaskSet.query.get(item.daily_set_id)
    if not daily_set or daily_set.user_id != current_user.id:
        return jsonify({
            "status": "error",
            "message": "Задача не принадлежит текущему пользователю",
        }), 403

    if item.user_answer is None:
        return _review_locked()

    if solve_task is None:
        # Fallback: отдаём эталонное решение из БД
        return jsonify({
            "status": "success",
            "solution": item.solution or "Решение временно недоступно.",
        })

    import concurrent.futures as _cf
    _result = None
    try:
        with _cf.ThreadPoolExecutor(max_workers=1) as _executor:
            _future = _executor.submit(
                solve_task,
                task_text=item.task_text or "",
                correct_answer=item.correct_answer or "",
                solution_ref=item.solution or "",
                deepseek_client_cls=DeepSeekClient if _DEEPSEEK_AVAILABLE else None,
                deepseek_available=_DEEPSEEK_AVAILABLE,
                max_tokens=4096,
            )
            try:
                _result = _future.result(timeout=20)
            except _cf.TimeoutError:
                logger.warning("solve_task_preview: solve_task timed out after 20s — fallback")
    except Exception as e:
        logger.exception("solve_task_preview: solve_task failed: %s", e)

    if _result and _result.get("success"):
        return jsonify({
            "status": "success",
            "solution": _result.get("solution", ""),
        })

    # Fallback: эталонное решение из БД
    return jsonify({
        "status": "success",
        "solution": item.solution or "Решение временно недоступно.",
    })


def _review_material(item_id, source):
    """Resolve the same saved attempt for both buttons. Only legacy techniques may omit source."""
    from services.daily_bank_keys import grade_of_theme

    if source not in (None, 'bank', 'set') or not 1 <= item_id <= 2147483647:
        return None, (jsonify(status="error", message="Неизвестная задача"), 400)
    item = None if source == 'bank' else db.session.get(DailyTaskItem, item_id)
    if not item and source == 'set':
        return None, (jsonify(status="error", message="Задача не найдена"), 404)
    if item:
        daily_set = db.session.get(DailyTaskSet, item.daily_set_id)
        if not daily_set or daily_set.user_id != current_user.id:
            return None, (jsonify(status="error", message="Задача недоступна"), 403)
        if item.user_answer is None:
            return None, _review_locked()
        topics = dict.fromkeys(subtopic_title(t) for t in (item.topic, item.subtopic) if t)
        return dict(statement=item.task_text or "", solution=item.solution or "",
                    answer=item.correct_answer, grade=daily_set.class_level,
                    topic=" · ".join(topics),
                    position=item.position, source="generated"), None

    from models import DailyTaskBank, BankIssue
    from services.probnik_daily import PROBNIK_BANK_PREFIX
    row = (db.session.query(BankIssue, DailyTaskBank)
           .join(DailyTaskBank, BankIssue.task_id == DailyTaskBank.id)
           .filter(BankIssue.user_id == current_user.id, BankIssue.task_id == item_id).first())
    if not row:
        return None, (jsonify(status="error", message="Задача не найдена"), 404)
    issue, task = row
    if issue.user_answer is None:
        return None, _review_locked()
    topic = task.subtopic or task.section
    if (task.subtopic or "").startswith(PROBNIK_BANK_PREFIX):
        topic = task.section  # The variant title, not its internal probnik:<code>.
    return dict(statement=table_statement(task), solution=table_solution(task),
                answer=table_answer(task), grade=grade_of_theme(task.subtopic),
                topic=subtopic_title(topic), source="bank"), None


@daily_tasks_bp.post("/<int:item_id>/explain")
@login_required
def explain_solution(item_id: int):
    """Only take an assignment ID and source from the client, never its prompt or draft."""
    from services import daily_explanation, limits
    from services.daily_olympiad import user_cycle_grade
    from services.security import validate_csrf

    if current_user.role != "student" or not validate_csrf(request.headers.get("X-CSRF-Token")):
        return jsonify(status="error", message="Обнови страницу и попробуй снова."), 403
    material, error = _review_material(item_id, request.args.get("source", ""))
    if error:
        return error
    if not _DEEPSEEK_AVAILABLE:
        return jsonify(status="error", message="Объяснение временно недоступно."), 503

    user_id = current_user.id
    grade = material["grade"] or user_cycle_grade(user_id)
    limited = limits.limits_active(current_user)
    db.session.rollback()  # Release the read transaction before waiting for DeepSeek.
    try:
        explanation = daily_explanation.explain(
            user_id, grade=grade, topic=material["topic"], statement=material["statement"],
            solution=material["solution"], answer=material["answer"], limited=limited)
    except daily_explanation.ExplanationError as exc:
        return jsonify(status="error", message=str(exc)), exc.status
    return jsonify(status="success", explanation=explanation)


@daily_tasks_bp.route("/<int:item_id>/analyze_techniques", methods=["POST"])
@login_required
def analyze_techniques(item_id: int):
    """Определяет методы из атласа, использованные в решении."""
    from services import atlas_methods

    material, error = _review_material(item_id, request.args.get("source"))
    if error:
        return error
    task_text, solution, source = material["statement"], material["solution"], material["source"]
    task_label = (f"Банковская задача #{item_id}" if source == "bank"
                  else f"Задача #{material['position'] or '—'}")

    if not solution.strip():
        return jsonify({
            "status": "error",
            "message": "У задачи нет эталонного решения",
        }), 400

    if not _DEEPSEEK_AVAILABLE or DeepSeekClient is None:
        return jsonify({
            "status": "error",
            "message": "AI-проверка временно недоступна",
        }), 503

    # ── Берём минимальный список методов: код + название + раздел 1 строкой ─
    cache = atlas_methods._load_atlas()
    all_methods = cache.get("methods", [])  # type: ignore[assignment]
    if not all_methods:
        return jsonify({
            "status": "error",
            "message": "Атлас методов недоступен",
        }), 503

    # Формат: "A1 — Прямые вычисления и арифметика\nA2 — Текстовые задачи (общее)\n..."
    catalog_lines = []
    for m in all_methods:
        if isinstance(m, dict):
            code = m.get("method_code", "")
            name = m.get("method_name", "")
            section = m.get("section", "")
            if code and name:
                catalog_lines.append(f"{code} ({section}) — {name}")
    catalog = "\n".join(catalog_lines)

    # Ограничиваем размеры, чтобы промпт помещался
    MAX_PROMPT_CONDITION = 4000
    MAX_PROMPT_SOLUTION = 6000
    MAX_PROMPT_CATALOG = 8000  # 102 * ~60 символов каждая, но с запасом

    task_text_trimmed = (task_text or "")[:MAX_PROMPT_CONDITION]
    solution_trimmed = (solution or "")[:MAX_PROMPT_SOLUTION]
    catalog_trimmed = catalog[:MAX_PROMPT_CATALOG]

    prompt = f"""Ты — эксперт по олимпиадной математике. Твоя задача: определить, какие методы/приёмы из приведённого каталога использованы в решении задачи.

## Каталог всех методов (102)
{catalog_trimmed}

## Условие задачи
{task_text_trimmed}

## Решение задачи
{solution_trimmed}

---

Ответь строго в формате JSON (массив кодов методов):
["A1", "C4"]

Правила:
- Указывай ТОЛЬКО те методы, которые реально использованы в приведённом решении.
- Не додумывай и не добавляй смежные методы.
- Если решение — чистая арифметика без специальных методов, верни пустой массив [].
- Обычно используется 1-3 метода. Не больше 3.
"""

    # ── Вызов DeepSeek flash ──────────────────────────────────────────────
    import json, re
    client = DeepSeekClient()  # сам прочитает DEEPSEEK_API_KEY
    try:
        raw = client.generate(
            prompt,
            system_prompt="Ты — помощник, возвращающий только валидный JSON-массив. Никаких пояснений, только JSON.",
            temperature=0.1,
            max_tokens=200,
        )
    except Exception as e:
        logger.exception("analyze_techniques: deepseek failed: %s", e)
        return jsonify({
            "status": "error",
            "message": "AI временно недоступен",
        }), 503

    # ── Парсим ответ ──────────────────────────────────────────────────────
    codes = []
    parsed_ok = False
    try:
        # Иногда модель добавляет markdown-блоки — ищем только массив
        m = re.search(r'\[.*?\]', raw, re.DOTALL)
        if m:
            codes = json.loads(m.group(0))
            if isinstance(codes, list):
                parsed_ok = True
    except (json.JSONDecodeError, TypeError):
        pass
    if not parsed_ok:
        # fallback: ищем коды вида A1, B12 в тексте
        codes = re.findall(r'[A-Z][0-9]+[a-z]*', raw)
        codes = list(dict.fromkeys(codes))  # dedupe, keep order

    # ── Фильтруем по реальному каталогу, чтобы не было выдуманных кодов ──
    methods_out = []
    valid_codes = {m.get("method_code") for m in all_methods if isinstance(m, dict)}
    for code in codes:
        if isinstance(code, str) and code in valid_codes:
            method_data = atlas_methods.get_method(code)
            if method_data:
                methods_out.append({
                    "code": code,
                    "name": method_data.get("method_name", ""),
                    "section": method_data.get("section", ""),
                    # TECHNIQUES_V2: ведём на страницу-враппер /olympiads/methods
                    # (шапка сайта + iframe атласа), hash пробрасывается в iframe
                    # — откроется карточка конкретного метода с шапкой сайта.
                    # НЕ /olympiads/methods/atlas.html (нет шапки) и
                    # НЕ /olympiads/methods/<code> (старое: чистый текст,
                    # Methods Block без визуализаций из атласа).
                    "url": f"/olympiads/methods#/methods/{code}",
                })

    return jsonify({
        "status": "success",
        "task_label": task_label,
        "source": source,
        "methods": methods_out,
    })


@daily_tasks_bp.route("/<int:item_id>/submit_ai", methods=["POST"])
@login_required
def submit_answer_ai(item_id: int):
    """AI-проверка решения «Задач дня» — тот же pipeline, что в адаптивном тесте."""
    # ── Сначала проверяем, не задача ли это из банка ─────────────────
    # Фронт задач дня шлёт id банковской задачи (daily_task_bank.id),
    # а раньше тут искали только в daily_task_items — ответ на задачу
    # из банка либо падал 404, либо (хуже) попадал в чужую задачу с
    # тем же id. BankIssue однозначно связывает (user, task_id).
    from models import BankIssue
    _bank_issue = BankIssue.query.filter_by(
        user_id=current_user.id, task_id=item_id,
    ).first()
    # Числовые ключи DailyTaskItem и DailyTaskBank могут совпасть.
    # Новые клиенты явно указывают источник, старые сохраняют прежний путь.
    source = request.args.get('source')
    if source not in (None, 'bank', 'set'):
        return jsonify({"status": "error", "message": "Неизвестный источник задачи"}), 400
    if source == 'bank' and _bank_issue is None:
        return jsonify({"status": "error", "message": "Задача не найдена"}), 404
    if _bank_issue is not None and source != 'set':
        _resp = _submit_bank_answer(item_id, _bank_issue)
        if isinstance(_resp, tuple) and _resp[1] != 200:
            return _resp
        # PROBNIK_DAILY_V1: отвечены все задачи варианта пробника —
        # завершаем занятие-пробник (идемпотентно, вне пилота — no-op).
        try:
            from services.probnik_daily import maybe_finish_probnik_day
            maybe_finish_probnik_day(current_user.id)
        except Exception:
            logger.exception("probnik daily finish hook failed")
        return _resp

    item = DailyTaskItem.query.get(item_id)
    if not item:
        return jsonify({"status": "error", "message": "Задача не найдена"}), 404

    daily_set = DailyTaskSet.query.get(item.daily_set_id)
    if not daily_set or daily_set.user_id != current_user.id:
        return jsonify({
            "status": "error",
            "message": "Задача не принадлежит текущему пользователю",
        }), 403

    if daily_set.triggered_by == 'logic_start':
        return jsonify(status='error', message='Открой задачу в разминке.'), 409

    if item.user_answer is not None:
        return jsonify({
            "status": "error",
            "message": "На эту задачу уже отвечено.",
            "already_answered": True,
            "user_answer": item.user_answer,
            "feedback": item.ai_feedback or "",
            "is_correct": item.is_correct,
            "correct_answer": item.correct_answer,
            "solution": item.solution,
            "figure_url": services._get_item_figure_url(item),
        }), 409

    data = request.get_json(silent=True) or {}
    user_answer = (data.get("user_answer") or data.get("answer") or "").strip()
    user_solution = (data.get("user_solution") or "").strip()
    if not user_answer:
        return jsonify({
            "status": "error",
            "message": "Не указан ответ",
        }), 400

    # Собираем фото (solution_image_b64 + solution_images_b64), режем data:
    raw_images = []
    single = data.get("solution_image_b64", "") or ""
    if single:
        raw_images.append(single)
    multi = data.get("solution_images_b64") or []
    if isinstance(multi, list):
        for it in multi:
            if isinstance(it, str) and it.strip():
                raw_images.append(it)

    def _strip_dataurl(b: str) -> str:
        return b.split(",", 1)[-1] if b.startswith("data:") else b

    images_b64 = [_strip_dataurl(b) for b in raw_images if b]

    # D2: серверная проверка наличия решения перед AI-вызовом
    has_solution_text = len(user_solution.strip()) > 0
    has_solution_photo = len(images_b64) > 0
    if not has_solution_text and not has_solution_photo:
        return jsonify({
            "status": "error",
            "error": "Опиши решение или прикрепи фото.",
        }), 400

    _verdict = _daily_check(
        task_text=item.task_text or "", correct_answer=item.correct_answer or "",
        solution_ref=item.solution or "", user_answer=user_answer,
        user_solution=user_solution, images_b64=images_b64,
        difficulty_level=getattr(item, "difficulty_level", 4) or 4,
    )
    from services.md_render import md_render
    from utils.math_text_fixer import wrap_bare_math

    if _verdict is None:
        return _retry_daily_check()
    elif _verdict.get("ocr_failed"):
        # 2026-09-15: фото не распозналось — НЕ считаем «неверно», просто
        # просим перефотографировать. Ответ в БД не пишем, чтобы можно было
        # попробовать ещё раз.
        return _daily_ocr_retry(_verdict)
    else:
        score = float(_verdict.get("score", 0.0))
        feedback = str(md_render(wrap_bare_math(_verdict.get("feedback") or "")))
        # В задачах дня не показываем строку «Оценка тьютора: ±N балл».
        import re as _re_fb
        feedback = _re_fb.sub(
            r"(?is)^\s*\*\*Оценка тьютора:[^*]*\*\*\s*(\n|$)",
            "",
            feedback,
        )
        is_correct = bool(_verdict.get("is_correct"))
        # Низкое доверие OCR — предупреждаем ученика
        if _verdict.get("ocr") and _verdict["ocr"].get("low_confidence"):
            warn = _verdict["ocr"].get("warning") or "Распознавание фото ненадёжно."
            feedback = f"⚠️ {warn}<br><br>{feedback}"

    # Сохраняем ответ ученика в БД
    from datetime import datetime as _dt
    try:
        from services.daily_bank_link import claim_set_answer, credit_answer
        if not claim_set_answer(item, user_answer[:4000]):
            db.session.rollback()
            return jsonify({"status": "conflict",
                            "message": "Ответ уже изменился. Обновите страницу."}), 409
        item.user_answer = user_answer[:4000]
        item.is_correct = is_correct
        item.answered_at = _dt.utcnow()
        item.ai_feedback = (feedback or "")[:8000]
        # P4 DEBT: снимаем с активного долга при ответе
        if item.debt_status == "active":
            item.debt_status = None
            item.debt_until = None
        # USERS_STATS_V2: сохраняем фото решений, чтобы админ видел их
        if images_b64:
            _photo_urls = _save_solution_photos(current_user.id, images_b64)
            if _photo_urls:
                import json as _json_ph
                item.solution_photos_json = _json_ph.dumps(_photo_urls)
        try:
            item.time_spent_seconds = int(data.get("time_spent_seconds") or 0)
        except (TypeError, ValueError):
            item.time_spent_seconds = 0
        # ОДНА транзакция: ответ и +5 XP коммитятся вместе (см. _submit_bank_answer).
        if is_correct:
            credit_answer(item, current_user.id)
        db.session.commit()
        _saved_ok = True

        # ── Записать результат в level_engine ──────────────────────────
        try:
            from services.daily_task_rotation import record_daily_answer
            record_daily_answer(current_user.id, item.id, is_correct)
            logger.info(
                "submit_answer_ai: level_engine updated user=%d item=%d correct=%s",
                current_user.id, item.id, is_correct,
            )
        except Exception as _le_err:
            db.session.rollback()
            logger.exception("submit_answer_ai: level_engine update failed: %s", _le_err)
    except Exception as e:  # pragma: no cover
        db.session.rollback()
        logger.exception("submit_answer_ai: db commit failed: %s", e)
        _saved_ok = False

    if not _saved_ok:
        return _retry_daily_check(saving=True)

    # STREAK_V2: верный ответ на задачу дня засчитывает день в серию —
    # только если ответ реально сохранён (не после rollback).
    try:
        if _saved_ok and is_correct:
            credit_streak_day(current_user.id, today_in_user_tz(), source="task")
            db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception("streak credit failed (submit_ai)")

    # SESSION_PLAN_V1 + P4 DEBT: закрываем сегодняшнюю практику или
    # пропущенный урок-практику в плане куратора, когда все задачи сета отвечены.
    try:
        if _saved_ok and daily_set is not None:
            today = today_in_user_tz()
            if daily_set.target_date == today:
                from curator.session_plan import maybe_complete_practice
                maybe_complete_practice(current_user.id, daily_set.id)
            elif daily_set.target_date and daily_set.target_date < today:
                from curator.session_plan import resolve_skipped_practice_for_date
                resolve_skipped_practice_for_date(current_user.id, daily_set.target_date)
    except Exception:
        logger.exception("session_plan practice/debt completion failed (submit_ai)")

    # «Банк неточностей»: ставим решение в очередь на скрининг (фоновый анализ).
    try:
        from services.insight_queue import enqueue_screen
        enqueue_screen(
            user_id=current_user.id,
            task_text=item.task_text or "",
            correct_answer=item.correct_answer or "",
            solution_ref=item.solution or "",
            user_solution=user_solution or user_answer,
            topic=getattr(item, "topic", "") or "",
            difficulty_level=getattr(item, "difficulty_level", 4) or 4,
            time_spent_sec=int(data.get("time_spent_seconds") or 0) or None,
            source="daily_task",
            source_task_id=item.id,
        )
    except Exception:
        pass  # анализ неточностей никогда не должен ронять основной поток

    # Прогресс сета
    try:
        all_items = DailyTaskItem.query.filter_by(daily_set_id=item.daily_set_id).all()
        completed = sum(1 for it in all_items if it.user_answer is not None)
        total = len(all_items)
    except Exception:
        completed = total = 0

    return jsonify({
        "status": "success",
        "score": score,
        "feedback": feedback,
        "is_correct": is_correct,
        "correct_answer": item.correct_answer or "",
        "solution": str(md_render(wrap_bare_math(item.solution or ""))),
        "figure_url": services._get_item_figure_url(item),
        "set_progress": {"completed": completed, "total": total},
    })


# ──────────────────────────────────────────────────────────────────────
# GET /daily_tasks/calendar?year=YYYY&month=MM
# ──────────────────────────────────────────────────────────────────────
#
# Возвращает агрегированную статистику по решённым задачам за каждый день
# указанного месяца (по умолчанию — текущий месяц). Используется для
# вертикального календаря справа от блока «Задачи дня».
#
# Цвета подсветки на фронте:
#   0          -> серая
#   1–3        -> бледно-зелёная
#   4–6        -> зелёная
#   7–9        -> яркая зелёная
#   10 (или больше) -> золотая (с короной)
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/calendar", methods=["GET"])
@login_required
def calendar_stats():
    """Статистика по решённым задачам за каждый день месяца."""
    today = today_in_user_tz()
    try:
        year = int(request.args.get("year") or today.year)
        month = int(request.args.get("month") or today.month)
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Неверный year/month"}), 400

    if not 1 <= year <= 9999 or not 1 <= month <= 12:
        return jsonify({"success": False, "message": "Неверный год или месяц"}), 400

    last_day = monthrange(year, month)[1]
    first_dt = date(year, month, 1)
    last_dt = date(year, month, last_day)

    from services.daily_calendar import assignments
    month_data = assignments(current_user.id, first_dt, last_dt)
    days = []
    for d in range(1, last_day + 1):
        the_date = date(year, month, d)
        day = month_data.get(the_date, {})
        solved = day.get("solved", 0)
        total = day.get("total", 0)
        status = day.get("status")

        # Категория для подсветки на фронте (информативно — фронт может
        # сам пересчитать, но сервер тоже отдаёт для удобства).
        if total == 0:
            tier = "empty"
        elif solved == 0:
            tier = "gray"
        elif solved <= 3:
            tier = "pale"
        elif solved <= 6:
            tier = "green"
        elif solved <= 9:
            tier = "bright"
        else:  # >= 10
            tier = "gold"

        days.append({
            "date": the_date.isoformat(),
            "day": d,
            "solved": solved,
            "total": total,
            "status": status,
            "tier": tier,
            "is_today": (the_date == today),
            "is_future": (the_date > today),
        })

    return jsonify({
        "success": True,
        "year": year,
        "month": month,
        "today": today.isoformat(),
        "days": days,
    }), 200


# ──────────────────────────────────────────────────────────────────────
# GET /daily_tasks/day_history/<date>
# ──────────────────────────────────────────────────────────────────────
#
# Возвращает список задач (и их статусы) за указанный день.
# Используется для модалки/панели, которая открывается по клику на
# дату в календаре.
# ──────────────────────────────────────────────────────────────────────


@daily_tasks_bp.route("/day_history/<date_iso>", methods=["GET"])
@login_required
def day_history(date_iso: str):
    """Задания пользователя за выбранную дату выдачи, включая поздние ответы."""
    try:
        target = date.fromisoformat(date_iso)
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "message": "Неверный формат даты (ожидается YYYY-MM-DD)",
        }), 400

    from services.daily_calendar import assignments
    day = assignments(current_user.id, target, target, previews=True).get(target)
    return jsonify({
        "success": True, "date": date_iso, "has_set": day is not None,
        **(day or {"solved": 0, "total": 0, "status": None, "items": []}),
    }), 200
