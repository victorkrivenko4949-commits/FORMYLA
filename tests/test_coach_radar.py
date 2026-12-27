"""The progress page must initialize its shared mastery canvas only once."""
import json

from flask import render_template
from flask_login import login_user


def test_coach_loads_one_mastery_radar(app, test_user):
    with app.test_request_context('/prep/coach'):
        login_user(test_user)
        html = render_template(
            'prep/coach.html',
            user=test_user,
            mastery_list_json=json.dumps([{'name': 'Алгебра', 'value': 2}]),
        )
    assert html.count('id="masteryRadar"') == 1
    assert html.count('/js/mastery_radar.js') == 1
