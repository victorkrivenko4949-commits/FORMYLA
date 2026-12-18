"""Проверка подписей без запуска приложения FORMYLA и подключения к его БД."""

from pathlib import Path

from flask import Flask, render_template
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
import pytest

from routes.olymp_catalog import olymp_catalog_bp
from routes.olymp_catalog_clean import STATUS_LABEL
from routes.olymp_catalog_export import public_task, task_md, task_tex, task_txt
from routes.olymp_catalog_tutor import task_context
from scripts.olymp_fix_rules import record_quality
from services import probnik_assign, real_probnik
from services.olymp_solution_origin import solution_status


TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


@pytest.fixture
def renderer():
    app = Flask(__name__)
    app.register_blueprint(olymp_catalog_bp)
    app.jinja_env.globals["csrf_token"] = lambda: ""
    app.jinja_env.filters["md_render"] = str
    app.jinja_loader = ChoiceLoader([
        DictLoader({"base.html": "{% block content %}{% endblock %}"}),
        FileSystemLoader(str(TEMPLATES)),
    ])
    with app.test_request_context("/"):
        yield app.jinja_env


@pytest.mark.parametrize(("status", "note", "proof", "expected"), [
    ("official", "Условие проверено редакцией.", "Текст.", "official"),
    ("official_found", "Редакционная формулировка ответа.", "Текст.", "official_found"),
    ("official_found", "Редакционное решение. Ответ сверен.", "Текст.", "editorial"),
    ("official", "Сверено. В каталоге приведено редакционное решение.", "Текст.", "editorial"),
    ("AI_verified", "", "Редакционное решение. Выберем две точки.", "editorial"),
    ("AI_verified", "", "Текст.", "AI_verified"),
    ("needs_review", "", "Редакционное решение. Условие спорно.", "needs_review"),
    ("editorial", "", "Текст.", "editorial"),
])
def test_solution_origin_does_not_change_raw_status(status, note, proof, expected):
    task = dict(status=status, check_note=note, solution=proof)
    assert solution_status(task) == expected
    assert public_task(task)["solution_status"] == expected
    assert public_task(task)["status"] == task["status"] == status
    assert "check_note" not in public_task(task)


def test_card_export_and_tutor_agree_on_editorial_solution(renderer):
    task = dict(uid="a" * 64, num="1", olymp="Тест", year=2025, grade="9", round="Финал",
                text="Условие", solution="Доказательство", answer="1", source="https://example.org",
                status="official_found", check_note="В каталоге приведено редакционное решение.")
    card = renderer.get_template("olymp_catalog/_task.html").module.render_task
    html = card(task, "demo", STATUS_LABEL)
    for result in (html, task_md(task, "demo"), task_txt(task), task_tex(task), task_context(task)):
        assert "редакционное решение" in result.lower()
        assert "официальное решение" not in result.lower()
    assert "Источник условия" in html
    assert "требует проверки" in card(dict(task, status="needs_review"), "demo", STATUS_LABEL)


def test_assignment_snapshot_and_old_assignments(renderer, monkeypatch):
    rows = [
        dict(uid=str(i) * 64, year=2025, grade=9, round="Финал", num=str(i),
             text="Условие", solution="Проверочный текст", answer="12345", status="official_found")
        for i in range(1, 4)
    ]
    rows[0]["check_note"] = "В каталоге приведено редакционное решение."
    monkeypatch.setattr(real_probnik, "_load_catalog", lambda slug: rows)
    variant, = probnik_assign.candidate_variants("kurchatov", 9, "final")
    assert not variant["all_official"]
    tasks = variant["tasks"]
    assert tasks[0]["solution_status"] == "editorial"
    assert "check_note" not in tasks[0]

    def render(task, state):
        return render_template("probnik_assign/work.html", tasks=[task], a={"status": state},
                               is_owner=True, nav={})

    started = render(tasks[0], "started")
    assert "Проверочный текст" not in started and "12345" not in started
    assert "Редакционное решение" in render(tasks[0], "reviewed")
    assert "Официальное решение" in render(tasks[1], "reviewed")
    legacy = dict(tasks[1])
    legacy.pop("solution_status")
    assert "Официальное решение" not in render(legacy, "reviewed")
    assert "Проверочный текст" in render(legacy, "reviewed")


def test_deduplication_ranks_editorial_between_official_and_automatic():
    def rank(code):
        return record_quality({"status": code, "solution": "Доказательство"})

    assert rank("official_found") > rank("editorial") > rank("AI_verified")
    assert rank("editorial") > rank("broken_text")


def test_rosatom_chess_solution_is_not_the_printed_key():
    import json
    from fractions import Fraction
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def win(a, b):
        if a == 7 or b == 7:
            return Fraction(int(a == 7))
        return (3 * win(a + 1, b) + 2 * win(a, b + 1)) / 5

    path = TEMPLATES.parent / 'data/olymp_catalog/rosatom.json'
    rows = json.loads(path.read_text(encoding='utf-8'))
    task, = [r for r in rows if r['uid'].startswith('b6a33cfb')]
    assert '3:4' in task['text']
    assert win(3, 4) == Fraction(task['answer'].replace(',', '.')) == Fraction('0.54432')
    assert win(4, 5) == Fraction('0.4752')
    assert solution_status(task) == 'editorial'
