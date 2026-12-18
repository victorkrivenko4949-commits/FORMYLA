"""Каталог. Реальные варианты, проверяемые ссылки и доступность сканов."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from flask import Flask
from jinja2 import FileSystemLoader
import pytest

from routes.olymp_catalog import olymp_catalog_bp
from routes.olymp_catalog_clean import STATUS_LABEL, clean_task, new_qa
from services import real_probnik as rp
from services.olymp_solution_origin import source_link
from services.probnik_assign import candidate_variants


ROOT = Path(__file__).resolve().parents[1]
RETIRED_CODE = "real-rosatom-2012-qual9x7fcd-g11"


@pytest.fixture
def render_card():
    app = Flask(__name__)
    app.register_blueprint(olymp_catalog_bp)
    app.jinja_env.filters["md_render"] = str
    app.jinja_loader = FileSystemLoader(str(ROOT / "templates"))
    with app.test_request_context("/"):
        card = app.jinja_env.get_template("olymp_catalog/_task.html").module.render_task
        yield lambda task: card(task, "kurchatov", STATUS_LABEL)


def test_partial_paper_is_not_assigned_automatically_or_manually():
    def qualifying(v):
        return v["year"] == 2012 and v["round"] == "Отборочный этап"

    chosen = [(code, v) for code, v in rp.variant_codes("rosatom", 11) if qualifying(v)]
    manual = [v for v in candidate_variants("rosatom", 11, stage=None) if qualifying(v)]
    assert RETIRED_CODE not in {code for code, _ in chosen}
    assert {v["label"] for _, v in chosen} >= {"(вар. 2)", "(вар. 3)"}
    assert {v["variant"] for v in manual} >= {"2", "3"}
    for v in [row for _, row in chosen] + manual:
        assert {int(t["num"]) for t in v["tasks"]} == set(range(1, 7))


def test_old_assignment_keeps_only_its_original_figures():
    rows = {r["num"].split()[0]: r for r in rp._load_catalog("rosatom")
            if r["year"] == 2012 and r["grade"] == "11" and r["round"] == "Отборочный этап"
            and r["num"].endswith("(вар. 1)")}
    figures = rp.figures_for_variant(RETIRED_CODE)
    assert set(figures) == {"4", "5", "6"}
    for number, fig in figures.items():
        assert [f["file"] for f in fig["condition"]] == rows[number]["fig_statement"]
        assert [f["file"] for f in fig["solution"]] == rows[number]["fig_solution"]


def test_pilot_catalog_links_and_scans(render_card):
    seen = set()
    for grade in (9, 10, 11):
        for _, paper in rp.variant_codes("kurchatov", grade):
            for task in paper["tasks"]:
                url = task.get("source_url") or task["source"]
                assert source_link(task) == url
                html = render_card(task)
                assert f'href="{url}"' in html
                if task.get("statement_image"):
                    assert f'/olymp-catalog/figures/{task["statement_image"]}' in html
                    assert "data-olympiad-transcript" in html
                seen.add(task["uid"])
    assert len(seen) >= 195


@pytest.mark.parametrize("value", [
    "https://tasks.olimpiada.ru@example.org/1.pdf",
    "https://example.org@tasks.olimpiada.ru/1.pdf",
    "https://tasks.olimpiada.ru.example.org/1.pdf",
    "https://tasks.olimpiada.ru\\@example.org/path",
    "https://[bad", "javascript:void(0)", None, ["not a URL"],
])
def test_untrusted_or_invalid_source_remains_unlinked(value):
    assert source_link({"source": value}) is None
    original = "https://rsr-olymp.ru/tasks.pdf#page=5"
    assert source_link({"source_url": value, "source": original}) == original


@pytest.mark.parametrize("path", ["v6/" + "0" * 24 + ".png", "../unknown.png", 45])
def test_bad_scan_keeps_statement_visible_and_is_counted(render_card, path, tmp_path):
    task = dict(uid="f" * 64, num="1", grade="9", year=2025, text="Задача без скана.",
                solution="Разбор", status="official", statement_image=path)
    qa = new_qa()
    clean_task(task, qa, tmp_path)
    assert task["statement_image"] == path
    assert qa["needs_review"] == qa["fig_missing"] == 1
    assert task["quality_issues"][0]["field"] == "statement_image"
    html = render_card(task)
    assert "Задача без скана." in html
    assert "data-olympiad-scan" not in html and "data-olympiad-transcript" not in html


def test_editor_flag_survives_clean_audit_and_is_counted_once(tmp_path):
    qa = new_qa()
    flagged = {"status": "needs_review", "text": "Условие", "solution": "Разбор"}
    for row in [deepcopy(flagged), dict(flagged, fig_statement=["missing.svg"])]:
        clean_task(row, qa, tmp_path)
        assert row["needs_review"]
    assert qa["needs_review"] == 2 and qa["fig_missing"] == 1


def test_student_downloads_hide_keys_and_use_public_statement_images(monkeypatch):
    from routes import olymp_catalog as catalog

    app = Flask(__name__, static_folder=str(ROOT / "static"))
    app.register_blueprint(olymp_catalog_bp)
    monkeypatch.setattr(catalog, "current_user", SimpleNamespace(is_authenticated=True, is_admin=True))
    paper, = [v for _, v in rp.variant_codes("kurchatov", 9)
              if v["year"] == 2024 and "Заключительный" in v["round"]]
    real, = [t for t in paper["tasks"] if t["num"] == "5"]
    task = dict(real, text="Проверочное условие", answer="Секретный ответ", solution="Секретный разбор",
                fig_statement=["example_statement.svg"], fig_solution=["example_solution.svg"],
                source="https://tasks.olimpiada.ru/secret_solution.pdf")
    extra = dict(task, uid="b" * 64, grade="10", text="Другой класс")
    monkeypatch.setattr(catalog, "_cache", {
        "kurchatov": [task, extra], "_index": [{"slug": "kurchatov", "name": "Курчатов"}],
    })
    client = app.test_client()
    root = "/olymp-catalog/kurchatov"
    single = root + "/" + task["uid"][:12] + "/export/"
    scan = rp.statement_image_url(real)
    assert scan
    for route in [single + "worksheet", root + "/export/worksheet?grade=9"]:
        response = client.get(route)
        assert response.status_code == 200 and "_student.md" in response.headers["Content-Disposition"]
        data = response.get_data(as_text=True)
        assert "Проверочное условие" in data and "Другой класс" not in data
        assert scan in data and "/static/olymp_figures/example_statement.svg" in data
        for hidden in ["Секретный", "example_solution.svg", "secret_solution.pdf", "/olymp-catalog/"]:
            assert hidden not in data
    # Формат с ответом для преподавателя сохранён.
    answers = client.get(single + "md?sol=0").get_data(as_text=True)
    assert "Секретный ответ" in answers and "Секретный разбор" not in answers
    full = client.get(single + "md").get_data(as_text=True)
    assert "Секретный ответ" in full and "Секретный разбор" in full


def test_catalog_rejects_non_competitions_and_ambiguous_ids(monkeypatch):
    from routes import olymp_catalog as catalog

    monkeypatch.setattr(catalog, "_cache", {})
    monkeypatch.setattr(catalog, "_HIDDEN_SLUGS", set())
    assert not catalog._slug_ok("quarantine")
    assert not catalog._find_task("quarantine", "abcd")
    assert "quarantine" not in catalog._cache
    assert catalog._slug_ok("kurchatov")
    assert not catalog._find_task("kurchatov", "")
    assert not catalog._find_task("kurchatov", "1")
    uid = "cd44a108088a45e9b34b3c8609a2c292e014e26fd9426902e04326093408168a"
    assert catalog._find_task("kurchatov", uid[:12])["uid"] == uid
    assert catalog._find_task("kurchatov", uid)["uid"] == uid
    monkeypatch.setattr(catalog, "_HIDDEN_SLUGS", {"kurchatov"})
    assert not catalog._find_task("kurchatov", uid)
