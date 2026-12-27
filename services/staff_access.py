# -*- coding: utf-8 -*-
"""Доступ «только поддержка и статистика» — без остальных админ-прав.

Права закрепляются за номером аккаунта, а не за ником: ник пользователь меняет
сам, а репозиторий публичный. При первом обращении находим уже существующий
аккаунт с ником из STAFF_NICK и записываем его id в app_config. После этого
смена ника ничего не даёт и не отнимает.

Отозвать доступ: записать '0' в app_config по ключу CONFIG_KEY.
"""
import logging
from datetime import datetime

from sqlalchemy import func, text

logger = logging.getLogger(__name__)

STAFF_NICK = 'victor2'
# Аккаунты, созданные позже выдачи прав, их не получают.
CREATED_BEFORE = datetime(2026, 12, 28)
CONFIG_KEY = 'staff_support_stats_user_id'


def _staff_user_id():
    from models import db, User
    try:
        with db.engine.begin() as conn:
            conn.execute(text(
                'CREATE TABLE IF NOT EXISTS app_config ('
                'config_key VARCHAR(64) PRIMARY KEY, config_value TEXT, '
                'updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)'))
            query = text('SELECT config_value FROM app_config WHERE config_key = :k')
            row = conn.execute(query, {'k': CONFIG_KEY}).first()
            if row is None:
                ids = [r[0] for r in db.session.query(User.id).filter(
                    func.lower(User.nickname) == STAFF_NICK,
                    User.created_at < CREATED_BEFORE,
                ).limit(2)]
                # Нет аккаунта или их несколько — не угадываем и ничего не даём.
                value = str(ids[0]) if len(ids) == 1 else '0'
                conn.execute(text(
                    'INSERT INTO app_config (config_key, config_value) '
                    'VALUES (:k, :v) ON CONFLICT (config_key) DO NOTHING'
                ), {'k': CONFIG_KEY, 'v': value})
                logger.info('[staff_access] %s -> user id %s', STAFF_NICK, value)
                row = conn.execute(query, {'k': CONFIG_KEY}).first()
        return int(row[0])
    except Exception:
        logger.exception('[staff_access] не удалось проверить доступ')
        return 0


def has_support_stats_access(user) -> bool:
    """Полный админ или закреплённый сотрудник поддержки."""
    if not getattr(user, 'is_authenticated', False) or getattr(user, 'is_guest', False):
        return False
    if getattr(user, 'is_admin', False) is True:
        return True
    return user.id == _staff_user_id()
