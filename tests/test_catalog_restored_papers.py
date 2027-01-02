"""Content, attribution and old links for the reconstructed olympiad papers."""

from services import real_probnik as practice
from services.daily_archive import _figure_url
from services.olymp_solution_origin import solution_status
from routes.olymp_catalog import _find_task


def test_vsosh_original_numbers_and_old_link():
    old = "real-vsosh-2011-regionaldjnoyr-g11"
    current = practice._prior_variants()[old]["current"]
    paper = dict(practice.variant_codes("vsosh", 11))[current]
    tasks = {int(t["num"]): t for t in paper["tasks"]}
    assert len(paper["tasks"]) == 8
    assert {n: t["day"] for n, t in tasks.items()} == {n: 1 + (n > 4) for n in range(1, 9)}
    assert "склад" in tasks[4]["text"] and tasks[4]["answer"] == "2010 рейсов."
    assert _find_task("vsosh", "cf4edae3fb81")["uid"] == tasks[8]["uid"]
    assert practice._code_key(old) == practice._code_key(current)
    assert set(practice.figures_for_variant(old)) == {str(i) for i in range(1, 9)}
    assert "прямоугольник" in _find_task("vsosh", "d3d18a019589")["text"]
    assert "1140/13" in _find_task("vsosh", "d3d18a019589")["answer"]


def test_hse_grades_and_existing_assignments():
    old = "real-vysshaya-proba-2014-finalpg9g0c-g8"
    history = practice._prior_variants()[old]
    paper = dict(practice.variant_codes("vysshaya-proba", 8))[history["current"]]
    tasks = {int(t["num"]): t for t in paper["tasks"]}
    assert sorted(tasks) == list(range(1, 7))
    assert all(t["grade"] == "8" for t in tasks.values())
    assert history["tasks"]["3"] == tasks[5]["uid"]
    assert _find_task("vysshaya-proba", history["tasks"]["4"])["grade"] == "9"
    assert set(practice.figures_for_variant(old)) == {"1", "2", "3", "4"}
    assert all(solution_status(tasks[n]) == "editorial" for n in (3, 4, 5, 6))
    for k in (3, 4):
        [drawing] = tasks[k]["fig_statement"]
        assert _figure_url(drawing) == "/static/olymp_figures/" + drawing


def test_restored_images_are_local_and_have_safe_names():
    for path in ("restored/../file.png", "restored/hse26-4-task.svg", "restored/no-such.png",
                 "https://example.org/image.png", "restored/hse26-4-task.png?x"):
        assert _figure_url(path) is None
