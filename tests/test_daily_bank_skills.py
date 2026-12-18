"""Проверки тематической разметки без приложения и рабочей базы."""

from collections import defaultdict
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

from services.daily_bank_keys import statement_key


ROOT = Path(__file__).resolve().parents[1]


def _digest(text):
    return hashlib.sha256(statement_key(text).encode("utf-8")).hexdigest()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        assert key not in result, f"Дубликат ключа {key!r}"
        result[key] = value
    return result


@lru_cache(maxsize=1)
def _load():
    skills = json.loads((ROOT / "data/daily_bank_skills.json").read_bytes(),
                        object_pairs_hook=_unique_pairs)["G9_T07"]
    title = json.loads((ROOT / "data/theme_titles.json").read_bytes())["G9_T07"]
    bank = defaultdict(list)
    with (ROOT / "FORMYLA_BANK.jsonl").open(encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            task = json.loads(line)
            if task.get("grade") == 9 and task.get("topic") == title:
                bank[_digest(task["task_text"])].append(task)
    return skills, bank


def test_skill_keys_match_unique_live_statements():
    skills, bank = _load()
    assert len(skills) >= 69
    for digest, row in skills.items():
        assert re.fullmatch(r"[a-f0-9]{64}", digest)
        assert len(bank.get(digest, ())) == 1, digest
        task, = bank[digest]
        assert task["level"] == row["level"] and not task.get("failed")
        assert re.fullmatch(r"[a-z]+(?:_[a-z]+)*", row["family"])
        assert isinstance(row["skills"], list)
        assert set(row["skills"]) <= {"geometry_bound", "construction"}
        assert re.search(r"[а-яё]", row["method"], re.I)


def test_skill_keys_ignore_solution_order_and_inline_delimiters():
    skills, bank = _load()
    tasks = [bank[key][0] for key in skills]
    edited = [dict(t, solution="Редакционное решение", correct_answer="…") for t in reversed(tasks)]
    assert {_digest(t["task_text"]) for t in edited} == set(skills)
    assert _digest("Сумма  $x+y$  равна 10") == _digest(r"Сумма \(x+y\) равна 10")
    assert _digest("Сумма x+y равна 10") != _digest("Сумма x+y равна 11")
    assert _digest("Сумма x+y равна 10") != _digest("Сумма x-y равна 10")


def test_kurchatov_anchor_skills_are_distinct_at_each_level():
    skills, _ = _load()
    for level in (1, 2, 3):
        current = {key: row for key, row in skills.items() if row["level"] == level}
        geometry = {key for key, row in current.items() if "geometry_bound" in row["skills"]}
        construction = {key for key, row in current.items() if "construction" in row["skills"]}
        assert len(geometry) >= 2 and len(construction) >= 4
        assert geometry.isdisjoint(construction)
        assert {current[key]["family"] for key in geometry}.isdisjoint(
            current[key]["family"] for key in construction
        )


def test_same_math_family_survives_rewording():
    skills, bank = _load()

    def family(level, needle):
        rows = [row for key, row in skills.items()
                if row["level"] == level and needle in statement_key(bank[key][0]["task_text"])]
        row, = rows
        return row["family"]

    assert family(1, "Периметр прямоугольника равен 20") == family(
        2, "Среди всех прямоугольников с периметром 20"
    ) == family(3, "Периметр прямоугольника равен 36")
    assert family(2, "3x+4y=25") == family(3, "3x+4y=25")
    assert family(1, "Гипотенуза прямоугольного треугольника") == family(
        3, "Прямоугольник вписан в окружность"
    )
