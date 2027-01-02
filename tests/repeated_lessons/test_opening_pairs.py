"""Opening practice, reviewed solutions and previously assigned papers."""
from fractions import Fraction
from itertools import combinations, permutations, product
import json
from pathlib import Path

import pytest

from services import daily_olympiad as daily, real_probnik as papers
from services.daily_bank_skills import applies_to
from services.olymp_solution_origin import source_link

DATA = Path(__file__).resolve().parents[2] / "data"

# Topics where either of the first two sessions previously lacked a match.
OPENING = {
    "fizteh": ["G10_T05", "G10_T06", "G11_T07", "G11_T18"],
    "formula-edinstva": [
        "G5_T01", "G6_T18", "G6_T19", "G7_T17", "G8_T17", "G10_T06",
        "G10_T17", "G11_T06", "G11_T18",
    ],
    "kurchatov": ["G7_T17"],
    "lomonosov": [
        "G5_T01", "G6_T01", "G8_T03", "G8_T04", "G10_T03", "G11_T03",
        "G11_T04",
    ],
    "matprazdnik": ["G7_T03"],
    "mmo": ["G7_T16", "G8_T01", "G8_T13", "G10_T01", "G10_T13", "G11_T14"],
    "rosatom": ["G7_T03", "G7_T17", "G8_T07", "G8_T17", "G11_T06", "G11_T18"],
    "spbgu": [
        "G6_T03", "G6_T16", "G7_T03", "G7_T14", "G8_T16", "G10_T06",
        "G10_T07", "G11_T06", "G11_T18",
    ],
    "vsosh": ["G5_T02", "G6_T01", "G7_T01", "G10_T04", "G10_T09", "G11_T04"],
    "vysshaya-proba": ["G8_T05", "G8_T06", "G11_T05", "G11_T06"],
}


def test_opening_practice_has_two_distinct_bank_choices_in_the_right_class():
    links = json.loads((DATA / "daily_archive_links.json").read_bytes())
    for slug, themes in OPENING.items():
        key = daily.catalog_slug(slug)
        for theme in themes:
            grade = int(theme.split("_")[0][1:])
            available = daily._reviewed_by_uid(slug, grade)
            linked = {digest: rule for digest, rule in links[key].items()
                      if rule["theme_id"] == theme and rule["level"] in (2, 3)
                      and not rule.get("stage_only")}
            # A method may also be used in a different topic. Only count
            # distinct exercises with a card in this specific topic.
            matches = {digest for digest, rule in linked.items()
                       if applies_to(slug, grade, theme, rule["level"])
                       and any(available[o["uid"]][0] == theme and o["skill"].strip()
                               for o in rule["options"])}
            assert len(matches) >= 2, (slug, theme)


def test_advanced_opening_keeps_level_and_matches_the_selected_olympiad():
    from services.daily_bank_skills import order_practice
    from services.theme_registry import theme_title

    # A level-three pupil targeting victory gets two level-four challenges.
    # This pair must work on its own and as the start of a level-four set.
    openings = {
        "fizteh": ["G9_T05", "G9_T17"],
        "lomonosov": ["G7_T03", "G7_T04"],
        "spbgu": ["G8_T07"],
        "vsosh": ["G5_T03", "G6_T03", "G7_T03", "G8_T01", "G8_T05"],
        "vysshaya-proba": ["G9_T06"],
    }
    bank = [json.loads(row) for row in (DATA.parent / "FORMYLA_BANK.jsonl").read_bytes().splitlines()]
    for slug, themes in openings.items():
        recent = {}
        for theme in themes:
            grade = int(theme.split("_")[0][1:])
            topic = theme_title(theme)
            candidates = [t for t in bank if t["grade"] == grade
                          and t["topic"] == topic and t["level"] == 4]
            ordered = order_practice(candidates, [], olympiad_slug=slug,
                                     grade=grade, level=4, preferred_round="final")
            assert len(ordered) == len(candidates) >= 5
            items = [dict(id=i, topic=topic, text=t["task_text"])
                     for i, t in enumerate(ordered[:2], 1)]
            context = dict(status="applied", slug=slug, grade=grade,
                           reviewed_tasks=1, preferred_round="final")
            card = daily.archive_example(context, items, set_grade=grade)
            assert card and card.get("skill") and card["practice_id"] in (1, 2), (slug, theme)
            assert daily._exercise_id(card) in {
                daily._exercise_id(pair[1])
                for pair in daily._reviewed_by_uid(slug, grade).values()
            }
            # A different topic can still point back to Monday's problem.
            # Wednesday needs a second reviewed option at the same level.
            history = recent.setdefault(grade, set())
            fresh = next((match for t in ordered if (match := daily._related_exercise(
                daily.catalog_slug(slug), grade, theme, t["task_text"], history, "final"))), None)
            assert fresh and daily._exercise_id(fresh) not in history, (slug, theme)
            history.add(daily._exercise_id(fresh))


def test_opening_cards_require_an_exact_review_and_do_not_auto_open_a_paper():
    cards = json.loads((DATA / "practice_examples_opening.json").read_bytes())
    for slug, grades in cards.items():
        source = {t["uid"]: t for t in papers._load_catalog(slug)}
        for grade, group in grades.items():
            reviewed = daily._reviewed_by_uid(slug, int(grade))
            for uid, entry in group.items():
                row = source[uid]
                digest = entry["archive_digest" if row.get("archive_only") else "review_digest"]
                assert daily._matches_review(row, digest)
                assert not daily._matches_review(dict(row, text=row["text"] + "?"), digest)
                assert source_link(row) and row["grade"] == grade
                theme, card = reviewed[uid]
                assert theme == entry["theme_id"] and card["hint"] == entry["method"]
                assert "answer" not in card and "solution" not in card
                if not card.get("individual"):
                    from services.reviewed_papers import REVIEWED_PAPERS
                    paper = REVIEWED_PAPERS[slug, row["year"], row["round"], int(grade)]
                    assert card["code"] == paper["code"]
                    assert paper["size"] > 1


@pytest.mark.parametrize("old,grade", [
    ("real-formula-unity-2019-qual9x7zye-g8", 8),
    ("real-formula-unity-2019-qual9x78t1-g10", 10),
    ("real-formula-unity-2019-qual9x700b-g11", 11),
])
def test_restored_formula_figure_does_not_shift_official_problem_numbers(old, grade):
    history = papers._prior_variants()[old]
    current = history["current"]
    variants = dict(papers.variant_codes("formula-unity", grade))
    assert old not in variants and papers._is_used(current, {old}, {papers._code_key(old)})
    rows = {r["num"]: r["uid"] for r in variants[current]["tasks"]}
    assert list(rows) == list("1234567")
    assert all(rows[str(i + 1)] == history["tasks"][str(i)] for i in range(1, 6))
    assert papers.figures_for_task(current, "1")["condition"]
    assert not papers.figures_for_task(old, "1")["condition"]


def test_hse_2014_grade_eleven_questions_and_source_boundaries():
    old = "real-vysshaya-proba-2014-finalpg9f2h-g11"
    history = papers._prior_variants()[old]
    variants = dict(papers.variant_codes("vysshaya-proba", 11))
    assert old not in variants and history["current"] in variants
    rows = {int(t["num"]): t for t in variants[history["current"]]["tasks"]}
    assert sorted(rows) == list(range(1, 7))
    assert history["tasks"] == {str(i): rows[i]["uid"] for i in range(1, 6)}
    # У всех шести условий одна страница. Разборы занимают разные страницы
    # отдельного файла ВШЭ, который не должен открываться вместо условия.
    questions = ("https://rsr-olymp.ru/upload/files/tasks/149/2013/"
                 "3036834-tasks-math-11-final-13-14.pdf#page=2")
    for number, page in enumerate([1, 2, 3, 4, 5, 7], 1):
        assert source_link(rows[number]) == questions
        solution = rows[number]["source"]
        assert solution.startswith("https://www.hse.ru/")
        assert source_link({"source": solution}).endswith(f"#page={page}")
        assert rows[number]["status"] == "editorial"
    assert source_link({"source": "https://www.hse.ru/other.pdf#page=1"}) is None
    assert "парабол" in rows[1]["text"] and "21x+97" in rows[1]["answer"]
    assert "целыми" in rows[2]["text"] and rows[2]["answer"].startswith("Да")
    # Coordinates are (x, y / sqrt(3)). Rotate clockwise by sixty degrees.
    x, y = 1, 5
    coords = []
    for _ in range(6):
        coords.append(x)
        x, y = Fraction(x + y, 2), Fraction(y - 3*x, 2)
    assert sorted(coords) == [-3, -2, -1, 1, 2, 3]
    assert "a_{10}=1" in rows[3]["text"]
    sequence = [55, 34]
    while len(sequence) < 10:
        sequence.append(min(abs(i - j) for i, j in combinations(sequence, 2)))
    assert sequence[-1] == 1 and str(sequence[2]) == rows[3]["answer"].rstrip(".")
    height = Fraction(1500, 749)
    assert 3000**2 * height == 2*3000**2 + 12000*height
    assert "1500/749" in rows[4]["solution"]
    assert r"\prod" in rows[5]["text"] and "3^m" in rows[5]["text"]
    for p in range(4, 101):
        if p % 3 == 0:
            continue
        value = Fraction(1)
        for a in range(-p, p):
            if 2*abs(a) < p and (p-a) % 3 == 0:
                value *= Fraction(p-a, abs(a))
        assert value.denominator == 1 and value > 1
        while value % 3 == 0:
            value /= 3
        assert value == 1
    assert "A_n-B_n" in rows[6]["text"]
    for n in range(1, 8):
        weight = sum((-1)**sum(bool(c) for c in board)
                     for board in product(range(3), repeat=n)
                     if all(not (a and a == b) for a, b in zip(board, board[1:])))
        assert weight == (-1, -1, 1, 1)[(n-1) % 4]


def test_spbgu_independent_counts_and_square_sums():
    def task(grade, year, num):
        return next(t for t in papers._load_catalog("spbgu")
                    if t["year"] == year + 1 and t["grade"] == str(grade) and t["num"] == str(num)
                    and ("тбор" if grade < 10 else "аключ") in t["round"])

    rules = [(3, 1), (3, 2), (4, 2), (4, 3)]
    def total(order):
        colors = dict.fromkeys(range(1, 151))
        for m, r in order:
            for i in colors:
                if i % m == r:
                    colors[i] = (m, r)
        return sum(color in (None, rules[0]) for color in colors.values())

    assert max(map(total, permutations(rules))) == int(task(6, 2023, 6)["answer"].rstrip("."))
    count = sum("3" in str(n) and n % 5 == 4 and n % 3 == 2 for n in range(100, 1000))
    assert count == int(task(7, 2023, 4)["answer"].rstrip("."))
    for grade in (10, 11):
        row = task(grade, 2023, 4)
        assert "2023^n" in row["text"] and row["paper_revision"] == "content"
        assert source_link(row).endswith("final-23-24.pdf#page=3")
    for n, result in [(0, (1, 9)), (1, (56, 84))]:
        assert [(a, b) for a in range(102) for b in range(a, 102)
                if a*a + b*b == 5*2023**n + 77] == [result]


def test_grade_six_final_has_its_own_six_questions():
    history = papers._prior_variants()["real-formula-unity-2019-finalpg92y5-g6"]
    variant = dict(papers.variant_codes("formula-unity", 6))[history["current"]]
    tasks = {r["num"]: r for r in variant["tasks"]}
    assert set(tasks) == set("123456")
    assert tasks["1"]["uid"] == history["tasks"]["2"]
    assert tasks["4"]["uid"] == history["tasks"]["1"]
    assert history["tasks"]["4"] not in {r["uid"] for r in tasks.values()}
    assert all(r["status"] == "editorial" and source_link(r) for r in tasks.values())
    assert "32" in tasks["4"]["answer"] and "1888" in tasks["5"]["answer"]
    edges = [(0, 1), (0, 3), (2, 1), (2, 5), (6, 3), (6, 7), (8, 5), (8, 7)]
    assert sum(all(board[a] >= board[b]+4 for a, b in edges)
               for board in permutations(range(1, 10))) == 32


def test_renumbering_a_reviewed_task_does_not_repeat_it_next_day(monkeypatch):
    from datetime import date

    old = "real-formula-unity-2019-qual9x700b-g11"
    issued = (old, "1")
    history = papers._prior_variants()[old]
    context = dict(slug="formula-edinstva", grade=11, status="applied", practice_examples=1)
    theme, card = daily._reviewed_by_uid(context["slug"], 11)[history["tasks"]["1"]]
    assert daily._exercise_id(card) == (history["current"], "2")
    yesterday = {date(2026, 12, 21): (None, [{"archive_choice": issued}])}
    monkeypatch.setattr(daily, "_recent_training", lambda *args: yesterday)
    recent = daily.recent_archive_ids(context, 1, date(2026, 12, 22))
    assert recent == {daily._exercise_id(card)}
    example = daily._pick_archive(context, [dict(id=1, topic=theme)], None, recent)
    assert not example or daily._exercise_id(example) not in recent
    assert daily._current_archive_id(dict(context, grade=10), issued) == issued
    assert daily._current_archive_id(context, (old, 99)) == (old, "99")
    assert yesterday[date(2026, 12, 21)][1][0]["archive_choice"] == issued


@pytest.mark.parametrize("grade,year,prefix,number,count", [
    (8, 2016, "d219154", "2", 6),
    (11, 2012, "5a6185b", "3", 8),
])
def test_lomonosov_restored_finals_are_not_qualifiers(grade, year, prefix, number, count):
    from services.practice_strategy import stage_for

    slug = "lomonosov"
    group = [t for t in papers._load_catalog(slug)
             if t["grade"] == str(grade) and t["year"] == year]
    assert len(group) == count and all(t["round"] == "Заключительный этап" for t in group)
    row, = [t for t in group if t["uid"].startswith(prefix)]
    _, example = daily._reviewed_by_uid(slug, grade)[row["uid"]]
    assert not example.get("individual") and example["number"] == number
    assert stage_for(example["label"]) == "final"
    option, = [v for v in daily.practice_options(slug, grade) if v["year"] == year]
    assert (option["code"], option["count"]) == (example["code"], count)


def test_coefficient_example_and_school_recurrence():
    def multiply(left, right):
        coeff = [0] * (len(left) + len(right) - 1)
        for i, a in enumerate(left):
            for j, b in enumerate(right):
                coeff[i+j] += a*b
        return coeff

    hse = next(t for t in papers._load_catalog("vysshaya-proba")
               if t["year"] == 2025 and t["grade"] == "11" and t["num"] == "2")
    p = [2, 3, -1, 3, 1]
    square = multiply(p, p)
    cube = multiply(square, p)
    assert min(square + cube) >= 0
    for coefficients in (square, cube):
        assert ",".join(map(str, coefficients)) in hse["solution"]
    assert 3 + 2*1011 == 2025
    school = next(t for t in papers._load_catalog("vsosh") if t["uid"].startswith("44b984d"))
    pairs = []
    for a, b in product(range(1, 165), range(1, 102)):
        x, y = a, b
        for _ in range(6):
            x, y = y, x + y
        if y == 1313:
            pairs.append((a, b))
    assert len(pairs) == 12 and dict(pairs)[13] == 93
    assert school["answer"] == "а) 12. б) 93."
