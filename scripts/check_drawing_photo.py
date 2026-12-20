"""Offline photo comparison checks with Playwright, a catalog scan and a simulated server."""
from base64 import b64decode
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
GEO = ROOT / "geoexact"
SCAN = ROOT / "static/olymp_figures/v6/221c3359292d1c03366f04cb.png"
TEXT = "В треугольнике ABC проведена высота AH. Пусть P и Q — основания перпендикуляров."


def render():
    base = """<!doctype html><meta charset="UTF-8">
              <meta name="viewport" content="width=device-width, initial-scale=1">
              <style>body{background:#0b1222;color:white;font:16px sans-serif}</style>
              {% block extra_css %}{% endblock %}
              {% block content %}{% endblock %}
              {% block extra_js %}{% endblock %}"""
    env = Environment(loader=ChoiceLoader([DictLoader({"base.html": base}),
                                         FileSystemLoader(GEO / "templates")]), autoescape=True)
    return env.get_template("geoexact_draw.html").render(
        current_user=SimpleNamespace(is_authenticated=False), asset_version="test",
        url_for=lambda endpoint, filename=None: "/" + (filename or endpoint.split(".")[-1]))


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 800})
    page.set_default_timeout(6000)
    errors, pending, submissions = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/":
            route.fulfill(content_type="text/html; charset=utf-8", body=render())
        elif path in ("/draw.js", "/draw.css"):
            route.fulfill(path=GEO / "static" / path[1:])
        elif path == "/recognize_photo":
            pending.append(route)
        elif path == "/submit":
            submissions.append(route.request.post_data_json["problem"])
            route.fulfill(status=503, json={"error": "Проверка отправки"})
        elif path in ("/active", "/last"):
            route.fulfill(json={"job_id": None})
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto("https://formyla.invalid/")
    problem = page.locator("#gx-problem")
    submit = page.locator("#gx-submit")
    expect(submit).to_be_enabled()
    preview = page.locator("#gx-preview")

    def start_photo(mime="image/png", upload=SCAN):
        with page.expect_request("**/recognize_photo"):
            page.locator("#gx-photo-input").set_input_files(upload)
        expect(submit).to_be_disabled()
        assert len(pending) == 1
        route = pending.pop()
        payload = route.request.post_data_json
        assert payload["mime"] == mime
        signature = b"\x89PNG\r\n\x1a\n" if mime == "image/png" else b"\xff\xd8"
        assert b64decode(payload["image"], validate=True).startswith(signature)
        return route

    start_photo().fulfill(json={"text": TEXT, "engine": "tesseract"})
    expect(problem).to_have_value(TEXT)
    expect(preview).to_be_visible()
    page.wait_for_function("document.getElementById('gx-preview').naturalWidth > 0")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#gx-zoom").click()
    expect(page.locator("#gx-zoom")).to_have_attribute("aria-pressed", "true")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#gx-dismiss").click()
    expect(preview).to_be_hidden()
    assert preview.get_attribute("src") is None
    expect(problem).to_have_value(TEXT)

    problem.fill("")
    # Small phone JPEGs should not lose another generation of fine markings.
    jpeg = page.evaluate("""() => {
        const c = document.createElement('canvas');
        c.width = 120; c.height = 40;
        c.getContext('2d').fillText('ABCD', 5, 25);
        return c.toDataURL('image/jpeg').split(',')[1];
    }""")
    upload = dict(name="test.jpg", mimeType="image/jpeg", buffer=b64decode(jpeg))
    noisy = "В тетраэдре АВС ∠BAD+ ABCO = ∠ABC. Вершины A\\, B₁, C₁. У треугольника X ВУ сторона OY || СМ."
    start_photo(upload=upload).fulfill(json={"text": noisy, "engine": "tesseract"})
    expect(problem).to_have_value(noisy)
    marks = page.locator("#gx-compare-hint button")
    assert marks.all_text_contents() == ["АВС", "ABCO", "A\\", "X ВУ", "СМ"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for fragment in ["АВС", "ABCO", "A\\", "X ВУ", "СМ"]:
        marks.filter(has_text=fragment).first.click()
        expect(problem).to_be_focused()
        assert problem.evaluate("f=>f.value.slice(f.selectionStart,f.selectionEnd)") == fragment
    page.keyboard.insert_text("CN")
    expect(marks).to_have_count(4)
    expect(problem).to_have_value(noisy.replace("СМ", "CN"))
    assert submissions == []
    problem.fill("Диагонали ABC'D. Точки Ри Q — середины отрезков AC'и BD соответственно.")
    expect(marks).to_have_count(3)
    assert marks.all_text_contents() == ["ABC'D", "Ри", "AC'и"]
    problem.fill("Диагонали ABCD. Точки P и Q — середины отрезков AC и BD соответственно.")
    expect(marks).to_have_count(0)
    page.locator("#gx-dismiss").click()
    problem.fill("")
    # A large lossless canvas should fall back to a real JPEG from the same canvas.
    page.evaluate("""() => {
      const original = HTMLCanvasElement.prototype.toBlob;
      HTMLCanvasElement.prototype.toBlob = function(cb, type, quality) {
        if (type !== "image/png") return original.call(this, cb, type, quality);
        HTMLCanvasElement.prototype.toBlob = original;
        cb(new Blob([new Uint8Array(1024 * 1024 + 1)], {type}));
      };
    }""")
    uncertain = "Выделены точки A, В,, C,, D. Докажите, что OX || АМ."
    start_photo("image/jpeg").fulfill(json={"text": uncertain, "engine": "tesseract"})
    expect(problem).to_have_value(uncertain)
    expect(page.locator("#gx-compare-hint")).to_contain_text("В,,")
    expect(page.locator("#gx-compare-hint")).to_contain_text("АМ")
    expect(page.locator("#gx-compare-hint")).to_contain_text("индекс")
    page.locator("#gx-dismiss").click()
    problem.fill("")
    request = start_photo()
    draft = "Свой текст, введённый во время ожидания."
    problem.fill(draft)
    request.fulfill(json={"text": TEXT, "engine": "tesseract"})
    expect(page.locator("#gx-proposal-text")).to_have_text(TEXT)
    expect(problem).to_have_value(draft)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    submit.click()
    expect(page.locator("#gx-compare-hint")).to_be_focused()
    assert submissions == []
    page.locator("#gx-dismiss").click()
    expect(problem).to_have_value(draft)

    start_photo().fulfill(status=422, json={"error": "Не удалось прочитать условие."})
    expect(page.locator("#gx-status")).to_contain_text("Не удалось")
    expect(problem).to_have_value(draft)
    start_photo().fulfill(json={"text": TEXT, "engine": "tesseract"})
    page.locator("#gx-use-photo").click()
    expect(problem).to_have_value(TEXT)
    expect(page.locator("#gx-compare-hint")).not_to_contain_text("В,,")
    changed = TEXT.replace("AH", "AK")
    problem.fill(changed)
    submit.click()
    expect(page.locator("#gx-status")).to_have_text("Проверка отправки")
    assert submissions == [changed]
    storage = page.evaluate("JSON.stringify(localStorage)")
    assert "blob:" not in storage and "base64" not in storage and len(storage) < 4096
    page.reload()
    expect(problem).to_have_value(changed)
    expect(preview).to_be_hidden()
    # A model's LaTeX must survive changing prose, editing a formula,
    # saving a draft and submitting again. Never flatten vector notation.
    raw = (r"Даны \(AB=\frac{1}{2a}\), \(BC=x^{2n+1}\) и "
           r"\(\vec{AB}=\frac{\sqrt{a+b}}{c^2}\vec{CD}\).")
    problem.fill("")
    start_photo().fulfill(json={"text": raw, "engine": "deepseek_vision"})
    expect(problem).to_have_value(raw)
    expect(page.locator("#gx-compare-hint")).to_contain_text("LaTeX")
    for edit in (raw + " Найдите угол.", raw.replace("2a", "3a").replace("2n+1", "2n-1")):
        problem.fill(edit)
        with page.expect_request("**/submit"):
            submit.click()
        expect(submit).to_be_enabled()
        assert submissions[-1] == edit
    page.reload()
    expect(problem).to_have_value(edit)
    expect(submit).to_be_enabled()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # A stale display can be regenerated only when its saved text is untouched.
    legacy = "Даны AB=1/2a, BC=x^2n+1."
    for prior in (legacy, legacy + " Моя правка."):
        page.evaluate("""([raw, plain, prior]) => {
          const key = 'gx-state:' + document.getElementById('geoexact').dataset.user;
          localStorage.setItem(key, JSON.stringify({
              problem:prior, recognized:{raw, plain, engine:'gemini_vision'}, mode:'base'
          }));
        }""", [raw, legacy, prior])
        page.reload()
        expect(problem).to_have_value(raw if prior == legacy else prior)
        expect(submit).to_be_enabled()
    problem.fill("")
    simple = r"В треугольнике \(\angle ABC=60^\circ\), \(AB=\frac{1}{4}\)."
    start_photo().fulfill(json={"text": simple, "engine": "gemini_vision"})
    expect(problem).to_have_value("В треугольнике ∠ ABC=60°, AB=1/4.")
    with page.expect_request("**/submit"):
        submit.click()
    expect(submit).to_be_enabled()
    assert submissions[-1] == simple

    assert not errors, errors
    page.close()
    print("Photo comparison OK", width)


if __name__ == "__main__":
    with sync_playwright() as pw:
        exe = next(p for p in (pw.chromium.executable_path,
                   "C:/Program Files/Google/Chrome/Application/chrome.exe",
                   "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe") if Path(p).exists())
        browser = pw.chromium.launch(headless=True, executable_path=exe)
        try:
            for size in (320, 390, 1280):
                check(browser, size)
        finally:
            browser.close()
