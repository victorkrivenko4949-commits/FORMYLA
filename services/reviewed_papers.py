"""Проверенные варианты с известным последним номером. Без зависимостей от Flask."""
import json
from pathlib import Path


def _load():
    path = Path(__file__).resolve().parents[1] / 'data' / 'olympiad_reviewed_papers.json'
    rows = json.loads(path.read_bytes())
    indexed = {(r['slug'], r['year'], r['round'], r['grade']): r for r in rows}
    if len(indexed) != len(rows) or len({r['code'] for r in rows}) != len(rows):
        raise ValueError('Повтор варианта или его кода в списке проверенных работ')
    return indexed


REVIEWED_PAPERS = _load()
REVIEWED_CODES = frozenset(row['code'] for row in REVIEWED_PAPERS.values())
