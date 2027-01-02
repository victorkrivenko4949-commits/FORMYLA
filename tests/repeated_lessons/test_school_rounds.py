"""Class and source boundaries for the additional archive lessons."""
from itertools import product
import json
from pathlib import Path

import pytest

from services import daily_archive, daily_olympiad as daily, real_probnik as papers
from services.olymp_solution_origin import source_link


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("grade,year,count", [
    (5, 2024, 6), (6, 2024, 6), (7, 2019, 7), (8, 2019, 7),
    (9, 2025, 8), (10, 2025, 8), (11, 2025, 8),
])
def test_full_paper_with_correct_numbers(grade, year, count):
    slug = "lomonosov"
    code, group = papers.variant_codes(slug, grade)[0]
    tasks = group["tasks"]
    option = daily.practice_options(slug, grade)[0]
    assert (option["code"], option["count"], option["year"]) == (code, count, year)
    assert sorted(int(t["num"]) for t in tasks) == list(range(1, count+1))
    assert len({t["uid"] for t in tasks}) == count
    assert all(t["grade"] == str(grade) and t["year"] == year for t in tasks)
    assert all(daily_archive._review(t)["source"] for t in tasks)
    reviewed = daily._reviewed_by_uid(slug, grade)
    assert {uid for uid, (_, card) in reviewed.items() if card["code"] == code} == {
        t["uid"] for t in tasks}
    extra = {5: 1, 6: 1, 7: 0, 8: 1, 9: 2, 10: 1, 11: 2}
    assert len(reviewed) == count + extra[grade]
    for changed in [tasks[:-1], [dict(tasks[0], solution="Ошибка."), *tasks[1:]]]:
        assert not papers.usable_variant(slug, year, group["round"], grade, changed)
    assert not papers.usable_variant(slug, year, group["round"], grade+1, tasks)


@pytest.mark.parametrize("grade", (5, 6))
def test_required_illustrations_are_not_optional(monkeypatch, grade):
    group = papers.ordered_variants("lomonosov", grade)[0]
    assert {t["num"] for t in group["tasks"] if daily_archive.statement_diagram(t)} == {"1", "3", "4"}
    monkeypatch.setattr(daily_archive, "statement_diagram", lambda task: None)
    assert not papers.ordered_variants("lomonosov", grade)


@pytest.mark.parametrize("slug,grade,count", [
    *(("vsosh", g, n) for g, n in enumerate((5, 5, 5, 4), 5)),
])
def test_individual_examples_never_open_a_paper(slug, grade, count):
    codes = dict(papers.variant_codes(slug, grade))
    assert {o["code"] for o in daily.practice_options(slug, grade)} <= set(codes)
    assert not any(t.get("archive_only") for v in codes.values() for t in v["tasks"])
    options = [o for o in daily.practice_variants(slug, grade, include_individual=True)
               if o["code"] not in codes]
    assert len(options) == len(daily._reviewed_by_uid(slug, grade)) == count
    original = json.loads((ROOT / "data/practice_examples_school.json").read_bytes())
    assert set(original[slug][str(grade)]) <= set(daily._reviewed_by_uid(slug, grade))
    for option in options:
        assert option["individual"] and option["count"] == 1
        assert not papers.parse_code(option["code"])
        row, = option["variant"]["tasks"]
        assert row["archive_only"] and row["adapted_statement"] and row["grade"] == str(grade)
        assert "#page=" in daily_archive._review(row)["source"]
        assert not papers.usable_variant(slug, row["year"], row["round"], grade,
                                         [dict(row, num=str(n)) for n in range(1, 7)])


def test_mixed_or_modified_card_is_unavailable(monkeypatch, app):
    original = papers._load_catalog("vsosh")
    row = next(t for t in original if t["grade"] == "5" and t.get("archive_only")
               and t["uid"] in daily._reviewed_by_uid("vsosh", 5))
    for damaged in ([row, row], [dict(row, grade="6")], [dict(row, text="Другое условие")],
                    [dict(row, solution="Утерян разбор")], [dict(row, archive_only=False)]):
        monkeypatch.setattr(papers, "_load_catalog", lambda slug: damaged)
        assert not daily.practice_variants("vsosh", 5, include_individual=True)
    variant = dict(tasks=[row] * 3, year=2024, grade=5, round=row["round"])
    assert papers.ensure_real_probnik("fake-archive-paper", variant, "vsosh") is None
    for domain in ("vos.olimpiada.ru", "olymp.msu.ru"):
        assert not source_link({"source": f"https://{domain}.example.org/1.pdf"})


def test_every_new_class_has_a_level_two_exercise():
    cards = json.loads((ROOT / "data/practice_examples_school.json").read_bytes())
    links = json.loads((ROOT / "data/daily_archive_links.json").read_bytes())
    for slug, grades in cards.items():
        for g, uids in grades.items():
            assert any(o["uid"] in uids for link in links[slug].values()
                       if link["level"] == 2 and link["theme_id"].startswith(f"G{g}_")
                       for o in link["options"]), (slug, g)


def test_new_profile_preserves_first_topic_and_offers_a_method(monkeypatch):
    from collections import Counter
    from curator.monthly_cycle import MAX_PER_SECTION, _opening_practice
    from services import daily_bank_skills
    from services.theme_registry import section_of_theme

    slug = "lomonosov"
    pool = ['G5_T04', 'G5_T05', 'G5_T02', 'G5_T09', 'G5_T11', 'G5_T07', 'G5_T17',
            'G5_T01', 'G5_T16']
    original = pool[:7]
    uid = next(uid for uid, (theme, _) in daily._reviewed_by_uid(slug, 5).items()
               if theme != original[0])
    links = {th: dict(theme_id=th, level=2, options=[dict(uid=uid)])
             for th in [original[0], *pool[7:]]}
    monkeypatch.setattr(daily_bank_skills, "method_links", lambda: {slug: links})
    assert _opening_practice(original, pool, [], slug, 5) == original
    del links[original[0]]
    ordered = _opening_practice(original, pool, [], slug, 5)
    assert ordered[0] == original[0]
    assert ordered[1] in {"G5_T01", "G5_T16"}
    assert len(set(ordered)) == len(original) == 7
    assert max(Counter(map(section_of_theme, ordered)).values()) <= MAX_PER_SECTION
    assert set(ordered) <= set(pool)
    assert _opening_practice(original, pool, original, slug, 5) == original
    assert _opening_practice(original, original, [], slug, 5) == original


def test_curator_can_use_a_real_example_in_each_supported_class():
    links = json.loads((ROOT / "data/daily_archive_links.json").read_bytes())
    profiles = set(daily.OLYMPIAD_PROFILES) | set(daily._freq_data()["olympiads"])
    profiles.update(daily._PREP_TO_CATALOG)
    for name in profiles:
        slug = daily.catalog_slug(name)
        for grade in range(5, 12):
            profile = daily.profile_for(name, grade)
            if not profile:
                continue
            approved = daily._reviewed_by_uid(name, grade)
            assert any(ref["uid"] in approved for rule in links[slug].values()
                       if rule["theme_id"] in profile["themes"] and rule["level"] in (2, 3)
                       for ref in rule["options"]), (name, grade)


def test_digit_constructions_and_cube_moves():
    tasks = {t["num"]: t for t in papers.ordered_variants("lomonosov", 10)[0]["tasks"]}
    def equal_parts(n):
        digits = list(map(int, str(n)))
        return any(sum(d*s for d, s in zip(digits, signs)) == 0
                   for signs in product((1, -1), repeat=len(digits)))
    good = [i for i in range(400, 2401) if equal_parts(i) and equal_parts(i+1)]
    assert good == [549, 1449, 1539, 1559, 1649, 2349]
    assert all(str(i) in tasks["7"]["answer"] for i in good)
    moves = [[j for j in range(6) if j//2 != i//2] for i in range(6)]
    assert sum(len(set(step)) == 6 for step in product(*moves)) == 80
    assert "256" in tasks["5"]["answer"]
    bank = [json.loads(b) for b in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()]
    for grade, digits, size in [(10, "2345", 3), (11, "123456", 4)]:
        number = sum(int("".join(ds)) % 2**size == 0 for ds in product(digits, repeat=size))
        ex, = [b for b in bank[19029:19042] if b["grade"] == grade and
               "значн" in b["task_text"] and "повтор" in b["task_text"]]
        assert str(number) == ex["correct_answer"]
