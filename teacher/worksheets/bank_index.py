# -*- coding: utf-8 -*-
"""Read-only индекс FORMYLA_BANK.jsonl для конструктора листка.

Читает тот же файл, что и daily_tasks/formyla_bank.py (``_BANK_PATH``), ничего
не пишет. Словари: by_id, by_grade_level[(grade, level)], by_topic[topic],
by_grade_topic_level[(grade, topic, level)]. Загружается один раз (lazy),
сброс — reset() (для тестов).
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from daily_tasks.formyla_bank import _BANK_PATH as BANK_PATH

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_loaded = False
by_id: Dict[int, Dict[str, Any]] = {}
by_grade_level: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}
by_topic: Dict[str, List[Dict[str, Any]]] = {}
by_grade_topic_level: Dict[Tuple[int, str, int], List[Dict[str, Any]]] = {}

ID_FIELD = "position"

# Старый индекс сохранял первую запись для каждого position. Из исходных
# 18 724 строк он открывал 15. Закрепляем именно эти условия, чтобы новый
# порядок строк не подменил задачу в уже выданном листке или ведомости.
# Ключ SHA-256 формируется в _fingerprint. При правке условия, класса или
# темы закрепите новый ключ за прежним ID до публикации изменений.
_PINNED_IDS = {
    "08c00a19f96613bf2dcd94be1a6a9545380776a6cc7cb6a3ccf030572cb15f0c": 1,
    "e844a191255c6211a1f5c3c4f391e20dba955ef50fcf5f3b41a09e6cb269bb9e": 2,
    "902404d5c1a82934d369302ae3f134594642ea658e8ac67dfdc3dd878a7f991e": 3,
    "6e7d1071da737769314a7bfb67161c5daef36bfb3130917c2941a0e61a589360": 4,
    "da324ec4dc12a665496ac8b494db93a88f2733a1209be95809182106e448993c": 5,
    "cbab1edc9c469cce5db96d92e90a788b48fd8a8de8141a085bb1d71e371e9a30": 6,
    "c56fc29ec7dc6da3956e59daa233803ecb626b8529b3dfa2691fadcec9edbd08": 7,
    "2fe7d3dc3e57e58c72dd1dfeb4411cb259ef3ea2a0a87c1c016576ce915c40f8": 8,
    "105de5fb347e7e2eabf22953a7b1c178726b707ab6c0b1285aa731d8b7cca548": 9,
    "5503e4613ee0b4ef9d796b9b062ca83dc0e4131cae200f02c68c94140201b245": 10,
    "623a2adbebc2549efab57638c5f0f3cb342c536f258ca6fcf623f883cfc0463e": 11,
    "4173395305f9a13aa4d4d4a3526b0e515d2154559b86c71610d576a0f29feddc": 12,
    "c75ce1a284969358b1e1ddbb5464bbcd7e3ba67b51b11ba42dc1182555d16f02": 13,
    "ba3666e6ee1407a53182285478b6caaa13aae9a08bb88662bfed9d0fe121b0c5": 14,
    "84ad9914268d315d993a89a30499417fbc648ecc02eb508f21f054698a87041d": 15,
    # Уточнение про первые девять чисел в задаче о среднем.
    "6effd42306fbbe00356ba45e51ea18ff6737c32b0a8eab4213e51050901f03d6": 782718577,
}
_MIN_GENERATED_ID = 1_000_000
_ID_LIMIT = 2 ** 31  # WorksheetTask.task_id и WorksheetMark.task_id — INTEGER.


def _fingerprint(grade, topic, text):
    # Перестановка, правки решения, ответа и уровня не меняют ссылку.
    return hashlib.sha256(f"{grade}\n{topic}\n{text}".encode("utf-8")).hexdigest()


def _worksheet_id(fingerprint):
    if fingerprint in _PINNED_IDS:
        return _PINNED_IDS[fingerprint]
    return _MIN_GENERATED_ID + int(fingerprint[:8], 16) % (_ID_LIMIT - _MIN_GENERATED_ID)


def _read_rows(path):
    # Если доступен msgspec, читаем большой файл за один проход. Стандартный
    # парсер также позволяет пропустить отдельную повреждённую строку.
    try:
        import msgspec
    except ImportError:
        pass
    else:
        decode = getattr(msgspec.json.Decoder(), "decode_lines", None)
        if decode is not None:
            try:
                with open(path, "rb") as source:
                    return decode(source.read())
            except msgspec.DecodeError:
                pass

    rows = []
    with open(path, encoding="utf-8") as source:
        for line in source:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _to_int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def reset() -> None:
    global _loaded
    with _lock:
        _loaded = False
        by_id.clear(); by_grade_level.clear(); by_topic.clear(); by_grade_topic_level.clear()


def load(path=None) -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        p = path or BANK_PATH
        if not p.exists():
            logger.warning("worksheets.bank_index: %s not found", p)
            _loaded = True
            return
        rows = _read_rows(p)
        # Отдельный банк со сквозной нумерацией сохраняет собственные
        # номера. В общем JSONL position относится лишь к ячейке.
        numbered = False
        if p != BANK_PATH:
            ids = [_to_int(r.get(ID_FIELD)) for r in rows if isinstance(r, dict)]
            numbered = len(ids) == len(set(ids)) and all(i and 0 < i < _ID_LIMIT for i in ids)

        # При конфликте блокируем только спорный ID. Порядок обхода
        # не должен определять, что увидят в уже выданном листке.
        indexed = {}
        for d in rows:
            if not isinstance(d, dict):
                continue
            grade = _to_int(d.get("grade"))
            level = _to_int(d.get("level"))
            topic = (d.get("topic") or "").strip()
            text = (d.get("task_text") or "").strip()
            if grade is None or level is None or not topic or not text:
                continue
            tid = int(d[ID_FIELD]) if numbered else _worksheet_id(_fingerprint(grade, topic, text))
            # Локальное представление. Файл банка остаётся неизменным.
            d[ID_FIELD] = tid
            if tid in indexed:
                if indexed[tid] and indexed[tid][-1] == d:
                    continue
                logger.error("worksheets.bank_index: ambiguous task_id=%s", tid)
                indexed[tid] = None
                continue
            indexed[tid] = (grade, level, topic, d)
        for tid, entry in indexed.items():
            if entry is None:
                continue
            grade, level, topic, d = entry
            by_id[tid] = d
            by_grade_level.setdefault((grade, level), []).append(d)
            by_topic.setdefault(topic, []).append(d)
            by_grade_topic_level.setdefault((grade, topic, level), []).append(d)
        _loaded = True
        logger.info("worksheets.bank_index: %d tasks, %d (grade,level) keys, %d topics",
                    len(by_id), len(by_grade_level), len(by_topic))


def get(task_id: int) -> Optional[Dict[str, Any]]:
    load()
    return by_id.get(int(task_id))


def candidates(grade: int, level: int, topics=None) -> List[Dict[str, Any]]:
    load()
    if not topics:
        return list(by_grade_level.get((grade, level), []))
    out: List[Dict[str, Any]] = []
    for t in topics:
        out.extend(by_grade_topic_level.get((grade, t, level), []))
    return out


def topics_for_grade(grade: int) -> List[str]:
    load()
    return sorted({t for (g, t, _l) in by_grade_topic_level if g == grade})
