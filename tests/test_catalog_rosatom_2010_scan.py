"""Check the separate Rosatom 2010 scan supplement without any external requests."""
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
import json
from math import cos, isclose, log, pi, sin, sqrt
from pathlib import Path
import re
import struct

from services import real_probnik as rp
from services.olymp_solution_origin import source_link, solution_status
from services.probnik_assign import candidate_variants


ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "docs" / "ROSATOM_2010_SCAN"
EXTRA = json.loads((FOLDER / "rosatom.json").read_bytes())
EVIDENCE = json.loads((FOLDER / "evidence.json").read_bytes())
LIVE = json.loads((ROOT / "data/olymp_catalog/rosatom.json").read_bytes())
HISTORIC = [t for t in LIVE if t["year"] == 2010 and t["grade"] == "11"]
EXPECTED = [
    ("Балаково и др.", 2, 4, 13),
    ("Волгодонск", 4, 1, 18),
    ("Мирный", 2, 4, 23),
    ("Саров и др.", 1, 4, 25),
    ("Электрогорск", 1, 2, 29),
    ("Электрогорск", 2, 2, 29),
    ("Электрогорск", 3, 2, 30),
    ("Электрогорск", 4, 2, 30),
]


def test_positions_and_scans_are_exact():
    assert EVIDENCE["source_sha256"] == "d96df1bec28bd62f1bc3c94aabebc76370729172ac7d7cc8763356887062e35f"
    assert EVIDENCE["render_dpi"] == 216
    assert len(EXTRA) == len(EVIDENCE["entries"]) == len(EXPECTED)
    assert len({r["statement_image"] for r in EXTRA}) == 8
    for row, item, (location, variant, n, page) in zip(EXTRA, EVIDENCE["entries"], EXPECTED):
        assert row["year"] == 2010 and row["grade"] == "11" and row["round"] == "Заключительный этап"
        assert row["num"] == item["num"] == f"{n} (вар. {variant}) [компл. {location}]"
        assert row["status"] == solution_status(row) == "needs_review"
        assert row["solution"].startswith("Редакционное решение.")
        assert row["check_note"] and row["answer"] and row["text"]
        assert not rp.damaged_content(row) and not rp.ANSWER_IN_STATEMENT.search(row["text"])
        assert item["page"] == page
        assert item["source_url"] == source_link(row) == EVIDENCE["source"] + f"#page={page}"
        assert EVIDENCE["source"].endswith("/411/2010/" + row["source"].split("__")[-1])
        norm = re.sub(r"[^0-9a-zа-яё]", "", row["text"].lower())[:500]
        key = "|".join((row["olymp"], "2010", row["round"], "11", "", row["num"], norm))
        assert sha256(key.encode()).hexdigest() == item["uid"] == row["uid"]
        assert row["statement_image"] == "v6/" + item["png_sha256"][:24] + ".png"
        assert rp.statement_image_url(row, fig_dir=FOLDER) is not None
        image = (FOLDER / row["statement_image"]).read_bytes()
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
        assert sha256(image).hexdigest() == item["png_sha256"]
        left, top, w, h = item["xywh"]
        assert struct.unpack(">II", image[16:24]) == (w, h)
        assert 0 < top < top + h < 1785
        assert (0 < left < left + w < 1263) if variant % 2 else (1263 < left < left + w < 2526)
        for column in ("text", "answer", "solution"):
            value = row[column]
            assert value.count(r"\(") == value.count(r"\)")
            assert value.count("{") == value.count("}")


def test_combined_positions_and_quarantine(monkeypatch):
    draft_ids = {row["uid"] for row in EXTRA}
    assert len(draft_ids) == 8 and draft_ids.isdisjoint(row["uid"] for row in LIVE)
    assert len(HISTORIC) == 222
    assert all(rp.statement_image_url(row) is None for row in EXTRA)
    groups = defaultdict(list)
    for row in HISTORIC + EXTRA:
        num, ticket = row["num"].split(" ", 1)
        groups[ticket].append(num)
    assert len(groups) == 46 and all(sorted(nums) == list("12345") for nums in groups.values())

    # Even with an accidental merge of the unreviewed drafts into the full
    # paper, neither an automatic nor a hand-picked practice may include one.
    def routes():
        automatic = {t["uid"] for _, paper in rp.variant_codes("rosatom", 11) for t in paper["tasks"]}
        manual = {t["uid"] for paper in candidate_variants("rosatom", 11, stage=None)
                  for t in paper["tasks"]}
        assert automatic and manual and not (draft_ids & (automatic | manual))
        return automatic, manual

    current = routes()
    monkeypatch.setattr(rp, "_load_catalog", lambda _: LIVE + EXTRA)
    assert routes() == current


def test_parameters_and_ambiguous_scans():
    first, second, third, fourth = EXTRA[:4]
    assert first["text"] == third["text"] and first["answer"] == third["answer"] == r"\(a>5\)."
    assert first["uid"] != third["uid"] and first["statement_image"] != third["statement_image"]
    for x in (2, 2.5, 3):
        base = abs(x / 3 + 1)
        assert base > 1
        for a in (1, 4.9, 5, 5.1):
            assert (log(5, base) >= log(a, base)) == (a <= 5)
    assert [i for i, t in enumerate(EXTRA) if r"\boxed{?}" in t["text"]] == [1, 4]
    assert "умножении" in second["answer"] and "вычитании" in second["answer"]
    for step in range(-24, -3):
        x = step / 4
        if not -5 <= x <= -2:
            assert x + 5 < 0 or -2 - x < 0
            continue
        a, b = sqrt(x + 5), sqrt(-2 - x)
        assert a*b / sqrt(3 - 2*x) >= 0
        assert ((a - b) / sqrt(3 - 2*x) >= 0) == (x >= -3.5)

    assert r"-2-\sqrt6" in fourth["answer"] and r"(\sqrt2,+\infty)" in fourth["answer"]
    for step in range(-30, 31):
        a = step / 5
        t = min(1, max(-1, a))
        assert (a*a + 2*a - (1-t*t) - 2*a*t > 2) == (a < -2-sqrt(6) or a > sqrt(2))
    for sign in (-1, 1):
        x = sign*2*pi/3
        assert isclose(sin(x)**2 + cos(x), 1/4)


def test_elektrogorsk_equations():
    # The first row is conditional on the faint sign being a minus.
    # Check both quadratic roots by substitution into the original logs.
    specs = [
        (4, 3, -1, 2, 2, -3, F(1, 2), 5, [-13, -5, F(5, 2)], r"\(-13,\ -5,\ \frac52\)."),
        (8, 2, -1, F(1, 4), 3, -1, F(8, 3), F(7, 2), [-6, F(-7, 2), F(7, 4)], r"\(-6,\ -\frac72,\ \frac74\)."),
        (9, 1, 1, 3, 2, -1, F(5, 2), 3, [F(-8, 9), 3, 26], r"\(-\frac89,\ 3,\ 26\)."),
        (27, 2, 1, F(1, 3), 3, 5, F(1, 3), 4, [F(-1457, 729), 1, 4], r"\(-\frac{1457}{729},\ 1,\ 4\)."),
    ]
    for row, spec in zip(EXTRA[4:], specs):
        base, offset, sign, multiplier, a, b, c, bound, roots, expected = spec
        assert row["answer"].endswith(expected)
        assert sum(offset + sign*x > 0 for x in (-bound, bound)) == 1
        for x in roots:
            u = offset + sign*x
            assert u > 0
            if abs(x) != bound:
                residual = a * log(u, base)**2 + b * log(multiplier*u, base) - c
                assert abs(residual) < 1e-10
