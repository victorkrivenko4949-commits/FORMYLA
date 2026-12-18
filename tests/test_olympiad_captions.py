"""Editorial context stays beside the exact reviewed asset and outside the scan."""
import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]


def test_two_geometry_captions_do_not_replace_the_statement():
    cards = json.loads((ROOT / "data/olymp_catalog/kurchatov.json").read_bytes())
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    env.filters["md_render"] = str
    ui = env.get_template("_olympiad_statement.html").module
    owners = [t for t in cards if t.get("statement_image") == "v6/09e698feb9caff7345ed41d3.png"]
    assert owners and all("CM=AC" in t["text"] for t in owners)
    for task in owners:
        html = str(ui.statement("/static/" + task["statement_image"], task["text"], "test"))
        assert html.index("</details>") < html.index("внутри сторон")
        assert "CM=AC" in html and task["solution"] not in html
    assert "внутри сторон" not in ui.statement("/unrelated.png", "Other", "test")
    task, = [t for t in cards if t["uid"].startswith("15b321c6")]
    fig, = task["fig_statement"]
    caption = ui.diagram_caption("/static/" + fig + "?v=1")
    assert "на AD" in caption and "на CD" in caption and "пересечения" in caption
    assert not str(ui.diagram_caption("/other.png")).strip()
    for path in ["probnik_assign/work.html", "olymp_catalog/_task.html"]:
        src = (ROOT / "templates" / path).read_text(encoding="utf-8")
        env.parse(src)
        assert "diagram_caption(f)" in src
