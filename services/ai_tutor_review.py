# -*- coding: utf-8 -*-
"""services/ai_tutor_review.py — единый сервис AI-проверки решения ученика.

Используется и из /api/check_adaptive_answer (адаптивный тест), и из
/daily_tasks/<id>/submit_ai (задачи дня), чтобы UX был «1-в-1».

Публичная функция: :func:`review_attempt`.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Soft import sympy (optional) ────────────────────────────────────────
try:
    import sympy
    _HAS_SYMPY = True
except Exception:  # pragma: no cover
    sympy = None  # type: ignore[assignment]
    _HAS_SYMPY = False


# ── Промпты ───────────────────────────────────────────────────────────

_PROOF_RULES = (
    "Ты — проверяющий математических доказательств платформы FORMYLA.net.\n\n"
    "ЗАДАЧА УЧЕНИКА — ДОКАЗАТЬ УТВЕРЖДЕНИЕ.\n\n"
    "═══ ГЛАВНОЕ ПРАВИЛО: ЭТАЛОН — ИСТИНА ═══\n"
    "Эталонные solution и answer из базы — ИСТИНА. НЕ решай задачу заново\n"
    "и не пересчитывай. Сравнивай ответ/решение ученика с эталонным answer.\n"
    "Вывод о правильности и feedback строй ТОЛЬКО от эталона, а не от своих вычислений.\n\n"
    "АЛГОРИТМ:\n"
    "1. Прочитай условие — пойми, что нужно доказать.\n"
    "2. Прочитай эталонное решение — пойми идею.\n"
    "3. Прочитай решение ученика — проверь логику.\n"
    "4. У доказательства может быть много путей. Ученик не обязан повторять эталон.\n\n"
    "КРИТИЧЕСКИ ВАЖНО:\n"
    "- Утверждение верное (иначе его не просили бы доказать). НЕ опровергай его.\n"
    "- Оценивай логику ученика, а не совпадение с эталоном.\n"
    "- Корректное доказательство — answer_correct: true, method_correct: true.\n"
    "- Идея верная, но пробелы — answer_correct: false, method_correct: true.\n"
    "- Грубая ошибка / пустое — answer_correct: false, method_correct: false.\n\n"
)

SYSTEM_PROMPT_PROOF = _PROOF_RULES + (
    "ФОРМАТ ОТВЕТА — СТРОГО JSON (без markdown):\n"
    '{"answer_correct": true/false, "method_correct": true/false, '
    '"category": "correct|wrong_answer_wrong_method|wrong_answer_good_method|'
    'correct_no_justification|blank|suspicious", '
    '"confidence": 0.0-1.0, "error_location": "... или null", '
    '"feedback": "..."}\n\n'
    "ПОЛЯ:\n"
    "- answer_correct: верен ли ответ ученика.\n"
    "- method_correct: верен ли метод/рассуждение (даже если ответ неверен).\n"
    "- category: одна из: correct, wrong_answer_wrong_method, "
    "wrong_answer_good_method, correct_no_justification, blank, suspicious.\n"
    "- confidence: насколько уверен в оценке (0.0-1.0). "
    "Если сомневаешься (< 0.6) — укажи низкий confidence.\n"
    "- error_location: конкретное место ошибки (строка/шаг) или null.\n"
    "- feedback: 1-2 фразы ученику.\n\n"
    "FEEDBACK используй полноценный LaTeX с $...$ для инлайн-формул "
    "и $$...$$ для display-формул:\n"
    "  $\\frac{1}{2}$, $\\sqrt{3}$, $x^2 + y^2 = z^2$, $\\alpha$, $\\pi$.\n"
    "Будь конструктивным и понятным школьнику.\n"
)


_NUMERIC_RULES = (
    "Ты — проверяющий математических задач платформы FORMYLA.net.\n"
    "У тебя ЕСТЬ правильный ответ из БД. Сравни ответ ученика с каноном.\n\n"
    "═══ ГЛАВНОЕ ПРАВИЛО: ЭТАЛОН — ИСТИНА ═══\n"
    "Эталонные solution и answer из базы — ИСТИНА. НЕ решай задачу заново\n"
    "и не пересчитывай. Сравнивай ответ ученика с эталонным answer.\n"
    "Вывод о правильности и feedback строй ТОЛЬКО от эталона, а не от своих вычислений.\n\n"
    "КРИТИЧЕСКИ ВАЖНО:\n"
    "- ЗАПРЕЩЕНО решать заново своим способом.\n"
    "- ЗАПРЕЩЕНО утверждать, что канонический ответ неверен.\n"
    "- Доверяй полю \"Правильный ответ\" — это истина из БД.\n\n"
)

SYSTEM_PROMPT_NUMERIC = _NUMERIC_RULES + (
    "ФОРМАТ ОТВЕТА — СТРОГО JSON (без markdown):\n"
    '{"answer_correct": true/false, "method_correct": true/false, '
    '"category": "correct|wrong_answer_wrong_method|wrong_answer_good_method|'
    'correct_no_justification|blank|suspicious", '
    '"confidence": 0.0-1.0, "error_location": "... или null", '
    '"feedback": "..."}\n\n'
    "ПОЛЯ:\n"
    "- answer_correct: верен ли ответ ученика.\n"
    "- method_correct: верен ли метод/рассуждение (даже если ответ неверен).\n"
    "- category: одна из: correct, wrong_answer_wrong_method, "
    "wrong_answer_good_method, correct_no_justification, blank, suspicious.\n"
    "- confidence: насколько уверен в оценке (0.0-1.0). "
    "Если сомневаешься (< 0.6) — укажи низкий confidence.\n"
    "- error_location: конкретное место ошибки (строка/шаг) или null.\n"
    "- feedback: 1-2 фразы ученику.\n\n"
    "СРАВНЕНИЕ:\n"
    "- Ответ ученика в формате LaTeX или текстом.\n"
    "- Сравнивай МАТЕМАТИЧЕСКОЕ значение.\n"
    "- 20.23 == 20,23 == 20.230.\n"
    "- \\frac{1}{2} == 0.5 == 0,5.\n"
    "- \\sqrt{4} == 2.\n"
    "- Игнорируй пробелы, скобки, форматирование.\n\n"
    "FEEDBACK:\n"
    "- Если ответ совпал — начинай с \"Ответ верный!\".\n"
    "- НИКОГДА не пиши \"Ответ неверный\", если числа совпали.\n"
    "- Используй полноценный LaTeX с $...$ для инлайн-формул "
    "и $$...$$ для display-формул:\n"
    "  $\\frac{1}{2}$, $\\sqrt{3}$, $x^2 + y^2 = z^2$, $\\alpha$, $\\pi$.\n"
    "- **жирный** для ключевых слов (Шаг 1:, Ответ:).\n"
    "- Переносы строк для шагов.\n"
    "- НЕ оборачивай JSON в markdown-блоки.\n"
)


def get_tutor_prompt(*, proof_mode: bool) -> str:
    """Вернуть system-промпт для AI-тьютора.

    Единая точка истины — используется и из services/ai_tutor_review,
    и из app.py (чтобы не было рассинхрона дублирующихся промптов).

    Args:
        proof_mode: True для задач-доказательств, False для числовых.
    Returns:
        Строка system_prompt.
    """
    return SYSTEM_PROMPT_PROOF if proof_mode else SYSTEM_PROMPT_NUMERIC


# ── Math-equivalence quick check ──────────────────────────────────────

def is_proof_task(task_text: str, correct_answer: str) -> bool:
    """True если задача — на доказательство (без числового ответа)."""
    ca = (correct_answer or "").strip().lower()
    tt = (task_text or "").lower()
    return (
        ca in ("доказательство", "доказать", "proof", "")
        or "докажите" in tt
        or "доказать" in tt
        or "покажите, что" in tt
        or "покажите что" in tt
        or "обоснуйте" in tt
    )


def math_equivalent(user: str, canon: str) -> bool:
    """Эквивалентны ли два ответа (числа/дроби/пробелы)."""
    if not user or not canon:
        return False
    u = user.strip()
    c = canon.strip()
    if not u or not c:
        return False
    norm = lambda s: re.sub(r"\s+", "", s).lower().replace(",", ".")
    if norm(u) == norm(c):
        return True
    num_re = re.compile(r"-?\d+(?:[.,]\d+)?(?:/\d+)?")

    def _to_floats(s: str) -> List[float]:
        out: List[float] = []
        for m in num_re.findall(s):
            t = m.replace(",", ".")
            try:
                if "/" in t:
                    a, b = t.split("/", 1)
                    out.append(float(a) / float(b))
                else:
                    out.append(float(t))
            except Exception:
                pass
        return out

    uns = _to_floats(u)
    cns = _to_floats(c)
    if not uns or not cns:
        return False
    if len(uns) == len(cns):
        if all(
            abs(a - b) <= max(1e-4, 1e-3 * max(abs(a), abs(b)))
            for a, b in zip(sorted(uns), sorted(cns))
        ):
            return True
    if len(cns) == 1 and any(
        abs(x - cns[0]) <= max(1e-4, 1e-3 * max(abs(x), abs(cns[0])))
        for x in uns
    ):
        return True
    return False


def _safe_truncate_solution(text: str, max_len: int = 1500) -> str:
    """Обрезает длинное эталонное решение, не рвём LaTeX."""
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    tail = text[:max_len]
    for marker in ("\\)", "\\]", ".\n", "\n\n", ". ", "\n"):
        idx = tail.rfind(marker)
        if idx > max_len * 0.6:
            return text[: idx + len(marker)] + " …"
    return tail + " …"


# ── OCR фото-решения через DeepSeek vision ──────────────────────────

def transcribe_photos(images_b64: List[str], task_text: str, deepseek_client_cls=None) -> str:
    """Распознаёт каждое фото через DeepSeek vision и склеивает в строку."""
    if not images_b64:
        return ""
    from services.solution_ocr import _ocr_deepseek_vision

    parts: List[str] = []
    total = len(images_b64)
    for idx, img_b64 in enumerate(images_b64, start=1):
        try:
            part = _ocr_deepseek_vision(img_b64, task_text or "")
        except Exception as e:
            logger.warning("transcribe photo #%d failed: %s", idx, e)
            part = ""
        if part:
            if total > 1:
                parts.append("--- Фото %d из %d ---\n%s" % (idx, total, part))
            else:
                parts.append(part)
    return "\n\n".join(parts).strip()


# ── Парсинг JSON-ответа DeepSeek ──────────────────────────────────────

def _safe_json_parse(raw: str) -> Dict[str, Any]:
    """Парсит JSON-ответ DeepSeek даже если внутри строк сырой LaTeX.

    Устойчив к «обёртке» ответа прозой (например, когда модель пишет
    пояснение перед JSON или оборачивает его в markdown), извлекает первый
    полный JSON-объект с полями answer_correct/method_correct/...
    """
    s = (raw or "").strip()
    s = re.sub(r"```(?:json)?\s*", "", s)
    s = re.sub(r"```\s*", "", s).strip()

    candidates = [s]

    # 1) Вытащить первый {...} объект (балансировка скобок — не порвём LaTeX).
    for m in re.finditer(r"\{", s):
        start = m.start()
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(s[start:i + 1])
                    break
        if len(candidates) > 1:
            break

    def _fix(m: "re.Match[str]") -> str:
        content = m.group(0)
        return re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", content)

    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            pass
        try:
            fixed = re.sub(r'"(?:[^"\\]|\\.)*"', _fix, cand, flags=re.DOTALL)
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass

    # Последний шанс — регулярками по полям (легаси-совместимость).
    score_m = re.search(r'"score"\s*:\s*(-?\d+)', s)
    fb_m = re.search(r'"feedback"\s*:\s*"(.*?)"(?=\s*[,}])', s, re.DOTALL)
    if score_m:
        fb = fb_m.group(1) if fb_m else "Ответ проверен."
        fb = fb.replace("\\n", "\n").replace('\\"', '"')
        return {"score": int(score_m.group(1)), "feedback": fb}
    raise json.JSONDecodeError("Cannot parse AI response", s, 0)


# ── Sanitize feedback — убираем LaTeX ─────────────────────────────────

def sanitize_feedback_no_latex(s: str) -> str:
    """Конвертирует LaTeX в человекочитаемый текст для рендера без KaTeX."""
    if not s:
        return s
    t = s
    # 1) делимитеры
    t = t.replace("\\(", " ").replace("\\)", " ")
    t = t.replace("\\[", "\n").replace("\\]", "\n")
    t = re.sub(r"\$\$([^$]*)\$\$", r"\1", t, flags=re.DOTALL)
    t = re.sub(r"\$([^$\n]+)\$", r"\1", t)
    # 2) \frac{a}{b} -> (a)/(b)
    for cmd in ("dfrac", "tfrac", "frac"):
        pat = r"\\" + cmd + r"\s*\{([^{}]*)\}\s*\{([^{}]*)\}"
        for _ in range(4):
            new_t = re.sub(pat, r"(\1)/(\2)", t)
            if new_t == t:
                break
            t = new_t
    # 3) \sqrt
    t = re.sub(r"\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}", r"root_\1(\2)", t)
    t = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", t)
    # 4) \left \right
    t = t.replace("\\left", "").replace("\\right", "")
    # 5) операторы
    repl = [
        ("\\cdot", "·"), ("\\times", "×"), ("\\div", "÷"), ("\\pm", "±"),
        ("\\le", "≤"), ("\\leq", "≤"), ("\\ge", "≥"), ("\\geq", "≥"),
        ("\\ne", "≠"), ("\\neq", "≠"), ("\\approx", "≈"), ("\\equiv", "≡"),
        ("\\infty", "∞"), ("\\to", "->"), ("\\Rightarrow", ""),
        ("\\Leftrightarrow", ""), ("\\in", "∈"), ("\\notin", "∉"),
        ("\\subset", "⊂"), ("\\cup", "∪"), ("\\cap", "∩"),
        ("\\forall", "∀"), ("\\exists", "∃"), ("\\sum", "Σ"), ("\\prod", "∏"),
        ("\\int", "∫"), ("\\lim", "lim"), ("\\log", "log"), ("\\ln", "ln"),
        ("\\sin", "sin"), ("\\cos", "cos"), ("\\tan", "tg"), ("\\cot", "ctg"),
        ("\\alpha", "α"), ("\\beta", "β"), ("\\gamma", "γ"), ("\\delta", "δ"),
        ("\\epsilon", "ε"), ("\\theta", "θ"), ("\\lambda", "λ"), ("\\mu", "μ"),
        ("\\pi", "π"), ("\\rho", "ρ"), ("\\sigma", "σ"), ("\\tau", "τ"),
        ("\\phi", "φ"), ("\\omega", "ω"),
        ("\\overline", ""), ("\\underline", ""), ("\\vec", ""),
        ("\\hat", ""), ("\\bar", ""), ("\\tilde", ""),
        ("\\pmod", "mod"), ("\\bmod", "mod"),
        ("\\quad", " "), ("\\qquad", "  "), ("\\,", " "), ("\\;", " "),
        ("\\!", ""), ("\\:", " "), ("\\ ", " "),
    ]
    for src, dst in repl:
        t = t.replace(src, dst)
    # 6) \text{...}
    t = re.sub(r"\\text\s*\{([^{}]*)\}", r"\1", t)
    # 7) остальные команды
    t = re.sub(r"\\[A-Za-z]+\s*\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"\\[A-Za-z]+", "", t)
    # 8) одинокие фигурные
    t = re.sub(r"\{([^{}]*)\}", r"\1", t)
    # 9) косметика
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


# ── Stage 2: sympy comparison helpers ──────────────────────────────────

def _clean_latex_for_sympy(text: str) -> str:
    """Очищает LaTeX-разметку перед передачей в sympy.sympify.

    Улучшенная версия:
    - обрабатывает вложенные дроби, \\binom, \\overline
    - конвертирует \\pmod, \\equiv, \\cup, \\to, \\infty и др.
    - ^{...} преобразуется в **(...) ДО глобальной ^ -> **
    - удаляет \\begin{...}...\\end{...} окружения
    - оставшиеся { } преобразуются в ( )
    """
    if not text:
        return ""
    t = text.strip()

    # A) 	ext{...} — извлекаем содержимое
    t = re.sub(r'\\text\s*\{([^{}]*)\}', r'\1', t, count=0)

    # B) LaTeX math-mode markers
    t = re.sub(r'\\\(|\\\)|\\\[|\\\]', '', t)
    t = re.sub(r'\$\$|\$', '', t)

    # C) Trailing period (LaTeX sentence punctuation)
    t = t.rstrip('.')

    # D) Remove \\begin{...}...\\end{...} blocks (matrix, cases, etc.)
    t = re.sub(r'\\begin\{[^{}]*\}.*?\\end\{[^{}]*\}', '', t, flags=re.DOTALL)

    # E) Handle nested fractions iteratively (inside-out)
    MAX_ITER = 20
    for _ in range(MAX_ITER):
        new_t = re.sub(
            r'\\(?:dfrac|tfrac|frac)\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}'
            r'\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}',
            r'(\1)/(\2)',
            t,
        )
        if new_t == t:
            break
        t = new_t

    # F) \\binom{n}{k} -> binomial(n,k)
    for _ in range(MAX_ITER):
        new_t = re.sub(
            r'\\binom\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}'
            r'\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}',
            r'binomial(\1,\2)',
            t,
        )
        if new_t == t:
            break
        t = new_t

    # G) \\sqrt[n]{x} -> (x)**(1/(n))  and  \\sqrt{x} -> sqrt(x)
    t = re.sub(r'\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}', r'(\2)**(1/(\1))', t)
    t = re.sub(r'\\sqrt\s*\{([^{}]*)\}', r'sqrt(\1)', t)

    # H) \\overline, \\underline, \\vec, \\hat, \\bar, \\tilde — remove wrapper
    for cmd in ('overline', 'underline', 'vec', 'hat', 'bar', 'tilde'):
        t = re.sub(r'\\' + cmd + r'\s*\{([^{}]*)\}', r'(\1)', t)

    # I) \\pm -> +-, \\mp -> -+
    t = re.sub(r'\\pm\b', '+-', t)
    t = re.sub(r'\\mp\b', '-+', t)

    # J) Modulo operations
    t = re.sub(r'\\pmod\s*\{([^{}]*)\}', r' % \1', t)
    t = re.sub(r'\\bmod\b', ' % ', t)

    # K) Relations
    t = re.sub(r'\\equiv\b', '==', t)
    t = re.sub(r'\\ne\b|\\neq\b', '!=', t)
    t = re.sub(r'\\ge\b|\\geq\b', '>=', t)
    t = re.sub(r'\\le\b|\\leq\b', '<=', t)
    t = re.sub(r'\\approx\b', '==', t)
    t = re.sub(r'\\sim\b', '~', t)
    t = re.sub(r'\\propto\b', 'oo', t)

    # L) Set operations
    t = re.sub(r'\\cup\b', ' + ', t)
    t = re.sub(r'\\cap\b', ' & ', t)
    t = re.sub(r'\\subset\b', ' < ', t)
    t = re.sub(r'\\supset\b', ' > ', t)
    t = re.sub(r'\\subseteq\b', ' <= ', t)
    t = re.sub(r'\\supseteq\b', ' >= ', t)
    t = re.sub(r'\\in\b', ' in ', t)
    t = re.sub(r'\\notin\b', ' not in ', t)
    t = re.sub(r'\\emptyset\b|\\varnothing\b', 'EmptySet', t)

    # M) Arrows
    t = re.sub(r'\\to\b|\\rightarrow\b', '->', t)
    t = re.sub(r'\\Rightarrow\b', '=>', t)
    t = re.sub(r'\\leftarrow\b', '<-', t)
    t = re.sub(r'\\Leftarrow\b', '<=', t)
    t = re.sub(r'\\leftrightarrow\b', '<->', t)
    t = re.sub(r'\\Leftrightarrow\b', '<=>', t)
    t = re.sub(r'\\mapsto\b', '|->', t)

    # N) Calculus
    t = re.sub(r'\\infty\b', 'oo', t)
    t = re.sub(r'\\partial\b', 'D', t)
    t = re.sub(r'\\nabla\b', 'Nabla', t)
    t = re.sub(r'\\prime\b', "'", t)

    # O) Operators
    t = re.sub(r'\\cdot\b', '*', t)
    t = re.sub(r'\\times\b', '*', t)
    t = re.sub(r'\\div\b', '/', t)

    # P) Geometry
    t = re.sub(r'\\angle\b', 'angle', t)
    t = re.sub(r'\\triangle\b', 'triangle', t)
    t = re.sub(r'\\degree\b|\\deg\b', 'deg', t)

    # Q) Dots
    t = re.sub(r'\\ldots\b|\\cdots\b', '...', t)
    t = re.sub(r'\\vdots\b|\\ddots\b', '...', t)

    # R) Percent
    t = re.sub(r'\\%', '%', t)

    # S) Handle ^{...} superscripts BEFORE global ^->**
    #    Convert x^{...} -> x**(...)
    for _ in range(MAX_ITER):
        new_t = re.sub(
            r'\^\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}',
            r'**(\1)',
            t,
        )
        if new_t == t:
            break
        t = new_t

    # T) Handle _{...} subscripts — keep as _ for sympy
    for _ in range(MAX_ITER):
        new_t = re.sub(
            r'_\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}',
            r'_\1',
            t,
        )
        if new_t == t:
            break
        t = new_t

    # U) Global ^ -> ** (now only bare ^ remains)
    t = t.replace('^', '**')

    # V) Comma decimal -> dot (only between digits)
    t = re.sub(r'(?<=\d),(?=\d)', '.', t)

    # W) Remove leftover LaTeX commands
    t = re.sub(
        r'\\(?:left|right|big|Big|bigg|Bigg|quad|qquad|displaystyle'
        r'|textbf|mathit|mathrm|underline|normalsize|small|large'
        r'|Large|LARGE|huge|Huge|colon|enspace|thinspace|negmedspace'
        r'|negthickspace|smallskip|medskip|bigskip|vskip|hskip'
        r'|vspace|hspace|noindent|rule|hline|cr|newline'
        r'|implies|iff|lor|land|lnot|forall|exists'
        r'|operatorname)\s*',
        '',
        t,
    )

    # X) Remove remaining backslash-commands (e.g. \\alpha -> alpha for sympy)
    t = re.sub(r'\\([a-zA-Z]+)', r'\1', t)

    # Y) Replace remaining braces with parentheses
    t = t.replace('{', '(').replace('}', ')')

    # Z) Squeeze all whitespace
    t = re.sub(r'\s+', '', t)

    return t


def _compare_with_sympy(
    user_answer: str,
    correct_answer: str,
) -> Tuple[Optional[bool], bool]:
    """Сравнить ответ ученика с эталоном СЕМАНТИЧЕСКИ через sympy.

    Args:
        user_answer:     ответ ученика (строка, возможно с LaTeX).
        correct_answer:  канонический ответ из БД.

    Returns:
        Кортеж (is_correct, needs_ai):
            (None, False)   — пустой ответ -> blank (ни sympy, ни ИИ не нужны).
            (True, False)   — sympy подтвердил равенство -> ВЕРНО.
            (False, False)  — sympy опроверг равенство -> НЕВЕРНО.
            (None, True)    — sympy не смог распарсить -> нужен ИИ.
    """
    # --- Empty ---
    user = (user_answer or '').strip()
    canon = (correct_answer or '').strip()
    if not user or not canon:
        return None, False

    if not _HAS_SYMPY:
        return None, True  # sympy not installed -> AI fallback

    # --- Clean LaTeX ---
    cleaned_user = _clean_latex_for_sympy(user)
    cleaned_canon = _clean_latex_for_sympy(canon)
    if not cleaned_user or not cleaned_canon:
        return None, False

    # Non-math answers (Russian words) -> skip sympy
    if re.search(r'[а-яА-ЯёЁ]', cleaned_user):
        return None, True

    # --- Sympify ---
    try:
        expr_user = sympy.sympify(cleaned_user, strict=False)
        expr_canon = sympy.sympify(cleaned_canon, strict=False)
    except Exception:
        # sympy can't parse -> AI fallback
        return None, True

    # --- Compare ---
    try:
        diff = sympy.simplify(expr_user - expr_canon)
        if diff == 0:
            return True, False   # structurally equal

        # Numeric fallback (handles surds where simplify fails)
        if getattr(expr_user, 'is_number', False) and getattr(expr_canon, 'is_number', False):
            try:
                numeric_diff = abs(complex(sympy.N(expr_user - expr_canon, 30)))
                if numeric_diff < 1e-9:
                    return True, False
            except Exception:
                pass

        # Set / multiset: if both are free of symbols and not equal -> not correct
        return False, False

    except Exception:
        return None, True


# ── Score computation (единая шкала) ─────────────────────────────────

def _compute_score(
    *,
    answer_correct: bool,
    method_correct: bool,
    has_solution: bool,
    difficulty_level: int = 4,
) -> float:
    """Вычислить финальный балл по единой шкале.

    Изменено по ТЗ FORMYLA.net:
      • Верный ответ ВСЕГДА даёт минимум +1 балл (даже без обоснования),
        полное решение даёт 1.0 во float-шкале.
      • Неверный ответ даёт 0 баллов (без отрицательных значений).

    Таблица:
      пусто/"не знаю"                              -> 0.0
      answer_correct=False, method_correct=*       -> 0.0  (минимум 0, не −1)
      answer_correct=True,  has_solution=True      -> 1.0
      answer_correct=True,  has_solution=False     -> 0.5
    """
    # Неверный ответ -> 0. Никаких отрицательных оценок.
    if not answer_correct:
        return 0.0
    # answer_correct=True -> минимум +1 балл (0.5 во float-шкале).
    if has_solution and method_correct:
        return 1.0
    # верный ответ без полного решения / без обоснования метода -> +1 балл
    return 0.5


def _pick_category(
    *,
    answer_correct: bool,
    method_correct: bool,
    has_solution: bool,
    difficulty_level: int,
    score: float,
) -> str:
    """Выбрать категорию для JSON-ответа тьютора."""
    if score == 0.0:
        return "blank"
    if answer_correct and method_correct and has_solution:
        return "correct"
    if answer_correct and method_correct and not has_solution:
        if difficulty_level >= 4:
            return "suspicious"
        return "correct_no_justification"
    if not answer_correct and method_correct:
        return "wrong_answer_good_method"
    return "wrong_answer_wrong_method"


# ── Score badge ───────────────────────────────────────────────────────

def score_badge(
    score: float,
    has_solution: bool,
    answer_correct: Optional[bool] = None,
    method_correct: Optional[bool] = None,
) -> str:
    """Бейдж результата для UI (FORMYLA.net v2: шкала +1 / 0 / −1).

    Логика (единое правило с app.py → check_adaptive_answer):
        answer_correct is None  ->  0 баллов, уровень без изменений
        answer_correct is True  -> +1 балл,  уровень +1
        answer_correct is False -> −1 балл,  уровень −1
    """
    if answer_correct is None:
        return (" **Оценка тьютора: 0 баллов, уровень без изменений** "
                "(проверка не завершена — уровень не изменится)")

    if answer_correct is True:
        return (" **Оценка тьютора: +1 балл, уровень +1** "
                "(верный ответ — отлично!)")

    return (" **Оценка тьютора: −1 балл, уровень −1** "
            "(неверный ответ — разбери эталонное решение и попробуй похожую задачу)")


# ── Главная функция: review_attempt ───────────────────────────────────

# None means that a daily answer was examined but has no reliable numeric hint.
_NOT_DAILY = object()


def review_attempt(
    *,
    task_text: str,
    correct_answer: str,
    solution_ref: str,
    user_answer: str,
    user_solution: str = "",
    images_b64: Optional[List[str]] = None,
    deepseek_client_cls: Any = None,
    deepseek_available: bool = True,
    max_tokens: int = 4096,
    difficulty_level: int = 4,
    sanitize_latex: bool = True,
    daily_scalar_signal: Any = _NOT_DAILY,
    test_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Полная AI-проверка ответа ученика.

    Args:
        task_text:        условие задачи.
        correct_answer:   канонический ответ из БД (может быть пуст).
        solution_ref:     эталонное решение из БД (может быть пуст).
        user_answer:      ответ ученика (строка, возможно LaTeX).
        user_solution:    текст решения ученика (опционально).
        images_b64:       список base64 фото-решений (без data: префикса).
        deepseek_client_cls: класс DeepSeekClient (или None — тогда fallback).
        deepseek_available: флаг доступности AI (на случай ImportError).
        max_tokens:       лимит генерации DeepSeek.
        test_mode:        regular или srez для краткой диагностики ошибки.
        difficulty_level: уровень сложности задачи (1-4, default 4).
                          Влияет на шкалу: correct без обоснования
                          на высоких уровнях снижает балл.

    Returns:
        dict с полями:
          score (float)       — финальный балл (-1.0, 0.0, 0.3, 0.5, 1.0).
          feedback (str)      — фидбек ученику.
          is_correct (bool)   — score >= 0.5.
          is_proof_task (bool).
          user_solution_enriched (str).
          answer_correct (bool|None) — верен ли ответ (если определено).
          method_correct (bool|None) — верен ли метод (если определено).
          category (str)      — категория результата.
          confidence (float|None) — уверенность AI (0.0-1.0).
          error_location (str|None) — место ошибки.
          needs_escalation (bool) — нужна ли проверка Claude.
          # TODO Stage 6: escalation router -> Claude-Sonnet, cost-tracked $4 max
    """
    user_answer = (user_answer or "").strip()
    user_solution = (user_solution or "").strip()
    images_b64 = list(images_b64 or [])
    correct_answer = (correct_answer or "").strip()
    solution_ref = solution_ref or ""

    proof_mode = is_proof_task(task_text, correct_answer)

    # 1) OCR фото — обогащаем user_solution
    if images_b64 and deepseek_available and deepseek_client_cls is not None:
        try:
            transcribed = transcribe_photos(
                images_b64=images_b64,
                task_text=task_text,
                deepseek_client_cls=deepseek_client_cls,
            )
            if transcribed:
                header = (
                    "[Распознанные фото-решения]"
                    if len(images_b64) > 1
                    else "[Распознанное фото-решение]"
                )
                if user_solution:
                    user_solution = f"{user_solution}\n\n{header}\n{transcribed}"
                else:
                    user_solution = f"{header}\n{transcribed}"
        except Exception as e:
            logger.warning("OCR photos failed: %s", e)

    # ── Stage 2: sympy computational verification ──────────────────
    sympy_determined = False  # только подсказка для проверяющего
    sympy_correct = False     # sympy's verdict

    if not proof_mode:
        # 2a) Полностью пустой ответ (нет ни поля, ни решения, ни фото) -> blank.
        # Если поле пустое, но есть решение (текст или распознанное фото),
        # НЕ ставим blank — даём ИИ проверить решение: правильный ответ внутри
        # решения всё равно должен приносить баллы (требование FORMYLA.net).
        if not user_answer and not user_solution and not images_b64:
            return {
                "score": 0.0,
                "feedback": (
                    "⏭️ **Ответ не предоставлен.**\n\n"
                    "Попробуй решить задачу и ввести ответ."
                ),
                "is_correct": False,
                "is_proof_task": False,
                "user_solution_enriched": user_solution,
                "answer_correct": False,
                "method_correct": False,
                "category": "blank",
                "confidence": 1.0,
                "error_location": None,
                "needs_escalation": False,
            }

        # 2b) Sympy semantic comparison
        if daily_scalar_signal is _NOT_DAILY and correct_answer and _HAS_SYMPY:
            try:
                _sc, _na = _compare_with_sympy(user_answer, correct_answer)
                if _sc is not None:
                    sympy_determined = True
                    sympy_correct = _sc
            except Exception as _exc:
                logger.debug("sympy comparison error: %s", _exc)

    # 3) Quick-check (для подсказки ИИ — НЕ для финального вердикта)
    #
    # ВАЖНО (по требованию продукта): вердикт +1/0/−1 принимает ТОЛЬКО ИИ-тьютор.
    # Ранее здесь были два «fast return»:
    #   3a) sympy_determined + sympy_correct -> возвращали ВЕРНО без ИИ.
    #   3b) math_equivalent(user, canon)    -> возвращали ВЕРНО без ИИ.
    # Из-за этого возникал «локальный кейс +1», параллельный с ИИ-тьютором,
    # и при разнице форматов ответа результаты расходились.
    # Теперь sympy/math-equivalent используются ИСКЛЮЧИТЕЛЬНО как hint
    # в промпте для модели — финальный вердикт всегда выдаёт DeepSeek.
    score = 0.0
    feedback = "Ваш ответ принят."

    # Подсказка для модели: если sympy не сработал, но строки совпадают
    # численно -> пометим это и отдадим как hint.
    math_equiv_hint: Optional[bool] = None
    if daily_scalar_signal is _NOT_DAILY and not proof_mode and not sympy_determined and correct_answer:
        try:
            math_equiv_hint = math_equivalent(user_answer, correct_answer)
        except Exception:
            math_equiv_hint = None

    # 4) AI-проверка через DeepSeek — ЕДИНСТВЕННЫЙ источник вердикта.
    #
    # sympy / math_equivalent ниже идут ИСКЛЮЧИТЕЛЬНО как hint в промпте
    # (подсказка), а финальные answer_correct / method_correct берём из
    # ответа модели. Если ИИ недоступен или вернул не-JSON — ставим
    # НЕЙТРАЛЬНЫЙ результат (score=0.0, category="suspicious", confidence=0.0),
    # а вызывающий код (см. app.py:check_adaptive_answer) поймёт это
    # как is_ai_failure и НЕ изменит уровень/стрик ученика.

    # Defaults для нейтрального исхода — на случай любых сбоев ниже.
    # ВАЖНО: answer_correct / method_correct = None (а не False), иначе
    # score_badge() при сбое AI выведет «−1 балл», хотя фактически вердикт
    # нейтральный (уровень не меняется). None -> нейтральный бейдж «0 баллов».
    has_sol = bool(user_solution.strip())
    answer_correct: Optional[bool] = None
    method_correct: Optional[bool] = None
    category = "suspicious"
    confidence = 0.0
    error_location = None
    error_kind = None
    needs_escalation = False

    if deepseek_available and deepseek_client_cls is not None:
        try:
            if test_mode:
                from services.tutor_diagnosis import TEST_FORMAT, diagnose
                system_prompt = (_PROOF_RULES if proof_mode else _NUMERIC_RULES) + TEST_FORMAT
            else:
                system_prompt = get_tutor_prompt(proof_mode=proof_mode)

            if proof_mode:
                etalon = solution_ref[:2000] if solution_ref else "(не загружено)"
                user_prompt = (
                    f"Задача (ДОКАЗАТЕЛЬСТВО): {task_text}\n\n"
                    f"Эталонное решение из БД:\n{etalon}\n\n"
                    f"Решение ученика: {user_answer}\n"
                )
                if user_solution:
                    user_prompt += f"Подробное решение:\n{user_solution}\n"
                user_prompt += ("\nОцени доказательство в формате JSON." if test_mode
                                else "\nОцени доказательство и дай фидбек в формате JSON.")
            else:
                # Computational: даём sympy/math_equivalent как ПОДСКАЗКУ,
                # но финальное решение — за моделью.
                hint_lines = []
                if type(daily_scalar_signal) is bool:
                    hint_lines.append(
                        "Точное сравнение числа: значения "
                        + ("равны." if daily_scalar_signal else "различаются.")
                        + " Проверь ход решения отдельно."
                    )
                if sympy_determined:
                    hint_lines.append(
                        "Проверка кодом (sympy): "
                        + ("численно совпадает с эталоном." if sympy_correct
                           else "численно НЕ совпадает с эталоном.")
                    )
                if math_equiv_hint is True:
                    hint_lines.append(
                        "Простая численная проверка: ответ ученика численно "
                        "эквивалентен эталону."
                    )
                elif math_equiv_hint is False and not sympy_determined:
                    hint_lines.append(
                        "Простая численная проверка: совпадений не найдено "
                        "(не доверяй на 100%, формат записи мог отличаться)."
                    )
                hint_block = ""
                if hint_lines:
                    hint_block = (
                        "\n\n[ПОДСКАЗКИ ОТ КОДА — не вердикт; учитывай, но решай сам]\n- "
                        + "\n- ".join(hint_lines)
                        + "\nФинальный вердикт ВСЕГДА выноси сам и заполняй "
                          "answer_correct/method_correct по факту."
                    )

                user_prompt = (
                    f"Задача: {task_text}\n\n"
                    f"Правильный ответ: {correct_answer or 'не указан'}\n\n"
                    f"Ответ ученика: {user_answer}\n\n"
                    f"Решение ученика: {user_solution if user_solution else 'не предоставлено'}\n"
                    f"{hint_block}\n\n"
                    + ("Оцени решение в формате JSON." if test_mode
                       else "Оцени решение и дай фидбек в формате JSON.")
                )

            client = deepseek_client_cls()
            ai_response = client.generate(
                prompt=user_prompt,
                system_prompt=system_prompt,
                temperature=0.3,
                max_tokens=max_tokens,
            )

            try:
                ai_data = _safe_json_parse(ai_response)
                if test_mode or daily_scalar_signal is not _NOT_DAILY:
                    # bool("false") даёт True. Не выдаём баллы и не считаем
                    # попытку, если от проверяющего пришёл некорректный JSON.
                    if (not isinstance(ai_data, dict)
                            or type(ai_data.get("answer_correct")) is not bool
                            or type(ai_data.get("method_correct")) is not bool
                            or not 0 <= float(ai_data.get("confidence", 1.0)) <= 1):
                        raise ValueError("Invalid task verdict")
                # Берём вердикт ИСКЛЮЧИТЕЛЬНО от модели — никаких
                # forced-override от sympy/math_equivalent.
                answer_correct = bool(ai_data.get("answer_correct", False))
                method_correct = bool(ai_data.get("method_correct", False))
                score = _compute_score(
                    answer_correct=answer_correct,
                    method_correct=method_correct,
                    has_solution=has_sol,
                    difficulty_level=difficulty_level,
                )
                category = _pick_category(
                    answer_correct=answer_correct,
                    method_correct=method_correct,
                    has_solution=has_sol,
                    difficulty_level=difficulty_level,
                    score=score,
                )
                confidence = float(ai_data.get("confidence", 1.0))
                if test_mode:
                    work = user_solution or (user_answer if proof_mode else "")
                    error_kind, feedback = diagnose(
                        ai_data, work, answer_correct, method_correct, confidence,
                    )
                    error_location = feedback if error_kind else None
                else:
                    error_location = ai_data.get("error_location") or None
                    feedback = str(ai_data.get("feedback", "Ответ проверен."))
                needs_escalation = (
                    confidence < 0.6 and proof_mode and difficulty_level >= 7
                )
            except (json.JSONDecodeError, ValueError) as parse_err:
                logger.error("Failed to parse AI response as JSON: %s", parse_err)
                # Сбой парсинга -> НЕЙТРАЛЬНО (не −1!): уровень не падает.
                score = 0.0
                category = "suspicious"
                confidence = 0.0
                feedback = (
                    "AI-разбор временно недоступен — оценка нейтральная, "
                    "уровень не изменится.\n\n"
                    f"Правильный ответ: **{correct_answer or 'см. БД'}**\n\n"
                    f"Решение:\n{(solution_ref or 'см. учебник')[:600]}"
                )
        except Exception as e:
            logger.exception("DeepSeek call failed: %s", e)
            # API/сетевой сбой -> НЕЙТРАЛЬНО (не −1!).
            score = 0.0
            category = "suspicious"
            confidence = 0.0
            feedback = (
                "AI-проверка временно недоступна — оценка нейтральная, "
                "уровень не изменится.\n\n"
                f"**Правильный ответ:** {correct_answer or 'см. БД'}\n\n"
                + (f"**Решение:**\n{solution_ref[:800]}" if solution_ref else "")
            )
    else:
        # ИИ не подключён в окружении -> НЕЙТРАЛЬНО (не −1!).
        score = 0.0
        category = "suspicious"
        confidence = 0.0
        feedback = (
            "AI-проверка сейчас недоступна — оценка нейтральная, "
            "уровень не изменится.\n\n"
            f"**Правильный ответ:** {correct_answer or 'см. БД'}\n\n"
            + (f"**Решение:**\n{solution_ref[:800]}" if solution_ref else "")
        )

    if test_mode and answer_correct is None:
        feedback = "Проверка временно недоступна. Уровень не изменился."

    # 5) Sanitize feedback (убираем LaTeX-команды, если требуется)
    if sanitize_latex:
        try:
            feedback = sanitize_feedback_no_latex(feedback)
        except Exception as e:
            logger.warning("sanitize_feedback failed: %s", e)

    # 6) Префикс с явной оценкой (FORMYLA.net v2: +1/0/−1)
    has_sol = bool(user_solution.strip()) or bool(images_b64)
    badge = score_badge(
        score,
        has_sol,
        answer_correct=answer_correct,
        method_correct=method_correct,
    )
    # The five-question test displays the actual level from the probe state.
    if test_mode != "srez" and badge.split(":", 1)[0] not in (feedback or "")[:80]:
        if test_mode:
            badge = badge.split(" (", 1)[0]
        feedback = f"{badge}\n\n{feedback or ''}".strip()

    return {
        "score": score,
        "feedback": feedback,
        "is_correct": bool(answer_correct),
        "is_proof_task": proof_mode,
        "user_solution_enriched": user_solution,
        "answer_correct": answer_correct,
        "method_correct": method_correct,
        "category": category,
        "confidence": confidence,
        "error_location": error_location,
        "error_kind": error_kind,
        "needs_escalation": needs_escalation,
    }


# ── solve_task — AI решает задачу с нуля ──────────────────────────────

SOLVE_SYSTEM_PROMPT = (
    "Ты — AI-репетитор платформы FORMYLA.net. Реши математическую задачу ПОЛНОСТЬЮ "
    "и ПОДРОБНО, как эталонное решение. Используй правильный математический язык.\n\n"
    "ФОРМАТ ОТВЕТА — СТРОГО JSON (без markdown):\n"
    '{"solution": "..."}\n\n'
    "ПРАВИЛА:\n"
    "- Реши задачу шаг за шагом.\n"
    "- Используй LaTeX для всех формул: $...$ для инлайн, $$...$$ для display.\n"
    "- Пиши $\\frac{a}{b}$, $\\sqrt{x}$, $x^2$, $\\alpha$, $\\pi$ и т.д.\n"
    "- Каждый шаг с новой строки, используй **жирный** для ключевых слов.\n"
    "- Если есть несколько способов — покажи один, самый понятный.\n"
    "- Заверши ответом в рамке: **Ответ:** $...$.\n"
    "- НЕ оборачивай JSON в markdown-блоки.\n"
)


def solve_task(
    *,
    task_text: str,
    correct_answer: str = "",
    solution_ref: str = "",
    deepseek_client_cls: Any = None,
    deepseek_available: bool = True,
    max_tokens: int = 4096,
) -> Dict[str, Any]:
    """AI решает задачу с нуля (без ответа ученика) — для превью в «Задачах дня».

    Args:
        task_text: условие задачи.
        correct_answer: канонический ответ (для сверки, передаётся как hint).
        solution_ref: эталонное решение из БД (для сверки, передаётся как hint).
        deepseek_client_cls: класс DeepSeekClient.
        deepseek_available: флаг доступности AI.
        max_tokens: лимит генерации.

    Returns:
        dict с полями:
            solution (str) — подробное решение с LaTeX.
            success (bool) — удалось ли решить.
    """
    if not deepseek_available or deepseek_client_cls is None:
        # Fallback: отдаём эталонное решение из БД, если есть
        if solution_ref:
            return {"solution": solution_ref, "success": True}
        return {
            "solution": "AI-решение временно недоступно.",
            "success": False,
        }

    try:
        hint_parts = []
        if correct_answer:
            hint_parts.append(f"Правильный ответ из БД (для сверки): {correct_answer}")
        if solution_ref:
            hint_parts.append(
                f"Эталонное решение из БД (можно использовать как основу, "
                f"но перепиши своими словами):\n{solution_ref[:1500]}"
            )
        hint_block = (
            "\n\n[Подсказка из БД — используй как ориентир, но реши сам]\n"
            + "\n".join(hint_parts)
            if hint_parts
            else ""
        )

        user_prompt = (
            f"Реши задачу:\n\n{task_text}\n"
            f"{hint_block}\n\n"
            "Верни JSON с полем 'solution' — полное подробное решение."
        )

        client = deepseek_client_cls()
        ai_response = client.generate(
            prompt=user_prompt,
            system_prompt=SOLVE_SYSTEM_PROMPT,
            temperature=0.4,
            max_tokens=max_tokens,
        )

        try:
            data = _safe_json_parse(ai_response)
            solution = str(data.get("solution", "") or "").strip()
            if solution:
                return {"solution": solution, "success": True}
        except (json.JSONDecodeError, ValueError):
            logger.warning("solve_task: failed to parse AI response as JSON")

        # Fallback: если не удалось распарсить JSON, пробуем взять сырой текст
        cleaned = ai_response.strip().strip("`").strip()
        if cleaned and len(cleaned) > 20:
            return {"solution": cleaned, "success": True}

    except Exception as e:
        logger.exception("solve_task: AI call failed: %s", e)

    # Ultimate fallback — эталон из БД
    if solution_ref:
        return {"solution": solution_ref, "success": True}
    return {
        "solution": "AI-решение временно недоступно. Попробуй решить самостоятельно.",
        "success": False,
    }


__all__ = [
    "review_attempt",
    "solve_task",
    "is_proof_task",
    "math_equivalent",
    "transcribe_photos",
    "sanitize_feedback_no_latex",
    "score_badge",
    "SYSTEM_PROMPT_PROOF",
    "SYSTEM_PROMPT_NUMERIC",
    "get_tutor_prompt",
    "_compute_score",
    "_pick_category",
]
