"""Auxiliary constructions on top of an already verified figure.

The main figure is built and checked first. The auxiliary layer is a small,
separate step, so a weak model answer can no longer leave the "with auxiliary
constructions" mode empty:

1. a deterministic rule for the classical trapezoid-diagonals construction;
2. otherwise the model is asked only for the auxiliary steps, in a tiny
   whitelisted language (new points from exact operations on existing ones);
3. every step is executed by the engine, checked (finite, not degenerate,
   near the figure) and only then drawn. Equal-length ticks are added only
   for equalities that follow from the operation itself and hold numerically.

Nothing here changes the main figure or any verified point.
"""
from __future__ import annotations

import copy
import math
import re

import numpy as np
from ..point_names import align_point_names

from .constructions import AUX_EXT, AUX_ROOTS, EXT_DOCS, OPS
from .schema import Construction

# op -> (number of point arguments, needs numeric value)
ALLOWED = {
    "midpoint": (2, False), "divide_segment": (2, True), "reflect_point": (2, False),
    "translate": (3, False), "parallel_point": (3, True), "line_intersect": (4, False),
    "foot": (3, False), "homothety": (2, True), "rotate": (2, True),
    "circumcenter": (3, False), "incenter": (3, False), "centroid": (3, False),
    "orthocenter": (3, False),
    # построения, которые эксперт часто предлагает вторым вариантом
    "bisector_point": (3, False), "bisector_circumcircle": (3, False),
    "external_bisector_point": (3, False), "line_circle_other": (4, False),
    "line_circle": (4, True), "circle_circle": (4, True),
    "tangent_point": (3, True), "excenter": (3, True),
}
_ROOT_OPS = {"line_circle": (0, 1), "circle_circle": (0, 1), "tangent_point": (0, 1), "excenter": (0, 1, 2)}
# операции-расширения из core/ops (register_op(..., aux=True))
ALLOWED.update({k: v for k, v in AUX_EXT.items() if k not in ALLOWED})
_ROOT_OPS.update({k: v for k, v in AUX_ROOTS.items() if k not in _ROOT_OPS})
MAX_NEW_POINTS = 6
# A', A'' (the reflected/translated point of a textbook) are ordinary names too.
_NAME = re.compile(r"^[A-Z](?:_?\d{1,2}|'{1,2})?$")
_PRIMES = str.maketrans({"′": "'", "’": "'", "`": "'", "´": "'", "″": "''"})


def _clean_names(value):
    """Typographic primes (A′, A’) and stray spaces in point names -> plain ASCII names."""
    if isinstance(value, str):
        return value.translate(_PRIMES).strip()
    if isinstance(value, list):
        return [_clean_names(v) for v in value]
    if isinstance(value, dict):
        return {k: (_clean_names(v) if k in ("out", "args", "steps", "aux_segments", "aux_extensions",
                                             "aux_lines", "aux_circles") else v)
                for k, v in value.items()}
    return value

OP_DOC = """Разрешённые операции (out — НОВОЕ имя точки, args — уже существующие точки; число k/t/градусы
пишется ОТДЕЛЬНЫМ полем "value", а не в args):
midpoint(A,B) — середина AB;
divide_segment(A,B,value=t) — точка A+t·(B−A) (t>1 даёт продолжение за B);
reflect_point(A,O) — точка, симметричная A относительно точки O;
translate(A,B,C) — A+(C−B), то есть A, сдвинутая на вектор BC;
parallel_point(A,B,C,value=k) — A+k·(C−B);
line_intersect(A,B,C,D) — пересечение прямых AB и CD;
parallel_intersect(P,A,B,C,D) — точка пересечения прямой, проведённой через P параллельно AB, с прямой CD
  («через P провести прямую, параллельную AB, до пересечения с CD»);
foot(P,A,B) — основание перпендикуляра из P на прямую AB;
homothety(A,O,value=k) — O+k·(A−O);
rotate(A,O,value=градусы) — поворот A вокруг O против часовой стрелки;
circumcenter(A,B,C), incenter(A,B,C), centroid(A,B,C), orthocenter(A,B,C);
bisector_point(A,B,C) — пересечение биссектрисы угла A со стороной BC;
bisector_circumcircle(A,B,C) — второе пересечение биссектрисы угла A с описанной окружностью ABC;
external_bisector_point(A,B,C) — пересечение внешней биссектрисы угла A с прямой BC;
line_circle_other(A,B,C,D) — второе пересечение прямой AB с окружностью (центр C, радиус CD), A на окружности;
line_circle(A,B,C,D,value=0|1), circle_circle(A,B,C,D,value=0|1) — пересечения с окружностями;
tangent_point(A,B,C,value=0|1) — точка касания из A к окружности (центр B, радиус BC);
excenter(A,B,C,value=0|1|2) — центр вневписанной окружности напротив A/B/C.""" + "".join(
    ";\n" + d for d in EXT_DOCS.values())

SYS_AUXPLAN = """Ты помогаешь оформить чертёж школьной или олимпиадной геометрической задачи.
Основной чертёж по условию УЖЕ построен и проверен. Если в описании чертежа приведено
построение, которое модель уже описала словами, нарисуй именно его. Сначала реши задачу про себя лучшим
способом и выбери построение, которое реально используется в этом решении. Твоя задача — ТОЛЬКО
указать дополнительное построение, которое сделал бы хороший учитель при решении: то, что
сводит задачу к известной конфигурации (параллельный перенос диагонали или стороны,
удвоение медианы, параллельная прямая через точку, продолжение стороны, симметрия,
высота, средняя линия, описанная окружность и т. п.).

""" + OP_DOC + """

Верни ТОЛЬКО JSON:
{"idea": "одна строка по-русски: зачем это построение",
 "steps": [{"op": "translate", "out": "E", "args": ["D","B","C"]}],
 "aux_segments": [["C","E"]],
 "aux_extensions": [],
 "aux_lines": [],
 "aux_circles": [["O","A"]],
 "result_marks": [{"pts": ["A","M"], "text": "6"}]}

Правила:
1. Не больше 6 новых точек; имена — заглавные латинские буквы, которых ещё нет на чертеже.
2. Используй только точки, которые есть в описании чертежа, и точки, созданные выше.
3. aux_segments — ВСЕ отрезки нового построения, в том числе продолжения сторон и
   медиан: продолжение AM за M до новой точки D задаётся отрезком [M,D]. aux_extensions
   не используй. aux_circles [центр, точка на окружности].
4. Не дублируй уже нарисованное (в том числе то, что перечислено как уже нарисованное
   доп. построение): добавляй только недостающее. Пустой ответ {"idea": "", "steps": []} допустим только
   для совсем элементарной задачи, где хороший учитель не рисует ничего сверх условия.
   Если решение можно упростить или прояснить построением, предложи его.
5. Не пиши решение и ответ, не выдумывай данных, только построение.
6. result_marks — ЧТО ПОЛУЧАЕТСЯ В ИТОГЕ построения: числовые длины отрезков, которые
   построение даёт и которые реально используются в решении. Пример: медианы 9 и 12
   пересекаются в точке M — тогда AM=6, MA1=3, BM=8, MB1=4 (медиана делится 2:1).
   Указывай ровно эти отрезки (два конца уже есть на чертеже, отрезок нарисован) и
   только те, что нужны решению, без лишних. Искомую величину задачи НЕ подписывай.
   Число пиши в text без единиц измерения. Если построение даёт равенство отрезков
   или прямой угол — засечки поставятся автоматически, result_marks для них не нужны.
   Движок проверит каждую подпись по чертежу и отбросит неверную."""


_CUE = re.compile(r"провед|продол|достро|параллел|перенес|сдвин|симметр|удво|отложим|отметим|"
                  r"опустим|высот[уа]|пересеч|описан|вписан|соедин|построим", re.I)


def mentions_construction(notes) -> bool:
    """Does the model's own text describe an auxiliary construction?"""
    return isinstance(notes, str) and bool(_CUE.search(notes))


STATEMENT_ONLY = ("(чертёж по условию строится автоматически параллельно; используй имена точек "
                  "из условия, новые точки называй буквами, которых в условии нет)")


def describe_figure(plan, coords) -> str:
    lines = ["Точки чертежа (имя: способ построения):"]
    by_out = {c.out: c for c in plan.constructions if c.out}
    for name in plan.points:
        if name in plan.draw.hide_labels or name not in coords:
            continue
        c = by_out.get(name)
        how = "свободная" if c is None or c.op == "free_point" else f"{c.op}({', '.join(c.args)})"
        lines.append(f"{name}: {how}")
    if plan.draw.segments:
        lines.append("Нарисованы отрезки: " + ", ".join("".join(s) for s in plan.draw.segments))
    if plan.draw.circles:
        lines.append("Окружности [центр, точка]: " + ", ".join("".join(c) for c in plan.draw.circles))
    d = plan.draw
    drawn = [("отрезки", d.aux_segments), ("прямые", d.aux_lines), ("лучи", d.aux_rays),
             ("окружности [центр, точка]", d.aux_circles)]
    for label, items in drawn:
        if items:
            lines.append(f"Уже нарисовано как доп. построение, {label}: "
                         + ", ".join("".join(x) for x in items))
    if plan.notes and mentions_construction(plan.notes):
        lines.append("Как модель уже описала построение (нарисуй именно его, если оно осмысленно): "
                     + plan.notes[:600])
    return "\n".join(lines)


def has_aux(plan) -> bool:
    d = plan.draw
    return bool(d.aux_segments or d.aux_lines or d.aux_rays or d.aux_extensions or d.aux_circles)


# ---------------------------------------------------------------- deterministic

def trapezoid_diagonals(plan, coords, text: str) -> dict | None:
    """Classical step: translate a diagonal by a base, giving a triangle with
    sides = both diagonals and the sum of the bases (also the midline*2)."""
    t = text.lower()
    if "трапец" not in t or "диагонал" not in t:
        return None
    m = re.search(r"трапеци\w*\s+([A-Z])([A-Z])([A-Z])([A-Z])(?![A-Za-z])", text, re.I)
    if not m:
        return None
    a, b, c, d = (g.upper() for g in m.groups())
    if not all(n in coords for n in (a, b, c, d)) or len({a, b, c, d}) != 4:
        return None
    bases = re.search(r"основани\w*\s+([A-Z])([A-Z])\s+и\s+([A-Z])([A-Z])", text, re.I)
    order = None
    if bases:
        s1, s2 = frozenset(x.upper() for x in bases.group(1, 2)), frozenset(x.upper() for x in bases.group(3, 4))
        if {s1, s2} == {frozenset((a, d)), frozenset((b, c))}:
            order = (a, b, c, d)
        elif {s1, s2} == {frozenset((a, b)), frozenset((c, d))}:
            order = (b, c, d, a)
    if order is None:
        # bases from the geometry: a pair of opposite sides that is parallel
        P = {n: np.asarray(coords[n], float) for n in (a, b, c, d)}
        cross = lambda u, v: abs(u[0] * v[1] - u[1] * v[0])
        scale = max(np.linalg.norm(P[x] - P[y]) for x in P for y in P) ** 2
        if cross(P[d] - P[a], P[c] - P[b]) < 1e-7 * scale:
            order = (a, b, c, d)
        elif cross(P[b] - P[a], P[d] - P[c]) < 1e-7 * scale:
            order = (b, c, d, a)
    if order is None:
        return None
    v0, v1, v2, v3 = order
    e = next((n for n in "EFGHKLMNPQ" if n not in coords and n not in plan.points), None)
    if e is None:
        return None
    return {"idea": f"Сдвиг диагонали {v1}{v3} на {v1}{v2}: треугольник {v0}{v2}{e} со сторонами, "
                    f"равными диагоналям и сумме оснований.",
            "steps": [{"op": "translate", "out": e, "args": [v3, v1, v2]}],
            "aux_segments": [[v2, e], [v3, e]], "aux_extensions": [], "aux_lines": [],
            "aux_circles": [], "_expect_collinear": [v0, v3, e]}


# ---------------------------------------------------------------- validation / apply

def _pair_list(value, known, limit=8):
    out = []
    for item in value if isinstance(value, list) else []:
        if (isinstance(item, list) and len(item) == 2 and all(isinstance(n, str) for n in item)
                and all(n in known for n in item) and item[0] != item[1]):
            out.append(list(item))
    return out[:limit]


_SEG = r"([A-Z][A-Z0-9_']?)\s*([A-Z][A-Z0-9_']?)"


def claims_hold(idea: str, coords: dict, why: list | None = None, involve: set | None = None) -> bool:
    """Numerically check equalities and parallelism the model states in words.

    Only explicit claims about named points are checked («DG = BD», «EF ∥ CD»); a
    claim that mentions an unknown point is ignored. False means the drawing
    contradicts the model's own description, so it must not be shown.
    """
    if not isinstance(idea, str) or not idea:
        return True
    pt = {k: np.asarray(v, float) for k, v in coords.items()}
    span = max((float(np.linalg.norm(a - b)) for a in pt.values() for b in pt.values()),
               default=0.0)
    if span <= 1e-9:
        return True

    def seg(a, b):
        return (pt[a], pt[b]) if a in pt and b in pt else None

    for m in re.finditer(rf"(?<![A-Za-z]){_SEG}\s*=\s*{_SEG}(?!\s*[=+\-*/\d])", idea):
        s1, s2 = seg(m[1], m[2]), seg(m[3], m[4])
        if s1 is None or s2 is None:
            continue
        if involve is not None and not ({m[1], m[2], m[3], m[4]} & involve):
            continue                # a claim about the original figure only: not ours to veto
        l1, l2 = float(np.linalg.norm(s1[0] - s1[1])), float(np.linalg.norm(s2[0] - s2[1]))
        if abs(l1 - l2) > 1e-3 * span:
            if why is not None:
                why.append(f"равенство {m[1]}{m[2]} = {m[3]}{m[4]} в тексте не выполняется на чертеже")
            return False
    for m in re.finditer(rf"(?<![A-Za-z]){_SEG}\s*(?:∥|\|\||параллельн\w*)\s*{_SEG}", idea):
        s1, s2 = seg(m[1], m[2]), seg(m[3], m[4])
        if s1 is None or s2 is None:
            continue
        if involve is not None and not ({m[1], m[2], m[3], m[4]} & involve):
            continue                # a claim about the original figure only: not ours to veto
        d1, d2 = s1[1] - s1[0], s2[1] - s2[0]
        n1, n2 = float(np.linalg.norm(d1)), float(np.linalg.norm(d2))
        if n1 > 1e-9 and n2 > 1e-9 and abs(d1[0] * d2[1] - d1[1] * d2[0]) > 1e-3 * n1 * n2:
            if why is not None:
                why.append(f"параллельность {m[1]}{m[2]} и {m[3]}{m[4]} в тексте не выполняется на чертеже")
            return False
    return True


_POINT_TOKEN = re.compile(r"[A-Z](?:_?\d{1,2}|'{1,2})?")
_STEP_TEXT = re.compile(r"^\s*(?:([A-Z](?:_?\d{1,2}|'{1,2})?)\s*=\s*)?([a-z_]+)\s*\((.*)\)\s*$")

# Точки, которые текст эксперта вводит как новые: «обозначим точку N», «продлим
# … до точки N», «пусть N — середина», «получим M и N».
_INTRO_LIST = re.compile(r"(?<![A-Za-zА-Яа-яЁё])(?:[Тт]очк[а-яё]*(?:\s+пересечени[а-яё]*)?|[Дд]о)\s+"
                         r"([A-Z](?:_?\d{1,2}|'{1,2})?(?:(?:\s*,\s*|\s+и\s+)"
                         r"[A-Z](?:_?\d{1,2}|'{1,2})?)*)")
_INTRO_VERB = re.compile(r"(?<![A-Za-zА-Яа-яЁё])(?:[Оо]бозначим|[Нн]азов[а-яё]*|[Пп]олуч[а-яё]*|"
                         r"[Вв]вед[а-яё]*|[Оо]тметим|[Пп]усть)\s+"
                         r"(?:(?:нов[а-яё]+|её|его|за|пересечени[а-яё]+)\s+|[Тт]очк[а-яё]*\s+)*"
                         r"([A-Z](?:_?\d{1,2}|'{1,2})?)(?![A-Za-z0-9_])")


def introduced_names(text) -> set:
    """Новые имена точек, которые эксперт называет в своём тексте.

    Это единственный источник правды о том, КАК зовут новую точку: если шаги
    построят её под другим именем, чертёж разойдётся со словами эксперта.
    """
    if not isinstance(text, str):
        return set()
    text = text.translate(_PRIMES)
    names: set = set()
    for m in _INTRO_LIST.finditer(text):
        names.update(_POINT_TOKEN.findall(m[1]))
    for m in _INTRO_VERB.finditer(text):
        names.add(m[1])
    return names


def _flatten_points(args, need):
    """["D","AC","BC"] -> ["D","A","C","B","C"] when the model glued point names together."""
    out = []
    for a in args:
        if not isinstance(a, str):
            return None
        toks = _POINT_TOKEN.findall(a) if _POINT_TOKEN.sub("", a) == "" else None
        if not toks:
            return None
        out += toks
    return out if len(out) == need else None


def _step_from_text(text):
    """«K = translate(D, B, C)» written as a string instead of an object."""
    m = _STEP_TEXT.match(text)
    if not m:
        return None
    out, op, raw = m.groups()
    args, value = [], None
    for part in (x.strip() for x in raw.split(",") if x.strip()):
        try:
            value = float(part)
        except ValueError:
            args.append(part.strip("\"' "))
    return {"op": op, "out": out, "args": args, **({"value": value} if value is not None else {})}


def _expand_steps(steps, taken: set, why: list | None = None):
    """Normalise model steps: a stray numeric last argument becomes `value`, glued point
    names are split, a step written as text is parsed, and the compound
    «parallel_intersect(P,A,B,C,D)» becomes two ordinary steps. On failure returns None and
    says which step was unusable (a silent None left nobody knowing the real format)."""
    def bad(reason, step):
        if why is not None:
            raw = str(step)
            why.append(f"{reason}: {raw[:110]}")
        return None
    out = []
    for step in steps:
        if isinstance(step, str):
            parsed = _step_from_text(step)
            if parsed is None:
                return bad("шаг записан не как объект", step)
            step = parsed
        if not isinstance(step, dict):
            return bad("шаг не объект", step)
        step = dict(step)
        op, args = step.get("op"), step.get("args")
        if op == "parallel_intersect" and isinstance(args, list) and len(args) != 5:
            flat = _flatten_points(args, 5)
            if flat:
                args = step["args"] = flat
        elif op in ALLOWED and isinstance(args, list) and len(args) != ALLOWED[op][0] \
                and not (ALLOWED[op][1] and len(args) == ALLOWED[op][0] + 1 and isinstance(args[-1], (int, float))):
            flat = _flatten_points(args, ALLOWED[op][0])
            if flat:
                args = step["args"] = flat
        if op in ALLOWED and isinstance(args, list) and ALLOWED[op][1] and step.get("value") is None \
                and len(args) == ALLOWED[op][0] + 1 and isinstance(args[-1], (int, float)) \
                and not isinstance(args[-1], bool):
            step["value"], step["args"] = args[-1], args[:-1]
        if op == "parallel_intersect":
            if not (isinstance(args, list) and len(args) == 5 and all(isinstance(a, str) for a in args)):
                return bad("parallel_intersect: нужно ровно 5 точек P,A,B,C,D", step)
            p, a, b, c, d = args
            helper = next((f"Z_{i}" for i in range(1, 100) if f"Z_{i}" not in taken), None)
            if helper is None:
                return bad("нет свободного имени для вспомогательной точки", step)
            taken.add(helper)
            out.append({"op": "translate", "out": helper, "args": [p, a, b]})
            out.append({"op": "line_intersect", "out": step.get("out"), "args": [p, helper, c, d]})
            continue
        out.append(step)
    return out


def _numeric_label(text):
    """Число из подписи длины: «6» — сразу, «AM = 6» — по хвосту после «=»."""
    from .gates import numeric_mark_value
    text = str(text or "").strip()
    value = numeric_mark_value(text, angle=False)
    if value is not None:
        return value
    m = re.search(r"=\s*([0-9]+(?:[.,][0-9]+)?)\s*$", text)
    return float(m.group(1).replace(",", ".")) if m else None


def _given_dists(plan):
    """Данные длины: dist-ограничения плана — источник, не зависящий от текста меток."""
    out = {}
    for c in getattr(plan, "constraints", None) or []:
        if getattr(c, "type", None) == "dist" and c.value is not None and len(c.args) == 2:
            out[frozenset(c.args)] = float(c.value)
    return out


def _strict_centroid(plan, mp_args=None):
    """Имя строгого центроида плана: line_intersect двух медиан одного
    треугольника XYZ (M1 = midpoint(Y,Z), M2 = midpoint(X,Z)), без учёта того,
    ссылается ли на него построение. None — центроида нет."""
    mp_args = mp_args if mp_args is not None else {
        c.out: frozenset(c.args) for c in plan.constructions if c.op == "midpoint"}

    def _vertex_midpoint(p, q):
        """Прямая «вершина—середина»: (вершина, середина) независимо от записи."""
        p_mid, q_mid = p in mp_args, q in mp_args
        if p_mid == q_mid:
            return None               # обе вершины или обе середины
        return (q, p) if p_mid else (p, q)

    for c in plan.constructions:
        if c.op != "line_intersect" or len(c.args) != 4:
            continue
        first = _vertex_midpoint(c.args[0], c.args[1])
        second = _vertex_midpoint(c.args[2], c.args[3])
        if first is None or second is None:
            continue
        (x, m1), (y, m2) = first, second
        if x == y:
            continue
        common = mp_args[m1] & mp_args[m2]
        if len(common) != 1:
            continue                    # нет единой общей вершины Z
        z = next(iter(common))
        if mp_args[m1] != frozenset((y, z)) or mp_args[m2] != frozenset((x, z)):
            continue                    # не медианы одного треугольника XYZ
        return c.out
    return None


def _point_on_segment(p, a, b, tol=1e-6) -> bool:
    """Точка p на отрезке [a, b] (векторная проверка с относительным допуском)."""
    import numpy as np
    p, a, b = (np.asarray(v, dtype=float) for v in (p, a, b))
    v = b - a
    den = float(v @ v)
    if den < 1e-20:
        return False
    t = float((p - a) @ v) / den
    if not (-1e-9 <= t <= 1 + 1e-9):
        return False
    proj = a + t * v
    return float(np.linalg.norm(p - proj)) <= tol * (1.0 + np.linalg.norm(v))


def _median_piece_marks(plan, known, referenced, visible):
    """Теорема о медианах: центроид делит каждую медиану 2:1 (AG = 2/3·AA1).

    Классический результат построения «обозначить точку пересечения медиан»: если
    построение пользуется центроидом, а на нарисованной медиане известна полная
    длина из ДАННОГО (dist-ограничение), куски выводятся из теоремы и сверяются
    с чертежом — даже если модель подписи результата не прислала. Источник —
    только данное: числовая подпись метки недоказуема и исходной длиной быть не
    может.

    Центроид ищется строго (см. _strict_centroid): line_intersect по двум медианам
    одного треугольника XYZ. Совпадение чисел на посторонних серединах
    не принимается (случайное отношение 2:1 — не теорема), база — только
    доказуемая конфигурация."""
    mp_args = {c.out: frozenset(c.args) for c in plan.constructions if c.op == "midpoint"}
    if not mp_args:
        return []
    name = _strict_centroid(plan, mp_args)
    centroid = name if (name is not None and name in referenced) else None
    if centroid is None or centroid not in known:
        return []
    given = _given_dists(plan)
    out: list[dict] = []
    have = {tuple(m["pts"]) for m in plan.draw.length_marks}
    have |= {tuple(m["pts"])[::-1] for m in plan.draw.length_marks}
    for key, full in given.items():
        if key not in visible or full is None or full <= 0:
            continue
        # медиана: ровно один конец — середина стороны
        pts = list(key)
        if not ((pts[0] in mp_args) ^ (pts[1] in mp_args)):
            continue
        a, b = (known[n] for n in pts)
        g = known[centroid]
        d = b - a
        L2 = float(d @ d)
        if L2 < 1e-12:
            continue
        t = float((g - a) @ d) / L2
        if not (1e-6 < t < 1.0 - 1e-6):
            continue                    # центроид не на этой медиане
        vertex = pts[1] if pts[0] in mp_args else pts[0]
        foot = pts[1] if vertex == pts[0] else pts[0]
        for piece, value in (([vertex, centroid], full * 2.0 / 3.0),
                             ([centroid, foot], full / 3.0)):
            actual = float(np.linalg.norm(known[piece[0]] - known[piece[1]]))
            tol = max(1e-7, value * 1e-4)   # тот же допуск, что у гейта
            if abs(actual - value) > tol:
                continue
            if tuple(piece) in have:
                continue
            out.append({"pts": piece, "text": f"{value:g}", "layer": "aux"})
    return out


def _result_marks(value, known, alias, why, visible, plan, referenced, aux_drawn, derivable):
    """Числовые подписи результата построения (data["result_marks"]).

    Контракт «никаких непроверенных подписей»: каждая длина сверяется с чертежом
    (допуск тот же, что у гейта: max(1e-7, |v|·1e-4)), имеет основание (отрезок
    нарисован построением или является куском разделённого им отрезка) И
    доказуема — выводится из теоремы или данного (derivable): центроид делит
    медиану 2:1, данная длина dist-ограничением. Число, случайно совпавшее с
    одним решением на постороннем или неопределённом построением отрезке,
    результатом построения не считается. Неверная или безосновательная подпись
    отбрасывается с причиной (в why для перепостроения и в notes для
    пользователя), а не валит весь чертёж и не появляется без проверки."""
    from .gates import numeric_mark_value

    def drop(reason):
        if why is not None:
            why.append(reason)
        plan.notes = ((plan.notes + " ") if plan.notes else "") + reason

    out: list[dict] = []
    if not isinstance(value, list):
        return out
    for mark in value[:12]:
        if not isinstance(mark, dict):
            continue
        pts = list(mark.get("pts") or [])
        text = str(mark.get("text") or "").strip()
        if len(pts) != 2 or not text:
            continue
        pts = [alias.get(a, a) for a in pts]
        if not all(a in known for a in pts):
            drop("результат-подпись на неизвестных точках: " + ",".join(pts))
            continue
        wanted = _numeric_label(text)
        if wanted is None:
            drop(f"результат-подпись не число: {text!r} — отброшена")
            continue
        if "=" in text:                # «AM = 6» — имя отрезка рендер добавит сам
            text = f"{wanted:g}"
        actual = float(np.linalg.norm(known[pts[0]] - known[pts[1]]))
        tol = max(1e-7, abs(wanted) * 1e-4)   # тот же допуск, что у гейта
        if abs(actual - wanted) > tol:
            drop(f"результат-подпись {','.join(pts)} {text!r} не сходится "
                 f"(измерено {actual:.6g}) — отброшена")
            continue
        if not _mark_has_basis(pts, visible, known, referenced, aux_drawn):
            drop("результат-подпись без основания (отрезок построением не тронут): "
                 + ",".join(pts) + " — отброшена")
            continue
        proven = derivable.get(frozenset(pts))
        if proven is None or abs(proven - wanted) > max(1e-7, abs(proven) * 1e-4):
            drop("результат-подпись не доказана (нет теоремы или данного): "
                 + ",".join(pts) + " — отброшена")
            continue
        out.append({"pts": pts, "text": text, "layer": "aux"})
    return out


def _mark_has_basis(pts, visible, known, referenced, aux_drawn):
    """Основание подписи результата: отрезок нарисован построением (aux_drawn)
    или является куском нарисованного отрезка, причём точка деления — та, которой
    построение пользуется (referenced). Медиана AA1 делится центроидом G на
    куски AG и GA1 — если построение ссылается на G, эти куски имеют основание."""
    if frozenset(pts) in aux_drawn or frozenset(pts) in visible:
        return frozenset(pts) in aux_drawn
    for seg in visible:
        a, b = (known[n] for n in seg)
        d = b - a
        length = float(np.linalg.norm(d))
        if length < 1e-12:
            continue
        tol = 1e-6 * length
        inside = []
        for name, pt in zip(pts, (known[pts[0]], known[pts[1]])):
            t = min(1.0, max(0.0, float((pt - a) @ d) / (length * length)))
            if float(np.linalg.norm(pt - (a + t * d))) > tol:
                inside = []
                break
            if 0.0 < t < 1.0:          # конец, лежащий строго внутри отрезка
                inside.append(name)
        if inside and all(n in referenced for n in inside):
            return True
    return False


def apply_aux(plan, coords: dict, data, why: list | None = None, *, point_aliases=None) -> tuple | None:
    """Validate and execute an auxiliary plan. Returns (plan, coords) or None.

    Every refusal appends a short human-readable reason to `why` (if given): a silent
    refusal used to leave the drawing without construction and nobody knew why."""
    def no(reason):
        if why is not None:
            why.append(reason)
        return None

    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        return no("ответ не в формате шагов")
    data = _clean_names(data)
    if len(data["steps"]) > MAX_NEW_POINTS:
        return no(f"больше {MAX_NEW_POINTS} новых точек")
    known = {k: np.asarray(v, float) for k, v in coords.items()}
    # Эксперт называет новые точки своими именами: если перевод в шаги их теряет
    # или переименовывает, пользователь видит не то, о чём написано в ответе.
    expect = {n for n in introduced_names(data.get("_expert_text"))
              if n not in known and n not in plan.points}
    pts = np.array(list(known.values()))
    span = float(np.max(np.ptp(pts, axis=0))) if len(pts) else 0.0
    if span <= 1e-9:
        return no("чертёж вырожден")
    centre = pts.mean(axis=0)
    new: list[Construction] = []
    # Новая точка, совпавшая с уже существующей, — не ошибка, а результат построения:
    # «D на BC с AD = AC» при ∠C = 60° даёт ровно середину M. Такая точка становится
    # псевдонимом существующей: шаги и отрезки ниже ссылаются на настоящую точку.
    alias: dict[str, str] = {}
    bad_steps: list = []
    steps = _expand_steps(data["steps"], set(known) | set(plan.points), bad_steps)
    if steps is None:
        return no("шаги не разобраны — " + (bad_steps[0] if bad_steps else "неизвестная форма"))
    for step in steps:
        if not isinstance(step, dict):
            return no("шаг не объект")
        op, out, args = step.get("op"), step.get("out"), step.get("args")
        value = step.get("value")
        if isinstance(args, list):
            args = [alias.get(a, a) if isinstance(a, str) else a for a in args]
        if op not in ALLOWED:
            return no(f"операция «{op}» не поддерживается")
        if not isinstance(out, str) or not _NAME.fullmatch(out) \
                or (out in plan.points and out not in known) \
                or not isinstance(args, list):
            return no(f"имя новой точки «{out}» занято или недопустимо")
        need, needs_value = ALLOWED[op]
        if len(args) != need:
            return no(f"{op}: нужно {need} точек, дано {len(args)}")
        missing = [a for a in args if not (isinstance(a, str) and a in known)]
        if missing:
            return no(f"{op}: на чертеже нет точек {', '.join(map(str, missing))}")
        if needs_value:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                return no(f"{op}: нужно число value")
            if op == "divide_segment" and not -3 <= value <= 4:
                return no("divide_segment: value вне [-3, 4]")
            if op in ("parallel_point", "homothety") and not -4 <= value <= 4:
                return no(f"{op}: value вне [-4, 4]")
            if op in _ROOT_OPS and value not in _ROOT_OPS[op]:
                return no(f"{op}: value должно быть одним из {_ROOT_OPS[op]}")
        else:
            value = None
        try:
            p = np.asarray(OPS[op](*[known[a] for a in args], value=value), dtype=float).reshape(2)
        except Exception:  # noqa: BLE001 - degenerate step
            return no(f"{op}({', '.join(args)}): построение невозможно на этом чертеже")
        if not np.all(np.isfinite(p)) or float(np.linalg.norm(p - centre)) > 3.0 * span:
            return no(f"точка {out} далеко за пределами чертежа")
        existing = alias.get(out, out)
        if existing in known:
            if float(np.linalg.norm(p - known[existing])) >= 1e-6 * span:
                return no(f"имя {out} уже занято другой точкой")
            continue
        same = next((name for name, q in known.items()
                     if float(np.linalg.norm(p - q)) < 1e-6 * span), None)
        if same is not None:
            alias[out] = same
            continue
        known[out] = p
        new.append(Construction(op=op, out=out, args=list(args),
                                value=float(value) if value is not None else None))

    missing = expect - {c.out for c in new} - alias.keys()
    if missing:
        return no("в ответе эксперта названа точка " + ", ".join(sorted(missing))
                  + ", но в шагах она не построена")

    names = set(known)

    def unalias(value):
        if not isinstance(value, list):
            return value
        out_pairs = []
        for item in value:
            if isinstance(item, list):
                item = [alias.get(n, n) if isinstance(n, str) else n for n in item]
                if len(item) == 2 and item[0] == item[1]:
                    continue        # отрезок схлопнулся в точку
            out_pairs.append(item)
        return out_pairs

    segments = _pair_list(unalias(data.get("aux_segments")), names)
    extensions = _pair_list(unalias(data.get("aux_extensions")), names)
    # A continuation "PQ beyond Q up to a new point R" is just the segment QR.
    for p, q in extensions:
        for c in new:
            r = known[c.out]
            d = known[q] - known[p]
            v = r - known[q]
            if float(d @ v) > 0 and abs(d[0] * v[1] - d[1] * v[0]) <= 1e-7 * float(d @ d) ** 0.5 * span:
                segments.append([q, c.out])
    extensions = []
    # The continuation created by a reflection or an extension must be visible.
    for c in new:
        if c.op == "reflect_point":
            segments.append([c.args[1], c.out])
        elif c.op == "divide_segment" and (c.value or 0) > 1:
            segments.append([c.args[1], c.out])
    lines = _pair_list(unalias(data.get("aux_lines")), names, 4)
    circles = _pair_list(unalias(data.get("aux_circles")), names, 2)
    # Окружность, нужная лишь для построения точки пересечения (D на BC с AD = AC),
    # целиком занимает весь чертёж и прячет саму фигуру. Вместо неё рисуется дуга
    # той же окружности от исходной точки радиуса до построенной точки: равенство
    # радиусов видно, фигура — тоже.
    arcs: list[dict] = []
    for c in new:
        if c.op in ("line_circle", "line_circle_other"):
            discs = [(c.args[2], c.args[3])]
        elif c.op == "circle_circle":
            discs = [(c.args[0], c.args[1]), (c.args[2], c.args[3])]
        else:
            continue
        for centre_name, radius_pt in discs:
            kept = [k for k in circles if not (k[0] == centre_name and k[1] in (radius_pt, c.out))]
            if len(kept) != len(circles) and radius_pt != c.out:
                arcs.append({"center": centre_name, "start": radius_pt, "end": c.out, "layer": "aux"})
            circles = kept
    have_now = {frozenset(s) for s in plan.draw.segments + plan.draw.aux_segments}
    fresh = [s for s in segments if frozenset(s) not in have_now]
    if not (fresh or extensions or lines or circles or arcs):
        if alias:
            return no("построение совпадает с уже нарисованным: "
                      + ", ".join(f"{k} = {v}" for k, v in alias.items()))
        return no("нет ни одного отрезка, прямой или окружности для рисования")
    expect = data.get("_expect_collinear")
    if expect:
        a, b, c = (known[alias.get(n, n)] for n in expect)
        d = b - a
        if abs(d[0] * (c - a)[1] - d[1] * (c - a)[0]) > 2e-2 * float(d @ d) ** 0.5 * span:
            return no("ожидаемая коллинеарность не выполняется")

    plan = copy.deepcopy(plan)
    draw = plan.draw
    for c in new:
        plan.points.append(c.out)
        plan.constructions.append(c)
    used = {n for grp in (segments, extensions, lines, circles) for pr in grp for n in pr}
    used |= {arc[k] for arc in arcs for k in ("start", "end")}
    for c in new:
        if c.out in used:
            draw.aux_points.append(c.out)
        else:
            draw.hide_labels.append(c.out)
    have = {frozenset(s) for s in draw.segments + draw.aux_segments}
    for s in segments:
        if frozenset(s) not in have:
            draw.aux_segments.append(s)
            have.add(frozenset(s))
    draw.aux_extensions += [e for e in extensions if e not in draw.aux_extensions]
    if data.get("idea") and isinstance(data["idea"], str):
        plan.notes = align_point_names(data["idea"], alias, known)[:300]
    # Результат построения строго отмечается: числовые длины, которые оно даёт,
    # — только с основанием и только на нарисованных отрезках; неверная или
    # безосновательная подпись отбрасывается с причиной, а не валит весь чертёж.
    # «Обозначить точку» — точка, на которую ссылается построение, обязана иметь
    # подпись: рендер прячет имя по сырому hide_labels даже тогда, когда точка
    # нарисована и построение ею пользуется (окружность финишер при этом оставляет,
    # и на чертеже возникает безымянная точка). Центры вспомогательных окружностей
    # и точки-свидетели радиуса — не «обозначенные» точки: имя не раскрываем.
    referenced = {n for pr in segments + extensions + lines for n in pr if n}
    referenced |= {arc.get(k) for arc in arcs for k in ("start", "end")}
    # Точки из result_marks — тоже часть построения: модель описывает ИТОГ
    # («AG = 6»), значит точка G нужна построению, даже если число не сошлось
    # и подпись отброшена. Без этого построение «провести третью медиану CC1»
    # (не ссылающееся на центроид явно) оставляло его безымянным и без меток.
    referenced |= {alias.get(n, n) for m in (data.get("result_marks") or [])
                   for n in (m.get("pts") or []) if isinstance(n, str)}
    # И связь по самой фигуре: строгий центроид, лежащий на нарисованной
    # построением прямой (третья медиана проходит через него точно), — тоже
    # часть построения. Без этого построение CC1 без result_marks оставляло
    # центроид безымянным и без итоговых меток.
    cn = _strict_centroid(plan)
    if cn and cn in known:
        for pr in list(segments) + list(lines):
            if len(pr) == 2 and pr[0] in known and pr[1] in known \
                    and _point_on_segment(known[cn], known[pr[0]], known[pr[1]]):
                referenced.add(cn)
                break
    aux_drawn = {frozenset(pr) for pr in segments + lines}
    visible_aux = {frozenset(s) for f in ("segments", "aux_segments") for s in getattr(draw, f)}
    for pr in segments:
        visible_aux.add(frozenset(pr))
    # Классический случай оформляем сами: теорема о медианах — центроид делит
    # медиану 2:1, куски выводятся из данного (dist) или числовой подписи полной
    # длины и сверяются с чертежом. Модель могла подписи результата не прислать.
    derived = _median_piece_marks(plan, known, referenced, visible_aux)
    derivable = {frozenset(m["pts"]): _numeric_label(m["text"]) for m in derived}
    derivable.update(_given_dists(plan))
    result_out = _result_marks(data.get("result_marks"), known, alias, why,
                               visible_aux, plan, referenced, aux_drawn, derivable)
    for m in result_out:
        if not any(list(x["pts"]) == m["pts"] for x in draw.length_marks):
            draw.length_marks.append(m)
    for m in derived:
        if not any(list(x["pts"]) == m["pts"] for x in draw.length_marks):
            draw.length_marks.append(m)
            result_out.append(m)
    draw.aux_lines += lines
    draw.aux_circles += circles
    draw.arcs += arcs
    referenced |= {n for m in result_out for n in m["pts"]}
    if referenced and draw.hide_labels:
        hidden_before = list(draw.hide_labels)
        draw.hide_labels = [p for p in draw.hide_labels if p not in referenced]
        if draw.hide_labels != hidden_before:
            note = ("Точка " + ", ".join(sorted(set(hidden_before) - set(draw.hide_labels)))
                    + " обозначена построением.")
            plan.notes = ((plan.notes + " ") if plan.notes else "") + note
    if alias:
        note = "Точка " + "; ".join(f"{k} совпадает с {v}" for k, v in alias.items()) + "."
        plan.notes = ((plan.notes + " ") if plan.notes else "") + note
    _verified_ticks(plan, known, new)
    if point_aliases is not None:
        point_aliases.update(alias)
    return plan, known


def _verified_ticks(plan, coords, new) -> None:
    """Equal-length ticks for equalities implied by the operation, if they hold."""
    d = plan.draw
    used = {m.get("count", 1) for m in d.equal_marks}
    pairs: list[list[tuple[str, str]]] = []
    arrays = {k: np.asarray(v, float) for k, v in coords.items()}
    span = max((float(np.linalg.norm(a - b)) for a in arrays.values() for b in arrays.values()),
               default=1.0) or 1.0
    for c in new:
        a = c.args
        if c.op in ("translate", "parallel_point") and (c.op == "translate" or c.value == 1.0):
            pairs.append([(a[0], a[1]), (c.out, a[2])])      # the translated segment first
            pairs.append([(a[1], a[2]), (a[0], c.out)])
        elif c.op == "midpoint":
            pairs.append([(a[0], c.out), (c.out, a[1])])
        elif c.op == "reflect_point":
            pairs.append([(a[1], a[0]), (a[1], c.out)])
            # Удвоение медианы: отражение A относительно середины M стороны XY даёт
            # параллелограмм AXDY, то есть XD = YA и YD = XA. Эти равенства
            # (и подписи длин, если стороны подписаны) переносятся на новые отрезки.
            centre = arrays[a[1]]
            others = [n for n in arrays if n not in (a[0], a[1], c.out)]
            for i, x in enumerate(others):
                for y in others[i + 1:]:
                    if float(np.linalg.norm(arrays[x] + arrays[y] - 2 * centre)) < 1e-6 * span:
                        pairs.append([(y, a[0]), (x, c.out)])
                        pairs.append([(x, a[0]), (y, c.out)])
    length = lambda p: float(np.linalg.norm(coords[p[0]] - coords[p[1]]))
    for group in pairs:
        if any(p[0] not in coords or p[1] not in coords for p in group):
            continue
        if max(length(p) for p in group) - min(length(p) for p in group) > 1e-6 * max(length(p) for p in group):
            continue
        # both segments must be visible to carry a mark
        visible = {frozenset(s) for f in ("segments", "aux_segments") for s in getattr(d, f)}
        if not all(frozenset(p) in visible for p in group):
            continue
        labelled = [m for m in d.length_marks if m.get("text")
                    and any(frozenset(m["pts"]) == frozenset(p) for p in group)]
        if labelled:
            # a segment already carries its length: its copy gets the same label
            text = labelled[0]["text"]
            for p in group:
                if not any(frozenset(m["pts"]) == frozenset(p) for m in d.length_marks + d.equal_marks):
                    d.length_marks.append({"pts": list(p), "text": text, "layer": "aux"})
            continue
        if any(frozenset(m["pts"]) == frozenset(p) for m in d.equal_marks + d.length_marks
               for p in group):
            continue
        count = next((n for n in (1, 2, 3) if n not in used), None)
        if count is None:
            return
        used.add(count)
        for p in group:
            d.equal_marks.append({"pts": list(p), "count": count, "layer": "aux"})


# ---------------------------------------------------------------- circles named in the text
_CIRCLE = re.compile(r"окружност\w*\s*\(?\s*([A-Z])\s*([A-Z])\s*([A-Z])\s*\)?(?![A-Za-z0-9_])")


def add_named_circles(plan, coords: dict, text: str):
    """The circle the statement names by three points, e.g. "окружности (PXQ)",
    belongs to the main drawing: build its centre exactly and draw it."""
    from .constructions import _circumcenter
    done = plan
    coords = dict(coords)
    for m in _CIRCLE.finditer(text):
        a, b, c = m.groups()
        if len({a, b, c}) != 3 or not all(n in coords for n in (a, b, c)):
            continue
        P = [np.asarray(coords[n], float) for n in (a, b, c)]
        try:
            centre = _circumcenter(*P)
        except Exception:  # noqa: BLE001 - collinear points
            continue
        r = float(np.linalg.norm(centre - P[0]))
        if not np.all(np.isfinite(centre)) or r <= 1e-9:
            continue
        drawn = False
        for k, ref in list(done.draw.circles) + list(done.draw.aux_circles):
            if k in coords and abs(np.linalg.norm(np.asarray(coords[k]) - centre)) < 1e-6 * r \
                    and abs(np.linalg.norm(np.asarray(coords[k]) - np.asarray(coords[ref])) - r) < 1e-6 * r:
                drawn = True
        if drawn:
            continue
        name = next((n for n in ("Z", "Y", "W", "V", "U", "T", "S", "R") if n not in coords
                     and n not in done.points), None)
        if name is None:
            return done, coords
        done = copy.deepcopy(done)
        done.points.append(name)
        done.constructions.append(Construction(op="circumcenter", out=name, args=[a, b, c]))
        done.draw.circles.append([name, a])
        done.draw.hide_labels.append(name)
        coords[name] = centre
    return done, coords
