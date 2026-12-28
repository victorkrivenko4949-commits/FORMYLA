"""Repair TeX in generated insights and old cards without rewriting stored data."""
import re

_MATH = re.compile(r"(?<!\\)(?:\$\$.*?(?<!\\)\$\$|\$(?:\\.|[^$\\])*\$|\\\(.*?\\\)|\\\[.*?\\\])", re.S)
_ROOT = re.compile(
    r"(?:\\root|(?<![a-zA-Z\\])(?:root|oot))\s*"
    r"(?:\{([^{}]+)\}|\[([^\]]+)\]|(\d+|[a-zA-Z]))\s*"
    r"(?:\\of\b\s*)?(?=\{)"
)
# JSON accepts the first two characters of these commands as control escapes.
_COMMANDS = (
    "root right rightarrow rangle rho rm frac forall fbox "
    "text textbf textrm times theta tan triangle to tfrac tau "
    "begin beta binom boxed bar big bigg bigl bigr boldsymbol "
    "neq ne notin nu nabla newline"
).split()
_CONTROLS = dict(zip("rftbn", "\r\f\t\b\n"))
_DAMAGED = {_CONTROLS[c[0]] + c[1:]: "\\" + c for c in _COMMANDS}
_CONTROL_RE = re.compile("(?:" + "|".join(map(re.escape, _DAMAGED)) + ")(?![a-zA-Z])")


def _repair(expr):
    expr = _CONTROL_RE.sub(lambda m: _DAMAGED[m[0]], expr)
    expr = _ROOT.sub(lambda m: r"\sqrt[" + next(x for x in m.groups() if x) + "]", expr)
    return re.sub(r"(?<![a-zA-Z\\])rac(?=\s*\{)", r"\\frac", expr)


def insight_math(value, *, answer=False):
    if not isinstance(value, str) or not value:
        return value
    if answer and not _MATH.search(value):
        return _repair(value)
    return _MATH.sub(lambda m: _repair(m[0]), value)


def repair_generated(value):
    if isinstance(value, list):
        return [repair_generated(item) for item in value]
    if isinstance(value, dict):
        return {k: insight_math(v, answer=True) if k == "answer" and isinstance(v, str)
                else repair_generated(v) for k, v in value.items()}
    return insight_math(value)


# Keep valid JSON escapes, including paired backslashes, intact. Rescue e.g.
# single-backslash sqrt or left when the model sends otherwise invalid JSON.
_INVALID_ESCAPE = re.compile(r'\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})|\\(?=[A-Za-z()[\]])')


def escape_invalid_tex(text):
    return _INVALID_ESCAPE.sub(lambda m: r"\\" if m[0] == "\\" else m[0], text)
