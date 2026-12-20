"""An optional objective, with a preparation date scoped to a specific profile."""
from __future__ import annotations

import json

# Only these statements go into the model's context. Legacy goal_text can be
# arbitrary text and still belongs to the original onboarding questionnaire.
GOALS = {
    'final': {
        'title': 'Выйти в финал',
        'step': 'Начни с задания отборочного тура, если оно доступно для твоего класса.',
    },
    'diploma': {
        'title': 'Стать призёром',
        'step': 'Попробуй одну задачу на ступень сложнее. В заданиях финала проверь каждый шаг доказательства.',
    },
    'win': {
        'title': 'Победить в олимпиаде',
        'step': 'Попробуй до двух задач повышенной сложности. Проверь полноту доказательства в задаче финала.',
    },
    'score': {
        'title': 'Повысить результат',
        'step': 'Разбери одну ошибку и закрепи приём на более простой задаче, если она есть в подборке.',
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


def save_personal_goal(user_id, key, *, deadline=None, scope=None, source='personal'):
    """The caller commits or rolls back. Legacy clients omit the date field."""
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
        if deadline:
            from services.practice_strategy import confirmed_deadline
            state['learning_deadline'] = confirmed_deadline(user_id, deadline, scope, source)
        elif deadline == '':
            state.pop('learning_deadline', None)
    else:
        state.pop('learning_goal', None)
        state.pop('learning_deadline', None)
    cs.prep_state = state
