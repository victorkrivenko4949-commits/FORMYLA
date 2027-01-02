import json

import pytest

from models_insights import Insight, InsightPracticeTask
from services.insight_llm_client import _parse_json
from services.insight_math import insight_math


@pytest.mark.parametrize("root", [
    "\root{3}", "\root3\\of", r"\root 3 \of ", r"\root[3]", "oot{3}", "oot3",
])
def test_existing_card(root):
    text = "Решите $ROOT{3x+2}+ROOT{x+2}=2$.".replace("ROOT", root)
    expected = r"Решите $\sqrt[3]{3x+2}+\sqrt[3]{x+2}=2$."
    card = Insight(title=text, what_went_wrong=text, better_way=text, canonical_fact=text)
    task = InsightPracticeTask(statement=text, hint=text, solution_sketch=text)
    for key in ("title", "what_went_wrong", "better_way", "canonical_fact"):
        assert card.to_dict()[key] == expected
    for key in ("statement", "hint", "solution_sketch"):
        assert task.to_dict(reveal=True)[key] == expected
    assert task.statement == text
    assert insight_math(expected) == expected


def test_generated_json_mixed_escaping():
    data = _parse_json(r'{"title":"$\root{n}{A}+\root{n}{B}=C$","practice":[{"statement":"$\frac{1}{\sqrt{2}} \times \theta \neq \\pi$","answer":"\root{3}{8}"}]}')
    assert data["title"] == r"$\sqrt[n]{A}+\sqrt[n]{B}=C$"
    assert data["practice"][0]["statement"] == r"$\frac{1}{\sqrt{2}} \times \theta \neq \pi$"
    assert data["practice"][0]["answer"] == r"\sqrt[3]{8}"


def test_prose_and_valid_math_unchanged():
    text = "root{3}{x}\n" + r"$\sqrt[3]{2x-1}+\frac{a}{b}$ и $$\begin{matrix}1\\2\end{matrix}$$"
    assert _parse_json(json.dumps({"text": text})) == {"text": text}
    assert insight_math(None) is None
    assert _parse_json("missing") == {}


def test_other_delimiters_and_nested_roots():
    assert insight_math(r"\(a\root{3}{\root{n}{b}}\) и \[ootn{B}\]") == (
        r"\(a\sqrt[3]{\sqrt[n]{b}}\) и \[\sqrt[n]{B}\]")
