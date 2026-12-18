"""Проверки по неизменным UID и содержимому самих файлов, без приложения и БД."""
import json
from hashlib import sha256
from pathlib import Path
import struct
import re


BASE = Path(__file__).resolve().parents[1]
META = json.loads((BASE / "docs" / "CATALOG_V6_KRPLUS.json").read_bytes())
TASKS = {
    row["uid"]: row
    for slug in {item["slug"] for item in META}
    for row in json.loads((BASE / "data" / "olymp_catalog" / (slug + ".json")).read_bytes())
}


def card(short):
    row, = (r for u, r in TASKS.items() if u.startswith(short))
    return row


def test_catalog_media_integrity():
    assert len({m["uid"] for m in META}) == len(META)
    for item in META:
        row = TASKS[item["uid"]]
        assert (row["year"], row["grade"], row["num"], row["round"]) == (
            item["year"], item["grade"], item["number"], item["stage"]
        )
        assert row["answer"].strip() and row["solution"].strip() and row["status"] != "needs_review"
        assert sha256(row["text"].encode()).hexdigest() == item["text_sha256"]
        assert not re.search(r"(?:^|[\s.])(?:Решение|Ответ)\s*[.:]", row["text"])
        if "file" not in item:
            continue
        assert row["statement_image"] == item["file"]
        assert re.fullmatch(r"v6/[0-9a-f]{24}\.png", item["file"])
        raw = (BASE / "static" / "olymp_figures" / item["file"]).read_bytes()
        assert sha256(raw).hexdigest() == item["png_sha256"]
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert list(struct.unpack(">II", raw[16:24])) == item["size"]
        for uid in item.get("shared_with", []):
            twin = TASKS[uid]
            assert twin["statement_image"] == item["file"]
            assert (twin["olymp"], twin["year"], twin["round"], twin["num"]) == (
                row["olymp"], row["year"], row["round"], row["num"]
            )


def test_kr_table_every_initial_state():
    # Каждый из 16 битов кодирует одну клетку. Сдвиги собирают соседей по четырём сторонам.
    def step(v):
        return (((v & 0x7777) << 1) ^ ((v & 0xeeee) >> 1)
                ^ ((v & 0x0fff) << 4) ^ (v >> 4))

    for v in range(1 << 16):
        t2 = step(step(v))
        assert step(step(t2)) == t2
    assert card("62ea6802")["statement_image"].startswith("v6/00261f29")


def test_kr_teams_color_balance():
    # Все остатки 0,1,2 по числу ненулевых школ, включая 300 отдельных школ.
    for twos in range(151):
        for ones in range((-2*twos) % 3, 301-2*twos, 3):
            if (ones, twos) == (1, 1):
                teams = ["ACD", "BCD", "BCD"]
                assert all(len(set(team)) == 3 for team in teams)
                assert sorted("".join(teams)) == list("ABBCCCDDD")
                continue
            x, y = ones, twos
            while x or y:
                assert x + y >= 3
                take_two = min(3, y)
                y -= take_two
                x += 2*take_two - 3
                assert x >= 0
    assert "BCD" in card("5b27e779")["solution"]
    assert "ACD" in card("5b27e779")["solution"]


def test_kr_cross_grade_and_complements():
    assert card("191aed49")["text"] == card("0b667304")["text"]
    assert card("529379c4")["text"] == card("0755fdd6")["text"]
    cards = set(range(1024))
    chosen = {a for a in cards if not a & 1}
    assert len(chosen) == 512
    assert {a ^ 1023 for a in chosen} == cards-chosen
    assert "512" in card("09c9c717")["answer"]
    assert card("9fc97dc8")["num"] == card("ea108c0e")["num"] == "6"
    assert "DCE" in card("9fc97dc8")["text"]
    assert r"\max" in card("ea108c0e")["text"]
