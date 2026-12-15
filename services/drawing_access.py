"""Кому открыт генератор чертежей (/geometry/draw, /figures).

15.12.2026 (владелец): генератор убран с сайта и оставлен только в
админ-разделе. Админ — User.is_admin (id 1 или email из белого списка).
Открыть снова всем вошедшим без деплоя кода: DRAWING_GENERATOR_PUBLIC=1.
"""
import os


def drawing_generator_public() -> bool:
    return os.getenv("DRAWING_GENERATOR_PUBLIC", "0").strip().lower() in ("1", "true", "yes", "on")


def drawing_generator_allowed(user) -> bool:
    if not getattr(user, "is_authenticated", False) or getattr(user, "is_guest", False):
        return False
    if drawing_generator_public():
        return True
    try:
        return bool(getattr(user, "is_admin", False))
    except Exception:  # noqa: BLE001 - сбой проверки = доступа нет
        return False
