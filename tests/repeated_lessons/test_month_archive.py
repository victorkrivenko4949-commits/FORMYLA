"""Recheck corrected archive answers independently of the stored solutions."""
from datetime import date
import json
from pathlib import Path

from services import daily_olympiad as daily, real_probnik as papers
from services.olymp_solution_origin import source_link, solution_status


ROOT = Path(__file__).resolve().parents[2]


def catalog_task(slug, short):
    row, = [t for t in papers._load_catalog(slug) if t["uid"].startswith(short)]
    return row


def test_euler_both_days_and_complete_paper_only(app):
    slug = "euler"
    option, = [v for v in daily.practice_variants(slug, 8) if v["year"] == 2023]
    variant = option["variant"]
    rows = variant["tasks"]
    assert option["count"] == len(rows) == 10
    assert [int(r["num"]) for r in rows] == list(range(1, 11))
    assert [r["day"] for r in rows] == [1]*5 + [2]*5
    assert all(f"day{t['day']}-sol.pdf#page=" in source_link(t) for t in rows)
    assert {t["uid"] for t in rows} <= daily._reviewed_by_uid(slug, 8).keys()
    for changed in [rows[:5], [dict(rows[0], solution="Ошибка."), *rows[1:]],
                    [dict(rows[0], num="1 а"), *rows[1:]]]:
        assert not papers.usable_variant(slug, 2023, variant["round"], 8, changed)
        assert not papers.ensure_real_probnik(option["code"], dict(variant, tasks=changed), slug)
    assert not papers.ensure_real_probnik(option["code"] + "x", variant, slug)
    assert papers.ensure_real_probnik(option["code"], variant, slug)["code"] == option["code"]


def test_prior_codes_keep_assigned_figures_and_do_not_repeat_corrected_papers():
    old_codes = [
        "real-euler-2023-regionaldjntbt-g8", "real-vsosh-2022-finalpg9m14-g9",
        "real-spbgu-2025-finalpg9yih-g9", "real-spbgu-2024-finalpg9kvx-g9",
        "real-spbgu-2023-qual9x787v-g9", "real-formula-unity-2023-finalpg9e3o-g9",
        "real-vysshaya-proba-2017-qual9x79bm-g9",
    ]
    for code in old_codes:
        info = papers.parse_code(code)
        history = papers._prior_variants()[code]
        versions = dict(papers.variant_codes(info["slug"], info["grade"]))
        assert code not in versions and history["current"] in versions
        assert papers._code_key(code) == papers._code_key(history["current"])
        prior = papers.figures_for_variant(code)
        assert prior.keys() == history["tasks"].keys()
        if info["slug"] == "euler":
            current = papers.figures_for_variant(history["current"])
            assert prior["3"]["solution"] == current["4"]["solution"]
            assert prior["3"]["solution"] and not current["3"]["solution"]


def test_corrected_card_cannot_borrow_the_review_of_an_earlier_statement(monkeypatch):
    option = next(x for x in daily.practice_variants("spbgu", 9, include_individual=True)
                  if any(t["uid"].startswith("e0fd9a8") for t in x["variant"]["tasks"]))
    tasks = option["variant"]["tasks"]
    changed = [dict(t, answer="37") if t["uid"].startswith("e0fd9a8") else t for t in tasks]
    monkeypatch.setattr(papers, "variant_codes", lambda *args: [
        (option["code"], dict(option["variant"], tasks=changed))])
    revised = next(x for x in daily.practice_variants("spbgu", 9, include_individual=True)
                   if x["code"] == option["code"])
    assert len(revised["variant"]["tasks"]) == len(tasks) - 1
    assert not any(t["uid"].startswith("e0fd9a8") for t in revised["variant"]["tasks"])


def test_six_key_paths_allow_revisiting_keys():
    row = catalog_task("formula-unity", "0bd97f6")
    paths = [1] * 9
    for _ in range(5):
        paths = [sum(paths[j] for j in range(9)
                     if abs(i // 3 - j // 3) + abs(i % 3 - j % 3) == 1) for i in range(9)]
    assert sum(paths) == 1536
    assert row["answer"].rstrip(".") == str(sum(paths))
    assert solution_status(row) == "editorial"


def test_spbgu_count_distinct_numbers_and_nonzero_products():
    entries = [n for n in range(1000, 10000) if n % 3 == 2 and n % 5 == 4
               and (n // 100 == 34 or n % 100 == 34)]
    assert len(entries) == 36 and entries.count(3434) == 1
    for sign in (-1, 1):
        nums = [0] + [sign * (-1)**i * i for i in range(1, 75)]
        assert all(x * nums[i-1] <= 0 for i, x in enumerate(nums))
        assert sum(x * nums[i-1] * nums[i-2] > 0 for i, x in enumerate(nums)) == 36
    for short in ("c870c38", "e0fd9a8"):
        row = catalog_task("spbgu", short)
        assert row["answer"] == r"\(36\)." and solution_status(row) == "editorial"
        assert "37" in row["solution"]
        _, card = daily._reviewed_by_uid("spbgu", 9)[row["uid"]]
        assert ("пример задания" if short == "c870c38" else "вариант 3") in card["label"]


def test_correct_grade_and_publisher_for_reprinted_tasks():
    sources = {source_link(catalog_task("lomonosov", uid)) for uid in ("3472dbd", "5d11ee7")}
    assert len(sources) == 1 and "math-9-10-otbor" in sources.pop()
    slug = "pokori-vorobievy-gory"
    from services.olympiad_history import issued_card
    rows = json.loads((ROOT / "data/olympiad_history/pvg.json").read_bytes())
    copies = [t for t in rows if t.get("source_note")]
    assert sorted(int(row["grade"]) for row in copies) == [5, 7, 9, 9, 9]
    for row in copies:
        assert source_link(row).startswith("https://mathus.ru/olymp/")
        grade = int(row["grade"])
        stamp = dict(olympiad_slug=slug, grade=grade, archive_choice=["archive-" + row["uid"], row["num"]])
        assert issued_card(stamp)[0] == row
        assert not issued_card(dict(stamp, grade=grade + 1))
        assert not daily._reviewed_by_uid(slug, grade)
        assert solution_status(row) == "editorial"
    for address in ("https://mathus.ru/olymp/extra.pdf", "https://pvg.mk.ru.bad.example/file",
                    "https://mathus.ru/olymp/PVG2022Math78.pdf#page=2",
                    "https://mathus.ru/olymp/PVG2019Math56v1a.pdf#page=2",
                    "https://mathus.ru/olymp/PVG2023Math9.pdf#page=2"):
        assert not source_link({"source": address})


def test_individuals_cannot_fill_or_create_gaps():
    from routes.olymp_catalog_gaps import summarize
    common = dict(grade="9", year=2025, round="Заключительный этап")
    rows = [dict(common, num=str(n), archive_only=n in (2, 8)) for n in (1, 2, 3, 8)]
    stats = summarize("example", "Example", rows)
    assert stats["individual"] == 2 and stats["tasks"] == 4
    assert stats["variants"] == 1 and stats["gaps"][0]["missing"] == [2]
    assert not summarize("individual", "Individual", [rows[1]])["variants"]


def test_new_divisor_tasks_have_exactly_the_given_largest_proper_divisors():
    texts = {r["task_text"]: r["correct_answer"] for r in map(
        json.loads, (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines())}
    for first, second in [(33, 11), (42, 28)]:
        answer, = [int(value) for text, value in texts.items()
                   if "два наибольших делителя" in text.lower() and f"равны {first} и {second}." in text]
        assert [x for x in range(answer-1, 0, -1) if answer % x == 0][:2] == [first, second]


def test_fresh_regional_method_after_recent_final(monkeypatch):
    from daily_tasks import formyla_bank as bank
    from services.daily_bank_source import theme_id_for
    from services.practice_mix import avoid_recent_example
    from services.theme_registry import theme_title

    slug, theme = "euler", "G8_T03"
    rows = (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
    topic = theme_title(theme)
    tasks = []
    for row in map(json.loads, rows):
        if (row["grade"] == 8 and row["level"] == 2
                and theme_id_for(8, row["topic"]) == theme):
            tasks.append(row)

    def card(row):
        return daily._related_exercise(slug, 8, theme, row["task_text"])

    linked = {card(t)["label"]: t for t in tasks if card(t)}
    original = linked["2012 · Заключительный этап"]
    fresh = linked["2023 · Региональный этап"]
    neutral = next(t for t in tasks if not card(t))
    monkeypatch.setattr(bank, "fresh_level_candidates", lambda *a, **k: [original, fresh])
    opts = dict(grade=8, level=2, user_id=1, on_date=date(2026, 12, 21),
                topic=topic, day_seed=7, exclude_texts=set())
    context = dict(grade=8, olympiad_slug=slug, preferred_round="final")
    old = {daily._exercise_id(card(original))}
    for task in [original, fresh]:
        current = [neutral, task]
        assert avoid_recent_example(current, context, **opts, recent=old) == [neutral, fresh]
        assert avoid_recent_example(current, context, **opts, recent=set()) == current
        both = old | {daily._exercise_id(card(fresh))}
        assert avoid_recent_example(current, context, **opts, recent=both) == current
