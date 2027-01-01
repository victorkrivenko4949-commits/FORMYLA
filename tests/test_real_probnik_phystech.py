"""Проверки каталога без приложения, БД и HTTP."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import real_probnik as rp
from services import probnik_assign as manual_service
from services.probnik_assign import candidate_variants


FINAL = "Заключительный этап"
DOC = "5550804-ans-math-10-final-15-16.pdf"


def final_2016(task):
    return task["year"] == 2016 and str(task["grade"]) == "10" and task["round"] == FINAL


@pytest.fixture
def tickets(monkeypatch):
    rows = [t for t in rp._load_catalog("phystech") if final_2016(t)]
    assert len(rows) == 12
    monkeypatch.setattr(rp, "_load_catalog", lambda _: rows)
    return rows


def by_ticket(slug="phystech"):
    pairs = rp.variant_codes(slug, 10)
    assert len({code for code, _ in pairs}) == len(pairs)
    return {variant["tasks"][0]["variant"]: (code, variant) for code, variant in pairs}


def test_both_aliases_offer_two_whole_tickets_in_both_flows(tickets):
    expected = by_ticket()
    assert set(expected) == {"5", "6"}
    assert by_ticket("fiztekh") == expected
    for slug in ("phystech", "fiztekh"):
        choices = candidate_variants(slug, 10)
        assert len(choices) == len({v["key"] for v in choices}) == 2
        for v in choices:
            ticket = v["variant"]
            code, auto = expected[ticket]
            assert len(code) <= 50 and rp.parse_code(code) == {
                "slug": "phystech", "year": 2016, "stage": "final", "grade": 10
            }
            assert auto["doc"] == DOC
            assert auto["label"] == v["label"] == f"билет {ticket}"
            assert {t["variant"] for t in auto["tasks"]} == {ticket}
            assert [t["num"] for t in v["tasks"]] == list("123456")
            assert {t["uid"] for t in v["tasks"]} == {t["uid"] for t in auto["tasks"]}
            fifth = next(t for t in auto["tasks"] if t["num"] == "5")
            assert fifth["uid"].startswith({"5": "12fcde14", "6": "358647ad"}[ticket])


@pytest.mark.parametrize("number", ["1", "3", "6"])
@pytest.mark.parametrize("issue", ["missing", "duplicate", "unlabelled", "other_pdf", "flagged"])
def test_damage_removes_only_that_ticket(tickets, issue, number):
    row = next(t for t in tickets if t["variant"] == "5" and t["num"] == number)
    if issue == "missing":
        tickets.remove(row)
    elif issue == "duplicate":
        tickets.append(dict(row))
    elif issue == "unlabelled":
        row.pop("variant")
    elif issue == "other_pdf":
        row["source"] = "https://example.test/other.pdf"
    else:
        row["status"] = "needs_review"
    assert set(by_ticket("fiztekh")) == {"6"}
    assert [v["variant"] for v in candidate_variants("phystech", 10)] == ["6"]


def test_unique_numbers_do_not_allow_two_partial_tickets_to_merge(tickets):
    tickets[:] = [t for t in tickets if (t["variant"] == "5") == (int(t["num"]) < 4)]
    assert sorted(t["num"] for t in tickets) == list("123456")
    assert not rp.usable_variant("fiztekh", 2016, FINAL, 10, tickets)
    assert not rp.ordered_variants("phystech", 10)
    assert not candidate_variants("phystech", 10)


def test_separate_rotation_and_conservative_legacy_code(tickets, monkeypatch):
    a, b = [code for code, _ in rp.variant_codes("phystech", 10)]
    assert rp.has_unused("fiztekh", 10, {a})
    assert rp.peek_next_probnik("phystech", 10, {a})["code"] == b
    monkeypatch.setattr(rp, "ensure_real_probnik", lambda code, *_, **kw: {"code": code})
    assert rp.next_real_probnik("phystech", 10, {a})["code"] == b
    assert not rp.has_unused("phystech", 10, {a, b})
    legacy = f"real-phystech-2016-final{rp._name_tag(FINAL)}abc-g10"
    assert not rp.has_unused("phystech", 10, {legacy})
    assert not rp.has_unused("fiztekh", 10, {legacy.replace('phystech', 'fiztekh')})
    assert rp.figures_for_variant(legacy) == {}


@pytest.mark.parametrize("change", ["different_uid", "same_uid", "renumber"])
def test_new_revision_does_not_replace_old_assignment(tickets, change):
    before = by_ticket()
    tickets.reverse()
    assert {t: c for t, (c, _) in before.items()} == {
        t: c for t, (c, _) in by_ticket().items()
    }
    manual = next(v for v in candidate_variants("phystech", 10) if v["variant"] == "6")
    changed = [task for task in tickets if task["variant"] == "6"]
    if change == "different_uid":
        changed[0]["uid"] = "a" * 64
    elif change == "renumber":
        changed[0]["num"], changed[1]["num"] = changed[1]["num"], changed[0]["num"]
    else:
        changed[0]["text"] += " Уточнение."
    after = by_ticket()
    old, new = before["6"][0], after["6"][0]
    assert new != old and rp._code_key(old) == rp._code_key(new)
    assert before["5"][0] == after["5"][0]
    assert rp.figures_for_variant(old) == {}
    assert len(rp.figures_for_variant(new)) == 6
    assert not rp.has_unused("phystech", 10, {old, before["5"][0]})
    current = next(v for v in candidate_variants("phystech", 10) if v["variant"] == "6")
    assert manual["key"] != current["key"]
    assert manual["tasks"] != current["tasks"]


def test_unmarked_codes_and_unrelated_review_remain_unchanged():
    # Год и этап этой работы исправлены. Прежняя ссылка ведёт на новый код.
    prior = rp._prior_variants()["real-phystech-2016-qual9x73tp-g10"]
    current = dict(rp.variant_codes("fiztekh", 10))[prior["current"]]
    assert set(prior["tasks"].values()) <= {t["uid"] for t in current["tasks"]}
    row = next(t for t in rp._load_catalog("phystech") if t["uid"].startswith("642d9e1b"))
    assert row["status"] == "needs_review" and row["qa"]
    assert not any(row["uid"] == t["uid"] for _, v in rp.variant_codes("phystech", 9)
                   for t in v["tasks"])


def test_manual_stale_key_never_retargets_or_overwrites_existing(tickets, monkeypatch):
    picked = next(v for v in candidate_variants("phystech", 10) if v["variant"] == "6")
    existing = SimpleNamespace(variant_key=picked["key"], tasks=picked["tasks"])
    db, model = Mock(), Mock()
    first = model.query.filter_by.return_value.first
    monkeypatch.setattr(manual_service, "_models", lambda: (db, model, None, None))
    next(t for t in tickets if t["variant"] == "6")["text"] = "Новая редакция"
    first.return_value = None
    with pytest.raises(ValueError):
        manual_service.assign(1, date(2026, 1, 1), slug="phystech", grade=10, variant_key=picked["key"])
    first.return_value = existing
    result = manual_service.assign(1, date(2026, 1, 1), slug="phystech", grade=10, variant_key=picked["key"])
    assert result is existing
    assert not any(t["text"] == "Новая редакция" for t in result.tasks)
    db.session.add.assert_not_called()
    db.session.commit.assert_not_called()


def test_swapped_fifth_tasks_are_detected_by_verified_pages(tickets):
    for row in tickets:
        if row["num"] == "5":
            row["variant"] = "6" if row["variant"] == "5" else "5"
    assert not rp.ordered_variants("phystech", 10)
    assert not candidate_variants("fiztekh", 10)
