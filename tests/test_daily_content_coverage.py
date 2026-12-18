"""Audit stock separately from repetition and from full mathematical review."""
import json

from scripts import audit_daily_content as audit


def test_repeated_or_unusable_exercises_do_not_fill_a_shortage(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "theme_titles.json").write_text(json.dumps({"G9_T07": "Angles"}), encoding="utf-8")
    row = dict(grade=9, topic="Angles", level=1, task_text="Solve $x+3$",
               verified=True, failed=False, correct_answer="0", solution="Steps")
    rows = [row, dict(row, task_text="Solve x+3"), dict(row, task_text="Solve x+4"),
            dict(row, task_text="Solve x+5", solution=""),
            dict(row, task_text="Solve x+6", verified=False),
            dict(row, task_text="Solve x+7", failed=True),
            dict(row, task_text="Deferred")]
    (tmp_path / "FORMYLA_BANK.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(audit, "ROOT", tmp_path)
    monkeypatch.setattr("services.daily_bank_hold.is_deferred", lambda g, t: t == "Deferred")
    result = audit.bank_report()
    assert result["rows"] == len(rows) and result["missing_fields"] == 1
    coverage = result["coverage"]
    assert coverage["deferred"] == 1
    assert coverage["distinct_statements_in_grade"] == 2
    assert coverage["minimum"] == 0
    assert coverage["below_ten"]["G9_T07 L1"] == 2
    assert coverage["below_five_numeric_patterns"]["G9_T07 L1"] == 1


def test_every_daily_theme_level_has_ten_distinct_statements():
    result = audit.bank_report()
    coverage = result["coverage"]
    assert result["cells"] == 528
    assert not coverage["below_ten"], coverage["below_ten"]
    assert coverage["minimum"] >= 10
    assert result["missing_svg"] == result["missing_fields"] == 0
