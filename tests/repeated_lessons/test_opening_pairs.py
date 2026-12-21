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
    "fizteh": ["G10_T06", "G11_T07"],
    "formula-edinstva": ["G5_T01", "G6_T18", "G7_T17", "G8_T17", "G10_T06", "G11_T18"],
    "kurchatov": ["G7_T17"],
    "lomonosov": ["G5_T01", "G6_T01", "G8_T03", "G10_T03", "G11_T04"],
    "matprazdnik": ["G7_T03"],
    "mmo": ["G7_T16", "G8_T01", "G10_T01", "G11_T14"],
    "pokori-vorobievy-gory": ["G5_T04", "G6_T05", "G7_T05", "G8_T09", "G10_T01", "G11_T01"],
    "rosatom": ["G7_T17", "G8_T17", "G11_T06"],
    "spbgu": ["G6_T16", "G7_T03", "G8_T16", "G10_T06", "G11_T06"],
    "turnir-gorodov": ["G10_T14", "G11_T15"],
    "vsosh": ["G5_T02", "G6_T01", "G7_T01", "G10_T04", "G11_T04"],
    "vysshaya-proba": ["G8_T06", "G11_T06"],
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
            assert len(linked) >= 2, (slug, theme)
            for rule in linked.values():
                assert applies_to(slug, grade, theme, rule["level"])
                assert any(available[o["uid"]][0] == theme and o["skill"].strip()
                           for o in rule["options"]), (slug, theme)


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
                assert card.get("individual") and "answer" not in card and "solution" not in card


@pytest.mark.parametrize("old,grade", [
    ("real-formula-unity-2019-qual9x7zye-g8", 8),
    ("real-formula-unity-2019-qual9x78t1-g10", 10),
    ("real-formula-unity-2019-qual9x700b-g11", 11),
])
def test_formula_missing_figure_does_not_shift_official_problem_numbers(old, grade):
    history = papers._prior_variants()[old]
    current = history["current"]
    variants = dict(papers.variant_codes("formula-unity", grade))
    assert old not in variants and papers._is_used(current, {old}, {papers._code_key(old)})
    rows = {r["num"]: r["uid"] for r in variants[current]["tasks"]}
    assert rows == {str(i + 1): history["tasks"][str(i)] for i in range(1, 6)}


def test_hse_2014_grade_eleven_questions_and_source_boundaries():
    old = "real-vysshaya-proba-2014-finalpg9f2h-g11"
    history = papers._prior_variants()[old]
    variants = dict(papers.variant_codes("vysshaya-proba", 11))
    assert old not in variants and history["current"] in variants
    rows = {int(t["num"]): t for t in variants[history["current"]]["tasks"]}
    assert sorted(rows) == list(range(1, 7))
    assert history["tasks"] == {str(i): rows[i]["uid"] for i in range(1, 6)}
    for number, page in enumerate([1, 2, 3, 4, 5, 7], 1):
        assert source_link(rows[number]).endswith(f"#page={page}")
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
                    if t["year"] == year and t["grade"] == str(grade) and t["num"] == str(num)
                    and ("тбор" if year == 2023 else "аключ") in t["round"])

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
        row = task(grade, 2024, 4)
        assert "2023^n" in row["text"] and row["paper_revision"] == "content"
        assert source_link(row).endswith("final-23-24.pdf#page=3")
    for n, result in [(0, (1, 9)), (1, (56, 84))]:
        assert [(a, b) for a in range(102) for b in range(a, 102)
                if a*a + b*b == 5*2023**n + 77] == [result]
