"""Нормализация полей заданий. Чистые функции доступны банку без запуска Flask."""
import json

from services.daily_math_normalize import (
    beautify_math, beautify_math_inner, normalize_math_full, normalize_math_text,
)

__all__ = [
    "beautify_math", "beautify_math_inner", "normalize_math_full", "normalize_math_text",
    "normalize_hints_json", "normalize_task_item",
]


def normalize_hints_json(value):
    """hints хранится JSON-строкой со списком — нормализуем каждый элемент."""
    if not isinstance(value, str) or not value.strip():
        return value
    try:
        data = json.loads(value)
    except (ValueError, TypeError):
        return value
    if not isinstance(data, list):
        return value
    return json.dumps([normalize_math_full(h) if isinstance(h, str) else h for h in data],
                      ensure_ascii=False)


def normalize_task_item(item):
    """Нормализовать текстовые поля dict-задачи (pipeline / сериализация)."""
    if not isinstance(item, dict):
        return item
    for key in ("task_text", "solution", "reason"):
        if isinstance(item.get(key), str):
            item[key] = normalize_math_full(item[key])
    hints = item.get("hints")
    if isinstance(hints, list):
        item["hints"] = [normalize_math_full(h) if isinstance(h, str) else h for h in hints]
    elif isinstance(hints, str):
        item["hints"] = normalize_hints_json(hints)
    return item
