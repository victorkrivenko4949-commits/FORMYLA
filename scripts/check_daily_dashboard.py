"""Offline dashboard smoke test. Run with python -m scripts.check_daily_dashboard.

Requires Playwright and local Chromium/Chrome. No Flask server, account, model
or network access. The first request returns after another task is opened.
"""
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
SNAIL = ("/static/olymp_figures/FINAL_FIGURES/"
         "197c8f65c681a162591f55cf447eff36dc0c494b180235065ba3bce56baf04da_statement.png")
PROOF = ("/static/olymp_figures/figures_all/"
         "cd44a108088a45e9b34b3c8609a2c292e014e26fd9426902e04326093408168a_editorial.svg")
BASE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>*{box-sizing:border-box}body{margin:0;font:16px sans-serif}
:root{--surface:white;--text:black;--accent:blue;--border:gray}</style>
{% block extra_css %}{% endblock %}
<body{% if data is defined %} class="page-daily-tasks"{% endif %}>
<main class="main">{% block content %}{% endblock %}</main>
{% include 'partials/olympiad_statement_fallback.html' %}
{% block extra_js %}{% endblock %}
<script defer src="/static/js/dt_solution_guard.js"></script>
<script defer src="/static/js/dt_solution_minlen.js"></script>"""


def dashboard(source, role="student", status="ready", complete=False):
    loader = ChoiceLoader([
        DictLoader({"base.html": BASE, "partials/math_keyboard.html": ""}),
        FileSystemLoader(str(ROOT / "templates")),
    ])
    env = Environment(autoescape=True, loader=loader)
    items = [
        dict(id=i, difficulty_level=2, text=f"Сегодня {i}", topic="Тема", task_text=f"Сегодня {i}",
             user_answer="5" if complete else None, is_answered=complete,
             is_correct=True if complete else None)
        for i in [3, 5]
    ]
    old = dict(id=3, difficulty_level=2, task_text="Вчера", topic="Вчера", days_left=1,
               task_source="bank" if source == "set" else "set")
    data = dict(
        date="2026-12-17", status=status, items=items,
        daily_set_id=9 if source == "set" else None,
        progress=dict(completed=2 if complete else 0, total=2),
        debt=dict(total=1, by_date=[dict(date="2026-12-16", tasks=[old])]),
    )
    if source == "bank":
        data["target_date"] = data.pop("date")
    data['daily_context'] = {'name': 'Курчатов'}
    if status == "blocked":
        data.update(blocked_theme_title="Неравенства", message="Пройди тест по теме дня.")
    extra = {}
    if role == 'student' and status in {'ready', 'partial'}:
        extra = dict(
            focus_choices=[dict(slug="kurchatov", name="Курчатов")],
            practice_variants=[dict(year=str(2025 - i // 2), code=f"sample-{i}", count=5,
                                    label=f"Тур {i}", images=0) for i in range(12)],
            archive_example=dict(
                practice_id=5, skill="Отражение относительно прямой",
                title='Углы', label='2024 · Финал', number='5', code='test-code',
                text='Текст из архива', image='/static/olymp_figures/v6/' + 'a' * 24 + '.png',
            ),
            focus_csrf='local', focus_grade=9, archive_ticket='example',
        )
        if complete:
            extra['archive_example'].update(image=None, diagram=SNAIL)
    return env.get_template("daily_tasks/daily_tasks_dashboard.html").render(
        data=data, current_user=dict(id=14, role=role),
        url_for=lambda endpoint, filename=None: "/static/" + filename if filename else (
            "/daily_tasks/focus/review" if endpoint.endswith("review_focus_exercise")
            else "/daily_tasks/focus/variant"
        ),
        **extra,
    )


def exercise(page, width, source):
    page.set_default_timeout(30000)
    expect.set_options(timeout=30000)
    errors, requests, pending, reviews = [], [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    html = dashboard(source)
    origin = "http://formyla.test"
    other = "bank" if source == "set" else "set"

    def intercept(route):
        req = route.request
        url = urlsplit(req.url)
        path = url.path
        if url.hostname != "formyla.test":
            return route.abort()
        if path == "/daily_tasks/":
            return route.fulfill(content_type="text/html", body=html)
        if path in (SNAIL, PROOF) and source == "bank":
            return route.fulfill(status=404, body="Unavailable")
        if path.startswith("/static/olymp_figures/v6/"):
            if source == "bank":
                return route.fulfill(status=404, body="Unavailable")
            return route.fulfill(path=next((ROOT / "static/olymp_figures/v6").glob("*.png")))
        if path.startswith("/static/"):
            asset = (ROOT / path[1:]).resolve()
            if asset.is_relative_to(ROOT / "static") and asset.is_file():
                return route.fulfill(path=asset)
        if path == "/daily_tasks/focus/review":
            reviews.append(req.post_data)
            if len(reviews) == 1:
                return route.fulfill(status=503, json={"error": "offline"})
            return route.fulfill(json=dict(origin="Редакционный разбор", answer="7", figures=[PROOF],
                                           solution="Разбор прошлой задачи", source="https://tasks.olimpiada.ru/"))
        if path.endswith("/submit_ai"):
            requests.append((path, url.query, req.post_data_json["user_answer"]))
            if len(requests) == 1:
                pending.append(route)
                return
            if len(requests) == 2:
                return route.fulfill(status=503, json=dict(status="error", retryable=True, message="Повтори"))
            return route.fulfill(json=dict(status="success", is_correct=True, solution="Подробности"))
        return route.fulfill(json={})

    page.add_init_script("window.dailyEvents=[];window.track=(event,...props)=>dailyEvents.push([event,...props])")
    page.route("**/*", intercept)
    page.goto(origin + "/daily_tasks/")
    el = page.locator
    nxt = el("#dt-next")
    summary = el("#dt-progress-summary")
    answer = el("#dt-answer-input")
    solution = el("#dt-solution-input")
    submit = el("#dt-submit-btn")
    close = el("#dt-modal-close")
    statement = el("#dt-modal-statement")
    archive = el("#dt-archive-example")
    expect(archive).to_be_hidden()
    expect(el("#dt-today-brief")).to_have_text("Тема · Тема")
    expect(el(".dt-ready-title")).to_have_text("Твои задачи на 17.12.2026")
    expect(nxt).to_have_text("Решить первую задачу")
    # Same task, same browser storage, three page loads and two different students.
    nxt.click()
    answer.fill("4")
    solution.fill("Черновик первого ученика")
    close.click()
    key = f"dt_draft_14_{source}_3"
    assert page.evaluate("key => !!localStorage.getItem(key)", key)
    html = html.replace('data-student="14"', 'data-student="28"')
    page.reload()
    nxt.click()
    expect(answer).to_be_empty()
    expect(solution).to_be_empty()
    close.click()
    html = dashboard(source)
    page.reload()
    nxt.click()
    expect(answer).to_have_value("4")
    expect(solution).to_have_value("Черновик первого ученика")
    close.click()
    page.evaluate("key => {const old = JSON.parse(localStorage.getItem(key)); old.savedAt = 1; "
                  "localStorage.setItem(key, JSON.stringify(old))}", key)
    page.reload()
    expect(nxt).to_have_text("Решить первую задачу")
    assert nxt.bounding_box()["y"] < 360
    assert nxt.bounding_box()["x"] + nxt.bounding_box()["width"] <= width + 1
    nxt.click()
    expect(statement).to_contain_text("Сегодня 3")
    expect(answer).to_be_empty()
    expect(solution).to_be_empty()
    answer.fill("4")
    solution.fill("Коротко")
    submit.click()
    expect(el("#dt-minlen-hint")).to_be_visible()
    assert not requests
    solution.fill("Полное обоснование 1")
    expect(el("#dt-minlen-hint")).to_have_count(0)
    assert page.evaluate("""() => new Promise(resolve => {
        let changes = 0;
        const node = document.querySelector('#dt-minlen-counter');
        const observer = new MutationObserver(() => ++changes);
        observer.observe(node, {childList:true});
        requestAnimationFrame(() => requestAnimationFrame(() =>
            requestAnimationFrame(() => {observer.disconnect(); resolve(changes);})));
    })""") == 0
    with page.expect_request("**/submit_ai?source=*"):
        submit.click()
    expect(submit).to_be_disabled()
    close.click()
    el("#dt-debt-toggle").click()
    el(".dt-debt-item-open").click()
    expect(statement).to_contain_text("Вчера")
    expect(answer).to_be_empty()
    assert not page.evaluate("Object.keys(localStorage).some(k => k.startsWith('dt_guard_v1:'))")
    answer.fill("9")
    solution.fill("Полное обоснование 2")
    pending.pop().fulfill(json=dict(status="success", is_correct=False,
                                    correct_answer="5", solution="Пояснение",
                                       figure_url="/static/daily_figures/f2_12468_9.svg" if source == "set" else None,
                                       solution_figures=["/static/olymp_figures/explanation.png"] if source == "bank" else []))
    expect(summary).to_have_text("1/2")
    expect(answer).to_have_value("9")
    expect(solution).to_have_value("Полное обоснование 2")
    expect(submit).to_be_enabled()
    submit.click()
    expect(submit).to_have_text("Проверить ещё раз")
    expect(el("#dt-modal-result")).to_have_text("Повтори")
    expect(answer).to_have_value("9")
    expect(solution).to_have_value("Полное обоснование 2")
    submit.click()
    expect(submit).to_have_text("Ответ уже отправлен")
    expect(summary).to_have_text("1/2")
    close.click()
    expect(archive).to_be_hidden()
    expect(nxt).to_have_text("Продолжить с задачи №2")
    if width == 1280:
        el(".dt-card").first.press("Enter")
    else:
        el(".dt-card").first.click()
    expect(solution).to_be_disabled()
    expect(solution).to_be_hidden()
    expect(el("#dt-modal-result")).to_be_visible()
    close.click()
    nxt.click()
    expect(statement).to_contain_text("Сегодня 5")
    expect(solution).to_be_enabled()
    expect(el("#dt-solution-photo")).to_be_enabled()
    answer.fill("5")
    solution.fill("Полное обоснование 3")
    submit.click()
    expect(summary).to_have_text("2/2")
    expect(el("#dt-correct-count")).to_contain_text("Верно 1")
    close.click()
    expect(archive).to_be_visible()
    archive.locator("summary").first.click()
    expect(archive.locator("a").first).to_have_attribute("target", "_blank")
    expect(archive.locator('input[name="code"]')).to_have_value('test-code')
    scan = archive.locator("img[data-olympiad-scan]")
    transcript = archive.locator("details[data-olympiad-transcript]")
    if source == "bank":
        expect(scan).to_be_hidden()
        expect(archive.locator("a").first).to_contain_text("Снимок не загрузился")
        expect(transcript).to_have_js_property("open", True)
    else:
        expect(scan).to_be_visible()
        assert scan.evaluate("img => img.complete && img.naturalWidth > 0")
        expect(transcript).to_have_js_property("open", False)
        transcript.locator("summary").click()
    expect(transcript.locator(".dt-archive-text")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(archive).to_contain_text("Текст из архива")
    expect(archive).to_contain_text("Отражение относительно прямой")
    assert reviews == []
    el("#dt-archive-notes").fill("Личный черновик")
    el("#dt-archive-compare").click()
    expect(el("#dt-archive-notice")).to_contain_text("не загрузился")
    expect(el("#dt-archive-notes")).to_have_value("Личный черновик")
    el("#dt-archive-compare").click()
    expect(el("#dt-archive-review")).to_contain_text("Разбор прошлой задачи")
    expect(el("#dt-archive-notes")).to_have_value("Личный черновик")
    assert reviews == ["csrf_token=local&ticket=example"] * 2
    def check_figure(link, path):
        expect(link).to_have_attribute("href", path)
        expect(link).to_have_attribute("target", "_blank")
        if source == "bank":
            expect(link).to_contain_text("Рисунок не загрузился")
        else:
            image = link.locator("img")
            expect(image).to_be_visible()
            assert image.evaluate("img => img.complete && img.naturalWidth > 0")
            assert image.bounding_box()["width"] <= width

    check_figure(el("#dt-archive-figures a"), PROOF)
    el("#dt-archive-back").click()
    expect(el(".dt-card").last).to_be_focused()
    year = el("#dt-paper-year")
    year.locator("xpath=ancestor::details/summary").click()
    papers = el('.dt-focus select[name="code"]')
    expect(papers.locator("option")).to_have_count(12)
    year.select_option("2023")
    expect(papers.locator("option")).to_have_count(2)
    expect(papers).to_have_value("sample-4")
    papers.select_option("sample-5")
    year.select_option("")
    expect(papers).to_have_value("sample-5")
    expect(papers.locator("option")).to_have_count(12)
    year.locator("xpath=ancestor::details/summary").click()
    assert not page.evaluate("Object.keys(localStorage).some(k => k.startsWith('dt_draft_'))")
    expect(nxt).to_have_text("Разобрать ошибку в задаче №1")
    nxt.click()
    expect(statement).to_contain_text("Сегодня 3")
    expect(answer).to_have_value("4")
    expect(el("#dt-report")).to_have_attribute("href", f"/about?daily_task={source}-3#contact")
    expect(el("#dt-rework")).to_be_editable()
    assert "Пояснение" not in el("#dt-modal-result").inner_text()
    el("#dt-rework").fill("Сверяю вычисление")
    el("#dt-reveal summary").click()
    expect(el("#dt-reveal")).to_contain_text("Пояснение")
    expected = "/static/daily_figures/f2_12468_9.svg" if source == "set" else "/static/olymp_figures/explanation.png"
    expect(el("#dt-reveal img")).to_have_attribute("src", expected)
    expect(el("#dt-reveal")).to_contain_text("Правильный ответ: 5")
    expect(el("#dt-rework")).to_have_value("Сверяю вычисление")
    assert page.evaluate(r"""() => {
      const area = document.createElement("section");
      area.innerHTML = renderRich('<p class="extra"><strong>Оценка</strong> \\(a<b\\)</p>') +
        '<textarea></textarea><p>$$S=42$$</p>';
      const draft = area.querySelector('textarea');
      draft.value = "Сохрани меня";
      renderLatexFallback(area);
      renderLatexFallback(area);
      return area.querySelector('textarea') === draft && draft.value === "Сохрани меня"
        && area.querySelectorAll('.dt-latex-fallback').length === 2
        && area.querySelector('.dt-latex-fallback').textContent === "a<b"
        && area.querySelector('p').attributes.length === 0;
    }""")
    expect(submit).to_be_disabled()
    expect(nxt).to_have_text("К задаче олимпиады")
    el("#dt-result-archive").click()
    expect(archive.locator("summary").first).to_be_focused()
    expect(el("#dt-archive-notes")).to_have_value("Личный черновик")
    el(".dt-card").first.click()
    expect(el("#dt-rework")).to_have_value("Сверяю вычисление")
    close.click()
    assert requests == [
        (f"/daily_tasks/{i}/submit_ai", "source=" + store, value)
        for i, store, value in [(3, source, "4"), (3, other, "9"), (3, other, "9"), (5, source, "5")]
    ], requests
    events = page.evaluate('window.dailyEvents')
    for action in ['next', 'archive', 'review', 'card']:
        shown = ['daily_' + action + '_v1_shown']
        opened = ['daily_' + action + '_v1_open', {'after_view': True}]
        assert events.count(shown) == events.count(opened) == 1, events
        assert events.index(shown) < events.index(opened)
    html = dashboard(source, complete=True)
    page.reload()
    expect(nxt).to_have_text("К задаче олимпиады")
    expect(el("#dt-today-brief")).to_contain_text("На сегодня всё")
    expect(archive).to_be_visible()
    expect(el("#dt-correct-count")).to_contain_text("Верно 2")
    nxt.click()
    expect(archive.locator("summary").first).to_be_focused()
    expect(archive.locator(".dt-archive-text")).to_be_visible()
    expect(archive.locator(".statement-caption")).to_contain_text("300 столбцов и 50 строк")
    check_figure(archive.locator(".dt-archive-figure"), SNAIL)
    # Check the real contact draft in isolation. No contact POST or polling.
    about = (ROOT / "templates/about.html").read_text(encoding="utf-8")
    start = about.index("  const taskRef =")
    script = about[start:about.index("  attachBtn.addEventListener", start)]
    draft = page.evaluate("""({script,source}) => {
      const field = document.createElement('textarea');
      const wrap = document.createElement('div');
      wrap.innerHTML = '<button type="button" data-category="bug"></button>';
      let clicked = 0;
      wrap.onclick = () => clicked++;
      const run = new Function('textEl','location','quickWrap','autoResize',script);
      for (const search of ['?daily_task=set-0','?daily_task=bank-3x','?daily_task=other-2']) {
        run(field, {search,hash:'#contact'},wrap,()=>{});
        if (field.value) throw Error('bad draft');
      }
      run(field, {search:'?daily_task='+source+'-3',hash:'#contact'},wrap,()=>{});
      run(field, {search:'?daily_task=set-5',hash:'#contact'},wrap,()=>{});
      return [field.value.trim(),clicked];
    }""", dict(script=script, source=source))
    assert draft == ["Задача дня (" + ("банк" if source == "bank" else "набор") + " №3).", 1]
    html = dashboard(source)
    page.reload()
    check_recovery(page, width, source)
    html = dashboard(source, status="blocked")
    page.reload()
    expect(el("#dt-blocked-message")).to_contain_text("Неравенства")
    expect(el("#dt-blocked-message")).to_contain_text("Пять задач")
    expect(el("#dt-blocked-message")).to_contain_text("уровень тренировки")
    start = el("#dt-blocked-state a")
    expect(start).to_be_visible()
    box = start.bounding_box()
    assert box["y"] + box["height"] <= 740 and box["x"] >= 0 and box["x"] + box["width"] <= width + 1
    assert not errors, errors
    print(width, source, "OK")


def check_recovery(page, width, source):
    """The verifier may finish after the student leaves the dialog or loses connection."""
    pending = []
    sent = []
    route_pattern = "**/submit_ai?source=*"

    def response(route):
        req = route.request
        sent.append((urlsplit(req.url).query, req.post_data_json))
        if len(sent) in (1, 3):
            pending.append(route)
            return
        if len(sent) == 2:
            # Even HTTP 200 must not turn a missing verdict into a wrong answer.
            return route.fulfill(json={"status": "success"})
        return route.fulfill(status=409, json=dict(status="error", already_answered=True,
            is_correct=True, user_answer="8", solution="Сервер уже сохранил первую попытку."))

    page.route(route_pattern, response)
    el = page.locator
    nxt = el("#dt-next")
    answer = el("#dt-answer-input")
    solution = el("#dt-solution-input")
    submit = el("#dt-submit-btn")
    notice = el("#dt-modal-result")
    status = el(".dt-card-status").first
    completed = el("#dt-progress-summary")
    nxt.click()
    if width <= 1024:
        expect(el("#dt-modal-title")).to_be_focused()
    answer.fill("8")
    solution.fill("Пример собственного решения")
    page.evaluate("""() => {
        const cv = document.createElement('canvas');
        cv.width = cv.height = 40;
        cv.getContext('2d').fillRect(20, 20, 20, 20);
        return new Promise(resolve => cv.toBlob(blob => {
            const input = document.getElementById('dt-solution-photo');
            const dt = new DataTransfer();
            dt.items.add(new File([blob], 'x'.repeat(140) + '.png', {type: 'image/png'}));
            input.files = dt.files;
            input.dispatchEvent(new Event('change', {bubbles: true}));
            resolve();
        }));
    }""")
    remove = el("#dt-photo-remove")
    expect(remove).to_be_visible()
    assert remove.bounding_box()["x"] + remove.bounding_box()["width"] <= width + 1
    assert el(".dt-modal-box").evaluate("box => box.scrollWidth <= box.clientWidth + 1")
    with page.expect_request(route_pattern):
        submit.evaluate("button => { button.click(); button.click(); }")
    expect(submit).to_be_disabled()
    assert len(sent) == 1
    assert page.evaluate("""async payload => {
        const img = new Image();
        img.src = 'data:image/jpeg;base64,' + payload;
        await img.decode();
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0);
        return ctx.getImageData(1,1,1,1).data[0] > 240 && ctx.getImageData(35,35,1,1).data[0] < 15;
    }""", sent[0][1]["solution_images_b64"][0])
    el("#dt-modal-close").click()
    expect(status).to_have_text("На проверке")
    expect(nxt).to_have_text("Продолжить с задачи №2")
    el(".dt-card").first.click()
    expect(submit).to_be_disabled()
    expect(notice).to_contain_text("Можно перейти к другой задаче")
    expect(answer).to_have_value("8")
    el("#dt-modal-close").click()
    nxt.click()
    answer.fill("7")
    pending.pop().abort()
    expect(nxt).to_have_text("Вернуться к задаче №1")
    expect(answer).to_have_value("7")
    expect(notice).to_be_empty()
    el("#dt-modal-close").click()
    nxt.click()
    expect(notice).to_contain_text("выбери его заново")
    expect(submit).to_have_text("Проверить ещё раз")
    expect(solution).to_have_value("Пример собственного решения")
    expect(answer).to_have_value("8")
    submit.click()
    expect(notice).to_contain_text("Результат не получен")
    expect(completed).to_have_text("0/2")
    page.clock.install()
    with page.expect_request(route_pattern):
        submit.click()
    page.clock.fast_forward(91000)
    expect(notice).to_contain_text("Проверка затянулась")
    # Release the intercepted route after the browser cancels the stalled fetch.
    pending.pop().abort()
    expect(submit).to_be_enabled()
    expect(completed).to_have_text("0/2")
    expect(answer).to_have_value("8")
    submit.click()
    expect(completed).to_have_text("1/2")
    expect(notice).to_contain_text("Сервер уже сохранил первую попытку")
    expect(submit).to_be_disabled()
    assert len(sent) == 4 and all(query == "source=" + source for query, _ in sent)
    assert all(body["user_answer"] == "8" for _, body in sent)
    page.unroute(route_pattern, response)


def check_intake(browser, width):
    loader = ChoiceLoader([
        DictLoader({"base.html": BASE.split("<script defer")[0]}),
        FileSystemLoader(str(ROOT / "templates")),
    ])
    page = browser.new_page(viewport={"width": width, "height": 800})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.add_init_script("""
        window.ev = [];
        window.track = (...args) => ev.push(args);
        window.tabState = "hidden";
        Object.defineProperty(document, 'visibilityState', {get: () => window.tabState});
        window.IntersectionObserver = class {
          constructor(fn) { window.reveal = () => fn([{isIntersecting:true, intersectionRatio:1}]); }
          observe() {}
          disconnect() {}
        };
        document.addEventListener("click", e => {
          if (e.target.closest("a")) e.preventDefault();
        }, true);
        document.addEventListener("submit", e => {
          e.preventDefault();
          window.formData = Object.fromEntries(new FormData(e.target));
        }, true);
    """)
    env = Environment(autoescape=True, loader=loader)
    html = env.get_template("intake.html").render(config={})
    picker = dict(grade=9, selected=None, csrf_token="token", choices=[
        dict(name="Курчатов", slug="kurchatov"), dict(name="Росатом", slug="rosatom")
    ])

    diagram = "/static/figures/anchors/A_G9_GEO.svg"
    sample = dict(task_id=21, statement="Найди площадь трапеции ABCD.", figure_url=diagram,
                  section_ru="Геометрия", anchor_idx=5, total_anchors=5)
    attempts = []

    def handle(route):
        path = urlsplit(route.request.url).path
        if path == "/intake/":
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        if path == "/intake/start":
            return route.fulfill(json=dict(done=True, result=dict(
                anchors_count=5, anchors_correct=4, daily_focus_picker=picker)))
        if path == diagram:
            return route.fulfill(path=ROOT / diagram.lstrip("/"))
        if path == "/intake/anchor":
            value = route.request.post_data_json["answer"]
            attempts.append(value)
            if value == "1 28":
                return route.fulfill(status=422, json=dict(
                    done=False, invalid_answer=True, error="Введи одно число без единиц измерения."))
            return route.fulfill(json=dict(done=True, result=dict(
                anchors_count=5, anchors_correct=4, daily_focus_picker=picker,
                anchor_solutions=[dict(sample, answer="128", solution="Площадь равна 128.",
                                       correct=False, skipped=True)])))
        return route.abort()

    page.route("**/*", handle)
    page.goto("http://127.0.0.1/intake/")
    later = page.locator("#intake-later")
    expect(later).to_be_visible(timeout=30000)
    later.scroll_into_view_if_needed()
    page.evaluate("window.reveal()")
    assert page.evaluate("ev") == []
    page.evaluate("window.tabState = 'visible'")
    later.click()
    assert page.evaluate("ev") == [
        ["daily_tasks_start_shown"], ["daily_tasks_start_later", {"after_view": True}]
    ]
    page.reload()
    start = page.locator("#intake-daily-start")
    expect(start).to_be_visible(timeout=30000)
    expect(page.locator("#intake-test-note")).to_contain_text("из пяти задач")
    expect(page.locator("#intake-start-note")).to_contain_text("без выбора")
    page.locator("#intake-focus-select").select_option("kurchatov")
    start.scroll_into_view_if_needed()
    page.evaluate("""() => {
        window.tabState = "visible";
        document.dispatchEvent(new Event('visibilitychange'));
        window.reveal();
    }""")
    assert page.evaluate("ev") == [["daily_tasks_start_shown"]]
    start.click()
    assert page.evaluate("window.formData") == {"slug": "kurchatov", "csrf_token": "token"}
    assert page.evaluate("ev") == [
        ["daily_tasks_start_shown"], ["daily_tasks_start_yes", {"after_view": True}]
    ]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("anchor => processResponse({anchor, q_index: 10, total_questions: 10})", sample)
    answer = page.locator("#anchor-answer")
    answer.fill("1 28")
    answer.press("Enter")
    expect(answer).to_have_attribute("aria-invalid", "true")
    expect(answer).to_be_focused()
    expect(answer).to_have_value("1 28")
    expect(answer).to_be_editable()
    expect(page.locator("#intake-step-error")).to_contain_text("одно число")
    page.get_by_role("button", name="Не знаю").click()
    expect(page.locator("#intake-card")).to_contain_text("Пропущено")
    expect(page.locator("#intake-card")).not_to_contain_text("❌")
    image = page.get_by_alt_text("Чертёж к разбору")
    expect(page.locator("a.intake-anchor-figure")).to_have_attribute("href", diagram)
    expect(page.locator("a.intake-anchor-figure")).to_have_attribute("target", "_blank")
    image.scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('.intake-anchor-figure img')?.naturalWidth > 0")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert attempts == ["1 28", "__skip__"]
    assert not errors, errors
    page.close()
    print(width, "intake OK")


def check_beacon(browser):
    for accepted in (False, True):
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.evaluate("""accepted => {
            window.now = 100000;
            Date.now = () => window.now;
            window.beats = [];
            navigator.sendBeacon = () => accepted;
            window.fetch = (url, opts) => {
              if (url === '/api/track/beat') beats.push([opts.keepalive, JSON.parse(opts.body).seconds]);
              return Promise.resolve({ok:false});
            };
        }""", accepted)
        page.add_script_tag(path=str(ROOT / "static/js/site_time.js"))
        page.evaluate("""() => { window.now += 13000; window.dispatchEvent(new Event('pagehide')); }""")
        assert page.evaluate("beats") == ([] if accepted else [[True, 13]])
        page.close()
    # The fallback heartbeat in the common layout only runs without the tracker.
    base = (ROOT / "templates/base.html").read_text(encoding="utf-8")
    marker = base.index("// ── SITE_TIME_V1:")
    code = base[marker:base.index("</script>", marker)]
    for loaded in (True, False):
        page = browser.new_page()
        page.evaluate("""loaded => {
            window.__ftSiteTime = loaded;
            window.sent = [];
            window.fetch = url => {sent.push(url); return Promise.resolve({ok: true});};
            window.setInterval = fn => { window.tick = fn; };
        }""", loaded)
        page.add_script_tag(content=code)
        assert page.evaluate("() => {tick(); return sent}") == ([] if loaded else ["/api/track/site-time"])
        page.close()
    print("beacon OK")


def main():
    with sync_playwright() as pw:
        exe = next(p for p in (pw.chromium.executable_path,
                   "C:/Program Files/Google/Chrome/Application/chrome.exe",
                   "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists())
        browser = pw.chromium.launch(headless=True, executable_path=exe)
        try:
            check_beacon(browser)
            for width, source in [(320, "bank"), (360, "set"), (390, "set"), (1280, "bank")]:
                check_intake(browser, width)
                page = browser.new_page(viewport={"width": width, "height": 800})
                exercise(page, width, source)
                page.close()
            for role, status in [("teacher", "teacher"), ("parent", "ready"),
                                 ("student", "method_day"), ("student", "probnik_assignment"),
                                 ("student", "blocked")]:
                assert 'id="dt-next"' not in dashboard("set", role, status)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
