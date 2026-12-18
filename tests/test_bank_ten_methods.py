"""Independent checks for ten original level-three tiling and solid geometry problems."""
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import json
from math import hypot
from pathlib import Path

import pytest

from services.daily_bank_keys import statement_key
from services.daily_scalar_answers import compare_daily_scalar

ROOT = Path(__file__).resolve().parents[1]
KEYS = [
    ('G5_T17', '25985c29c61210110ed0a61d2631507dac85840cfc91329f59e8a3660da4d909'),
    ('G5_T17', '4bbc94fd5afec94392fe5bbb1aef1707deafa937cb7938b85448a658ca01df0e'),
    ('G5_T17', 'c530c133eee9a5b169a9051f3b719ded59fab3c85856bc190e2b3d542702fc25'),
    ('G5_T17', '103f09a79b9f2487e67ee2e4bf01e13948f4ebe4452d1ebe5602bed192da3e0b'),
    ('G6_T19', '3749f752f60d59443ad883117c857012823ccf9dc5176437885913179cdb734b'),
    ('G6_T19', '1e7eff2d9d11c2a89c4da1cb738d0be443ab7f515979f82a37553204dfb8c3bb'),
    ('G6_T19', '698fec0ef4cf1450b45ba70beba3b45606c0f3b5299a1586081bfae892a43cea'),
    ('G6_T19', '3344b00c55bfd9481c81e55724ebca7d782f985d5b1fd59f989437a593a70761'),
    ('G11_T20', '3e99161e997e122721822bf93399b30139c98224377c79b41069116aad6d7039'),
    ('G11_T20', '38e0384e1eb4540ce3243f62bd43d7be12855cf6d73a8dd7480d4c5eba6cd996'),
]


@pytest.fixture(scope="module")
def answers():
    by_hash = {key: (i, theme) for i, (theme, key) in enumerate(KEYS, 1)}
    titles = json.loads((ROOT / "data/theme_titles.json").read_bytes())
    values = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        text = task["task_text"]
        key = sha256(statement_key(text).encode()).hexdigest()
        if key not in by_hash:
            continue
        i, theme = by_hash[key]
        assert i not in values
        assert task["grade"] == int(theme.split("_")[0][1:])
        assert task["level"] == 3 and task["topic"] == titles[theme]
        a = task["correct_answer"]
        assert compare_daily_scalar(a + ",0", a, task_text=text) is True
        assert compare_daily_scalar(str(int(a) + 1), a, task_text=text) is False
        values[i] = int(a)
    assert len(values) == len(KEYS) == 10
    return values


def test_domino_count_and_folds(answers):
    @lru_cache(None)
    def fill(columns, vertical):
        if not columns:
            return int(vertical == 0)
        if columns < 0 or vertical < 0:
            return 0
        return fill(columns - 1, vertical - 1) + fill(columns - 2, vertical)

    assert answers[1] == fill(10, 4)
    cuts = [0]
    for pos in range(1, 24):
        x = pos
        for length in (24, 12, 6):
            x = min(x, length - x)
        if x == 1:
            cuts.append(pos)
    cuts.append(24)
    assert answers[2] == sum((b - a) ** 2 for a, b in zip(cuts, cuts[1:]))


def test_free_cell_by_exact_cover(answers):
    strips = [{5*r+c+i*d for i in range(3)} for d in (1, 5)
              for r in range(5 if d == 1 else 3) for c in range(3 if d == 1 else 5)]

    @lru_cache(None)
    def tile(free):
        if not free:
            return True
        first = min(free)
        return any(tile(free - strip) for strip in strips if first in strip and strip <= free)

    assert [i+1 for i in range(25) if tile(frozenset(range(25)) - {i})] == [answers[3]]
    # Four full-height cuts, two horizontal cuts across the remaining square,
    # then one cut through the middle of each of the three pieces.
    assert answers[4] == 4*6 + 2*6 + 3*2


def test_overlapping_cover(answers):
    cells = {(i, j) for i in range(7) for j in range(9)}
    anchors = {(i, j) for i, j in cells if i % 2 == j % 2 == 0}
    squares = [{(a+x, b+y) for x in range(2) for y in range(2)}
               for a in range(6) for b in range(8)]
    assert all(len(s & anchors) == 1 for s in squares)
    example = [s for s in squares if min(s)[0] in (0, 2, 4, 5) and min(s)[1] in (0, 2, 4, 6, 7)]
    assert set.union(*example) == cells
    assert len(example) == answers[5] == len(anchors)


def test_t_shapes(answers):
    rows = ["AAABBB", "CAD.BE", "CCDDEE", "CFDGHE", "FFGGHH", ".F.GH."]
    blocks = set("".join(rows)) - {"."}
    for letter in blocks:
        cells = {(i, j) for i, row in enumerate(rows) for j, v in enumerate(row) if v == letter}
        degrees = [sum(abs(x-i) + abs(y-j) == 1 for x, y in cells) for i, j in cells]
        assert sorted(degrees) == [1, 1, 1, 3]
        assert sum((i+j) % 2 for i, j in cells) in (1, 3)
    assert len(blocks) == answers[6] == 8
    assert all(3*n + (9-n) != 18 for n in range(10))


def test_grid_lines_and_diagonal_pairs(answers):
    crossings = Counter()
    for row in range(6):
        lines = (1, 3, 5, 7) if row < 2 else ((2, 4, 6) if row < 4 else ())
        crossings.update(lines)
    assert crossings == Counter({i: 2 for i in range(1, 8)})
    assert sum(crossings.values()) == answers[7]
    marks = {(i, j) for i in range(11) for j in (i, 10-i)}
    doubles = [{(i, j), (k, l)} for (i, j), (k, l) in combinations(marks, 2)
               if (i == k or j == l) and abs(i-k) + abs(j-l) <= 4]
    paired = set.union(*doubles)
    assert len(paired) == 8 and len(marks - paired) == 13
    assert sum(len({i for i, _ in pair}) == 1 for pair in doubles) == 4
    assert len(marks) - len(paired)//2 == answers[8]


def test_volume_and_path(answers):
    # Alternate vertices of the rectangular box. Subtract four corner pyramids.
    pts = [(0, 0, 0), (0, 4, 5), (3, 0, 5), (3, 4, 0)]
    for i, side in enumerate((3, 4, 5)):
        assert {tuple((x+y)/2 for x, y in zip(a, b)) for a, b in combinations(pts, 2)
                if a[i] == b[i]} == {
                    tuple(t if j == i else d/2 for j, d in enumerate((3, 4, 5))) for t in (0, side)
                }
    assert answers[9] == 3*4*5 - 4*(3*4*5/6)
    assert answers[10] == sum(hypot(a, 12*a/16) for a in (5, 5, 6)) == hypot(16, 12)
