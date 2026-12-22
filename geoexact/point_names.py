"""Use the drawing's point names in the text describing the same construction."""
import re
from xml.etree import ElementTree


_POINT = r"[A-Z](?:_\{[0-9]{1,2}\}|_?[0-9]{1,2}|[₀-₉]{1,2}|['′’]{1,2}|″)?"
_ATOM = re.compile(_POINT)
# A run may be a point, segment, angle or polygon. Consume TeX commands whole.
_RUN = re.compile(r"\\[A-Za-z]+|(?<![A-Za-z0-9_])(?:" + _POINT + r")+(?![A-Za-z0-9_₀-₉'′’″])")
_SPELLING = str.maketrans("₀₁₂₃₄₅₆₇₈₉′’", "0123456789''", "{}")


def align_point_names(text, aliases, points):
    """Change only known geometric names, preserving the rest of the explanation."""
    if not aliases or not isinstance(text, str):
        return text
    names = set(points) | aliases.keys()

    def replace_run(match):
        run = match[0]
        if run.startswith("\\"):
            return run
        result = []
        for written in _ATOM.findall(run):
            name = written.translate(_SPELLING).replace("″", "''")
            if name not in names:
                # E1, E_1, E_{1} and E₁ can denote the same indexed point.
                variants = [n for n in names if n.replace("_", "") == name.replace("_", "")]
                if len(variants) != 1:
                    return run
                name = variants[0]
            result.append(aliases.get(name, written))
        return "".join(result)

    return _RUN.sub(replace_run, text)


def align_last_reply(history, aliases, points):
    if not history or not isinstance(history[-1], dict) or history[-1].get("role") != "assistant":
        return history
    reply = history[-1]
    return [*history[:-1], {**reply, "content": align_point_names(reply.get("content"), aliases, points)}]


_ID = r"[A-Z](?:_?[0-9]{1,2}|'{1,2})?"
_PAIR = rf"{_ID} совпадает с {_ID}"
_ALIAS_FOOTNOTE = re.compile(rf"(?<!\S)Точка (?P<pairs>{_PAIR}(?:; {_PAIR})*)\.$")


def align_saved_drawing(result):
    """Old jobs recorded the resolved aliases as a final footnote in the plan."""
    if not isinstance(result, dict) or not isinstance(result.get("plan"), dict):
        return result
    plan = result["plan"]
    notes = plan.get("notes")
    footnote = _ALIAS_FOOTNOTE.search(notes) if isinstance(notes, str) else None
    if not footnote:
        return result
    points = set(plan.get("points") or ())
    aliases = dict(pair.split(" совпадает с ") for pair in footnote["pairs"].split("; "))
    if aliases.keys() & points or not points.issuperset(aliases.values()):
        return result
    aligned = align_point_names(notes[:footnote.start()], aliases, points) + footnote[0]
    plan["notes"] = aligned
    if result.get("notes") == notes:
        result["notes"] = aligned
    if result.get("expert_status") == "OK" and isinstance(result.get("expert_history"), list):
        result["expert_history"] = align_last_reply(result["expert_history"], aliases, points)
    return result


def drawing_reference(result):
    """Extract the labels actually rendered, plus their constructions, from a saved job."""
    plan = result.get("plan")
    if not isinstance(plan, dict):
        plan = {}
    try:
        svg = ElementTree.fromstring(result["svg"])
    except (KeyError, TypeError, ElementTree.ParseError):
        return None
    points = list(dict.fromkeys(
        e.attrib["data-point"] for e in svg.findall(".//{*}text[@data-point]")
        if e.attrib["data-point"]))
    if not points:
        return None
    definitions = []
    for step in plan.get("constructions") or []:
        if not isinstance(step, dict) or step.get("out") not in points:
            continue
        if not step.get("op") or step["op"] == "free_point":
            continue
        args = [str(arg) for arg in step.get("args") or []]
        if step.get("value") is not None:
            args.append(str(step["value"]))
        definitions.append(f"{step['out']} = {step['op']}({', '.join(args)})")
    draw = plan.get("draw") or {}
    segments = ["".join(s) for group in ("segments", "aux_segments") for s in (draw.get(group) or [])
                if isinstance(s, (list, tuple)) and len(s) == 2 and all(n in points for n in s)]
    return {"points": points, "definitions": definitions, "segments": segments}


def reference_prompt(drawing):
    lines = ["Подписи точек на готовом чертеже: " + ", ".join(drawing["points"]) + "."]
    if drawing["definitions"]:
        lines.append("Способы построения: " + "; ".join(drawing["definitions"]) + ". "
                     "foot(P,A,B) — основание перпендикуляра из P на прямую AB.")
    if drawing["segments"]:
        lines.append("Нарисованные отрезки: " + ", ".join(drawing["segments"]) + ".")
    lines.append("Используй эти имена во всех шагах и формулах. Для уже построенной точки "
                 "сохрани её подпись. Если необходима новая точка, отдельно определи её.")
    return "\n".join(lines)


def additional_segment_points(text, points):
    """Names occurring alongside a rendered point in a segment, angle or polygon."""
    def key(atom):
        return atom.translate(_SPELLING).replace("_", "").replace("″", "''")

    drawn = {key(p) for p in points}
    extra = set()
    for match in _RUN.finditer(text):
        if match[0].startswith("\\"):
            continue
        atoms = _ATOM.findall(match[0])
        if len(atoms) >= 2 and any(key(a) in drawn for a in atoms):
            extra.update(key(a) for a in atoms if key(a) not in drawn)
    return extra
