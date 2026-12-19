"""Verify the intake geometry against the published mathematical conditions."""
import json
from math import acos, degrees, dist
from pathlib import Path
import random
from xml.etree import ElementTree as ET

import pytest

from geometric_engine.engine import GeometricEngine


ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "static/figures/anchors"


def build(grade):
    spec = json.loads((SPECS / f"A_G{grade}_GEO.json").read_text(encoding="utf-8"))
    state = random.getstate()
    try:
        svg, ctx = GeometricEngine().build(spec)
    finally:
        random.setstate(state)
    return ctx, ET.fromstring(svg)


def angle(a, b, c):
    u, v, w = dist(a, b), dist(b, c), dist(a, c)
    return degrees(acos((u*u + v*v - w*w) / (2*u*v)))


def test_cut_perimeters():
    points = build(5)[0].points
    a, b, d, e, f = (points[k] for k in "ABDEF")
    scale = 2 * (dist(a, b) + dist(a, d)) / 30
    assert dist(e, f) / scale == pytest.approx(8)
    pieces = sorted(2 * (dist(p, e) + dist(e, f)) / scale for p in (a, b))
    assert pieces == pytest.approx([20, 26])


def test_cube_face_has_nine_squares():
    ctx, _ = build(6)
    points = ctx.points
    a, b, d = (points[k] for k in "ABD")
    assert dist(a, b) == pytest.approx(dist(a, d))
    for j in (1, 2):
        v, w = ctx.segments[f"grid_v{j}"]
        x, y = ctx.segments[f"grid_h{j}"]
        assert v[0] == pytest.approx(w[0])
        assert x[1] == pytest.approx(y[1])
        assert dist(a, v) / dist(a, b) == pytest.approx(j / 3)
        assert dist(a, x) / dist(a, d) == pytest.approx(j / 3)
        depth = dist(b, points["B2"])
        for edge in ("top_w", "side_h"):
            assert dist(*ctx.segments[f"{edge}{j}"]) == pytest.approx(depth)
        for edge in ("top_d", "side_d"):
            assert dist(*ctx.segments[f"{edge}{j}"]) == pytest.approx(dist(a, b))


def test_height_and_internal_bisector():
    ctx, _ = build(7)
    a, b, c = (ctx.points[k] for k in "ABC")
    assert [angle(b, a, c), angle(a, b, c)] == pytest.approx([34, 78])
    foot = ctx.segments["h_C"][1]
    bisector = ctx.points["L"]
    assert ctx.segments["bis_C"] == (c, bisector)
    assert a[0] < bisector[0] < b[0] and bisector[1] == pytest.approx(a[1])
    assert angle(a, c, bisector) == pytest.approx(angle(bisector, c, b))
    assert angle(foot, c, bisector) == pytest.approx(22)


def test_isosceles_trapezoid():
    ctx, _ = build(8)
    a, b, c, d = (ctx.points[k] for k in "ABCD")
    scale = dist(a, b) / 24
    assert [dist(*pair)/scale for pair in ((a, d), (b, c), (c, d))] == pytest.approx([25, 25, 10])
    assert dist(*ctx.segments["h"]) / scale == pytest.approx(24)


def test_g9_named_bases_and_area():
    ctx, _ = build(9)
    a, b, c, d, o = (ctx.points[k] for k in "ABCDO")
    assert a[1] == d[1] and b[1] == c[1]
    scale = dist(a, d) / 20
    assert dist(b, c) / scale == pytest.approx(12)
    assert dist(b, c) * abs(o[1] - b[1]) / (2 * scale**2) == pytest.approx(18)
    assert (dist(a, d) + dist(b, c)) * abs(a[1] - b[1]) / (2 * scale**2) == pytest.approx(128)


def test_chords_on_one_side():
    ctx, _ = build(10)
    center, radius = ctx.circles["circle_omega"]
    scale = radius / 25
    offsets, lengths = [], []
    for key in ("chord1", "chord2"):
        a, b = ctx.segments[key]
        assert a[1] == b[1]
        assert dist(a, center) == pytest.approx(radius)
        assert dist(b, center) == pytest.approx(radius)
        lengths.append(dist(a, b) / scale)
        offsets.append((center[1] - a[1]) / scale)
    assert sorted(lengths) == pytest.approx([30, 40])
    assert offsets[0]*offsets[1] > 0
    assert abs(offsets[0] - offsets[1]) == pytest.approx(5)


def test_parallelogram_diagonals():
    ctx, _ = build(11)
    a, b, c, d = (ctx.points[k] for k in "ABCD")
    scale = max(dist(a, b), dist(a, d)) / 9
    assert sorted(dist(*pair) / scale for pair in ((a, b), (a, d), (b, c), (c, d))) == pytest.approx([7, 7, 9, 9])
    assert sorted([dist(a, c) / scale, dist(b, d) / scale]) == pytest.approx([8, 14])


@pytest.mark.parametrize("grade", range(5, 12))
def test_checked_in_lines_match_construction_and_fit_canvas(grade):
    _, built = build(grade)
    saved = ET.parse(SPECS / f"A_G{grade}_GEO.svg").getroot()

    def lines(root):
        return [tuple(float(line.get(key)) for key in ("x1", "y1", "x2", "y2"))
                for line in root.findall("{*}line")]

    rendered = lines(saved)
    assert rendered and rendered == lines(built)
    width, height = (float(saved.get(k)) for k in ("width", "height"))
    for x1, y1, x2, y2 in rendered:
        assert (x1, y1) != (x2, y2)
        assert 0 < min(x1, x2) <= max(x1, x2) < width
        assert 0 < min(y1, y2) <= max(y1, y2) < height
