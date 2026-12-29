"""Offline Chromium checks for student help, with intercepted API responses."""
import os
import shutil
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, Template
from playwright.sync_api import sync_playwright, expect

from scripts.check_daily_dashboard import ROOT, dashboard


def check(page, source):
    errors, calls = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.set_default_timeout(3500)
    expect.set_options(timeout=3500)
    pending = []
    html = ''
    origin = 'http://formyla.test'

    def serve(route):
        url = urlsplit(route.request.url)
        path = url.path
        if url.hostname != 'formyla.test':
            return route.abort()
        if path == '/':
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        if path.startswith('/static/'):
            asset = (ROOT / path.lstrip('/')).resolve()
            if asset.is_relative_to(ROOT / 'static') and asset.is_file():
                return route.fulfill(path=asset)
            return route.abort()
        if path.endswith('/prepare'):
            return route.fulfill(json=dict(ok=True, cached=True))
        if path.endswith('/explain') or '/api/tutor/' in path:
            calls.append(path)
            if path.endswith('/explain'):
                assert url.query == 'source=' + source
                assert route.request.headers.get('x-csrf-token') == 'local'
                if calls.count(path) == 2:
                    pending.append(route)
                    return
            if calls.count(path) == 1:
                return route.fulfill(status=503, json=dict(error='Сбой', message='Сбой'))
            return route.fulfill(json=dict(ok=True, hint='Попробуй пары', solution='Сложи пары',
                                           answer=0, reply='Составь пары',
                                           explanation=dict(idea='Пары', steps=['Выбери число'], check='Готово')))
        return route.fulfill(json=dict(ok=True))

    page.route('**/*', serve)
    el = page.locator

    def show(body):
        nonlocal html
        html = body
        page.goto(origin)

    about = (ROOT / 'templates/about.html').read_text()
    css = about[about.index('<style>'):about.index('</style>')+8]
    hero = about[about.index('<section class="hero">'):].split('</section>')[0]
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    show(css + '<div class="about2">' + env.from_string(hero).render(
        current_user=dict(is_authenticated=False), url_for=lambda _, filename: '/static/' + filename
    ) + '</section></div>')
    el('.hero__try').click()
    assert page.url.endswith('#warmup')
    el('.warmup__hint summary').click()
    expect(el('.warmup__hint p')).to_be_visible()
    expect(el('.warmup__solution p')).to_be_hidden()
    for key in '212325414547':
        el('[data-digit="' + key + '"]').click()
    expect(el('.warmup__message')).to_contain_text('Все 6')
    el('.warmup__reset').click()
    expect(el('.warmup__found')).to_be_hidden()
    el('.warmup__explain summary').press('Enter')
    expect(el('.warmup__explain p').first).to_be_visible()
    expect(el('.warmup__next')).to_be_visible()
    assert el('#warmup').evaluate('el => el.scrollWidth <= el.clientWidth')
    print('warmup ok')
    show(dashboard(source).replace('"id": 5,', '"id": 5, "practice_hint": "Сложи попарно",'))
    el('#dt-next').click()
    el('#dt-practice-hint summary').click()
    expect(el('#dt-practice-hint p')).to_be_visible()
    expect(el('#dt-reveal')).to_have_count(0)
    el('#dt-modal-close').click()
    el('.dt-card').last.click()
    el('#dt-practice-hint summary').press('Enter')
    expect(el('#dt-practice-hint p')).to_have_text('Сложи попарно')
    show(dashboard(source, complete=True).replace('"user_answer": "5"', '"solution": "Пример", "user_answer": "5"'))
    el('.dt-card').first.click()
    el('#dt-reveal summary').click()
    el('.dt-explain').click()
    expect(el('.dt-explanation')).to_contain_text('Сбой')
    el('.dt-explain').click()
    expect(el('.dt-explain')).to_be_disabled()
    page.wait_for_function("document.querySelector('.dt-explanation').getAttribute('aria-busy') === 'true'")
    assert pending
    pending.pop().fulfill(json=dict(explanation=dict(steps=[])))
    expect(el('.dt-explanation')).to_contain_text('неполный')
    el('.dt-explain').click()
    expect(el('.dt-explanation')).to_contain_text('Выбери число')
    el('.dt-explain').click()
    expect(el('.dt-explanation')).to_be_hidden()
    el('.dt-explain').click()
    expect(el('.dt-explanation')).to_be_visible()
    assert len(calls) == 3
    print('daily ok')
    detail = (ROOT / 'templates/problem_detail.html').read_text()
    buttons = detail[detail.index('<div class="ai-tutor-section"'):].split('{% else %}')[0]
    js = detail[detail.index('function protectAndRenderMarkdown'):].split('</script>')[0]
    show(Template(buttons).render(problem=dict(id=123)) + '<script>' + js + '</script>')
    for kind, expected in [('hint', 'Попробуй пары'), ('solution', 'Сложи пары')]:
        btn = el('#' + kind + '-btn-123')
        panel = el('#ai-' + kind + '-123')
        btn.click()
        expect(panel).to_contain_text('Сбой')
        expect(btn).to_be_enabled()
        btn.click()
        expect(panel).to_contain_text(expected)
        btn.click()
        expect(panel).to_have_class('reveal-content hidden')
        btn.click()
        assert calls.count('/api/tutor/' + kind + '/123') == 2
    print('detail ok')
    catalog = (ROOT / 'templates/olymp_catalog/task.html').read_text()
    tutor = catalog[catalog.index('<aside class="oc-tutor"'):].split('</aside>')[0] + '</aside>'
    show(Template(tutor).render(slug='test', t=dict(uid='demo'), url_for=lambda _: '/') +
         '<script src="/static/olymp_catalog.js"></script>')
    el('#oc-input').fill('Мой черновик')
    el('[data-quick]').first.click()
    el('.oc-msg.err button').click()
    expect(el('#oc-msgs')).to_contain_text('Составь пары')
    expect(el('#oc-input')).to_have_value('Мой черновик')
    assert not errors, errors
    print('catalog ok')


if __name__ == '__main__':
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('CHROMIUM') or shutil.which('chromium'))
        for width, source in [(320, 'set'), (360, 'bank'), (768, 'bank'), (1280, 'set')]:
            page = browser.new_page(viewport=dict(width=width, height=820))
            check(page, source)
            page.close()
        browser.close()
