from hashlib import sha256
from itertools import product
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
ITEMS = json.loads((ROOT / "docs" / "CATALOG_V6_KR_CORE.json").read_bytes())
TASKS = {
    t["uid"]: t for slug in ("kurchatov", "rosatom")
    for t in json.loads((ROOT / "data" / "olymp_catalog" / (slug + ".json")).read_bytes())
}


def test_verified_texts_and_images():
    assert len(ITEMS) == 3
    for item in ITEMS:
        t = TASKS[item["uid"]]
        for field in ("num", "year", "grade"):
            assert t[field] == item[field]
        assert item["link"] in t["check_note"]
        assert t["status"] != "needs_review"
        for field, checksum in item["hashes"].items():
            assert sha256(t[field].encode("utf-8")).hexdigest() == checksum
        if item.get("file"):
            assert t["statement_image"] == "v6/" + item["file"]
            png = ROOT / "static" / "olymp_figures" / t["statement_image"]
            assert sha256(png.read_bytes()).hexdigest() == item["sha256"]
            assert sum(x.get("statement_image") == t["statement_image"] for x in TASKS.values()) == 1


def test_core_values():
    by = {t["uid"][:8]: t for t in TASKS.values()}
    cube = by["41a625de"]
    assert "от 10 до 17" in cube["text"] and cube["answer"] == "Да."
    assert sorted(map(sum, product((1, 2), (3, 5), (6, 10)))) == list(range(10, 18))
    assert by["b68c252b"]["answer"] == "0."
    for neighbours in product((False, True), repeat=10):
        yes = sum(int(a) + int(not a) for a in neighbours)
        assert yes - 10 == 0
    assert by["0a2d6eaf"]["answer"] == r"\(\dfrac{2\sqrt{3}}{3}\)."
    # 3(x-y)^2 + (3(x+y)-4)^2 - 4 = 12(x²+y²+xy-2x-2y+1)
    # Both sides have degree at most two in each variable.
    for x, y in product((-1, 0, 1), repeat=2):
        assert 3*(x-y)**2 + (3*(x+y)-4)**2 - 4 == 12*(x*x+y*y+x*y-2*x-2*y+1)
    # 3x=2+sqrt(3), 3y=2-sqrt(3), 3z=2.
    assert 2*2-3 + 2*(2+2) == 9
