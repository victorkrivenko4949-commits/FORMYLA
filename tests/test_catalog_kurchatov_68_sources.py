"""Check the corrected grades 6–8 papers against the linked rounds and independent examples."""
from fractions import Fraction
from itertools import product
import json
from operator import add, sub, mul, truediv
from pathlib import Path

from services.olymp_solution_origin import source_link, solution_status
from services import real_probnik as real


ROOT = Path(__file__).resolve().parents[1]
K = json.loads((ROOT / "data/olymp_catalog/kurchatov.json").read_bytes())


def rows(year, grade, stage):
    return {int(t["num"]): t for t in K if
            (t["year"], t["grade"], t["round"]) == (year, str(grade), stage)}


def test_papers_link_to_the_matching_published_page():
    # The shared 2025 qualifier is stored once, under grade 10. Only the
    # practice picker expands it to grade 11, never the source catalogue.
    assert len({t["uid"] for t in K}) == len(K) == 364
    shared = rows(2025, 10, "Отборочный этап")
    assert sorted(shared) == list(range(1, 7))
    assert not rows(2025, 11, "Отборочный этап")
    assert [source_link(shared[i]) for i in sorted(shared)] == [
        f"https://old.olimpiadakurchatov.ru/upload/files/2025/math_10-11_2025_0.pdf#page={page}"
        for page in (1, 2, 4, 5, 6, 7)
    ]
    assert all(t["source"].strip() for t in K)
    for paper, url, pages in (
        (rows(2022, 6, "Отборочный этап"),
         "https://old.olimpiadakurchatov.ru/upload/files/Kurchatov_2022_1_Math_11.pdf", [2, 4, 5, 6, 8, 10]),
        (rows(2024, 7, "Заключительный этап"),
         "https://tasks.olimpiada.ru/upload/files/tasks/389/2023/389-sol-math-7-final-23-24.pdf", [1, 1, 2, 3, 4]),
        (rows(2015, 8, "Заключительный этап"),
         "https://old.olimpiadakurchatov.ru/2015/math2015-final-sols.pdf", [5] * 5),
    ):
        assert sorted(paper) == list(range(1, len(pages) + 1))
        assert [source_link(paper[i]) for i in sorted(paper)] == [
            f"{url}#page={page}" for page in pages
        ]


def test_grade_six_counts():
    paper = rows(2022, 6, "Отборочный этап")
    assert not paper[3]["geo"] and "все уцелевшие" in paper[3]["text"]
    assert [39 + 6*x for x in range(50) if 14 + 2*x > max(18+x, 7+3*x)] == [69, 75]
    assert paper[3]["answer"] == "69 или 75."
    counts = []
    for initial in product([True, False], repeat=2):
        seats = list(initial)
        while len(seats) < 63:
            seats.append(not any(seats[-2:]))
        counts.append(sum(seats))
    assert paper[4]["answer"] == f"{max(counts)}." == "22."
    assert "порядку номеров" in paper[4]["text"]
    assert "пустыми" in paper[5]["text"]
    # Six 2x2 squares cover the full grid. Each possible 2x2 square
    # contains exactly one of the six cells with two even coordinates.
    blocks = [{(a + i, b + j) for i, j in product(range(2), repeat=2)}
              for a in range(2) for b in range(4)]
    filled = set(product((0, 2), (0, 2, 4)))
    assert len(set.union(*(blocks[i] for i in (0, 2, 3, 4, 6, 7)))) == 15
    assert all(len(s & filled) == 1 for s in blocks)
    assert paper[5]["answer"] == f"{180 // len(filled)}." == "30."
    triples = [tuple(map(int, str(n))) for n in range(100, 1000)]
    diff = sum(a == b+c-2 for a, b, c in triples) - sum(c == a+b-2 for a, b, c in triples)
    assert str(diff) == paper[6]["answer"] == "5"


def test_calculator_includes_two_operations():
    task = rows(2024, 7, "Заключительный этап")[5]
    assert task["text"].endswith("?") and task["fig_statement"]
    assert all((ROOT / "static/olymp_figures" / path).is_file() for path in task["fig_statement"])
    assert "действий два" in task["solution"] and "8165" in task["solution"]
    assert task["answer"] == "Не всегда." and solution_status(task) == "editorial"
    ops = [add, sub, mul, truediv]
    start = Fraction(8165)
    operands = set(range(1000)) | {Fraction(d, 10) for d in range(100)}
    results = {op(start, n) for op, n in product(ops, operands) if op != truediv or n}
    for op, a, other, b in product(ops, range(10), ops, range(10)):
        if (op == truediv and not a) or (other == truediv and not b):
            continue
        results.add(other(op(start, a), b))
    assert max(n for n in results if n <= 10000) == 9798
    assert min(n for n in results if n >= 10000) == Fraction(40825, 4)


def test_grade_eight_correct_round_and_no_second_assignment():
    old = "real-kurchatov-2015-qual9x7vf1-g8"
    new = "real-kurchatov-2015-finalpg9vf1-g8"
    live = dict(real.variant_codes("kurchatov", 8))
    assert old not in live and new in live
    assert real._is_used(new, {old}, {real._code_key(old)})
    assert not real._is_used(new, set(), set())
    prior = real._prior_variants()[old]
    assert prior["current"] == new
    assert prior["tasks"] == {t["num"]: t["uid"] for t in live[new]["tasks"]}
    figures = real.figures_for_variant(old)
    assert figures == real.figures_for_variant(new)
    drawing, = figures["3"]["solution"]
    paper = rows(2015, 8, "Заключительный этап")
    filename, = paper[3]["fig_solution"]
    assert filename.endswith("_parallel.svg")
    assert drawing == real._fig(filename)
    assert (ROOT / "static/olymp_figures" / filename).is_file()
    assert not rows(2015, 8, "Отборочный этап")
    assert not paper[2]["geo"] and paper[2]["answer"] == "26."
    assert r"AD\parallel BC" in paper[3]["text"] and r"\perp" not in paper[3]["text"]
    assert r"BC\parallel AD" in paper[3]["solution"]
    assert solution_status(paper[3]) == solution_status(paper[5]) == "editorial"
    assert max(1 + sum(abs(i-a) + abs(i-b) for i in range(8))
               for a, b in product(range(8), repeat=2)) == 57
    assert "=57" in paper[5]["solution"]
