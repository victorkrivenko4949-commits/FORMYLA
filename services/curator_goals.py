"""An optional personal objective, independent of the chosen olympiad and plan."""
from __future__ import annotations

import json

# Only these statements go into the model's context. Legacy goal_text can be
# arbitrary text and still belongs to the original onboarding questionnaire.
GOALS = {
    'final': {
        'title': 'Выйти в финал',
        'step': 'После тренировки попробуй задание отборочного тура своей олимпиады.',
    },
    'score': {
        'title': 'Повысить результат',
        'step': 'Разбери одну ошибку. Когда тема повторится, попробуй другую задачу того же уровня.',
    },
    'admission': {
        'title': 'Подготовиться к поступлению',
        'step': 'Проверь на сайте вуза правила для своей программы и года поступления. '
                'Условия приёма зависят от олимпиады и результата.',
    },
}


def goal_from_state(state):
    key = state.get('learning_goal')
    if isinstance(key, str) and key in GOALS:
        return dict(key=key, **GOALS[key])
    return None


def personal_goal(user_id):
    from models_curator import CuratorState
    from services.intake_service import _prep_state_dict

    cs = CuratorState.query.filter_by(user_id=user_id).first()
    return goal_from_state(_prep_state_dict(cs)) if cs else None


def save_personal_goal(user_id, key):
    """Update just the goal. The caller must commit or roll back."""
    from models import db
    from models_curator import CuratorState

    if key != '' and key not in GOALS:
        raise ValueError('unknown goal')
    cs = (CuratorState.query.filter_by(user_id=user_id)
          .populate_existing().with_for_update().first())
    if not cs:
        if not key:
            return
        cs = CuratorState(user_id=user_id)
        db.session.add(cs)
    raw = cs.prep_state
    if isinstance(raw, str):
        raw = json.loads(raw)
    if raw is not None and not isinstance(raw, dict):
        raise ValueError('invalid profile')
    state = dict(raw or {})
    if key:
        state['learning_goal'] = key
    else:
        state.pop('learning_goal', None)
    cs.prep_state = state
