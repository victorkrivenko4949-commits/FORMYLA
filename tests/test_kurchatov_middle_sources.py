"""Проверки источников и восстановления условий олимпиады «Курчатов»."""
import json
from itertools import permutations, product
from math import comb
from pathlib import Path

from services.olymp_solution_origin import solution_status, source_link


CATALOG = Path(__file__).resolve().parents[1] / "data/olymp_catalog/kurchatov.json"
FINAL = {
    (row["year"], int(row["grade"]), int(row["num"])): row
    for row in json.loads(CATALOG.read_bytes())
    if row["round"] == "Заключительный этап"
}


def test_final_papers_link_to_the_published_grade_and_page():
    # Одинаковые задачи в разных классах выходили под разными номерами.
    for year, grade, url, pages in (
        (2018, 7, "https://rsr-olymp.ru/upload/files/tasks/389/2017/389-ans-math-7-final-17-8.pdf",
         {1: 1, 2: 1, 3: 1, 4: 1, 5: 2}),
        (2019, 8, "https://old.olimpiadakurchatov.ru/2019/final/kurchatov-2019-final-math-8-sol.pdf",
         {1: 1, 2: 1, 3: 1, 4: 2, 5: 3}),
        (2020, 7, "https://rsr-olymp.ru/upload/files/tasks/389/2019/389-ans-math-7-final-19-0.pdf",
         {1: 1, 2: 1, 3: 2, 4: 3, 5: 4}),
        (2020, 8, "https://rsr-olymp.ru/upload/files/tasks/389/2019/389-ans-math-8-final-19-0.pdf",
         {2: 1, 5: 4}),
    ):
        for number, page in pages.items():
            task = FINAL[year, grade, number]
            assert source_link(task) == f"{url}#page={page}", task["uid"]


def test_printed_math_symbols_survive_text_extraction():
    angles = FINAL[2024, 7, 4]
    assert "10° и 50°, а угол BCM равен 40°." in angles["text"]
    assert angles["answer"] == "20°."
    for grade, number, width in ((7, 3, 5), (8, 2, 5), (8, 5, 8)):
        assert f"{width} × {width}" in FINAL[2020, grade, number]["text"]


def test_merging_stacks_counts_each_unordered_pair_once():
    task = FINAL[2018, 7, 5]
    pairs = comb(2018, 2)
    assert pairs == sum(range(1, 2018)) == (2018**2 - 2018) // 2
    assert task["answer"] == f"{pairs}." == "2035153."
    assert str(pairs) in task["solution"]


def test_digit_cards_answer_excludes_printed_page_number():
    count = 0
    for a, b, c, d, e, f in permutations(range(1, 8), 6):
        x, y = 100*a + 10*b + c, 100*d + 10*e + f
        if x < y and x*y % 81 == 0 and (x + y) % 9 == 0:
            count += 1
    assert FINAL[2020, 7, 2]["answer"] == f"{count}." == "36."


def test_counties_maximum_and_example_agree_with_every_statement():
    task = FINAL[2019, 8, 1]
    assert solution_status(task) == "editorial"
    assert "??" not in task["solution"]
    # У неугловых граничных клеток три соседа. После их исключения
    # в углах тоже остаются только лжецы. Перебираем 2**9 внутренних клеток.
    board = set(product(range(5), repeat=2))
    neighbors = {
        (i, j): {(i-1, j), (i+1, j), (i, j-1), (i, j+1)} & board
        for i, j in board
    }
    inner = list(product(range(1, 4), repeat=2))
    valid = []
    for mask in product((False, True), repeat=len(inner)):
        knights = {cell for cell, knight in zip(inner, mask) if knight}
        if all((cell in knights) == (2 * len(adjacent & knights) == len(adjacent))
               for cell, adjacent in neighbors.items()):
            valid.append(knights)
    example = set(inner) - {(2, 2)}
    assert example in valid
    assert len(example) == max(map(len, valid)) == 8
    assert task["answer"] == f"{len(example)}."
