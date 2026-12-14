"""Общий режим доступа. Не меняет историю платежей, подписок и роли."""
import os


FREE_NOTICE = 'Все функции FORMYLA.net доступны бесплатно. Подписка и оплата не нужны.'


def free_access_enabled() -> bool:
    """По умолчанию открыт полный доступ, независимо от старых настроек продаж."""
    return os.getenv('FORMYLA_FREE_ACCESS', '1').strip().lower() not in (
        '0', 'false', 'no', 'off',
    )


def free_access_for(user) -> bool:
    """Внутренние вызовы передают идентификатор, обработчики запросов — пользователя."""
    if not free_access_enabled():
        return False
    if isinstance(user, int):
        return user > 0
    return bool(getattr(user, 'is_authenticated', False) and getattr(user, 'id', None))
