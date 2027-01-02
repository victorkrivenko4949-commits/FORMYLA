"""Проверки сборщика без приложения, базы и перезаписи рабочего профиля."""

from collections import Counter
import json
from pathlib import Path

import pytest

from scripts import build_olympiad_topic_profiles as profiles


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _catalog_nine():
    # Новые карточки каталога не меняют план, пока их метод не разобран вручную.
    path = Path(profiles.CATALOG) / "kurchatov.json"
    reviewed = _kurchatov()
    return [
        item for item in json.loads(path.read_bytes())
        if 9 in profiles._grades_of(item["grade"])
        and item["uid"] in reviewed
        and not item.get("garbled")
        and item.get("status") != "needs_review"
        and (item.get("text") or "").strip()
        and not (item.get("answer") or "").strip().casefold().startswith("критерии")
    ]


def _kurchatov():
    return profiles._load_overrides(profiles._load_titles())["kurchatov"]["9"]


def test_all_eligible_kurchatov_nine_tasks_have_editorial_methods():
    tasks = _catalog_nine()
    records = _kurchatov()
    assert len(tasks) == len(records) >= 57
    assert {t["uid"] for t in tasks} == set(records)
    assert all(t["solution"].strip() for t in tasks)
    titles = profiles._load_titles()
    for record in records.values():
        topic = record["theme_id"]
        assert topic is None or (topic.startswith("G9_") and topic in titles)
        assert any("а" <= c <= "я" for c in record["method"].casefold())


@pytest.mark.parametrize(("prefix", "topic", "word"), [
    ("197c8f65", "G9_T15", "спирали"),
    ("ad1fc142", "G9_T09", "период"),
    ("b2fc2c35", "G9_T05", "контрпример"),
    ("bfa791df", "G9_T12", "граф"),
    ("2c8cbc68", "G9_T16", "проекции"),
    ("6a0a5137", "G9_T18", "симметрия"),
    ("b41711ca", None, "правдивость"),
])
def test_solution_method_takes_priority_over_story(prefix, topic, word):
    record, = [r for uid, r in _kurchatov().items() if uid.startswith(prefix)]
    assert record["theme_id"] == topic
    assert word in record["method"].casefold()


def test_kurchatov_profile_uses_reviews_even_for_null(monkeypatch, tmp_path):
    tasks = _catalog_nine()
    records = _kurchatov()
    titles, bank = profiles._load_titles(), profiles._bank_coverage()
    _write(tmp_path / "kurchatov.json", tasks)
    monkeypatch.setattr(profiles, "CATALOG", str(tmp_path))
    monkeypatch.setattr(profiles, "_bank_coverage", lambda: bank)
    monkeypatch.setattr(profiles, "classify", lambda *a: pytest.fail("Повторная классификация"))
    result = profiles.build()["kurchatov"]["9"]
    expected = Counter(
        r["theme_id"] for r in records.values()
        if r["theme_id"] and bank.get((9, titles[r["theme_id"]]), 0)
    )
    assert result["n_tasks"] == result["n_reviewed"] == len(tasks)
    assert result["n_classified"] == sum(expected.values())
    assert {t["id"]: t["count"] for t in result["themes"]} == expected
    assert all(t["share"] == round(t["count"] / result["n_classified"], 3)
               for t in result["themes"])


def test_partial_review_filters_before_counting_and_respects_slug_and_grade(monkeypatch, tmp_path):
    overrides = tmp_path / "overrides.json"
    data = tmp_path / "catalog"
    data.mkdir()
    out = tmp_path / "result.json"
    a, b, c, d, e = [ch * 64 for ch in "abcde"]
    _write(overrides, {"sample": {"9": {
        a: {"theme_id": "G9_T09", "method": "Период последовательности"},
        b: {"theme_id": None, "method": "Нет подходящей темы"},
        c: {"theme_id": "G9_T12", "method": "Граф дружбы"},
        d: {"theme_id": "G9_T15", "method": "Алгоритм"},
    }}})
    tasks = [
        {"grade": "9-10", "uid": a, "text": "одинаковое условие"},
        {"grade": "9", "uid": b, "text": "пустая привязка"},
        {"grade": "9", "uid": c, "text": "тема без упражнений"},
        {"grade": "9", "uid": d, "text": "отбраковано", "status": "needs_review"},
        {"grade": "9", "uid": e, "text": "новое условие"},
    ]
    _write(data / "sample.json", tasks)
    _write(data / "other_contest.json", [tasks[0]])
    titles = profiles._load_titles()
    bank = {(9, titles["G9_T09"]): 1, (9, titles["G9_T05"]): 2,
            (10, titles["G10_T01"]): 1}
    monkeypatch.setattr(profiles, "OVERRIDES", str(overrides))
    monkeypatch.setattr(profiles, "CATALOG", str(data))
    monkeypatch.setattr(profiles, "OUT", str(out))
    monkeypatch.setattr(profiles, "_bank_coverage", lambda: bank)
    calls = []

    def classify(text, grade, _titles):
        calls.append((text, grade))
        return "G9_T05" if grade == 9 else "G10_T01"

    monkeypatch.setattr(profiles, "classify", classify)
    profiles.main()
    payload = json.loads(out.read_bytes())
    assert "olympiad_topic_overrides.json" in payload["_about"]
    result = payload["olympiads"]
    assert Counter(calls) == Counter({
        ("одинаковое условие", 9): 1, ("одинаковое условие", 10): 2,
        ("новое условие", 9): 1,
    })
    nine = result["sample"]["9"]
    assert (nine["n_tasks"], nine["n_reviewed"], nine["n_classified"]) == (4, 3, 2)
    assert [(t["id"], t["share"]) for t in nine["themes"]] == [
        ("G9_T05", 0.5), ("G9_T09", 0.5),
    ]
    assert "n_reviewed" not in result["other_contest"]["9"]
    assert "n_reviewed" not in result["sample"]["10"]


@pytest.mark.parametrize("record", [
    {"method": "Нет ключа темы"},
    {"theme_id": "G9_T00", "method": "Такого номера нет"},
    {"theme_id": "G10_T01", "method": "Другой класс"},
    {"theme_id": None, "method": "  "},
])
def test_bad_override_cannot_silently_change_the_profile(tmp_path, monkeypatch, record):
    path = tmp_path / "overrides.json"
    _write(path, {"sample": {"9": {"a" * 64: record}}})
    monkeypatch.setattr(profiles, "OVERRIDES", str(path))
    with pytest.raises(ValueError, match="sample/9/"):
        profiles._load_overrides(profiles._load_titles())


def test_all_null_group_has_review_count_and_no_misleading_leader(tmp_path, monkeypatch):
    folder = tmp_path / "catalog"
    folder.mkdir()
    path = tmp_path / "overrides.json"
    _write(path, {"sample": {"9": {"c" * 64: {
        "theme_id": None, "method": "Нужна сверка исходного условия",
    }}}})
    _write(folder / "sample.json", [
        {"grade": "9", "uid": "c" * 64, "text": "Угол треугольника"},
    ])
    monkeypatch.setattr(profiles, "CATALOG", str(folder))
    monkeypatch.setattr(profiles, "OVERRIDES", str(path))
    monkeypatch.setattr(profiles, "OUT", str(tmp_path / "result.json"))
    monkeypatch.setattr(profiles, "_bank_coverage", lambda: {})
    profiles.main()
    payload = json.loads((tmp_path / "result.json").read_bytes())
    assert payload["olympiads"]["sample"]["9"] == {
        "n_tasks": 1, "n_reviewed": 1, "n_classified": 0, "themes": [],
    }


def test_kurchatov_2016_final_four_uses_line_from_statement():
    task, = [t for t in _catalog_nine() if t["uid"].startswith("6a0a5137")]
    assert (task["year"], task["round"], task["num"]) == (2016, "Заключительный этап", "4")
    assert "параллельные осям координат" in task["text"]
    assert r"9^\circ" in task["text"]
    assert "y=10-x" in task["text"] and "y=20-x" not in task["text"]
    assert task["answer"].rstrip(".") == "95"
    assert task["status"] == "editorial"
    proof, note = task["solution"].split("Примечание редакции.")
    assert proof.startswith("Редакционное решение.")
    assert "19 различных точек" in proof and r"\sum x=95" in proof
    assert "y=20-x" not in proof
    assert "y=10-x" in note and "y=20-x" in note and "190" in note
    assert "7122068-ans-math-9-final-15-6.pdf" in task["source"]
    assert _kurchatov()[task["uid"]]["theme_id"] == "G9_T18"


def test_tied_methods_prefer_practice_without_changing_frequency():
    counts = {"G9_T05": 6, "G9_T18": 6, "G9_T07": 6, "G9_T01": 7}
    assert profiles._theme_order(counts, {"G9_T07"}) == [
        ("G9_T01", 7), ("G9_T07", 6), ("G9_T05", 6), ("G9_T18", 6)
    ]
    assert profiles._theme_order(counts, set())[1] == ("G9_T05", 6)
    assert "G9_T07" in profiles._skill_coverage()
