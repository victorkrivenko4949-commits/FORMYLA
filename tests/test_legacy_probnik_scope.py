from datetime import datetime

import pytest

import app as legacy
from models import db
from models_olympiad import OlympiadTask, Probnik, StageAttempt, TaskAttempt
from routes import olympiad


def test_legacy_selector_hides_retired_competitions_but_solutions_survive(monkeypatch):
    combos = [
        {'id': 1, 'olympiad': 'pvg', 'year': 2024, 'round': 'final', 'grade': '7'},
        {'id': 2, 'olympiad': 'turgor', 'year': 2024, 'round': 'final', 'grade': '7'},
        {'id': 3, 'olympiad': 'mmo', 'year': 2024, 'round': 'final', 'grade': '7'},
    ]
    monkeypatch.setattr(legacy, 'COMBOS', combos)
    monkeypatch.setattr(legacy, 'OLYMPIADS_INFO', [{'slug': row['olympiad']} for row in combos])
    monkeypatch.setattr(legacy, 'render_template', lambda template, **kwargs: kwargs)

    with legacy.app.test_request_context('/olympiads/probniks'):
        context = legacy.olympiads_probniks()
        assert list(context['olympiad_data']) == ['mmo']
        assert context['olympiads'] == [{'slug': 'mmo'}]
    with legacy.app.test_request_context('/olympiads/solution/2'):
        context = legacy.olympiad_solution.__wrapped__(2)
        assert context['combo']['id'] == 2
        assert context['olympiad']['slug'] == 'turgor'


@pytest.mark.parametrize('slug', ['pvg', 'turgor', 'pokori-vorobievy-gory', 'turnir-gorodov'])
def test_legacy_open_rejects_retired_direct_post(slug):
    from werkzeug.exceptions import NotFound

    with legacy.app.test_request_context('/olympiads/open', method='POST', data={'olympiad': slug}):
        with pytest.raises(NotFound):
            legacy.olympiad_open.__wrapped__()


@pytest.fixture(params=[('pvg', 'Покори Воробьёвы горы!'), ('turgor', 'Архив')])
def retired_probnik(app, monkeypatch, request):
    slug, competition = request.param
    probnik = Probnik(
        code=f'real-{slug}-2024-final-g7', competition=competition,
        title='Архивный пробник', type='stage', number=1, grade=7, season_year=2024,
    )
    task = OlympiadTask(number='1', method_primary='A1', condition_md='1 + 1',
                        idea_md='', solution_md='2', answer='2')
    probnik.tasks.append(task)
    db.session.add(probnik)
    db.session.commit()
    monkeypatch.setattr(olympiad, 'render_template',
                        lambda template, **ctx: f"{template}:{ctx.get('can_save_attempt', '')}")
    monkeypatch.setattr(olympiad, 'get_figures_for_probnik_task', lambda p, t: {})
    return probnik, task


def test_retired_urls_do_not_start_new_work(auth_client, retired_probnik):
    probnik, task = retired_probnik
    base = f'/olympiads/probnik/{probnik.code}'
    task_url = f'/olympiads/task/{task.id}'

    assert auth_client.get(base).status_code == 404
    assert auth_client.post(f'{base}/start').status_code == 404
    assert auth_client.get(task_url).status_code == 404
    assert auth_client.post(f'{task_url}/attempt', json={'status': 'viewed'}).status_code == 404
    assert auth_client.post(f'{task_url}/submit', json={'answer': '2'}).status_code == 404
    assert StageAttempt.query.filter_by(probnik_id=probnik.id).count() == 0
    assert TaskAttempt.query.filter_by(task_id=task.id).count() == 0


def test_retired_start_resumes_and_preserves_history(auth_client, test_user, retired_probnik):
    probnik, task = retired_probnik
    base = f'/olympiads/probnik/{probnik.code}'
    task_url = f'/olympiads/task/{task.id}'
    stage = StageAttempt(user_id=test_user.id, probnik_id=probnik.id, started_at=datetime.utcnow())
    db.session.add(stage)
    db.session.commit()

    response = auth_client.post(f'{base}/start')
    assert response.status_code == 302 and response.location.endswith('/active')
    assert auth_client.get(f'{base}/active').status_code == 200
    assert StageAttempt.query.filter_by(probnik_id=probnik.id).count() == 1
    assert stage.result is None
    assert auth_client.post(f'{task_url}/attempt', json={'status': 'viewed'}).status_code == 200

    response = auth_client.post(f'{base}/submit', json={'attempt_id': stage.id, 'scores': {'1': 2}})
    assert response.status_code == 200
    assert auth_client.get(f'{base}/submit?attempt_id={stage.id}').status_code == 200
    assert auth_client.post(f'{base}/start').status_code == 404
    assert auth_client.post(f'{task_url}/submit', json={'answer': '2'}).status_code == 200
    assert TaskAttempt.query.filter_by(task_id=task.id).one().status == 'solved'


def test_archive_selector_includes_only_available_collections():
    # The shared fixture installs blueprints only. This route lives on the main app.
    with legacy.app.test_request_context("/olympiads/probniks"):
        assert legacy.app.url_map.bind("localhost").match("/olympiads/probniks")[0] == "olympiads_probniks"
        html = legacy.olympiads_probniks()
    for name in ("Турнир городов", "Покори Вороб", '"pvg"', '"turgor"'):
        assert name not in html
    assert "выбери олимпиаду в задачах дня" in html
    assert "полный пробник как на настоящей олимпиаде" not in html
    for slug, title in (("mos", "Московская математическая олимпиада"),
                        ("math_holiday", "Математический праздник · основная подборка"),
                        ("matprazdnik", "Математический праздник · дополнительная подборка")):
        if legacy.get_olympiad_by_slug(slug):
            assert f'<option value="{slug}">{title}</option>' in html
