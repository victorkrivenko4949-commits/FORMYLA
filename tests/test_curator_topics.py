"""One conversation for study, general questions and short follow-ups."""
import pytest

import services.curator_chat as curator_chat
from models import db, User, CuratorChatMessage


@pytest.fixture
def free_user(app, monkeypatch):
    """Обычный бесплатный пользователь (без подписки и без админ-прав).

    is_admin_id отключаем: в свежей тестовой базе он получает id=1,
    который в проде принадлежит владельцу и считается админом.
    """
    import services.curator_actions as curator_actions
    monkeypatch.setattr(curator_actions, 'is_admin_id', lambda uid=None, **k: False)
    u = User(email='free_user@test.ru', nickname='free_user')
    db.session.add(u)
    db.session.commit()
    return u


@pytest.mark.parametrize("question", [
    "Какая завтра будет погода в Москве?",
    "Объясни, почему листья осенью меняют цвет",
    "Реши уравнение x^2 - 5x + 6 = 0",
    "Сколько задач в день даётся на бесплатном тарифе?",
    "А почему?",
])
def test_one_generation_without_topic_gate(free_user, monkeypatch, question):
    calls = []

    def answer(messages, **kwargs):
        calls.append(messages)
        return 'Ответ на вопрос.'

    monkeypatch.setattr(curator_chat, '_call_deepseek', answer)
    reply = curator_chat.generate_reply(free_user.id, question)
    assert not reply['off_topic'] and not reply['fallback']
    assert reply['content'] == 'Ответ на вопрос.'
    assert len(calls) == 1 and calls[0][-1] == {'role': 'user', 'content': question}
    assert 'только по математике' not in curator_chat.SYSTEM_PROMPT
    assert 'Всегда давай план' not in curator_chat.SYSTEM_PROMPT


def test_guide_included_for_everyone(free_user, monkeypatch):
    """Справка FORMYLA и действия куратора — в промпте у всех
    (CURATOR_ACTIONS_ALL_V1: бесплатный куратор = платный)."""

    ctx = curator_chat.build_context(free_user.id)
    msgs = curator_chat._system_messages(ctx)
    joined = '\n'.join(m['content'] for m in msgs)
    assert 'Справка FORMYLA' in joined
    # действия куратора ([[ACTION) теперь доступны и бесплатнику
    assert '[[ACTION' in joined


# ── Доступ на бесплатном тарифе ──────────────────────────────────────────────

@pytest.fixture
def curator_app(app):
    """Тестовое приложение с blueprint'ом куратора.

    routes/__init__.py авто-регистрирует curator_chat_bp на любом Flask-приложении
    (admin_base autoreg), поэтому дублирующую регистрацию не делаем.
    """
    from routes.curator_chat import curator_chat_bp
    if 'curator_chat' not in app.blueprints:
        app.register_blueprint(curator_chat_bp)
    return app


def test_curator_page_open_for_free_user(curator_app, free_user):
    """Бесплатник открывает /curator — 200, а не 404."""
    client = curator_app.test_client()
    with client.session_transaction() as sess:
        sess['_user_id'] = str(free_user.id)

    resp = client.get('/curator')
    assert resp.status_code == 200
    assert 'Куратор'.encode('utf-8') in resp.data


def test_curator_chat_send_for_free_user(curator_app, free_user, monkeypatch):
    """Бесплатник пишет в чат — сообщение сохраняется, куратор отвечает."""
    client = curator_app.test_client()
    with client.session_transaction() as sess:
        sess['_user_id'] = str(free_user.id)

    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda *_: 'Разберём принцип Дирихле.')

    resp = client.post('/api/curator/chat',
                       json={'text': 'Как решать задачи на принцип Дирихле?'})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['ok'] is True
    roles = [m['role'] for m in data['messages']]
    assert 'user' in roles and 'curator' in roles
    # сообщение и ответ сохранены в истории
    saved = CuratorChatMessage.query.filter_by(user_id=free_user.id).all()
    assert any(m.role == 'curator' and 'Дирихле' in m.content for m in saved)


def test_curator_chat_off_topic_for_free_user(curator_app, free_user, monkeypatch):
    """A general question goes to the same tutor."""
    client = curator_app.test_client()
    with client.session_transaction() as sess:
        sess['_user_id'] = str(free_user.id)

    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda *_: 'Вот короткая шутка.')

    resp = client.post('/api/curator/chat', json={'text': 'Расскажи анекдот'})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['ok'] is True
    curator_msgs = [m['content'] for m in data['messages'] if m['role'] == 'curator']
    assert curator_msgs
    assert curator_msgs[-1] == 'Вот короткая шутка.'
