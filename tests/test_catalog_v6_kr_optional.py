from hashlib import sha256
from itertools import product
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
ITEMS = json.loads((ROOT / "docs" / "CATALOG_V6_KR_OPTIONAL.json").read_bytes())
TASKS = {
    t["uid"]: t for slug in ("kurchatov", "rosatom")
    for t in json.loads((ROOT / "data" / "olymp_catalog" / (slug + ".json")).read_bytes())
}


def test_verified_texts_and_images():
    assert len(ITEMS) == 13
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
