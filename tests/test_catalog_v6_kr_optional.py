from hashlib import sha256
from itertools import product
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
ITEMS = json.loads((ROOT / "docs" / "CATALOG_V6_KR_OPTIONAL.json").read_bytes())
KR910 = json.loads((ROOT / "docs" / "CATALOG_V6_KR910.json").read_bytes())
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
            # В финале 2021 года задача № 2 общая для 9 и 10 классов.
            # Допускаем только явно сверенные пары, отклоняем лишнюю привязку.
            expected = {item["uid"]}
            for other in KR910:
                if item["uid"] in other.get("shared_with", []):
                    assert other["file"] == t["statement_image"]
                    assert other["png_sha256"] == item["sha256"]
                    expected.add(other["uid"])
            actual = {uid for uid, row in TASKS.items()
                      if row.get("statement_image") == t["statement_image"]}
            assert actual == expected
