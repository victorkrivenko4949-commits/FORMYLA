"""Complete practice papers with verified sources and preserved attempts."""
from pathlib import Path
import json

import pytest

from services import daily_archive, daily_olympiad as daily, real_probnik as papers
from services.reviewed_papers import REVIEWED_PAPERS


FINAL = "Заключительный этап"
FIRST = [
    ("matprazdnik", 7, 2012, FINAL, 6, None),
    ("vsosh", 9, 2024, "Муниципальный этап", 8, "real-vsosh-2024-municipaljjc58v-g9"),
    ("spbgu", 8, 2024, FINAL, 6, "real-spbgu-2024-finalpg9zo8-g8"),
    ("mmo", 10, 2025, FINAL, 6, "real-mmo-2025-finalpg9rub-g10"),
    ("matprazdnik", 6, 2011, FINAL, 6, "real-matprazdnik-2011-finalpg98il-g6"),
    ("formula-unity", 9, 2024, "Отборочный этап", 7, "real-formula-unity-2024-qual9x7lty-g9"),
    ("mmo", 9, 2025, FINAL, 6, "real-mmo-2025-finalpg9xzx-g9"),
    ("vsosh", 10, 2024, "Школьный этап", 8, "real-vsosh-2024-school9wginb-g10"),
    ("spbgu", 9, 2024, FINAL, 6, "real-spbgu-2024-finalpg921e-g9"),
    ("vysshaya-proba", 11, 2014, FINAL, 6, None),
]


def test_all_supported_olympiads_have_a_complete_paper_in_at_least_one_class():
    base = Path(__file__).resolve().parents[2] / "data"
    names = set(json.loads((base / "daily_archive_links.json").read_bytes()))
    assert len(names) == 11
    for slug in names:
        assert any(daily.profile_for(slug, g) and daily.practice_options(slug, g)
                   for g in range(5, 12)), slug


def test_available_papers_have_sources_and_rosatom_references_keep_their_document():
    from urllib.parse import urlsplit

    from services.olymp_solution_origin import source_link

    base = Path(__file__).resolve().parents[2] / "data"
    documents = set()
    for slug in json.loads((base / "daily_archive_links.json").read_bytes()):
        for grade in range(5, 12):
            for entry in daily.practice_variants(slug, grade):
                for task in entry["variant"]["tasks"]:
                    url = source_link(task)
                    assert url, (entry["code"], task["num"])
                    legacy = task.get("source") or ""
                    if not legacy.startswith("olimpiada.ru/activity/411#411__"):
                        continue
                    assert slug == "rosatom"
                    if task.get("statement_source_url"):
                        # Публикация условия сама по себе не подтверждает решение.
                        assert task["uid"] not in daily._reviewed_by_uid(slug, grade)
                    _, season, filename = legacy.split("__")
                    document = filename.removesuffix(".pdf") + ".pdf"
                    assert urlsplit(url).path == f"/upload/files/tasks/411/{season}/{document}"
                    assert f"-{grade}-" in document
                    documents.add(document)
    assert len(documents) >= 32


@pytest.mark.parametrize("slug,grade,year,rnd,count,prior", FIRST)
def test_complete_paper_requires_exact_review_and_keeps_old_attempts(
        auth_client, test_user, monkeypatch, slug, grade, year, rnd, count, prior):
    from models import db
    from models_olympiad import Probnik, StageAttempt

    meta = REVIEWED_PAPERS[slug, year, rnd, grade]
    code = meta["code"]
    assert meta["size"] == count
    entry, = [v for v in daily.practice_variants(slug, grade) if v["code"] == code]
    tasks = entry["variant"]["tasks"]
    assert entry["count"] == len(tasks) == count
    assert {t["num"] for t in tasks} == {str(n) for n in range(1, count+1)}
    assert all(int(t["grade"]) == grade and daily_archive._review(t)["source"] for t in tasks)
    assert not papers.usable_variant(slug, year, rnd, grade, tasks[:-1])
    modified = [dict(tasks[0], solution="Повреждено"), *tasks[1:]]
    assert not papers.usable_variant(slug, year, rnd, grade, modified)
    assert not papers.usable_variant(slug, year, rnd, grade + 1, tasks)
    assert not papers.usable_variant(slug, year + 1, rnd, grade, tasks)
    assert not papers.usable_variant(slug, year, "Другой этап", grade, tasks)
    wrong = dict(entry["variant"], grade=grade + 1)
    assert papers.ensure_real_probnik(papers._variant_code(slug, wrong), wrong, slug) is None
    if prior:
        assert papers._code_key(code) == papers._code_key(prior)
        # Найденные последние номера тура не меняют задачи ранее выданной работы.
        assert papers._prior_variants()[prior]["tasks"].items() <= {t["num"]: t["uid"] for t in tasks}.items()
        assert papers.ensure_real_probnik(prior, entry["variant"], slug) is None
        old = Probnik(code=prior, competition="Архив", title="Сохранённая работа",
                      type="stage", number=91, grade=grade, season_year=year)
        db.session.add(old)
        db.session.flush()
        attempt = StageAttempt(user_id=test_user.id, probnik_id=old.id, result="prize")
        db.session.add(attempt)
        db.session.commit()
    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    focus = dict(grade=grade, slug=slug)
    monkeypatch.setattr(daily, "user_olympiad", lambda uid: focus)
    with auth_client.session_transaction() as state:
        state["_csrf_token"] = "mock-token"
    url = "/daily_tasks/focus/variant"
    form = dict(code=code, csrf_token="mock-token")
    focus["grade"] = 6 if grade != 6 else 7
    assert auth_client.post(url, data=form).status_code == 400
    focus["grade"] = grade
    response = auth_client.post(url, data=form)
    assert response.status_code == 303 and response.location.endswith(code)
    assert auth_client.get(response.location).status_code == 200
    current = Probnik.query.filter_by(code=code).one()
    assert len(current.tasks) == count
    assert {t.condition_md for t in current.tasks} == {t["text"].strip() for t in tasks}
    assert current.max_score == 7*count
    if prior:
        assert current.id != old.id and old.title == "Сохранённая работа"
        assert attempt.probnik_id == old.id and attempt.result == "prize"
        assert papers.ensure_real_probnik(prior, entry["variant"], slug)["title"] == old.title
