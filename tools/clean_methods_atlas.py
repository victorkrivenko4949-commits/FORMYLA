"""Keep only geometry-related drawings in the 102-method atlas.

The HTML files are self-contained: both the public index and the older direct
atlas URL carry their own JSON. Run this script after regenerating the atlas.
"""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from atlas_geometry_fixes import FIXES


ROOT = Path(__file__).resolve().parents[1]
FILES = (ROOT / "static/methods/index.html", ROOT / "static/methods/atlas.html")
STAGES = ("condition", "construction", "result")
# F8.1 is a Ramsey graph, not a geometry diagram, despite its section label.
NON_GEOMETRY_VISUALS = {"f8-1"}

# lavrik-bugs #8 (B2, «Принцип периодичности»): кванторы ∃/∀ школьнику
# непонятны («значок E, повёрнутый в другую сторону») — пишем словами.
# Шаблоны намеренно узкие: только эта формула, в Unicode- и LaTeX-записи.
# lavrik-bugs #11 (F3, «Описанный четырёхугольник»): обратная теорема Пито верна
# для выпуклого четырёхугольника (Штейнер, 1846) — условие необходимое и достаточное.
TEXT_FIXES = (
    (re.compile(r"∃\s*p\s*>\s*0\s*,\s*T\s*>\s*0\s*:\s*∀\s*k\s*>\s*p"),
     lambda m: "существуют p > 0 и T > 0 такие, что для всех k > p"),
    (re.compile(r"\\exists\s*p\s*>\s*0\s*,?\\?[ ,]*T\s*>\s*0\s*:\\?[ ,]*\\forall\s*k\s*>\s*p"),
     lambda m: r"\text{существуют } p > 0 \text{ и } T > 0 \text{ такие, что для всех } k > p"),
    (re.compile(r"Обратное\s+в\s+общем\s+случае\s+неверно[^.<]{0,160}?"
                r"необходимое,?\s+но\s+не\s+достаточное\s+условие", re.S),
     lambda m: "Верно и обратное (теорема Штейнера): если у выпуклого четырёхугольника "
               "AB+CD=BC+AD, в него можно вписать окружность. Равенство сумм "
               "противоположных сторон — необходимое и достаточное условие; "
               "выпуклость существенна"),
)


def fix_text(value, counter):
    if isinstance(value, str):
        for pattern, replacement in TEXT_FIXES:
            value, n = pattern.subn(replacement, value)
            counter[0] += n
        return value
    if isinstance(value, list):
        return [fix_text(item, counter) for item in value]
    if isinstance(value, dict):
        return {key: fix_text(item, counter) for key, item in value.items()}
    return value


def embedded(html, name):
    pattern = rf'(<script type="application/json" id="{name}">)(.*?)(</script>)'
    match = re.search(pattern, html, re.DOTALL)
    if not match:
        raise ValueError(f"Missing {name}")
    return match, json.loads(match.group(2))


def simplify_height_example(example):
    """Keep the original problem. Replace only the old circle-first explanation."""
    condition, _, explanation = example["body"].partition("\n\n")
    if "вместо утомительного подсчёта углов" not in explanation:
        return
    title = "Задача 3. Угол между высотами"
    example.update(
        title=title, display_title=title, index_title=title,
        body=condition + r"""

**Как думать:** Найди на рисунке четырёхугольник $CA_1HB_1$. Какие три его угла уже известны?

**Решение:** Высоты перпендикулярны сторонам треугольника, поэтому углы при $A_1$ и $B_1$ прямые. Вместе они дают $180^\circ$. Прибавим угол при $C$ и получим $180^\circ + 70^\circ = 250^\circ$.

Сумма углов четырёхугольника равна $360^\circ$. Значит, на угол при $H$ остаётся
$$360^\circ - 250^\circ = 110^\circ.$$

**Ответ:** $110^\circ$.

**Что было главным:** Для ответа достаточно трёх известных углов.

**Второй способ через окружность.** Из точек $A_1$ и $B_1$ отрезок $CH$ виден под прямым углом. Значит, обе точки лежат на окружности с диаметром $CH$. У вписанного четырёхугольника противоположные углы в сумме дают $180^\circ$, поэтому угол при $H$ равен $180^\circ - 70^\circ = 110^\circ$.""",
        visual_type="orthocenter_quadrilateral",
        visual_spec="Квадратики у оснований высот обозначают прямые углы.",
        stage_notes={
            "condition": "Высоты AA₁ и BB₁ пересекаются в H.",
            "construction": "Выделим четырёхугольник CA₁HB₁.",
            "result": "Вычтем три известных угла из 360°.",
        },
    )


def clean(path, check=False):
    original = path.read_text(encoding="utf-8")
    html = original
    methods_match, methods = embedded(html, "methods-data")
    visuals_match, visuals = embedded(html, "visuals-data")
    stats_match, stats = embedded(html, "build-stats")
    if len(methods) != 102:
        raise ValueError(f"{path}: expected 102 methods, found {len(methods)}")

    text_fixes = [0]
    methods = fix_text(methods, text_fixes)
    if text_fixes[0]:
        print(f"{path.name}: text fixes applied: {text_fixes[0]}")

    keep = set()
    example_count = 0
    for method in methods:
        for example in method.get("examples", []):
            example_count += 1
            if method["method_code"] == "F2" and example.get("visual_id") == "f2-3":
                simplify_height_example(example)
            if (method["section"] == "F" and example.get("visual_id")
                    and example["visual_id"] not in NON_GEOMETRY_VISUALS):
                keep.add(example["visual_id"])
            else:
                for field in ("visual_id", "visual_type", "visual_spec", "visual_need", "stage_notes"):
                    example.pop(field, None)

    kept_visuals = {}
    for visual_id in sorted(keep):
        for stage in STAGES:
            key = f"{visual_id}:{stage}"
            svg = visuals.get(key)
            if not svg:
                raise ValueError(f"{path}: missing geometry drawing {key}")
            if visual_id in FIXES:
                svg = FIXES[visual_id](stage)
            ET.fromstring(svg)
            kept_visuals[key] = svg
    if example_count != 306 or len(keep) != 62:
        raise ValueError(f"{path}: unexpected examples ({example_count}) or geometry drawings ({len(keep)})")

    stats.update(methods=len(methods), examples=example_count,
                 rendered=len(keep), stages=len(kept_visuals))
    replacements = {
        "methods-data": json.dumps(methods, ensure_ascii=False, separators=(",", ":")),
        "visuals-data": json.dumps(kept_visuals, ensure_ascii=False),
        "build-stats": json.dumps(stats, ensure_ascii=False),
    }
    # Work backwards so each JSON payload is replaced at its original offset.
    for match, name in sorted(
        ((methods_match, "methods-data"), (visuals_match, "visuals-data"), (stats_match, "build-stats")),
        key=lambda item: item[0].start(), reverse=True,
    ):
        html = html[:match.start(2)] + replacements[name] + html[match.end(2):]
    html = re.sub(
        r'102 метода, 306 разобранных задач и 828 встроенных SVG-стадий: условие → построение → результат\.',
        "102 метода, 306 разобранных задач и геометрические чертежи.",
        html,
        count=1,
    )
    if check:
        if html != original:
            raise ValueError(f"{path}: run tools/clean_methods_atlas.py")
    elif html != original:
        path.write_text(html, encoding="utf-8")
    return len(visuals), len(kept_visuals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail if either file needs cleaning")
    args = parser.parse_args()
    try:
        for file in FILES:
            before, after = clean(file, check=args.check)
            print(f"{file.name}: {before} -> {after} SVG stages; 62 geometry examples kept")
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
