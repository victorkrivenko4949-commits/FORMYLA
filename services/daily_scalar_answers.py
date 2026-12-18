"""Exact, bounded comparison of one short answer to a daily exercise.

A signal for the answer field only. It never evaluates a submitted program,
checks a proof, decides a grade, or calls an external model.
"""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache
import hashlib
import json
from math import isqrt
from pathlib import Path
import re
from typing import NamedTuple

from services.daily_bank_keys import statement_key


_PROFILE = Path(__file__).resolve().parents[1] / "data/daily_scalar_answers.json"
_MAX_INPUT = 160
_MAX_REFERENCE = 1024
_MAX_STATEMENT = 8192
_MAX_TOKENS = 40
_MAX_TERMS = 4
_MAX_DIGITS = 14
_MAX_RADICAND = 1_000_000

_TOKEN = re.compile(
    r"\s+|[0-9]+(?:\.[0-9]+)?|\\(?:dfrac|tfrac|frac|sqrt|cdot|times)|sqrt|√|[-+*/(){}×·]"
)
_ROOT = ("√", "sqrt", r"\sqrt")
_FRACTION = (r"\frac", r"\dfrac", r"\tfrac")
_FOURTH = re.compile(
    r"([+-]?)(?:⁴√([0-9]{1,7})|\\sqrt\[4\]\{([0-9]{1,7})\}|"
    r"([0-9]{1,7})\^(?:\(([13])/4\)|\{([13])/4\}))"
)


@lru_cache(maxsize=1)
def _reviewed():
    try:
        data = json.loads(_PROFILE.read_bytes())
        if not isinstance(data, dict):
            return {}
        # The same exact condition in two classes must have one interpretation.
        verified = {}
        for theme in ("G5_T17", "G5_T18", "G6_T17", "G6_T18", "G6_T19", "G6_T20",
                      "G7_T16", "G7_T17", "G7_T19",
                      "G8_T16", "G8_T17", "G8_T19",
                      "G9_T05", "G9_T07", "G9_T16", "G9_T17", "G9_T18",
                      "G10_T07", "G10_T09", "G10_T16", "G10_T17",
                      "G11_T02", "G11_T05", "G11_T07", "G11_T12", "G11_T13", "G11_T15", "G11_T17",
                      "G11_T18", "G11_T20"):
            table = data.get(theme)
            if isinstance(table, dict):
                for key, entry in table.items():
                    if key in verified and verified[key] != entry:
                        verified[key] = None
                    else:
                        verified[key] = entry
        return {key: v for key, v in verified.items() if isinstance(v, dict)}
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bare(text, variable):
    if not isinstance(text, str) or not text or len(text) > _MAX_INPUT:
        raise ValueError
    s = re.sub(r"(?i)^ответ\s*:\s*", "", text.strip()).replace("−", "-")
    for start, end in ((r"\(", r"\)"), ("$", "$")):
        if s.startswith(start) and s.endswith(end):
            s = s[len(start):-len(end)].strip()
            break
    if variable is not None:
        if not isinstance(variable, str) or not re.fullmatch(r"[a-zA-Z]", variable):
            raise ValueError
        s = re.sub("^" + variable + r"\s*=\s*", "", s)
    return s.replace("{,}", ".").replace(",", ".")


def _tokenize(text):
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match:
            raise ValueError
        token = match.group()
        pos = match.end()
        if token.isspace():
            continue
        if len(tokens) == _MAX_TOKENS:
            raise ValueError
        tokens.append(token)
    return tokens


def _integer(token):
    if not token.isdecimal() or len(token) > 7 or int(token) > _MAX_RADICAND:
        raise ValueError
    return int(token)


def _root(n):
    """Return coefficient and square-free part, using at most 999 divisors."""
    if n == 0:
        return Fraction(0), 1
    coefficient = 1
    for d in range(2, isqrt(n) + 1):
        while n % (d * d) == 0:
            coefficient *= d
            n //= d * d
    return Fraction(coefficient), n


def _combine(a, b, divide):
    # A product or quotient has at most two factors and at most one radical.
    x, u = a
    y, v = b
    if u != 1 and v != 1:
        raise ValueError
    if divide:
        if not y:
            raise ValueError
        # 1/sqrt(v) = sqrt(v)/v.
        return x / (y * v), u * v
    return x * y, u * v


class _Parser:
    """Nonrecursive, full-consumption grammar. A space never joins two digits."""

    def __init__(self, text):
        self.tokens = _tokenize(text)
        self.index = 0

    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else ""

    def pop(self, expected=None):
        token = self.peek()
        if not token or (expected and token != expected):
            raise ValueError
        self.index += 1
        return token

    def factor(self):
        token = self.pop()
        if token in _ROOT:
            if self.peek() in ("(", "{"):
                opening = self.pop()
                n = _integer(self.pop())
                self.pop(")" if opening == "(" else "}")
            else:
                number = self.pop()
                if token == "sqrt" or (token == r"\sqrt" and len(number) != 1):
                    raise ValueError
                n = _integer(number)
            return _root(n)
        if not token[0].isdecimal() or len(token.replace(".", "")) > _MAX_DIGITS:
            raise ValueError
        return Fraction(token), 1

    def term(self):
        if self.peek() in _FRACTION:
            self.pop()
            self.pop("{")
            negative = self.peek() == "-"
            if negative:
                self.pop()
            numerator = self.factor()
            self.pop("}")
            self.pop("{")
            denominator = self.factor()
            self.pop("}")
            coeff, rad = _combine(numerator, denominator, True)
            return (-coeff if negative else coeff), rad
        number_first = self.peek() not in _ROOT
        first = self.factor()
        if self.peek() in ("*", "/", "×", "·", r"\cdot", r"\times"):
            divide = self.pop() == "/"
            return _combine(first, self.factor(), divide)
        if number_first and self.peek() in _ROOT:
            return _combine(first, self.factor(), False)
        return first

    def parse(self):
        # Distinct square-free roots are linearly independent over the rationals.
        terms = {}
        for i in range(_MAX_TERMS):
            sign = 1
            if self.peek() in ("+", "-"):
                sign = -1 if self.pop() == "-" else 1
            elif i:
                raise ValueError
            coeff, rad = self.term()
            terms[rad] = terms.get(rad, Fraction(0)) + sign * coeff
            if not self.peek():
                return {n: q for n, q in terms.items() if q}
        raise ValueError


class _Fourth(NamedTuple):
    sign: int
    power: Fraction


def _parse(text, variable=None):
    s = _bare(text, variable)
    special = _FOURTH.fullmatch(s)
    if special:
        sign, unicode_root, tex_root, base, p, q = special.groups()
        n = _integer(unicode_root or tex_root or base)
        power = n ** int(p or q or 1)
        return _Fourth(-1 if sign == "-" and n else 1, Fraction(power))
    return _Parser(s).parse()


def _as_fourth(value):
    if isinstance(value, _Fourth):
        return value
    if not value:
        return _Fourth(1, Fraction(0))
    if len(value) != 1:
        raise ValueError
    n, coeff = next(iter(value.items()))
    return _Fourth(-1 if coeff < 0 else 1, coeff ** 4 * n ** 2)


def compare_daily_scalar(
    user_answer: str,
    correct_answer: str,
    *,
    task_text: str = "",
    single_value: bool = False,
    variable: str | None = None,
) -> bool | None:
    """Compare one number, returning None when no reliable conclusion is possible.

    Either the statement and original answer match a reviewed bank entry, or
    the caller supplies trusted server-side metadata single_value=True.
    Never infer that metadata from a student's input. A phrase, tuple or proof
    must not be sent as a scalar reference. No grade or state changes occur.
    """
    if not isinstance(user_answer, str) or not 0 < len(user_answer) <= _MAX_INPUT:
        return None
    if not isinstance(correct_answer, str) or not 0 < len(correct_answer) <= _MAX_REFERENCE:
        return None
    if not isinstance(task_text, str) or len(task_text) > _MAX_STATEMENT:
        return None
    try:
        entry = _reviewed().get(_sha(statement_key(task_text))) if task_text else None
        if entry is not None:
            if not isinstance(entry, dict) or entry.get("answer_sha256") != _sha(correct_answer):
                return None
            correct_answer = entry.get("canonical")
            variable = entry.get("variable")
        elif single_value is not True:
            return None
        expected = _parse(correct_answer, variable)
        entered = _parse(user_answer, variable)
        if isinstance(expected, _Fourth) or isinstance(entered, _Fourth):
            return _as_fourth(expected) == _as_fourth(entered)
        return entered == expected
    except (ValueError, ZeroDivisionError):
        return None
