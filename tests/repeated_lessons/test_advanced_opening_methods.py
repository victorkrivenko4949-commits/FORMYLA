"""Advanced first lessons should use the technique practised at that difficulty."""
from itertools import product
import json
from pathlib import Path

from services import daily_olympiad as daily
from services.theme_registry import theme_title


def test_new_remainder_sum_and_folding_problems():
    root = Path(__file__).resolve().parents[2]
    lines = (root / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
    exercises = [json.loads(row) for row in lines[19198:19201]]
    ids = [("euler", 8, "G8_T01"), ("euler", 8, "G8_T07"), ("matprazdnik", 7, "G7_T19")]
    assert len(exercises) == 3
    for task, (slug, grade, theme) in zip(exercises, ids):
        assert (task["grade"], task["level"], task["topic"]) == (grade, 3, theme_title(theme))
        card = daily._related_exercise(slug, grade, theme, task["task_text"])
        assert card and card["skill"]
    chain, pencils, folds = (int(t["correct_answer"]) for t in exercises)

    # Each successor is strictly smaller. Count the longest path from each start.
    lengths = {}
    for a in range(5, 51):
        lengths[a] = 1 + max((lengths[b] for b in range(5, a) if a % b == 4), default=0)
    assert chain == max(lengths.values())

    # In the sum of all leave-one-out inequalities each box occurs seven times.
    boxes = [12] * 7 + [13]
    assert pencils == sum(boxes) == 8 * 85 // 7
    assert max(sum(boxes) - b for b in boxes) <= 85

    # A fold along one axis cannot change the projection on the other.
    assert folds == min(h + v for h, v in product(range(6), repeat=2)
                        if 2 * 2**h >= 14 and 3 * 2**v >= 12)
    covered = set(product(range(2), range(3)))
    for axis, cut in [(1, 3), (1, 6), (0, 2), (0, 4), (0, 8)]:
        for i, j in list(covered):
            x, y = (2 * cut - 1 - i, j) if axis == 0 else (i, 2 * cut - 1 - j)
            if 0 <= x < 14 and 0 <= y < 12:
                covered.add((x, y))
    assert len(covered) == 14 * 12
