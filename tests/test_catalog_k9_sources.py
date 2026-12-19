"""Cross-check every reviewed Kurchatov grade-nine row, including the paper-only one."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from services.daily_archive import _review
from services.daily_olympiad import _reviewed_by_uid, practice_variants
from services.olymp_solution_origin import source_link

ROOT = Path(__file__).resolve().parents[1]
PILOT = json.loads((ROOT / "docs/CATALOG_KURCHATOV_PILOT_9.json").read_bytes())
# Physical pages of the actual linked PDFs. A couple of papers combine multiple PDFs.
PAGES = {
    (2025, "О"): [1, 2, 4, 6, 7, 8],
    (2025, "З"): [18, 19, 20, 21, 22],
    (2024, "З"): [1, 1, 2, 3, 5],
    (2023, "З"): [17, 18, 18, 19, 20],
    (2022, "О"): [11, 11, 13, 14, 15, 16],
    (2022, "З"): [14, 14, 3, 16, 5],
    (2021, "З"): [1, 2, 2, 3, 3],
    (2020, "З"): [1, 15, 2, 17, 18],
    (2019, "З"): [1, 1, 2, 3, 3],
    (2018, "З"): [1, 1, 1, 2, 2],
    (2017, "З"): [1, 1, 1, 1, 1],
    (2016, "З"): [4, 4, 4, 4, 5],
}


def test_pilot_source_and_daily_proof_match_for_every_task():
    by_uid = {task["uid"]: task for option in practice_variants("kurchatov", 9)
              for task in option["variant"]["tasks"]}
    available = _reviewed_by_uid("kurchatov", 9)
    assert len(PILOT) == 62
    for original in PILOT:
        uid = original["uid"]
        task = by_uid[uid]
        for field in ("num", "year", "grade", "round", "answer"):
            assert task[field] == original[field], (uid, field)
        for field in ("text", "solution"):
            digest = hashlib.sha256(task[field].encode("utf-8")).hexdigest()
            assert digest == original[field + "_sha256"], (uid, field)

        link = source_link(task)
        assert link and _review(task)["source"] == link, uid
        source = urlsplit(link)
        key = (task["year"], task["round"][0])
        page = PAGES[key][int(task["num"]) - 1]
        assert source.fragment == f"page={page}", uid
        if key == (2016, "З"):
            assert source.hostname == "old.olimpiadakurchatov.ru"
            assert source.path == "/2016/kurchatov_math_sol.pdf"
        elif key == (2025, "З"):
            assert source.hostname == "old.olimpiadakurchatov.ru"
        else:
            assert link.split("#")[0] == task["source"].split("#")[0]
        if uid.startswith("b41711ca"):
            assert uid not in available  # logic, no registered topic for this class
        else:
            assert uid in available, uid
