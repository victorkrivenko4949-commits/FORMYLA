# -*- coding: utf-8 -*-
"""
services/srez_bank.py — Банк задач утреннего среза из файла FORMYLA_SREZ.jsonl.

Читает FORMYLA_SREZ.jsonl из корня проекта и индексирует задачи по
(grade, theme_id, level). Используется services/theme_probe.py как
ПРИОРИТЕТНЫЙ источник задач утреннего среза (когда AdaptiveTask пуст).

Формат одной строки (JSONL):
    {
      "grade": 7,                # класс 5..11
      "theme_id": "G7_T01",      # id подтемы (как в цикле куратора)
      "theme": "Многочлены...",  # человеческое название (опционально)
      "level": 1,                # уровень сложности 1..4
      "text": "...",             # условие задачи
      "answer": "...",           # ответ
      "solution": "...",         # решение (опционально)
      "method": "..."            # метод (опционально)
    }

Ключ подбора: (grade, theme_id, level).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

_BANK_PATH: Path = Path(__file__).resolve().parents[1] / "FORMYLA_SREZ.jsonl"
# Запасной источник: банк в zip-архиве. Сам FORMYLA_SREZ.jsonl лежит в
# .gitignore (*.jsonl), а файловая система Render эфемерна и чистится при
# каждом деплое — поэтому на продакшене доступен именно закоммиченный архив.
_BANK_ZIP: Path = Path(__file__).resolve().parents[1] / "FORMYLA_SREZ_банк_среза.zip"

_index: Dict[Tuple[int, str, int], List[Dict[str, Any]]] = {}
_loaded: bool = False


def _read_bank_lines() -> List[str]:
    """Прочитать строки банка: из FORMYLA_SREZ.jsonl, а при его отсутствии —
    из закоммиченного архива FORMYLA_SREZ_банк_среза.zip."""
    if _BANK_PATH.exists():
        with open(_BANK_PATH, "r", encoding="utf-8") as f:
            return f.read().splitlines()
    if _BANK_ZIP.exists():
        import zipfile
        with zipfile.ZipFile(_BANK_ZIP) as zf:
            with zf.open("FORMYLA_SREZ.jsonl") as zobj:
                return zobj.read().decode("utf-8").splitlines()
    return []


# В исходнике 40540 достигается только при нулевом количестве яблок
# у части школьников. Уточняем именно эту версию условия при чтении.
_APPLES_UID = "RG3-06b0ba8063bbac700ad8a6d2"
_APPLES_ORIGINAL = (
    "В очереди в столовую стоят 41 школьник. У каждого из них с собой некоторое количество яблок. "
    "Известно, что у любых двух стоящих подряд школьников вместе не меньше 2027 яблок. "
    "Какое наименьшее общее количество яблок может быть у всех школьников в очереди?"
)
_APPLES_CLARIFIED = _APPLES_ORIGINAL.replace(
    "У каждого из них с собой некоторое количество яблок.",
    "У некоторых школьников яблок может не быть.",
).replace("стоят 41", "стоит 41")


def load() -> None:
    """Загрузить FORMYLA_SREZ.jsonl в память (идемпотентно)."""
    global _loaded, _index
    if _loaded:
        return
    _index = {}
    lines = _read_bank_lines()
    if not lines:
        logger.warning("srez_bank: bank not found (%s or %s)", _BANK_PATH, _BANK_ZIP)
        _loaded = True
        return

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        grade = d.get("grade")
        theme_id = (d.get("theme_id") or "").strip()
        level = d.get("level")
        if grade is None or not theme_id or level is None:
            continue
        sol = d.get("solution")
        if isinstance(sol, list):
            d["solution"] = "\n".join(str(x) for x in sol if x is not None).strip()
        ans = d.get("answer")
        if isinstance(ans, list):
            d["answer"] = ", ".join(str(x) for x in ans if x is not None).strip()
        if d.get("task_uid") == _APPLES_UID and str(d.get("answer")) == "40540":
            for field in ("text", "statement"):
                if d.get(field) == _APPLES_ORIGINAL:
                    d[field] = _APPLES_CLARIFIED
        key = (int(grade), theme_id, int(level))
        _index.setdefault(key, []).append(d)

    total = sum(len(v) for v in _index.values())
    logger.info("srez_bank: loaded %d tasks for %d keys", total, len(_index))
    _loaded = True


def has_rows() -> bool:
    load()
    return bool(_index)


def get_tasks(grade: int, theme_id: str, level: int,
              count: int = 5,
              exclude_texts: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    """Вернуть до ``count`` задач по (grade, theme_id, level).

    При нехватке доливает задачи соседних уровней той же подтемы.
    exclude_texts — уже показанные условия (для исключения повторов).
    """
    if count <= 0:
        return []
    load()
    topic = (theme_id or "").strip()
    seen = set(exclude_texts or ())
    if _APPLES_ORIGINAL in seen:
        seen.add(_APPLES_CLARIFIED)
    unique: List[Dict[str, Any]] = []
    # Считаем только пригодные задачи. Иначе дубли на основном уровне
    # могли оставить ученика без среза при наличии свежих соседних задач.
    for lv in (level, level - 1, level + 1, level - 2, level + 2):
        for task in _index.get((grade, topic, lv), ()):
            text = (task.get("text") or task.get("statement") or "").strip()
            if not text or text in seen:
                continue
            seen.add(text)
            unique.append(task)
            if len(unique) == count:
                return unique
    return unique


_FIGURE_DIR = Path(__file__).resolve().parents[1] / "static" / "srez_figures"
_figure_cache: Dict[str, str] = {}


def load_figure_svg(uid: str) -> Optional[str]:
    """Вернуть содержимое SVG-чертежа для задачи среза по task_uid.

    Чертежи лежат в static/srez_figures/<uid>.svg (распакованы из архива
    «Итоговый набор чертежей — 362 SVG»).  Возвращает SVG-строку или None.
    Кэшируется в памяти процесса.
    """
    uid = (uid or "").strip()
    if not uid:
        return None
    if uid in _figure_cache:
        return _figure_cache[uid]
    p = _FIGURE_DIR / f"{uid}.svg"
    if not p.exists():
        _figure_cache[uid] = None
        return None
    try:
        svg = p.read_text(encoding="utf-8")
    except Exception:
        _figure_cache[uid] = None
        return None
    _figure_cache[uid] = svg
    return svg


def has_figure(uid: str) -> bool:
    """Есть ли готовый чертёж для task_uid."""
    return load_figure_svg(uid) is not None
