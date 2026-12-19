# -*- coding: utf-8 -*-
"""
services/intake_service.py — Оркестратор новой анкеты входа (P9 Intake).

API:
  start(user_id) -> dict              # первый вопрос
  answer(user_id, qid, key) -> dict   # записать ответ, вернуть следующий шаг
  submit_anchor(user_id, task_id, user_answer) -> dict  # проверка якоря
  finish(user_id) -> dict             # финализация: compute_prior, сохранение в БД
  restart(user_id) -> dict            # сброс пройденной анкеты (пройти заново)

Состояние: CuratorState.prep_state['_intake_session'] (БД).

Q1 теперь содержит опции teacher/parent наряду с классами 5-11.
Выбор teacher/parent → сразу завершает анкету, проставляет user.role
и редиректит в раздел учителя/родителя.
"""

from __future__ import annotations

import json as _json
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from services.intake_questions import (
    Q1_CLASS, Q2_GOAL, Q3_EXPERIENCE, Q5_WEAK_SECTIONS,
    Q6_COMMITMENT,
    compute_prior, IntakeResult,
)
from services.anchors import pick_anchors
from services.anchors import check_intake_answer as check_anchor_answer

logger = logging.getLogger(__name__)

# Идентификаторы шагов сохранены для незаконченных анкет. Старый q4 снят.
QUESTIONS = {
    'q1': Q1_CLASS,
    'q2': Q2_GOAL,
    'q3': Q3_EXPERIENCE,
    'q5': Q5_WEAK_SECTIONS,
    'q6': Q6_COMMITMENT,
}
ACTIVE_STEPS = tuple(QUESTIONS)


# Ключи ролей, которые могут быть выбраны в Q1
TEACHER_ROLE_KEY = "teacher"
PARENT_ROLE_KEY = "parent"
NON_STUDENT_ROLE_KEYS = {TEACHER_ROLE_KEY, PARENT_ROLE_KEY}


# ══════════════════════════════════════════════════════════════════════
# Вспомогательные функции
# ══════════════════════════════════════════════════════════════════════

def _prep_state_dict(cs: Any) -> Dict:
    """Прочитать prep_state из CuratorState как dict.

    На PostgreSQL колонка curator_state.prep_state создаётся как TEXT
    (см. auto-migration в app.py), поэтому SQLAlchemy db.JSON там возвращает
    JSON-строку, а не dict. Обрабатываем оба варианта, чтобы анкета не
    падала с «Сессия истекла» на проде.
    """
    ps = getattr(cs, 'prep_state', None)
    if isinstance(ps, dict):
        # Глубокая копия: иначе правка «на месте» + `cs.prep_state = ps` не
        # помечает JSON-колонку изменённой (SQLite) и шаги анкеты теряются.
        import copy as _copy
        return _copy.deepcopy(ps)
    if isinstance(ps, str):
        try:
            parsed = _json.loads(ps)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def _get_session_state() -> Optional[Dict]:
    """Получить состояние анкеты из CuratorState (БД).

    Состояние намеренно НЕ хранится во Flask-сессии: полный state
    (включая anchor_tasks с условиями и решениями) раздувает signed-cookie
    свыше 4KB, браузер молча отбрасывает такой cookie, и анкета «заедает»
    на середине (ответы перестают регистрироваться).
    """
    try:
        from models_curator import CuratorState
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            cs = CuratorState.query.filter_by(user_id=current_user.id).first()
            if cs:
                return _prep_state_dict(cs).get('_intake_session', None)
    except Exception as exc:
        from werkzeug.exceptions import ServiceUnavailable
        from models import db
        db.session.rollback()
        logger.exception("Could not read intake step")
        raise ServiceUnavailable("Не удалось загрузить анкету.") from exc
    return None


def _save_session_state(state: Dict) -> None:
    """Сохранить состояние анкеты ТОЛЬКО в CuratorState (БД).

    Не пишем в Flask-сессию — это устраняет переполнение cookie (>4KB) и
    связанные с ним «зависания» анкеты. CuratorState — единственный источник.
    """
    from flask_login import current_user
    try:
        from models_curator import CuratorState
        from models import db
        if current_user and current_user.is_authenticated:
            cs = CuratorState.query.filter_by(user_id=current_user.id).first()
            if not cs:
                cs = CuratorState(user_id=current_user.id, prep_state={})
                db.session.add(cs)
            ps = _prep_state_dict(cs)
            ps['_intake_session'] = state
            cs.prep_state = ps
            db.session.commit()
    except Exception as exc:
        from werkzeug.exceptions import ServiceUnavailable
        from models import db
        db.session.rollback()
        logger.exception("Could not save intake step")
        raise ServiceUnavailable("Не удалось сохранить ответ. Повтори попытку.") from exc


def _mark_intake_skipped(user_id: int) -> None:
    """Пометить анкету как пропущенную (пользователь читает сайт, но анкету не проходил).

    Гейт на /intake НЕ снимается: всё, кроме «С чего начать» и «О сайте»,
    по-прежнему ведёт на анкету. Пройти её можно в любой момент —
    кнопка «Пройти анкету» есть на обеих разрешённых страницах.
    """
    from models_curator import CuratorState
    from models import db
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        cs = CuratorState(user_id=user_id, prep_state={})
        db.session.add(cs)
    ps = _prep_state_dict(cs)
    intake = ps.get('intake', {})
    if not isinstance(intake, dict):
        intake = {}
    if intake.get('completed'):
        return
    intake['skipped'] = True
    # НЕ completed: теперь гейт пропускает только реально пройденную анкету —
    # всё, кроме «С чего начать» и «О сайте», отправляет на /intake.
    intake['completed'] = False
    intake['skipped_at'] = datetime.utcnow().isoformat()
    # «Пройти позже» сохраняет ответы и незавершённое задание.
    ps['intake'] = intake
    cs.prep_state = ps
    db.session.commit()
    logger.info(f"intake: user={user_id} skipped questionnaire")


def restart(user_id: int) -> Dict[str, Any]:
    """Сбросить пройденную анкету, чтобы пользователь прошёл её заново.

    Кнопка «Пройти анкету заново» в профиле (без удаления аккаунта —
    в отличие от старого /account/reintake).

    Что делаем:
      - старый prep_state['intake'] складываем в prep_state['intake_history']
        (чтобы ничего не терять и видеть, что было до перепрохождения);
      - удаляем prep_state['intake'] и незавершённую сессию '_intake_session';
      - считаем prep_state['intake_retakes'] (нужно, чтобы не начислять
        +20 XP повторно);
      - CuratorState.onboarding_done = False.

    После этого ВСЁ, что читает intake.completed (гейт app.before_request,
    задачи дня, ИИ-куратор, next_action), снова считает анкету не пройденной
    и ведёт пользователя на /intake — пока он не завершит её заново.
    Решённые задачи, рейтинг и прогресс по темам не трогаем.
    """
    from models_curator import CuratorState
    from models import db

    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        cs = CuratorState(user_id=user_id, prep_state={})
        db.session.add(cs)
    ps = _prep_state_dict(cs)

    old_intake = ps.get('intake')
    if isinstance(old_intake, dict) and old_intake:
        history = ps.get('intake_history')
        if not isinstance(history, list):
            history = []
        archived = dict(old_intake)
        archived['archived_at'] = datetime.utcnow().isoformat()
        history.append(archived)
        # Храним не больше 10 прошлых анкет, чтобы prep_state не раздувался
        ps['intake_history'] = history[-10:]

    ps.pop('intake', None)
    ps.pop('_intake_session', None)
    ps['intake_retakes'] = int(ps.get('intake_retakes') or 0) + 1
    ps['intake_restarted_at'] = datetime.utcnow().isoformat()

    cs.prep_state = ps
    try:
        cs.onboarding_done = False
    except Exception:
        pass
    db.session.commit()

    logger.info(
        f"intake: user={user_id} restarted questionnaire "
        f"(retake #{ps['intake_retakes']}, had_previous={bool(old_intake)})"
    )
    return {'done': True, 'redirect_url': '/intake/', 'retakes': ps['intake_retakes']}


def _clear_session_state() -> None:
    """Очистить состояние анкеты (только CuratorState, БД)."""
    from flask_login import current_user
    try:
        from models_curator import CuratorState
        if current_user and current_user.is_authenticated:
            cs = CuratorState.query.filter_by(user_id=current_user.id).first()
            if cs:
                ps = _prep_state_dict(cs)
                ps.pop('_intake_session', None)
                cs.prep_state = ps
                from models import db
                db.session.commit()
    except Exception:
        pass


def _get_user_grade(user_id: int) -> Optional[int]:
    """Получить класс ученика из профиля."""
    from models import db, User
    user = db.session.get(User, user_id)
    if user is None:
        return None
    grade = getattr(user, 'preferred_grade', None) or getattr(user, 'grade', None)
    try:
        return int(grade) if grade is not None else None
    except (TypeError, ValueError):
        return None


def _format_question(qdef: Dict) -> Dict:
    """Форматировать определение вопроса для API."""
    return {
        'id': qdef['id'],
        'text': qdef['text'],
        'options': [
            {'key': o['key'], 'label': o['label']}
            for o in qdef['options']
        ],
        'multi': qdef.get('multi', False),
    }


# ══════════════════════════════════════════════════════════════════════
# Публичный API
# ══════════════════════════════════════════════════════════════════════

def _save_non_student_role(user_id: int, role: str) -> None:
    """Сохранить роль teacher/parent в User.role и отметку onboarded_at."""
    from models import db, User
    user = db.session.get(User, user_id)
    if user is not None:
        user.role = role
        from datetime import datetime as _dt
        if not user.onboarded_at:
            user.onboarded_at = _dt.utcnow()
        db.session.commit()
        logger.info(
            f"intake: user={user_id} set role={role}, onboarded_at set"
        )


def _question_payload(state: Dict) -> Dict[str, Any]:
    step = state["step"]
    question = QUESTIONS[step]
    saved = state.get("answers", {}).get(question["id"])
    if saved is None and step == "q1":
        saved = state.get("suggested_class")
    return {
        "done": False,
        "question": _format_question(question),
        "step": step,
        "q_index": ACTIVE_STEPS.index(step) + 1,
        "total_questions": len(ACTIVE_STEPS),
        "saved_answer": saved,
        "anchor": None,
    }


def _move_to(state: Dict, step: str) -> Dict[str, Any]:
    state["step"] = step
    payload = _question_payload(state)
    state["q_index"] = payload["q_index"]
    state["total_questions"] = payload["total_questions"]
    _save_session_state(state)
    return payload


def _resume_state(user_id: int, state: Dict[str, Any]) -> Dict[str, Any]:
    step = state.get("step")
    if step == "q4":
        return _move_to(state, "q5")
    if step in QUESTIONS:
        return _question_payload(state)
    if step == "anchors":
        idx = state.get("current_anchor_idx", 0)
        if idx < len(state.get("anchor_tasks", [])):
            return _format_anchor_response(state, idx)
        return finish(user_id, state)
    return {"done": True, "error": "Начни анкету заново."}


def back(user_id: int, step: Optional[str] = None) -> Dict[str, Any]:
    """Повторный запрос с уже пройденного шага не листает анкету ещё раз."""
    state = _get_session_state()
    if not state:
        return {"done": False, "error": "Нет активной анкеты."}
    current = state.get("step")
    if step and step != current:
        return _resume_state(user_id, state)
    if current == "q4":
        return _move_to(state, "q3")
    if current not in ACTIVE_STEPS or current == ACTIVE_STEPS[0]:
        return {"done": False, "error": "Сейчас нельзя вернуться назад."}
    return _move_to(state, ACTIVE_STEPS[ACTIVE_STEPS.index(current) - 1])


def _valid_choice(question: Dict, key: str) -> bool:
    valid = {option["key"] for option in question["options"]}
    if not question.get("multi"):
        return key in valid
    values = key.split(",")
    return (len(values) == len(set(values)) and set(values) <= valid
            and ("dont_know" not in values or len(values) == 1))


def _get_completed_result(user_id: int) -> Optional[Dict[str, Any]]:
    """Вернуть сохранённый результат пройденной анкеты (для показа после refresh)."""
    try:
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs:
            ps = _prep_state_dict(cs)
            intake = ps.get('intake', {})
            if isinstance(intake, dict) and intake.get('completed') and not intake.get('skipped'):
                return {
                    'done': True,
                    'result': {
                        'class_level': intake.get('class_level'),
                        'goal': intake.get('goal'),
                        'goal_auto': intake.get('goal_auto'),
                        'experience': intake.get('experience'),
                        'daily_tasks': intake.get('daily_tasks'),
                        'weak_sections': intake.get('weak_sections'),
                        'weak_priority': intake.get('weak_priority'),
                        'prior_mu': intake.get('prior_mu'),
                        'prior_sigma': intake.get('prior_sigma'),
                        'anchors_count': len(intake.get('anchor_results', [])),
                        'anchors_correct': sum(
                            1 for a in intake.get('anchor_results', [])
                            if isinstance(a, dict) and a.get('correct')
                        ),
                        'anchor_solutions': intake.get('anchor_solutions', []),
                    },
                }
    except Exception:
        pass
    return None


def start(user_id: int) -> Dict[str, Any]:
    """Начать анкету, продолжить с сохранённого шага или показать результат.

    Порядок:
      1) если анкета уже пройдена — вернуть сохранённый результат (решения
         переживают перезагрузку страницы);
      2) если есть незавершённое состояние — продолжить с текущего шага;
      3) иначе начать с подтверждения класса из профиля.
    """
    completed = _get_completed_result(user_id)
    if completed is not None:
        return completed

    existing = _get_session_state()
    if existing and existing.get('step') and existing.get('step') != 'done':
        return _resume_state(user_id, existing)

    grade_from_profile = _get_user_grade(user_id)

    state = {
        'step': 'q1',
        'answers': {},
        'anchor_tasks': [],
        'anchor_results': [],
        'anchor_task_ids': [],
        'anchor_sections': [],
        'current_anchor_idx': 0,
    }

    if grade_from_profile in range(5, 12):
        state["suggested_class"] = str(grade_from_profile)
    return _move_to(state, "q1")


def answer(user_id: int, qid: str, key: str) -> Dict[str, Any]:
    """Записать ответ на вопрос и вернуть следующий шаг."""
    state = _get_session_state()
    if not state:
        return _get_completed_result(user_id) or {'done': True, 'error': 'Сессия истекла. Начните заново.'}

    current_step = state['step']
    question = QUESTIONS.get(current_step)
    if not question or qid != question["id"]:
        # Опоздавший ответ (например, после потери связи) не меняет следующий шаг.
        return _resume_state(user_id, state)
    if not _valid_choice(question, key):
        return {"done": False, "error": "Выбери вариант ответа из списка."}
    state['answers'][qid] = key

    # ── Q1: проверяем, не выбрал ли пользователь teacher/parent ─────
    if current_step == 'q1' and qid == 'class' and key in NON_STUDENT_ROLE_KEYS:
        # Сохраняем роль в БД
        _save_non_student_role(user_id, key)
        _clear_session_state()
        redirect_url = (
            '/teacher' if key == TEACHER_ROLE_KEY
            else '/parent'
        )
        return {
            'done': True,
            'role': key,
            'redirect_url': redirect_url,
            'message': (
                'Вы зарегистрированы как учитель. Добро пожаловать в панель учителя!'
                if key == TEACHER_ROLE_KEY
                else 'Вы зарегистрированы как родитель. Добро пожаловать в панель родителя!'
            ),
        }

    next_index = ACTIVE_STEPS.index(current_step) + 1
    if next_index < len(ACTIVE_STEPS):
        return _move_to(state, ACTIVE_STEPS[next_index])

    grade = int(state['answers'].get('class', 9))

    state['step'] = 'anchors'
    state['q_index'] = len(ACTIVE_STEPS) + 1
    try:
        anchor_tasks, anchor_meta = pick_anchors(grade)
    except Exception as _anchor_err:
        logger.warning(f"intake: pick_anchors failed for grade={grade}: {_anchor_err}")
        anchor_tasks = []

    if not anchor_tasks:
        # Нет задач — не блокируем регистрацию, завершаем без среза.
        logger.warning(f"intake: no anchors for grade={grade}")
        state['anchors_unavailable'] = True
        _save_session_state(state)
        return finish(user_id, state)

    state['total_questions'] = len(ACTIVE_STEPS) + len(anchor_tasks)
    state['anchor_tasks'] = anchor_tasks
    state['anchor_task_ids'] = [a['db_id'] for a in anchor_tasks]
    state['anchor_sections'] = [a['section'] for a in anchor_tasks]
    state['current_anchor_idx'] = 0
    _save_session_state(state)

    return _format_anchor_response(state, 0)


def submit_anchor(user_id: int, task_id: int, user_answer: str) -> Dict[str, Any]:
    """Проверить ответ на якорную задачу и вернуть следующую."""
    state = _get_session_state()
    if not state or state['step'] != 'anchors':
        return _get_completed_result(user_id) or {'done': True, 'error': 'Нет активной анкеты.'}

    idx = state['current_anchor_idx']
    anchor_tasks = state.get('anchor_tasks', [])

    if idx >= len(anchor_tasks):
        return finish(user_id, state)

    current_anchor = anchor_tasks[idx]
    if str(current_anchor['db_id']) != str(task_id):
        return _format_anchor_response(state, idx)
    correct_answer = current_anchor.get('answer', '')
    skipped = user_answer.strip() == '__skip__'
    is_correct = False if skipped else check_anchor_answer(user_answer, correct_answer)
    if is_correct is None:
        return {
            'done': False, 'invalid_answer': True,
            'error': 'Введи одно число без единиц измерения. Если не знаешь ответ, нажми «Не знаю».',
        }

    state['anchor_results'].append({
        'task_id': current_anchor['db_id'],
        'correct': is_correct,
        'section': current_anchor['section'],
        'level': current_anchor.get('level', 1),
        'user_answer': '' if skipped else user_answer,
        'skipped': skipped,
    })

    idx += 1
    state['current_anchor_idx'] = idx
    state['q_index'] = len(ACTIVE_STEPS) + min(idx + 1, len(anchor_tasks))

    if idx >= len(anchor_tasks):
        # Все якоря пройдены -> финал
        _save_session_state(state)
        return finish(user_id, state)

    _save_session_state(state)
    return _format_anchor_response(state, idx)


def _format_anchor_response(state: Dict, idx: int) -> Dict[str, Any]:
    """Сформировать ответ с якорной задачей."""
    anchor = state['anchor_tasks'][idx]
    return {
        'done': False,
        'question': None,
        'step': 'anchors',
        'q_index': len(ACTIVE_STEPS) + idx + 1,
        'total_questions': len(ACTIVE_STEPS) + len(state['anchor_tasks']),
        'anchor': {
            'task_id': anchor['db_id'],
            'statement': anchor['statement'],
            'section': anchor['section'],
            'section_ru': {
                'algebra': 'Алгебра',
                'number_theory': 'Теория чисел',
                'geometry': 'Геометрия',
                'combinatorics': 'Комбинаторика',
                'logic': 'Логика',
            }.get(anchor['section'], anchor['section']),
            'anchor_idx': idx + 1,
            'total_anchors': len(state['anchor_tasks']),
            'figure_url': anchor.get('figure_url'),
        },
    }


def finish(user_id: int, state: Optional[Dict] = None) -> Dict[str, Any]:
    """Финализировать анкету: вычислить prior, сохранить в БД.

    Сохраняет в CuratorState.prep_state.intake:
      - answers (все ответы анкеты)
      - goal, goal_auto
      - daily_tasks (дневная норма)
      - weak_sections, weak_priority
      - prior_mu, prior_sigma
      - anchor_results
      - completed_at
    """
    if state is None:
        state = _get_session_state()
    if not state:
        return {'done': True, 'error': 'Нет данных анкеты.'}

    # Вычисляем результат
    result = compute_prior(state.get('answers', {}), state.get('anchor_results', []))

    # Собираем решения всех 5 якорей для финального показа
    anchor_solutions = []
    anchor_tasks = state.get('anchor_tasks', [])
    anchor_results = state.get('anchor_results', [])
    for i, task in enumerate(anchor_tasks):
        user_correct = None
        if i < len(anchor_results):
            user_correct = anchor_results[i].get('correct')
        anchor_solutions.append({
            'section': task.get('section', ''),
            'section_ru': {
                'algebra': 'Алгебра',
                'number_theory': 'Теория чисел',
                'geometry': 'Геометрия',
                'combinatorics': 'Комбинаторика',
                'logic': 'Логика',
            }.get(task.get('section', ''), task.get('section', '')),
            'statement': task.get('statement', ''),
            'answer': task.get('answer', ''),
            'solution': task.get('solution', ''),
            'correct': user_correct,
            'skipped': bool(i < len(anchor_results) and anchor_results[i].get('skipped')),
            'figure_url': task.get('figure_url'),
        })

    result_payload = {
        'class_level': result.class_level,
        'goal': result.goal,
        'goal_auto': result.goal_auto,
        'experience': result.experience,
        'daily_tasks': result.daily_tasks,
        'weak_sections': result.weak_sections,
        'weak_priority': result.weak_priority,
        'prior_mu': result.prior_mu,
        'prior_sigma': result.prior_sigma,
        'anchors_count': len(result.anchors),
        'anchors_correct': sum(1 for a in result.anchors if a.get('correct')),
        'anchor_solutions': anchor_solutions,
    }

    # Сохраняем в БД (включая решения, чтобы они пережили перезагрузку страницы)
    if not _save_intake_to_db(user_id, result, state, anchor_solutions):
        return _get_completed_result(user_id) or {"done": True, "error": "Загрузи анкету ещё раз."}

    # Создаём месячный цикл подготовки сразу после анкеты, чтобы
    # /daily_tasks увидел активный цикл и показал «пройди утренний срез»
    # вместо «Задач пока нет». Без этого get_cycle_info вернёт active=False.
    try:
        from curator.monthly_cycle import build_or_get_cycle
        _grade = int(result.class_level) if result.class_level else 9
        build_or_get_cycle(user_id, _grade)
    except Exception as _cycle_err:
        logger.warning("intake: build_or_get_cycle failed: %s", _cycle_err)

    return {
        'done': True,
        'result': result_payload,
    }


def _save_intake_to_db(user_id: int, result: IntakeResult, state: Dict, anchor_solutions: Optional[List] = None) -> bool:
    """Сохранить результат анкеты в CuratorState.prep_state.intake."""
    from models import db
    from models_curator import CuratorState

    cs = (CuratorState.query.filter_by(user_id=user_id)
          .populate_existing().with_for_update().first())
    if cs is None:
        cs = CuratorState(user_id=user_id)
        db.session.add(cs)

    prep_state = _prep_state_dict(cs)
    existing = prep_state.get('intake')
    if isinstance(existing, dict) and existing.get('completed'):
        return False

    # Перепрохождение (после restart()): XP не начисляем повторно,
    # класс из анкеты перезаписывает профильный.
    is_retake = int(prep_state.get('intake_retakes') or 0) > 0

    prep_state['intake'] = {
        'completed': True,
        'completed_at': datetime.utcnow().isoformat(),
        'skip_probe': bool(state.get('anchors_unavailable')),  # срез пройден в анкете
        'retake': is_retake,
        'class_level': result.class_level,
        'goal': result.goal,
        'goal_auto': result.goal_auto,
        'experience': result.experience,
        'daily_tasks': result.daily_tasks,
        'weak_sections': result.weak_sections,
        'weak_priority': result.weak_priority,
        'prior_mu': result.prior_mu,
        'prior_sigma': result.prior_sigma,
        'answers': state.get('answers', {}),
        'anchor_results': state.get('anchor_results', []),
        'anchor_solutions': anchor_solutions or [],
    }

    prep_state.pop('_intake_session', None)
    cs.prep_state = prep_state

    # Подтверждённый класс, уровень, завершение и награда записываются вместе.
    # До последнего ответа анкета ещё не пройдена.
    from models import User
    from services.level_engine import apply_prior
    user = db.session.get(User, user_id)
    if user:
        if result.class_level:
            user.preferred_grade = int(result.class_level)
        if not is_retake:
            user.experience_points = (user.experience_points or 0) + 20
    cs.grade = result.class_level
    apply_prior(cs, result.prior_mu, result.prior_sigma)
    db.session.commit()
    logger.info(
        f"intake saved: user={user_id} class={result.class_level} "
        f"goal={result.goal} auto={result.goal_auto} "
        f"daily={result.daily_tasks} weak={result.weak_sections} "
        f"mu={result.prior_mu} sigma={result.prior_sigma} retake={is_retake}"
    )
    return True
