"""Check the single-number warm-up puzzles without Flask or a database."""
from collections import deque
from itertools import combinations_with_replacement, permutations, product

from services.logic_bank import BANK
from services.logic_practice import FOLLOWUPS


PUZZLES = (*BANK, *FOLLOWUPS.values())
BY_KEY = {p.key: p for p in PUZZLES}


def test_warmup_card_contract():
    assert len(BY_KEY) == len(PUZZLES) == len({p.text for p in PUZZLES})
    for p in PUZZLES:
        assert type(p.answer) is int and 0 <= p.answer <= 999999, p.key
        assert all(s.strip() for s in (p.text, p.hint, p.solution)), p.key


def test_one_pour_asks_for_the_source():
    moves = []
    for source, target in product(range(1, 4), range(4, 7)):
        full = {1, 2, 3} - {source} | {target}
        if full in ({1, 3, 5}, {2, 4, 6}):
            moves.append((source, target))
    puzzle = BY_KEY['cups']
    assert moves == [(puzzle.answer, 5)]
    assert 'который опустеет' in puzzle.text
    assert 'из стакана 2 в стакан 5' in puzzle.solution


def test_minimum_crossings_including_returns():
    # Adults and children left on the starting bank, and direction of next trip.
    start = (2, 2, 1)
    queue = deque([(start, 0)])
    seen = {start}
    while queue:
        (adults, kids, direction), trips = queue.popleft()
        if adults == kids == 0:
            assert BY_KEY['river'].answer == trips
            return
        for a, k in ((1, 0), (0, 1), (0, 2)):
            left = (adults - direction * a, kids - direction * k, -direction)
            if left not in seen and all(0 <= n <= 2 for n in left[:2]):
                seen.add(left)
                queue.append((left, trips + 1))
    raise AssertionError('No legal crossing')


def test_counts_and_guarantees():
    triples = combinations_with_replacement((2, 3, 4), 3)
    assert BY_KEY['tri'].answer == sum(a + b > c for a, b, c in triples)
    assert BY_KEY['post'].answer == sum(
        all(i != j for i, j in enumerate(order)) for order in permutations(range(3)))
    assert BY_KEY['lamp'].answer == sum(
        (i % 2 == 0) == (i % 3 == 0) for i in range(1, 11))
    # One more than the largest draw which still misses the requested groups.
    misses = [sum(counts) for counts in product(range(5), repeat=3)
              if sum(n >= 2 for n in counts) < 2]
    assert BY_KEY['switch'].answer == max(misses) + 1
    assert BY_KEY['digits'].answer == sum(str(i).count('1') for i in range(1, 21))
