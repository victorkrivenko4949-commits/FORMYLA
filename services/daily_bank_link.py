"""Одна выдача банка на ученика. Владельцем ответа служит либо
BankIssue, либо DailyTaskItem с явным идентификатором задачи банка.
"""
from __future__ import annotations

import json


def item_spec(task, **fields):
    """Формат прежний. Добавляем идентификатор только реальным строкам таблицы."""
    spec = {'source': 'formyla_bank', **fields}
    if task.get('source') == 'daily_task_bank':
        key = task['bank_task_id']
        if type(key) is not int or key <= 0:
            raise ValueError('Некорректный bank_task_id')
        spec['bank_task_id'] = key
    return json.dumps(spec, ensure_ascii=False)


def linked_task_id(raw):
    """Никаких совпадений по тексту, дате, позиции или id из разных таблиц."""
    if not raw or '"bank_task_id"' not in raw:
        return None
    try:
        spec = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(spec, dict) or spec.get('source') != 'formyla_bank':
        return None
    key = spec.get('bank_task_id')
    return key if type(key) is int and key > 0 else None


def issued_bank_tasks(user_id):
    """Выборка под блокировкой до записи владельца в той же транзакции.

    Два разных потока могут одновременно подбирать задачи для одного ученика.
    В PostgreSQL блокируем строку пользователя, в SQLite резервируем запись
    до чтения истории. Существующую транзакцию не завершаем.
    """
    from models import BankIssue, DailyTaskBank, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet

    connection = db.session.connection()
    if connection.dialect.name == 'postgresql':
        from models import User
        db.session.query(User.id).filter(User.id == user_id).with_for_update().one()
    elif connection.dialect.name == 'sqlite':
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql('BEGIN IMMEDIATE')

    direct = (db.session.query(BankIssue.task_id, DailyTaskBank.statement)
              .outerjoin(DailyTaskBank, DailyTaskBank.id == BankIssue.task_id)
              .filter(BankIssue.user_id == user_id))
    issued, texts = set(), set()
    for task_id, statement in direct:
        issued.add(task_id)
        if statement:
            texts.add(statement)
    linked = (db.session.query(DailyTaskItem.gemini_spec_json, DailyTaskItem.task_text)
              .join(DailyTaskSet, DailyTaskSet.id == DailyTaskItem.daily_set_id)
              .filter(DailyTaskSet.user_id == user_id,
                      DailyTaskItem.gemini_spec_json.like('%"bank_task_id"%')))
    for raw, statement in linked:
        task_id = linked_task_id(raw)
        if task_id is not None:
            issued.add(task_id)
            if statement:
                texts.add(statement)
    return issued, texts


def claim_linked_answer(item, answer):
    """Второй ответ на уже решённую задачу не может начислить ещё +5 XP.

    Проверка актуальности и запись выполняются одним UPDATE внутри транзакции
    сохранения ответа. Старые попытки и повтор после неверного ответа доступны.
    """
    if linked_task_id(item.gemini_spec_json) is None:
        return True
    from daily_tasks.models import DailyTaskItem

    return (DailyTaskItem.query
            .filter(DailyTaskItem.id == item.id,
                    DailyTaskItem.user_answer == item.user_answer,
                    DailyTaskItem.is_correct.isnot(True),
                    DailyTaskItem.xp_awarded.isnot(True))
            .update({DailyTaskItem.user_answer: answer}, synchronize_session=False)) == 1
