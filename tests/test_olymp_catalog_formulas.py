"""Формулы каталога олимпиад не должны показываться ученику сырым LaTeX."""
from scripts.check_olymp_formulas import outside_math, scan


def test_outside_math_handles_braces():
    assert outside_math(r"a \(x_{1}\) b").split() == ["a", "◼", "b"]
    assert "\\frac" in outside_math(r"итак \frac{1}{2}")


def test_catalog_has_no_raw_latex():
    errors, _ = scan()
    assert not errors, errors[:20]
