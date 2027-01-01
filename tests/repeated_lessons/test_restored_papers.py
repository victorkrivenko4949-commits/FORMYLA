"""Independent expected sizes from the published papers, including the last task."""
from pathlib import Path

import pytest

from routes.olymp_catalog_gaps import summarize
from services import daily_archive as archive, daily_olympiad as daily, real_probnik as papers
from services.probnik_assign import candidate_variants
from services.reviewed_papers import REVIEWED_PAPERS

FINAL = "Заключительный этап"
QUAL = "Отборочный этап"
PAPERS = [
    *(("formula-unity", 2019, QUAL, grade, 7) for grade in (8, 10, 11)),
    *(("vysshaya-proba", 2015, FINAL, grade, 6) for grade in (9, 10)),
    ("lomonosov", 2011, QUAL, 9, 10),
    ("lomonosov", 2011, FINAL, 7, 7),
    ("lomonosov", 2012, FINAL, 11, 8),
    ("lomonosov", 2016, FINAL, 8, 6),
    ("lomonosov", 2020, FINAL, 11, 8),
    ("lomonosov", 2022, FINAL, 5, 5),
    ("lomonosov", 2022, FINAL, 6, 5),
]


@pytest.mark.parametrize("slug,year,stage,grade,size", PAPERS)
def test_complete_work_for_self_check_and_assignment(slug, year, stage, grade, size):
    review = REVIEWED_PAPERS[slug, year, stage, grade]
    code = review["code"]
    assert review["size"] == size
    variant = dict(papers.variant_codes(slug, grade))[code]
    rows = variant["tasks"]
    assert [int(t["num"]) for t in rows] == list(range(1, size + 1))
    assert {t["round"] for t in rows} == {stage}
    assert [r["count"] for r in daily.practice_options(slug, grade) if r["code"] == code] == [size]
    assert len({t["uid"] for t in rows}) == size
    assert all(t["grade"] == str(grade) and t["year"] == year for t in rows)
    assert all(archive._review(t)["source"] for t in rows)
    assert all(not t.get("archive_only") for t in rows)
    assert papers.usable_variant(slug, year, stage, grade, rows[::-1])
    assert not papers.usable_variant(slug, year, stage, grade, rows[:-1])
    for key in ("answer", "solution", "text", "source_url", "uid", "fig_statement"):
        altered = [*rows[:-1], dict(rows[-1], **{key: "подмена"})]
        assert not papers.usable_variant(slug, year, stage, grade, altered)
    variants = candidate_variants(slug, grade, stage=None)
    matched, = [v for v in variants if [t["uid"] for t in v["tasks"]] == [t["uid"] for t in rows]]
    assert len(matched["tasks"]) == size
    for t in rows:
        if t.get("fig_statement"):
            url = archive.statement_diagram(t)
            assert url and (Path(__file__).resolve().parents[2] / url.lstrip("/")).is_file()
            assert papers.figures_for_task(code, t["num"])["condition"][0]["url"] == url


def test_a_valid_prefix_or_individual_cannot_mask_a_missing_last_task():
    slug = "lomonosov"
    catalog = papers._load_catalog(slug)
    def gap(rows):
        return [v for v in summarize(slug, slug, rows)["gaps"]
                if v["year"] == 2011 and v["round"] == QUAL and v["grade"] == "9"]

    assert not gap(catalog)
    group = sorted((t for t in catalog if (t["year"], t["round"], t["grade"]) == (2011, QUAL, "9")),
                   key=lambda t: int(t["num"]))
    rest = [t for t in catalog if t not in group]
    assert gap(rest)[0]["missing"] == list(range(1, 11))
    short = rest + group[:-1]
    assert gap(short)[0]["missing"] == [10]
    assert gap(short + [dict(group[-1], archive_only=True)])[0]["missing"] == [10]


def test_standalone_issue_maps_to_its_own_grade_and_number_only():
    slug = "vysshaya-proba"
    context = dict(slug=slug, grade=9)
    uid, = [k for k in daily._reviewed_by_uid(slug, 9) if k.startswith("746793a")]
    old = ("archive-" + uid, "2")
    code = REVIEWED_PAPERS[slug, 2015, FINAL, 9]["code"]
    assert daily._current_archive_id(context, old) == (code, "2")
    assert daily._current_archive_id(dict(context, grade=10), old) == old
    assert daily._current_archive_id(dict(context, slug="lomonosov"), old) == old
    assert daily._current_archive_id(context, (old[0], "5")) == (old[0], "5")


def test_review_does_not_inherit_the_wrong_picture_or_show_a_solution_early():
    rows = dict(papers.variant_codes("vysshaya-proba", 10))[
        REVIEWED_PAPERS["vysshaya-proba", 2015, FINAL, 10]["code"]]["tasks"]
    assert "отражения" in rows[3]["text"] and not rows[3]["fig_statement"]
    code = REVIEWED_PAPERS["formula-unity", 2019, QUAL, 8]["code"]
    images = papers.figures_for_task(code, "1")
    assert images["condition"][0]["file"].endswith("_statement.png")
    assert images["solution"][0]["file"].endswith("_solution.png")
    assert "AAABBBCC" not in dict(papers.variant_codes("formula-unity", 8))[code]["tasks"][0]["text"]


def test_domino_chain_and_digit_scores():
    chain = [1, 2, 3, 4, 5, 3, 1, 4, 2, 5, 1, 6]
    assert {tuple(sorted(pair)) for pair in zip(chain, chain[1:])} == {
        (i, j) for i in range(1, 5) for j in range(i+1, 6)} | {(1, 6)}
    assert sum((10**m - 1) % 37 == 0 for m in range(1, 2021)) == 673
    assert (10**2020 - 1) <= 37 * 10**2019 < (10**2021 - 1)
