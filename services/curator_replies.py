"""Short answers based on the student's actual lesson, without an LLM round trip."""
from __future__ import annotations

import logging
import re

logger = logging.getLogger('formyla.curator_chat')

NEXT_STEPS = frozenset({'daily', 'progress', 'goal', 'focus', 'help'})


def _reply(text, step=None):
    return dict(content=text, next_step=step, fallback=False, off_topic=False)


def introduction(user_id):
    from services.daily_olympiad import user_olympiad

    focus = user_olympiad(user_id)
    if focus:
        opening = f"Твоя цель — {focus['name']}, {focus['grade']} класс. "
    else:
        opening = 'Могу помочь выбрать олимпиаду или начать с общей подготовки. '
    return _reply(
        opening + 'Покажу, что делать сегодня и как меняются твои результаты. '
        'Напиши «Подскажи первый шаг в задаче дня №2» или пришли скриншот решения.', 'daily')


def _progress(user_id, grade=None):
    from services.daily_activity import topic_progress, recent_daily_activity
    from services.daily_olympiad import user_cycle_grade

    grade = grade or user_cycle_grade(user_id)
    pair = topic_progress(user_id, grade)
    if pair:
        a, b = pair['earlier'], pair['later']
        text = (f"«{pair['title']}», сложность {pair['level']} из 4. "
                f"{a['date']:%d.%m} верно {a['correct']} из {a['answered']}, "
                f"{b['date']:%d.%m} — {b['correct']} из {b['answered']}. "
                f"Во второй день доля верных ответов {pair['trend']}.")
        if b['correct'] < b['answered']:
            text += ' Посмотри разбор одной ошибки и попробуй повторить этот шаг самостоятельно.'
        else:
            text += ' Попробуй объяснить, почему сработал твой способ решения.'
        return _reply(text, 'progress')

    # The same seven completed Moscow dates shown by the dashboard, excluding today.
    week = recent_daily_activity(user_id)
    if week:
        text = (f"За семь полных дней до сегодняшнего верно {week['correct']} из {week['answered']}. "
                f"Дней с ответами — {week['active']}. ")
    else:
        text = 'Для сравнения пока мало данных. '
    return _reply(text + 'Чтобы увидеть динамику, реши в разные дни задачи по одной теме и на одном уровне сложности.', 'progress')


def _lesson(user_id, explain):
    from curator.session_plan import session_info
    from services.curator_day import student_day
    from services.daily_olympiad import daily_context, topic_stats
    from services.theme_registry import theme_title

    context = daily_context(user_id)
    day = student_day(user_id, session_info(user_id), context)
    status = context.get('status')
    if day.kind in ('mock', 'method', 'rest'):
        return _reply(day.description, 'progress' if day.kind == 'rest' else 'daily')
    if status == 'stale_set':
        former = context.get('former_name')
        source = f'Прежняя цель — {former}. ' if former else ''
        return _reply(source + 'Сегодняшние задачи и ответы сохранились. '
                      f"Следующий набор учтёт новую цель — {context['name']}. "
                      + day.description, 'daily')
    if day.kind == 'done' and (not explain or not day.theme):
        return _reply(day.description, 'daily' if day.has_set else 'progress')
    if day.kind == 'pending':
        return _reply(day.description, 'daily')
    if status == 'no_profile':
        return _reply('Для этой олимпиады и класса пока нет отдельного плана. '
                      'Сейчас доступна общая подготовка. ' + day.description, 'daily')

    title = theme_title(day.theme) if day.theme else None
    parts = []
    if title:
        parts.append(f'Тема занятия — «{title}».')
    if explain:
        if status == 'applied' and title:
            parts.append(f"Она входит в твой план подготовки. Цель — {context['name']}, {context['grade']} класс.")
            if context.get('source') == 'catalog_frequency':
                stats = topic_stats(context['slug'], context['grade']) or {}
                total = stats.get('n_classified')
                count = next((t.get('count') for t in stats.get('themes', []) if t['id'] == day.theme), None)
                if count and total:
                    parts.append(f'В архиве она встречается в {count} из {total} заданий с известной темой.')
        elif status == 'no_olympiad':
            parts.append('Сейчас у тебя общая подготовка. Если выберешь олимпиаду, '
                         'при подборе тем учтём задания прошлых лет для твоего класса.')
        elif not title:
            parts.append('У этого занятия я не вижу одной общей темы. Уточни, какую задачу ты имеешь в виду.')
        if day.base_level:
            parts.append(f'Основная сложность тренировки — {day.base_level} из 4.')
    if day.kind == 'probe':
        parts.append('Начни с теста из пяти задач. Он поможет подобрать сложность по этой теме. '
                     'После него откроется тренировка.')
    elif day.kind == 'done':
        parts.append(day.description)
    elif day.has_set:
        if day.quota is not None:
            if day.answered:
                parts.append(f'Ты ответил на {day.answered} из {day.quota}. Осталось — {day.quota - day.answered}.')
            else:
                parts.append(f'Задач в тренировке — {day.quota}.')
        parts.append('В «Задачах дня» продолжи с первой задачи без ответа.' if day.answered else
                     'В «Задачах дня» нажми «Решить первую задачу».')
    elif not explain or not parts:
        parts.append('Открой «Задачи дня» и начни с первой задачи. '
                     'Если будет трудно, выпиши, что дано и что нужно найти.')
    return _reply(' '.join(parts), 'daily')


def quick_reply(user_id, user_text, *, grade=None):
    """Match whole, standalone questions only. Leave multi-part requests to the tutor."""
    q = ' '.join(user_text.casefold().replace('ё', 'е').split()).strip(' .?!…')
    q = re.sub(r'^(?:привет|здравствуй(?:те)?|куратор)[ ,!.]+', '', q)
    try:
        if q in ('привет', 'ку', 'здравствуй', 'здравствуйте', 'добрый день', 'привет куратор',
                 'зачем ты нужен', 'зачем нужен куратор', 'кто ты', 'что ты умеешь', 'что умеешь',
                 'чем ты можешь помочь', 'чем можешь помочь', 'как ты можешь мне помочь'):
            return introduction(user_id)
        if q in ('как выбрать олимпиаду', 'как сменить олимпиаду', 'как поменять олимпиаду'):
            return _reply('В списке над чатом выбери олимпиаду для своего класса и нажми «Применить». '
                          'Уже выданные задачи сохранятся. Новый выбор повлияет на следующие занятия.', 'focus')
        if q in ('как поставить цель', 'как изменить цель', 'как указать дату', 'как задать цель'):
            return _reply('В разделе «Личная цель» выбери желаемый результат. '
                          'Если знаешь дату, укажи её и сохрани изменения.', 'goal')
        if q in ('как разобрать ошибку', 'что делать если ошибся'):
            return _reply('Открой разбор и найди первый шаг, где твоё решение отличается. '
                          'Напиши номер задачи дня или пришли скриншот. Помогу проверить рассуждение.', 'daily')
        if q in ('прогресс', 'мой прогресс', 'какой у меня прогресс', 'какой мой прогресс',
                 'покажи мой прогресс', 'как я продвигаюсь', 'какие у меня результаты', 'как мои успехи'):
            return _progress(user_id, grade)
        if q in ('что делать сегодня', 'что мне делать сегодня', 'что сегодня', 'что на сегодня',
                 'что у меня сегодня', 'что сегодня решать', 'что решать сегодня', 'что мне делать',
                 'с чего начать', 'с чего начать подготовку', 'какой план на сегодня', 'план на сегодня',
                 'сколько задач осталось', 'какая тема сегодня', 'сколько мне осталось'):
            return _lesson(user_id, False)
        if q in ('почему эта тема', 'почему именно эта тема', 'почему сегодня эта тема',
                 'почему такие задачи', 'почему мне дали эту тему', 'как выбрана тема'):
            return _lesson(user_id, True)
    except Exception:
        logger.warning('curator_chat: student data unavailable for direct reply', exc_info=True)
        return _reply('Не могу сейчас проверить твои данные. Посмотри текущее занятие в «Задачах дня».', 'daily')
    return None
