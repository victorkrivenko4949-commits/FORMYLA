"""Восстановление ранее выданной карточки по сохранённой паре (код, номер)."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from services.olympiad_scope import retired_key


_HISTORY = Path(__file__).resolve().parents[1] / "data" / "olympiad_history"


@lru_cache(maxsize=2)
def _history(key):
    # Имя файла выбирает только сервер. Эта директория не участвует в подборе.
    if key not in {"turgor", "pvg"}:
        return {}
    cards = json.loads((_HISTORY / "cards.json").read_bytes())
    rows = json.loads((_HISTORY / (key + ".json")).read_bytes())
    indexed = {}
    for task in rows:
        uid = task["uid"]
        meta = cards.get(uid, {})
        raw = json.dumps(task, ensure_ascii=False, sort_keys=True).encode()
        if (meta.get("olympiad") != key or meta.get("grade") != task.get("grade")
                or not task.get("archive_only")
                or meta.get("archive_digest") != hashlib.sha256(raw).hexdigest()):
            continue
        indexed[("archive-" + uid, task["num"], task["grade"])] = (task, meta)
    return indexed


def issued_card(stamp):
    """Только точная выдача из БД. Нет номера или класса — нет подстановки."""
    if not isinstance(stamp, dict):
        return None
    key = retired_key(stamp.get("olympiad_slug"))
    ref = stamp.get("archive_choice")
    if (not key or not isinstance(ref, list) or len(ref) != 2
            or not isinstance(ref[0], str) or not isinstance(ref[1], (str, int))):
        return None
    return _history(key).get((ref[0], str(ref[1]), str(stamp.get("grade"))))
