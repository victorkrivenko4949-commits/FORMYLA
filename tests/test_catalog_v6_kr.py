"""Проверка уже сверенных вручную условий. Сеть и приложение не нужны."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
AUDIT = json.loads((ROOT / "docs" / "CATALOG_V6_KR.json").read_bytes())
CAT = ROOT / "data" / "olymp_catalog"
FIG = ROOT / "static" / "olymp_figures" / "v6"


def test_v6_kr_manifest_and_images():
    unique_hashes = set()
    all_tasks = []
    for path in CAT.glob("*.json"):
        if path.name.startswith("_"):
            continue
        data = json.loads(path.read_bytes())
        if isinstance(data, list):
            all_tasks.extend((path.stem, t) for t in data if isinstance(t, dict) and "uid" in t)
    tasks = {(slug, t["uid"]): t for slug, t in all_tasks}
    paths = Counter(t.get("statement_image") for _, t in all_tasks)
    identifiers = Counter(t["uid"] for _, t in all_tasks)
    assert len(AUDIT) == 36
    assert len({a["uid"] for a in AUDIT}) == len(AUDIT)
    for a in AUDIT:
        uid = a["uid"]
        assert identifiers[uid] == 1
        t = tasks[(a["slug"], uid)]
        assert t["status"] != "needs_review"
        assert t["solution"].strip() and t["answer"].strip()
        for field in ("num", "grade", "year", "round", "day", "source"):
            assert t[field] == a[field], (uid, field)
        assert hashlib.sha256(t["text"].encode("utf-8")).hexdigest() == a["text_sha256"]
        name = a["file"]
        assert re.fullmatch(r"[a-f0-9]{24}\.png", name)
        assert t.get("statement_image") == "v6/" + name
        assert paths["v6/" + name] == 1
        contents = (FIG / name).read_bytes()
        assert contents.startswith(b"\x89PNG\r\n\x1a\n")
        assert hashlib.sha256(contents).hexdigest() == a["sha256"]
        assert a["sha256"] not in unique_hashes
        unique_hashes.add(a["sha256"])
        assert a["url"].startswith("https://") and a["page"] >= 1 and a["evidence"]
        assert a["page"] == int(a["link"].split("#page=")[1])


def test_v6_kr_same_text_different_class_or_variant():
    entries = {a["file"][:8]: a for a in AUDIT}
    for prefix, grade, num, uid in [
        ("01781a46", "7", "3", "ed4a1e8f"),
        ("2fa15803", "6", "3", "1195606e"),
        ("31390e31", "7", "3", "25f3e07c"),
        ("39078c6d", "8", "3", "3d97d243"),
        ("14a11377", "10", "4 (вар. 1)", "1504a9a7"),
        ("080e8b66", "11", "4 (вар. Москва-1)", "0a2fa5a4"),
    ]:
        a = entries[prefix]
        assert a["uid"].startswith(uid)
        assert a["grade"] == grade and a["num"] == num
        assert a["ocr"] != uid
        assert a["round"] == "Заключительный этап"
    assert not set(entries).intersection({"1e60a92b", "07ce0f6b", "34b00ec2"})
