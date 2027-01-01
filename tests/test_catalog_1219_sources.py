"""Independent checks for the December source and answer audit."""
from fractions import Fraction as F
import json
from pathlib import Path
import re

from services.olymp_solution_origin import source_link
from services.real_probnik import variant_codes


ROOT = Path(__file__).resolve().parents[1]
PAPERS = {
    slug: json.loads((ROOT / "data/olymp_catalog" / (slug + ".json")).read_bytes())
    for slug in ("kurchatov", "rosatom")
}
ROWS = {r["uid"][:8]: r for data in PAPERS.values() for r in data}
BEFORE = json.loads((ROOT / "docs/CATALOG_REVIEW_1219.json").read_bytes())


def test_sources_and_quarantine():
    assigned = {task["uid"] for slug in PAPERS for grade in (8, 9, 10, 11)
                for _, variant in variant_codes(slug, grade) for task in variant["tasks"]}
    for uid, original in BEFORE.items():
        row = ROWS[uid]
        assert original["source"] == row["source"]
        assert original["answer"] and original["uid"] == row["uid"]
        assert row["status"] == "needs_review" and row["uid"] not in assigned
    for row in PAPERS["kurchatov"]:
        if row["grade"] in ("9", "10", "11"):
            assert re.search(r"\.pdf#page=[1-9]\d*$", source_link(row)), row["uid"]
    # Задачи, добавленные с официального сайта, сразу хранят ссылку на страницу.
    papers = [r for r in PAPERS["rosatom"] if not r["source"].startswith("https://olymp.mephi.ru/")
              and ((r["year"] == 2022 and r["grade"] in ("9", "10"))
                   or (r["year"] == 2023 and r["grade"] == "10"))]
    assert len(papers) == 125
    for row in papers:
        file = row["source"].split("__")[-1].removesuffix(".pdf")
        link = source_link(row)
        assert link.startswith(f'https://tasks.olimpiada.ru/upload/files/tasks/411/{row["year"]}/{file}.pdf#page=')
        if row["year"] == 2022:
            variant = int(re.search(r"вар\. (\d+)", row["num"])[1])
            assert int(link.split("=")[-1]) == (variant + 1)//2
    for uid, page in (("96d7fbd1", 1), ("943f300e", 2), ("983990c6", 3),
                      ("7dd92d08", 5), ("d379fa8c", 8), ("aa794343", 3)):
        assert source_link(ROWS[uid]).endswith(f"#page={page}")


def test_triangle_projections_and_threshold():
    def foot(b, c):
        direction = tuple(v - u for u, v in zip(b, c))
        t = -F(sum(u*v for u, v in zip(b, direction)), sum(v*v for v in direction))
        return tuple(u + t*v for u, v in zip(b, direction))

    e, k = foot((3, 0), (6, 6)), foot((0, 4), (6, 6))
    assert e == (F(12, 5), -F(6, 5)) and k == (-F(6, 5), F(18, 5))
    assert sum((v-u)**2 for u, v in zip(e, k)) == 36
    task = ROWS["8f708aa7"]
    assert task["status"] == "needs_review" and "EK=6" in task["qa"]["evidence"]
    dragon = ROWS["4599903e"]
    assert "не менее" in dragon["text"]
    assert int(dragon["answer"]) == 1 + 4*(2025-1)


def test_concatenation_and_radical_bounds():
    numbers = []
    for a in range(1000, 10000):
        b, remainder = divmod(10000*a, 3*a-1)
        if remainder == 0 and 1000 <= b < 10000:
            numbers.append(int(f"{a}{b}"))
    assert numbers == [16673334] == [int(ROWS["004185e5"]["answer"].strip("."))]
    # A weighted Cauchy bound for u+v=4, with u=sqrt(x-3), v=sqrt(y-4).
    u, v = F(12, 5), F(8, 5)
    x, y = u*u+3, v*v+4
    assert u+v == 4 and 2*u*u+3*v*v == 16/(F(1,2)+F(1,3))
    assert (x, y, 2*x+3*y) == (F(219,25), F(164,25), F(186,5))
    assert r"\frac{164}{25}" in ROWS["ae0eb01e"]["answer"]


def test_seating_and_conflicting_grade_ten_keys():
    configurations = {(1,) + (0,)*8}
    for guest in range(2, 10):
        configurations = {seats[:i] + (guest,) + seats[i+1:]
                          for seats in configurations for i in range(9)
                          if not seats[i] and (seats[i-1] or seats[(i+1)%9])}
    assert len(configurations) == 128
    assert ROWS["6e89d662"]["answer"] == "128 способов."
    # A centre outside the segment needs a distance difference of four.
    assert abs(3-1) != 3+1 and "не существует" in ROWS["4e8d9355"]["answer"]
    assert all(9*n != 37 for n in range(38)) and "не может" in ROWS["6f6f52e6"]["answer"]
    # P(x) = 10-x exhibits a fixed point at (5,5), disproving the old key.
    assert [10-x for x in (4, 6, 5)] == [6, 4, 5]
    assert ROWS["7dd92d08"]["answer"] == r"\(5\sqrt{2}\)."


def test_grade_eleven_literal_conditions():
    assert [n for n in range(100) if 18*n == 12*(n+3)] == [6]
    assert 6%2 == 0 and "не существует" in ROWS["aa794343"]["answer"]
    def w(x, y):
        return min(1/x**2, y/x, 8*(x**2+x/y))
    assert w(F(1,2), 1) == 2 and w(F(1,2), 2) == 4
    assert "y=2" in ROWS["7c9574ff"]["answer"]
    assert 2*3 > 5 and "не существует" in ROWS["ce0d496e"]["answer"]
    for uid, k, width, area in [("1215f144",4,2,9), ("4d47715e",8,3,25)]:
        row = ROWS[uid]
        assert area > k*width and int(row["answer"]) == area - k*width/2
        assert str(area) in row["check_note"]


def test_rosatom_2010_scan_indices():
    # Physical pages in the RSOSh scan, in printed variant order, not file order.
    page_numbers = {
        "Десногорск и др.": (1, 1, 2, 2),
        "Обнинск и др.": (7, 7, 8, 8),
        "Великие Луки": (11, 11, 12, 12),
        "Балаково и др.": (13, 13, 14, 14),
        "Волгодонск": (17, 17, 18, 18),
        "Томск и др.": (19, 19, 20, 20),
        "Мирный": (23, 23, 24, 24),
        "Саров и др.": (25, 25, 26, 26),
        "Электрогорск": (29, 29, 30, 30),
        "Новоуральск и др.": (31, 31, 32, 32),
        "дата 18.04.2010 и др.": (35, 35, 36, 36),
        "Якутск": (37, 37),
    }
    file = "5_8272-tasks-math-11-final-10.pdf"
    prefix = f"https://rsr-olymp.ru/upload/files/tasks/411/2010/{file}#page="
    seen = {}
    assigned = {task["uid"] for _, variant in variant_codes("rosatom", 11)
                for task in variant["tasks"]}
    for row in PAPERS["rosatom"]:
        if row["year"] != 2010 or row["grade"] != "11":
            continue
        match = re.fullmatch(r"([1-5]) \(вар\. ([1-4])\) \[компл\. (.+)\]", row["num"])
        assert match, row["uid"]
        number, variant, location = match.groups()
        key = (location, int(variant), int(number))
        assert key not in seen
        seen[key] = row
        assert row["source"].endswith("__" + file)
        assert source_link(row) == prefix + str(page_numbers[location][int(variant) - 1])
        if row["status"] == "needs_review":
            assert row["uid"] not in assigned
    assert len(seen) >= 222
    assert {(loc, var) for loc, var, _ in seen} == {
        (loc, var) for loc, pages in page_numbers.items() for var in range(1, len(pages) + 1)
    }
    # The scan actually repeats this first problem on successive pages.
    town = "Новоуральск и др."
    assert seen[town, 2, 1]["text"] == seen[town, 3, 1]["text"]
    assert seen[town, 2, 1]["uid"] != seen[town, 3, 1]["uid"]
    # The last sheet prints variant 2 on the left and variant 1 on the right.
    assert r"2\cos 2x+13\cos x+5" in seen["Якутск", 2, 1]["text"]
    assert r"3\sin x-\cos 2x-1" in seen["Якутск", 1, 1]["text"]
