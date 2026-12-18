"""По отдельности проверенные задачи с историческими названиями тем.

Не определяет тему по названию. Применяется только для отдельных
исходных записей JSONL, для которых у этого класса нет точного заголовка.
"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from services.daily_bank_keys import _theme_titles, grade_of_theme, statement_key


DATA = Path(__file__).resolve().parents[1] / "data"
_FIELDS = ("grade", "topic", "level", "task_text", "correct_answer", "solution",
           "verified", "failed", "figure_svg_path")


def statement_sha256(text):
    return hashlib.sha256(statement_key(text).encode("utf-8")).hexdigest()


def content_sha256(row):
    """Отдельная проверка исходных текстов, без номеров строк и дат импорта."""
    payload = {field: row.get(field) for field in _FIELDS}
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def _load():
    titles = _theme_titles()
    original = {(grade_of_theme(key), name) for key, name in titles.items()}
    mapping = json.loads((DATA / "daily_reviewed_topics.json").read_bytes())
    if mapping.get("schema") != 1:
        return {}, {}, {}
    return titles, original, mapping["tasks"]


def reviewed_theme_id(row):
    """Возвращает точный id темы либо None, если задача не прошла проверку."""
    if not isinstance(row, dict):
        return None
    grade, level, title = row.get("grade"), row.get("level"), row.get("topic")
    if type(grade) is not int or type(level) is not int or not isinstance(title, str):
        return None
    if row.get("failed") or row.get("verified") is not True:
        return None
    if not isinstance(row.get("task_text"), str):
        return None
    try:
        titles, original, mapping = _load()
        if (grade, title.strip()) in original:
            return None
        entry = mapping.get(statement_sha256(row["task_text"]))
        if not entry or (grade, level, title) != (entry["grade"], entry["level"], entry["topic"]):
            return None
        target = entry["theme_id"]
        if grade_of_theme(target) != grade or titles.get(target) != entry["target_title"]:
            return None
        if entry["content_sha256"] != content_sha256(row):
            return None
        return target
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
