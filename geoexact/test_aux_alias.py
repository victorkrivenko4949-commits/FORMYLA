# -*- coding: utf-8 -*-
"""Новая точка доп. построения, совпавшая с существующей, — псевдоним, а не отказ.

Задача с чертежа: ∠C = 60°, медиана AM = 6, BC = 12 (∠A = 90°). Эксперт предлагает
«отметим D на BC так, что AD = AC»; при этих данных D совпадает с M (ΔACD правильный).
Раньше apply_aux отвечал «точка D совпадает с уже существующей», и слой доп.
построения пропадал целиком."""
import math

import numpy as np
import pytest

from geoexact.core.auxplan import apply_aux
from geoexact.core.constructions import execute
from geoexact.core.schema import FigurePlan


def _figure():
    plan = FigurePlan.from_dict({
        "points": list("ABCM"),
        "constructions": [{"op": "free_point", "out": n} for n in "ABC"]
        + [{"op": "midpoint", "out": "M", "args": ["B", "C"]}],
        "constraints": [],
        "draw": {"segments": [["A", "B"], ["B", "C"], ["C", "A"], ["A", "M"]]},
        "target": {"kind": "none", "args": []},
        "scale_free": True})
    coords = execute(plan, free_values=np.array([0.0, 0.0, 6 * math.sqrt(3), 0.0, 0.0, 6.0]))
    return plan, coords


def test_coincident_point_becomes_alias_and_layer_survives():
    plan, coords = _figure()
    why = []
    out = apply_aux(plan, coords, {
        "idea": "Отметим D на BC так, что AD = AC.",
        "steps": [{"op": "line_circle", "out": "D", "args": ["B", "C", "A", "C"], "value": 0}],
        "aux_segments": [["A", "D"], ["D", "C"]]}, why)
    assert out is not None, why
    new_plan, new_coords = out
    assert "D" not in new_plan.points and "D" not in new_coords
    assert ["M", "C"] in new_plan.draw.aux_segments        # D C -> M C
    assert "D совпадает с M" in new_plan.notes


def test_alias_is_used_by_later_steps():
    plan, coords = _figure()
    why = []
    out = apply_aux(plan, coords, {
        "idea": "",
        "steps": [{"op": "line_circle", "out": "D", "args": ["B", "C", "A", "C"], "value": 1},
                  {"op": "midpoint", "out": "F", "args": ["D", "C"]}],
        "aux_segments": [["A", "F"]]}, why)
    assert out is not None, why
    f = next(c for c in out[0].constructions if c.out == "F")
    assert f.args == ["M", "C"]


def test_nothing_new_is_refused_with_the_coincidence_named():
    plan, coords = _figure()
    why = []
    out = apply_aux(plan, coords, {
        "idea": "x",
        "steps": [{"op": "line_circle", "out": "D", "args": ["B", "C", "A", "C"], "value": 0}],
        "aux_segments": [["A", "D"]]}, why)
    assert out is None
    assert why and "D = M" in why[0]


def test_point_spelling_in_geometry_text():
    from geoexact.point_names import align_point_names
    names = {"B", "C", "F", "H", "M", "E1", "E'", "N"}
    source = r"BE, EBCF, \triangle BCE, E_{1}F, E₁, BE′, EF². DeepSeek, HTTP, \AE."
    expected = r"BH, HBCF, \triangle BCH, MF, M, BN, HF². DeepSeek, HTTP, \AE."
    assert align_point_names(source, {"E": "H", "E1": "M", "E'": "N"}, names) == expected


def test_reused_name_must_have_the_same_coordinates():
    plan, coords = _figure()
    data = {"idea": "Проведём MC.", "steps": [{"op": "midpoint", "out": "M", "args": ["B", "C"]}],
            "aux_segments": [["M", "C"]]}
    assert apply_aux(plan, coords, data) is not None
    data["steps"][0]["args"] = ["A", "C"]
    why = []
    assert apply_aux(plan, coords, data, why) is None
    assert "занято другой точкой" in why[0]


def test_false_claim_about_an_alias_is_checked():
    from geoexact.core.pipeline import _checked_aux
    plan, coords = _figure()
    why = []
    applied, _ = _checked_aux(plan, coords, {
        "steps": [{"op": "midpoint", "out": "E", "args": ["B", "C"]}],
        "aux_segments": [["E", "C"]], "idea": "Соединим EC.",
        "_expert_text": "Отметим точку E. BE = BC."}, why)
    assert applied is None and "BM = BC" in why[-1]


def test_trapezoid_uses_the_svg_names_in_the_next_request_and_cache(monkeypatch, tmp_path):
    from xml.etree import ElementTree as ET
    from geoexact.core import llm, pipeline

    problem = ("В равнобедренной трапеции ABCD основания AD = 14 и BC = 6, "
               "боковые стороны AB = CD = 5. Найдите высоту трапеции.")
    base = {
        "points": list("ABCDH"),
        "constructions": [{"op": "free_point", "out": n} for n in "ABCD"] +
                         [{"op": "foot", "out": "H", "args": list("BAD")}],
        "constraints": [{"type": "dist", "args": list(s), "value": v}
                        for s, v in [("AB", 5), ("BC", 6), ("CD", 5), ("AD", 14)]] +
                       [{"type": "parallel", "args": list("ADBC")},
                        {"type": "opposite_side", "args": list("ACBD")}],
        "draw": {"segments": [list(s) for s in ("AB", "BC", "CD", "DA")]},
        "target": {"kind": "dist", "args": list("BH")}, "scale_free": False}
    source = r"Отметим точки E и F. Опустим BE и CF. \(EBCF\) — прямоугольник."
    data = {"idea": "Опустим BE и CF.", "_expert_text": source,
            "steps": [{"op": "foot", "out": n, "args": list(args)} for n, args in [("E", "BAD"), ("F", "CAD")]],
            "aux_segments": [list("BE"), list("CF")]}
    monkeypatch.setattr(llm, "classify", lambda *a: {"ok": True, "class": "M", "space": "plane"})
    monkeypatch.setattr(llm, "formalize", lambda *a, **kw: (FigurePlan.from_dict(base), []))
    monkeypatch.setattr(llm, "expert_text", lambda *a, **kw: source)
    monkeypatch.setattr(llm, "aux_plan_from_text", lambda *a: data)
    monkeypatch.setattr(llm, "aux_plan", lambda *a, **kw: {"steps": []})
    monkeypatch.setattr(pipeline, "CACHE", tmp_path)
    result = pipeline.generate(problem, True, sess=object())
    assert result.ok and result.measured == pytest.approx(3) and result.expert_status == "OK"
    assert "Опустим BH и CF." in result.notes and "Опустим BE" not in result.notes
    labels = {x.get("data-point") for x in ET.fromstring(result.svg).findall(".//{*}text[@data-point]")}
    assert {"H", "F"} <= labels and "E" not in labels
    expected = r"Отметим точки H и F. Опустим BH и CF. \(HBCF\) — прямоугольник."
    assert result.expert_history[-1]["content"] == expected
    assert llm.solution_messages(problem, result.expert_history)[-2]["content"] == expected
    assert llm.expert_messages(problem, result.expert_history)[-2]["content"] == expected
    monkeypatch.setattr(pipeline, "_AuxJob", lambda *a: pytest.fail("cache hit called the expert"))
    cached = pipeline.generate(problem, True, sess=object())
    assert cached.from_cache and cached.expert_history == result.expert_history


def test_saved_trapezoid_repairs_only_the_current_answer():
    from geoexact.point_names import align_saved_drawing
    notes = "Высоты BE и CF. Точка E совпадает с H."
    history = [{"role": r, "content": s} for r, s in
               [("user", "Рассмотрим E."), ("assistant", "Предыдущее BE."),
                ("user", "Ещё способ."), ("assistant", "Проведём BE и CF.")]]
    result = {"ok": True, "expert_status": "OK", "plan": {"points": list("ABCDHF"), "notes": notes},
              "notes": notes, "expert_history": history}
    for _ in range(2):
        align_saved_drawing(result)
        assert result["notes"] == result["plan"]["notes"] == "Высоты BH и CF. Точка E совпадает с H."
        assert result["expert_history"][:-1] == history[:-1]
        assert result["expert_history"][-1]["content"] == "Проведём BH и CF."
