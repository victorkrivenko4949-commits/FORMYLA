"""The orientation page must not start a lesson on the student's behalf."""
import re
from urllib.parse import urlsplit

import pytest
from flask import render_template
from flask_login import login_user


@pytest.mark.parametrize("role,needs_intake,chosen,first,step", [
    (None, False, False, "/about#warmup", 1),
    ("student", True, False, "/intake/", 1),
    ("student", False, False, "/daily_tasks/", 3),
    ("student", False, True, "/daily_tasks/", 3),
    ("teacher", False, False, "/about#warmup", 1),
])
def test_student_guide_next_action(monkeypatch, role, needs_intake, chosen, first, step):
    import app as site
    from models import User
    from services import daily_olympiad

    seen = []

    def focus(uid):
        seen.append(uid)
        return {"name": "Курчатов", "grade": 9} if chosen else None

    monkeypatch.setitem(site.app.config, "TESTING", True)
    monkeypatch.setattr(site, "_user_needs_intake", lambda: needs_intake)
    monkeypatch.setattr(daily_olympiad, "user_olympiad", focus)
    with site.app.test_request_context("/olympiad-start"):
        if role:
            login_user(User(id=42424, role=role, nickname="guide-test"))
        guide = site.olympiad_start().split('<div class="start-guide">', 1)[1]
        guide = guide.split("</script>", 1)[0]
        assert seen == ([42424] if role == "student" and not needs_intake else [])
        assert 'window.location' not in guide and "location.href" not in guide
        assert guide.count('name="lesson-guide" open') == 1
        opened = guide.split('name="lesson-guide" open', 1)[1].split('</summary>', 1)[0]
        assert f'class="sg-num">{step}</span>' in opened
        links = re.findall(r'href="([^"]+)"', guide)
        assert links[0] == first
        assert ("Курчатов · 9 класс" in guide) == chosen
        assert ("/daily_tasks/#dt-practice-papers" in links) == chosen
        if role != "student" or needs_intake:
            assert not any(url.startswith(("/curator", "/daily_tasks/", "/prep/")) for url in links)
        adapter = site.app.url_map.bind("formyla.invalid")
        for url in links:
            adapter.match(urlsplit(url).path, method="GET")


@pytest.mark.parametrize("needs_intake", [True, False])
def test_return_from_signup_has_one_current_action(monkeypatch, needs_intake):
    from app import app
    from models import User

    monkeypatch.setitem(app.config, "TESTING", True)
    with app.test_request_context("/about?onboarding=1"):
        login_user(User(id=42424, role="student", nickname="guide-test"))
        html = render_template("about.html", need_intake=needs_intake)
        hero = html.split('<div class="about2"', 1)[1].split('id="how"', 1)[0]
        assert hero.count("Выбрать класс") == int(needs_intake)
        assert hero.count("Открыть задачи дня") == int(not needs_intake)
        assert '/olympiad-start' in hero
