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


def lock_daily_issuance(user_id):
    """Блокировка на время проверки выдачи и записи задач, без commit."""
    from models import db

    connection = db.session.connection()
    if connection.dialect.name == 'postgresql':
        from models import User
        db.session.query(User.id).filter(User.id == user_id).with_for_update().one()
    elif connection.dialect.name == 'sqlite':
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql('BEGIN IMMEDIATE')


def issued_bank_tasks(user_id):
    """Выборка под блокировкой до записи владельца в той же транзакции.

    Два разных потока могут одновременно подбирать задачи для одного ученика.
    В PostgreSQL блокируем строку пользователя, в SQLite резервируем запись
    до чтения истории. Существующую транзакцию не завершаем.
    """
    from models import BankIssue, DailyTaskBank, db
    from daily_tasks.models import DailyTaskItem, DailyTaskSet

    lock_daily_issuance(user_id)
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


def _claim_first_answer(rows, model, answer):
    """Фиксируем первую проверенную попытку в транзакции с результатом и XP.

    Проверка решения может занять время. К её завершению другая вкладка
    уже могла записать ответ. Условный UPDATE не перезаписывает попытку.
    """
    return (rows.filter(model.user_answer.is_(None), model.answered_at.is_(None),
                        model.is_correct.is_(None), model.xp_awarded.isnot(True))
            .update({model.user_answer: answer}, synchronize_session=False)) == 1


def claim_set_answer(item, answer):
    from daily_tasks.models import DailyTaskItem

    rows = DailyTaskItem.query.filter_by(id=item.id, daily_set_id=item.daily_set_id,
                                        task_text=item.task_text)
    return _claim_first_answer(rows, DailyTaskItem, answer)


def claim_bank_answer(issue, answer):
    from models import BankIssue

    rows = BankIssue.query.filter_by(id=issue.id, user_id=issue.user_id, task_id=issue.task_id)
    return _claim_first_answer(rows, BankIssue, answer)


def credit_answer(row, user_id):
    """Вызывается только после успешного захвата первой верной попытки."""
    from sqlalchemy import func
    from models import User

    # Блокируемая операция увеличения хранит предыдущие начисления, даже
    # если одновременно проверили другую задачу этого же ученика.
    credited = User.query.filter_by(id=user_id).update({
        User.experience_points: func.coalesce(User.experience_points, 0) + 5,
        User.total_problems_solved: func.coalesce(User.total_problems_solved, 0) + 1,
    }, synchronize_session="fetch")
    if credited != 1:
        raise LookupError("Ученик не найден при начислении баллов")
    row.xp_awarded = True
