"""Landing pages and the optional olympiad suggestion in onboarding."""

import pytest
from flask import session
from flask_login import login_user

from services.olympiad_landing import LANDING_FOCUS_SESSION_KEY, olympiad_landing


@pytest.mark.parametrize(('slug', 'classes'), [
    ('euler', '8 класс'),
    ('formula-unity', '5–11 классы'),
    ('kurchatov', '6–11 классы'),
    ('lomonosov', '5–11 классы'),
    ('matprazdnik', '6–7 классы'),
    ('mmo', '7–11 классы'),
    ('phystech', '9–11 классы'),
    ('spbgu', '6–11 классы'),
    ('vsosh', '5–11 классы'),
    ('vysshaya-proba', '8–11 классы'),
    ('rosatom', '7–11 классы'),
])
def test_landing_advertises_supported_classes(slug, classes):
    assert olympiad_landing(slug)['grades'] == classes


@pytest.mark.parametrize('slug', ['', 'phystech', 'pvg', 'https://example.test'])
def test_public_landing_only_remembers_supported_slugs(slug):
    import app as site

    with site.app.test_request_context('/olympiad-start', query_string={'olympiad': slug}):
        html = site.olympiad_start()
        if slug == 'phystech':
            assert 'Подготовка к олимпиаде «Физтех»' in html
            assert '9–11 классы' in html
            assert 'href="/login">Войти и начать подготовку' in html
            assert session[LANDING_FOCUS_SESSION_KEY] == 'phystech'
        else:
            assert '<h1>С чего начать' in html
            assert LANDING_FOCUS_SESSION_KEY not in session


def test_landing_preserves_logged_in_students_focus(monkeypatch):
    import app as site
    from models import User
    from services import daily_olympiad

    monkeypatch.setattr(site, '_user_needs_intake', lambda: False)
    monkeypatch.setattr(daily_olympiad, 'user_olympiad',
                        lambda uid: {'slug': 'kurchatov', 'name': 'Курчатов', 'grade': 9})
    with site.app.test_request_context('/olympiad-start?olympiad=phystech'):
        login_user(User(id=42424, role='student', nickname='landing-test'))
        html = site.olympiad_start()
        assert 'Курчатов · 9 класс' in html
        assert 'href="/daily_tasks/">Открыть задачи дня' in html
        assert LANDING_FOCUS_SESSION_KEY not in session


@pytest.mark.parametrize(('grade', 'selected', 'suggested'), [
    (9, None, 'phystech'),
    (8, None, None),
    (9, 'kurchatov', None),
])
def test_intake_passes_compatible_suggestion_separately_from_saved_focus(
        app, client, test_user, monkeypatch, grade, selected, suggested):
    from models import db, OlympiadPrep
    from routes.intake import intake_bp
    from services import daily_olympiad, intake_service

    app.register_blueprint(intake_bp)
    db.session.add_all([
        OlympiadPrep(slug='phystech', name='Физтех', short_name='Физтех'),
        OlympiadPrep(slug='kurchatov', name='Курчатов', short_name='Курчатов'),
    ])
    db.session.commit()
    monkeypatch.setattr(daily_olympiad, 'user_cycle_grade', lambda uid: grade)
    monkeypatch.setattr(daily_olympiad, 'user_olympiad',
                        lambda uid: {'slug': selected} if selected else None)
    monkeypatch.setattr(intake_service, 'start',
                        lambda uid: {'done': True, 'result': {'class_level': grade}})
    with client.session_transaction() as state:
        state['_user_id'] = str(test_user.id)
        state[LANDING_FOCUS_SESSION_KEY] = 'phystech'
    response = client.post('/intake/start', json={})
    assert response.status_code == 200
    picker = response.get_json()['result']['daily_focus_picker']
    assert picker['selected'] == selected
    assert picker.get('suggested') == suggested
