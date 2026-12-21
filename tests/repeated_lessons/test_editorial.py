"""Independent checks for the four corrected solutions."""
from hashlib import sha256
from itertools import product
import json
from math import isclose, isqrt, sqrt
from pathlib import Path
from types import SimpleNamespace

from services.daily_archive import _review
from services.daily_bank_keys import statement_key
from services.daily_bank_source import table_solution

ROOT = Path(__file__).resolve().parents[2]


def test_shortest_multiple_and_divisor_counts():
    def divisors(n):
        return sum(1 if i*i == n else 2 for i in range(1, isqrt(n)+1) if n % i == 0)

    counts = [divisors(2025*i) for i in range(1, 11)]
    assert counts == [15, 30, 18, 45, 20, 36, 30, 60, 21, 40]
    # Enumerate binary strings in increasing decimal order, without using
    # the congruence from the proof.
    first = next(n for digits in range(12) for suffix in product("01", repeat=digits)
                 if (n := int("1" + "".join(suffix))) % 2025 == 0)
    assert first == 111111110100 and first // 2025 == 54869684
    expected = {12676: (counts.index(40)+1)*2025, 15487: first}
    bank = (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
    rules = json.loads((ROOT / "data/daily_proof_corrections.json").read_bytes())
    for i, answer in expected.items():
        row = json.loads(bank[i-1])
        assert row["correct_answer"] == str(answer) and str(answer) in row["solution"]
        key = sha256(statement_key(row["task_text"]).encode()).hexdigest()
        assert rules[key]["solution"] == row["solution"]
        task = SimpleNamespace(level=row["level"], statement=row["task_text"],
                               answer=row["correct_answer"], solution="Свой разбор")
        assert table_solution(task) == task.solution


def test_mmo_editorial_proofs():
    tasks = json.loads((ROOT / "data/olymp_catalog/mmo.json").read_bytes())
    polynomial, = [t for t in tasks if t["uid"].startswith("471515e5877d")]
    solid, = [t for t in tasks if t["uid"].startswith("ea6166c1ed2a")]
    for task in (polynomial, solid):
        review = _review(task)
        assert review["origin"] == "Редакционный разбор" and review["source"]
    assert "P(1997)" in polynomial["solution"] and "P(k+1996)" in polynomial["solution"]
    h = 1/(2*(1+sqrt(2)))
    assert 0 < h < 0.5 and isclose(2*h, sqrt(2)*(0.5-h))
    assert r"\sqrt2(\tfrac12-h)" in solid["solution"]
    # Double the coordinates. Enumerate all edges of the cuboctahedron.
    vertices = [p for p in product((-1, 0, 1), repeat=3) if p.count(0) == 1]
    planes = [{p for p in vertices if p[0]+a*p[1]+b*p[2] == 0}
              for a, b in product((-1, 1), repeat=2)]
    edges = [{u, v} for i, u in enumerate(vertices) for v in vertices[:i]
             if sum((a-b)**2 for a, b in zip(u, v)) == 2]
    assert len(edges) == 24 and all(len(plane) == 6 for plane in planes)
    assert all(any(edge <= plane for plane in planes) for edge in edges)
