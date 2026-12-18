"""Проверки каталога без инициализации Flask, БД или генерации пробника."""

from fractions import Fraction
from itertools import combinations
from math import comb
from pathlib import Path
import re

from services import real_probnik as rp


ROOT = Path(__file__).resolve().parents[1]
# Для каждого восстановленного комплекта зафиксированы одна задача и размер.
VARIANTS = {
    "vsosh": {
        9: {
            "8a9739b0": 8,
            "01ea6b11": 6,
            "24d9b66e": 10,
            "5012eb0f": 8,
            "295d2396": 6,
            "5d28cbcc": 8,
            "b76f226a": 8,
        },
        10: {
            "0cb7ad7b": 8,
            "2af48b0c": 10,
            "a13dc114": 8,
            "307f890a": 6,
            "a4c514f3": 8,
        },
        11: {
            "1f678748": 8,
            "a48f768d": 6,
            "eae81f38": 10,
            "90a155e8": 6,
            "dc5e5f94": 6,
            "43b89e5e": 8,
            "51eabd02": 6,
        },
    },
    "mmo": {
        9: {
            "6011af3c": 6,
            "aab0d176": 6,
            "360b902c": 6,
        },
        10: {
            "7e1a5337": 6,
        },
        11: {
            "049e44a9": 5,
            "3a7cc075": 5,
        },
    },
}
IMAGES = {
    "85914004": "v6/08127eb194992a6fd4a02a0b.png",
    "202049eb": "v6/045bd233ae68870f75cbe004.png",
    "f2caac8e": "v6/0ae8a085ab27df9d2cc1950a.png",
    "21ed1876": "v6/1817c0dba6adf07c4c8b83a7.png",
    "a2930683": "v6/1b734efd98e3d32b60462dd8.png",
    "307f890a": "v6/22b38928e526faffd8c08af4.png",
    "c08490dc": "v6/26f4f5e848841d8b2f4ee5db.png",
    "2904f99b": "v6/2736797a622825722d765dc8.png",
    "3b698f98": "v6/27a146f1cbbecff468e3e5ca.png",
    "16822a56": "v6/27ed6422a23447447ffab5d0.png",
    "9a9045d7": "v6/33489ec6c5abae45ca357bcf.png",
    "4d38650d": "v6/341bb6807c9f59ed73ff0f39.png",
    "0f6e50fe": "v6/3a44080e26fc7ad752900688.png",
    "80e556d8": "v6/3ab201e3228c97a9e3d03161.png",
    "e4ad37ca": "v6/3ddf84534bbccce8d81c67a4.png",
    "2b02ef44": "v6/04a71c659221f995ab1c7f1d.png",
    "25d0afd1": "v6/0ab210b96c783d7a54e589b2.png",
    "6011af3c": "v6/09ffd7ede15cc370068cbb31.png",
    "aab0d176": "v6/02750e7f3bbf542b5e3b3d99.png",
    "360b902c": "v6/1c69b94c3733570f48b4314f.png",
    "7e1a5337": "v6/0930d10c3558dc6e7428bf22.png",
    "049e44a9": "v6/011214710f48714fa1575898.png",
    "3a7cc075": "v6/0104f1816ca5fa6c0e6c0742.png",
}


def _row(slug, prefix):
    task, = [t for t in rp._load_catalog(slug) if t["uid"].startswith(prefix)]
    return task


def test_repaired_variants_are_served_whole():
    for slug, grades in VARIANTS.items():
        for grade, samples in grades.items():
            variants = [v["tasks"] for _, v in rp.variant_codes(slug, grade)]
            for prefix, size in samples.items():
                target = _row(slug, prefix)
                matches = [ts for ts in variants if any(t["uid"] == target["uid"] for t in ts)]
                assert matches, (slug, grade, prefix)
                for tasks in matches:
                    assert sorted(int(t["num"]) for t in tasks) == list(range(1, size + 1))
                    assert all(t["solution"].strip() and not rp.damaged_content(t) for t in tasks)
                assert target["solution"].startswith("Редакционное решение.")
                assert "редакционное" in target["check_note"].lower()


def test_verified_crops_and_solution_figures():
    for prefix, path in IMAGES.items():
        slug = "mmo" if prefix in {"6011af3c", "aab0d176", "360b902c", "7e1a5337", "049e44a9",
                                      "3a7cc075", "f2caac8e", "3b698f98"} else "vsosh"
        task = _row(slug, prefix)
        assert task["statement_image"] == path
        assert rp.statement_image_url(task).endswith("/" + path)
        assert (ROOT / "static" / "olymp_figures" / path).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    for prefix in ("2af48b0c", "1b057005", "f599038e"):
        assert not _row("vsosh", prefix)["fig_statement"]
    assert not _row("vsosh", "9b4f5efa")["fig_solution"]


def test_restored_mathematical_notation():
    for prefix, fragment in [
        ("8a9739b0", "v_2/v_1"),
        ("1f678748", r"\sqrt{29+\sqrt{x}}+\sqrt{29-\sqrt{x}}"),
        ("ec371671", r"x^2-2(a_1+a_2+\dots+a_n)^2x"),
        ("9aef585b", r"\frac{a_1^2+a_2^2+\dots+a_9^2}"),
        ("eae81f38", r"n\ge2"),
        ("e6f6120c", r"\frac{AC\cdot BD}{AB\cdot CD}"),
    ]:
        task = _row("vsosh", prefix)
        assert fragment in task["text"]
        assert task["answer"].strip()
    parabola = _row("vsosh", "25d0afd1")
    assert parabola["text"].count(r"\ell_") == 4
    assert r"\sqrt{1+k^2}" in parabola["solution"]


def test_mmo_2010_polyline_has_no_self_intersections():
    """Проверяем саму опубликованную конструкцию, включая оба крайних звена."""
    solution = _row("mmo", "aab0d176")["solution"]
    b = tuple(map(int, re.search(r"=\(([-,\d]+)\)", solution)[1].split(",")))
    route = tuple(map(int, re.search(r"\d{37}", solution)[0]))
    assert len(b) == 9 and route[0] == route[-1] == 6
    edges = [tuple(sorted(pair)) for pair in zip(route, route[1:])]
    assert sorted(edges) == list(combinations(range(9), 2))

    def x(i, j):
        return Fraction(b[j] - b[i], i - j)

    vertices = [Fraction(-6), *(x(i, j) for i, j in edges), Fraction(2)]
    for k, i in enumerate(route):
        intersections = {x(i, j) for j in range(9) if i != j}
        assert len(intersections) == 8
        lo, hi = sorted(vertices[k:k + 2])
        assert lo < hi and not any(lo < t < hi for t in intersections)
    assert vertices[0] < min(x(6, j) for j in range(9) if j != 6)
    assert vertices[-1] > max(x(6, j) for j in range(9) if j != 6)


def test_mmo_2019_stone_construction_attains_bound():
    piles = [400] * 100
    score = 0
    for i in range(100):
        j = (i + 1) % 100
        assert min(piles[i], piles[j]) >= 200
        score += 200 * abs(piles[i] - piles[j])
        piles[i] -= 200
        piles[j] -= 200
    assert not any(piles)
    assert score == 98 * sum(min(k, 400 - k) for k in range(1, 400))
    assert score == int("".join(_row("mmo", "6011af3c")["answer"].split()))


def test_solution_fragments_removed_from_statements():
    for prefix in ("21ed1876", "2bc7b5d5", "c024ce13", "0de5a324", "78e11bb5", "cd38e81d"):
        assert not _row("vsosh", prefix)["fig_statement"]
    assert "см. рисунок" in _row("vsosh", "21ed1876")["text"]
    assert "2bc7b5d5" in _row("vsosh", "2bc7b5d5")["fig_solution"][0]


def test_vsosh_2016_tiling_covers_every_grid_edge_once():
    edges = set()
    empty = 0
    for i in range(1, 101):
        for j in range(1, 101):
            if 52 <= i + j <= 150 and abs(i - j) <= 50:
                if (i + j) % 2:
                    empty += 1
                    continue
                sides = [("h", i - 1, j), ("h", i, j), ("v", i, j - 1), ("v", i, j)]
            else:
                sides = [("h", i - (i <= 50), j), ("v", i, j - (j <= 50))]
            assert edges.isdisjoint(sides)
            edges.update(sides)
    assert len(edges) == 2 * 100 * 101
    assert empty == 2450
    assert str(empty) in _row("vsosh", "c024ce13")["answer"]


def test_mmo_archival_reconstructions():
    for prefix in ("881e7d6f", "2bacf9a0"):
        task = _row("mmo", prefix)
        assert r"S_{A'B'C'D'E'}\ge\frac12 S_{ABCDE}" in task["text"]
        assert task["solution"].startswith("Редакционное решение.")
    assert sum(1 for k in range(2013) if comb(2012, k) % 3) == 324
    value = pow(2012, 2011, 2011**4)
    assert [(value // (2011**i)) % 2011 for i in range(4)] == [1, 0, 1, 1005]
    assert "324" in _row("mmo", "ed1a2634")["answer"]
