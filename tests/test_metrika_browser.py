"""Use the real template and an offline recorder, never the production counter."""
import os
from pathlib import Path

import pytest
from flask import Flask, render_template


ROOT = Path(__file__).resolve().parents[1]


def _render(path='/intake/', counter='1234567', pending=None):
    app = Flask(__name__, template_folder=str(ROOT / 'templates'))
    app.config['YANDEX_METRIKA_ID'] = counter
    with app.test_request_context(path):
        opts = {'take_metrika_goals': pending} if pending is not None else {}
        return render_template('partials/metrika.html', **opts)


@pytest.mark.parametrize('path', ['/admin/stats/', '/login', '/verify_code', '/auth/yandex/login', '/yandex_receiver'])
def test_private_pages_never_claim_goals(path):
    assert not _render(path, pending=lambda: pytest.fail('goal consumed')).strip()


def test_disabled_and_configured_counters():
    assert not _render(counter='').strip()
    assert not _render(counter='bad value').strip()
    assert 'const signup = false' in _render()
    assert 'const signup = true' in _render(pending=lambda: ['signup'])


def test_offline_metrika_delivery():
    pw = pytest.importorskip('playwright.sync_api')
    with pw.sync_playwright() as driver:
        exe = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or driver.chromium.executable_path
        if not Path(exe).is_file():
            pytest.skip('no local chromium')
        browser = driver.chromium.launch(executable_path=exe)
        try:
            page = browser.new_page()
            page.route('**/*', lambda route: route.abort())
            page.set_content('<html><head>' + _render(pending=lambda: ['signup']) + '</head></html>')
            assert page.evaluate('() => ym.a[0][2].webvisor') is False
            page.evaluate("""() => {
                const deliver = window.formylaFirstSolve;
                const good = {is_correct: true, metrika_goals:['first_task_solved', 'unknown'],
                              user_answer:'never send', email:'private@example.test'};
                deliver(null);
                deliver({is_correct: true});
                for (const bad of [{already_answered:true}, {is_correct:false},
                                   {status:'error'}, {retryable:true}, {success:false}]) {
                    deliver({...good, ...bad});
                }
                if (ym.a.length !== 2) throw Error('spurious goal');
                deliver(good);
                deliver(good);
            }""")
            goals = page.evaluate('() => ym.a.slice(1).map(a => Array.from(a))')
            assert goals == [[1234567, 'reachGoal', 'signup'],
                             [1234567, 'reachGoal', 'first_task_solved']]
            page.set_content('<html><head><script>window.ym = () => { throw Error("blocked"); };</script>'
                             + _render() + '</head></html>')
            page.evaluate("() => formylaFirstSolve({is_correct:true, metrika_goals:['first_task_solved']})")
        finally:
            browser.close()
