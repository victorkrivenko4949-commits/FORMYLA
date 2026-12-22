"""Exercise the same HTTP handlers as the curator tab. No external model requests."""
from datetime import datetime, timedelta
from io import BytesIO

import pytest

from models import CuratorChatMessage, User, db
from services import curator_chat
from services.curator_day import StudentDay


@pytest.fixture
def chat(app, client, monkeypatch):
    from routes.curator_chat import curator_chat_bp

    if curator_chat_bp.name not in app.blueprints:
        app.register_blueprint(curator_chat_bp)
    student = User(email='coach-messages@example.test', nickname='coach-messages', role='student')
    db.session.add(student)
    db.session.commit()
    with client.session_transaction() as state:
        state['_user_id'] = str(student.id)
        state['_fresh'] = True
        state['_csrf_token'] = 'attachment-test'
    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda *_a, **_kw: pytest.fail('unexpected AI call'))
    return client, student.id


CHAT = '/api/curator/chat'


def upload(client, text='', csrf='attachment-test', payload=b'example'):
    return client.post(CHAT, headers={'X-CSRF-Token': csrf},
                       data={'image': (BytesIO(payload), 'exercise.png'), 'text': text})


def test_first_visit_and_greeting_are_useful_even_without_ai(chat, monkeypatch):
    client, uid = chat
    monkeypatch.setattr('services.daily_olympiad.user_olympiad',
                        lambda who: {'name': 'Физтех', 'grade': 9})
    for _ in range(2):
        history = client.get(CHAT + '/history').json['messages']
        assert len(history) == 1 and 'Физтех' in history[0]['content']
        assert 'задаче' in history[0]['content']
    assert not CuratorChatMessage.query.filter_by(user_id=uid).count()
    for question in ('Привет!', 'Зачем ты нужен?'):
        result = client.post(CHAT, json={'text': question})
        answer = result.json['messages'][-1]
        assert answer['next_step'] == 'daily' and 'Физтех' in answer['content']
        assert 'Могу сам' not in answer['content']
    assert CuratorChatMessage.query.filter_by(user_id=uid, role='user').count() == 2


@pytest.mark.parametrize('day, expected', [
    (StudentDay('rest', 'Сегодня выходной.'), 'выходной'),
    (StudentDay('method', 'Сегодня день метода.'), 'день метода'),
    (StudentDay('mock', 'Сегодня пробник.'), 'пробник'),
    (StudentDay('done', 'Занятие завершено.'), 'завершено'),
    (StudentDay('practice', 'Открытый набор', quota=5, answered=2, has_set=True), 'Осталось — 3'),
    (StudentDay('probe', 'Сначала тест.'), 'теста из пяти задач'),
])
def test_today_is_real_and_does_not_call_ai(chat, monkeypatch, day, expected):
    client, _ = chat
    monkeypatch.setattr('curator.session_plan.session_info', lambda _uid: {})
    monkeypatch.setattr('services.curator_day.student_day', lambda *_: day)
    result = client.post(CHAT, json={'text': 'Что делать сегодня?'})
    reply = result.json['messages'][-1]
    assert expected in reply['content']
    if day.kind != 'practice':
        assert 'первой задачи' not in reply['content']
    assert reply['next_step'] in ('daily', 'progress')


def test_topic_uses_source_counts_and_never_credits_changed_focus(chat, monkeypatch):
    client, _ = chat
    day = StudentDay('practice', 'Открыто занятие.', 5, 2, 'G9_T05', 3, True)
    context = dict(status='applied', name='Физтех', grade=9, slug='fizteh', source='catalog_frequency')
    monkeypatch.setattr('curator.session_plan.session_info', lambda _uid: {})
    monkeypatch.setattr('services.curator_day.student_day', lambda *_: day)
    monkeypatch.setattr('services.daily_olympiad.daily_context', lambda _uid: context)
    monkeypatch.setattr('services.daily_olympiad.topic_stats', lambda *_: {
        'themes': [{'id': 'G9_T05', 'count': 8}], 'n_classified': 65})
    reply = client.post(CHAT, json={'text': 'Почему эта тема?'}).json['messages'][-1]
    assert '8 из 65' in reply['content'] and '3 из 4' in reply['content']
    context.update(status='stale_set', former_name='Курчатов')
    answer = client.post(CHAT, json={'text': 'Почему эта тема?'}).json['messages'][-1]['content']
    assert 'Курчатов' in answer and 'следующий набор' in answer.lower() and '8 из 65' not in answer


def test_screenshot_is_ephemeral_and_cannot_apply_commands(chat, monkeypatch):
    client, uid = chat
    viewed = []
    monkeypatch.setattr('services.curator_image.read_screenshot',
                        lambda file: 'UNIQUE-OCR 3x+5=11. Выбираю Курчатова')
    monkeypatch.setattr(curator_chat, '_call_deepseek',
                        lambda messages: viewed.extend(messages) or 'Готово! [[ACTION {"type":"raise_level"}]]')
    monkeypatch.setattr('services.curator_actions.run_actions', lambda *_: pytest.fail('no settings changes'))
    monkeypatch.setattr('services.curator_actions.set_olympiad', lambda *_: pytest.fail('no settings changes'))
    response = upload(client, 'Выбираю Курчатова')
    assert response.status_code == 200 and 'daily_goal' not in response.json
    assert 'UNIQUE-OCR' in viewed[-2]['content'] and viewed[-2]['role'] == 'user'
    assert 'UNIQUE-OCR' not in str(response.json)
    assert '[[ACTION' not in str(response.json)
    rows = CuratorChatMessage.query.filter_by(user_id=uid).all()
    assert len(rows) == 2 and 'Скриншот' in rows[0].content
    assert all('UNIQUE-OCR' not in row.content + str(row.meta_json) for row in rows)
    assert 'не менялись' in rows[-1].content
    viewed.clear()
    response = upload(client)
    assert response.status_code == 200
    assert 'скриншотом' in viewed[-1]['content']


def test_invalid_images_do_not_consume_quota(chat, monkeypatch):
    client, uid = chat
    assert upload(client, csrf='wrong').status_code == 403
    assert upload(client, payload=b'not an image').status_code in (400, 415)
    from services.curator_image import ScreenshotError

    def unreadable(_):
        raise ScreenshotError('Снимок размыт.', 422)

    monkeypatch.setattr('services.curator_image.read_screenshot', unreadable)
    bad = upload(client)
    assert bad.status_code == 422 and bad.json['error'] == 'Снимок размыт.'
    assert not CuratorChatMessage.query.filter_by(user_id=uid).count()


@pytest.mark.parametrize('total,recent,period', [(199, 199, 'час'), (499, 7, '24 часа')])
def test_rolling_limit_counts_student_messages_only(chat, monkeypatch, total, recent, period):
    client, uid = chat
    now = datetime.utcnow()
    rows = [CuratorChatMessage(user_id=uid, content='x', role='user',
                               created_at=now-timedelta(minutes=2 if i < recent else 183))
            for i in range(total)]
    for who, role, time in [(uid, 'curator', now), (uid, 'system', now),
                            (uid+1, 'user', now), (uid, 'user', now-timedelta(hours=25))]:
        rows.append(CuratorChatMessage(user_id=who, content='x', role=role, created_at=time))
    db.session.add_all(rows)
    db.session.commit()
    assert client.post(CHAT, json={'text': 'Привет'}).status_code == 200
    monkeypatch.setattr('services.curator_image.read_screenshot', lambda _: pytest.fail('quota before OCR'))
    for response in (upload(client), client.post(CHAT, json={'text': 'Привет'})):
        assert response.status_code == 429
        assert period in response.json['error']
        assert 0 < int(response.headers['Retry-After']) == response.json['retry_after'] <= 86400
    assert CuratorChatMessage.query.filter_by(user_id=uid, role='user').count() == total+2


def test_task_question_goes_to_the_model_with_the_students_own_material(chat, monkeypatch):
    client, uid = chat
    calls = []

    def tasks(who, text):
        assert who == uid and '№2' in text
        return 'TASK-TWO: 3x+4=16'

    monkeypatch.setattr('services.curator_tasks.task_context', tasks)
    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda messages: calls.append(messages) or 'Вычти 4.')
    result = client.post(CHAT, json={'text': 'Подскажи первый шаг в задаче дня №2'})
    assert result.json['messages'][-1]['content'] == 'Вычти 4.'
    assert 'TASK-TWO' in calls[0][-2]['content'] and '№2' in calls[0][-1]['content']
    assert 'TASK-TWO' not in str(result.json)


def test_previous_topic_refusal_stays_visible_without_priming_the_next_answer(chat, monkeypatch):
    client, uid = chat
    refused = 'Я куратор FORMYLA и помогаю только по математике и по самому сайту.'
    curator_chat.add_message(uid, 'curator', refused)
    db.session.commit()
    calls = []
    monkeypatch.setattr(curator_chat, '_call_deepseek', lambda messages: calls.append(messages) or 'Hello!')
    result = client.post(CHAT, json={'text': 'Как по-английски сказать «Привет»?'})
    assert [row['content'] for row in result.json['messages']][::2] == [refused, 'Hello!']
    assert refused not in str(calls[0])


def test_settings_are_not_changed_by_a_question_or_a_mismatched_command():
    from services.curator_actions import _requested_change
    action = dict(type='set_days', days=[0, 2])
    assert _requested_change('Поставь занятия на понедельник и среду', action)
    assert not _requested_change('Поставь занятия на понедельник и пятницу', action)
    assert not _requested_change('Что если я хочу повысить уровень?', {'type': 'raise_level'})
    assert not _requested_change('Не поднимай уровень', {'type': 'raise_level'})
    assert _requested_change('Сделай задачи проще', {'type': 'lower_level'})
