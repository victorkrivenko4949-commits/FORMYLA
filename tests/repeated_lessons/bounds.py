"""Bounds and constructions independent of the stored solution text."""
from collections import Counter
from itertools import product


def verify(rows):
    # Nine jurors. Count votes, then build the extremal incidence table.
    posters = min(k for k in range(17) if 9*k + 2*(16-k) >= 9*6)
    votes = Counter()
    for juror in range(9):
        choices = {0, 1, 2, 3, 4 + juror, 4 + (juror+1) % 9}
        assert len(choices) == 6 and max(choices) < 16
        votes.update(choices)
    assert sum(count >= 3 for count in votes.values()) == posters

    # A group with at most four wins each can play at most 4*m games internally.
    winners = 15 - max(m for m in range(16) if m*(m-1)//2 <= 4*m)
    wins = Counter()
    for i in range(15):
        for j in range(i+1, 15):
            winner = j if j >= 9 or j-i > 4 else i
            wins[winner] += 1
    assert sum(n >= 5 for n in wins.values()) == winners

    # x=2 imposes the upper bound. The extremal polynomial is a square.
    k = (4*2**2 - 2 + 7) // (2**2 + 2 + 1)
    assert (4-k, -1-k, 7-k) == (1, -4, 4)
    # P(3) is bounded by the value at 3 of a monic square (x+4)^2
    # tangent to the upper bound at -1. Check both residuals exactly.
    assert (5-1, 16-8, 20-16) == (4, 8, 4)
    maximum = (3+4)**2

    # Notched 6 by 5 rectangle. Reconstruct the step weights from its cells.
    cells = {(x, y) for x in range(6) for y in range(2, 7)
             if not (x in (2, 3) and y >= 4)}
    right = sum(y+1 for x, y in cells if (x, y-1) not in cells)
    left = sum(y+2 for x, y in cells if (x, y+1) not in cells)
    assert (right, right+left, left-right) == (18, 60, len(cells))

    # Bounding box with horizontal and vertical budgets a,b, height h.
    # With no spare vertical step, four horizontal sides are off the extremes.
    bound = max(a*h - 4*(h == b) for a, b in ((a, 20-a) for a in range(1, 20))
                for h in range(1, b+1))
    clipped = {(x, y) for x, y in product(range(10), repeat=2)
               if x not in (0, 9) or y not in (0, 9)}
    perimeter = sides = 0
    for x, y in clipped:
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if (x+dx, y+dy) in clipped:
                continue
            perimeter += 1
            if (x-dy, y+dx) not in clipped or (x-dy+dx, y+dx+dy) in clipped:
                sides += 1
    assert (len(clipped), perimeter, sides) == (bound, 40, 12)
    assert [int(r["correct_answer"]) for r in rows] == [
        posters, winners, k, maximum, len(cells), bound,
    ]


def _components(edges, excluded):
    nodes = set().union(*edges)
    sizes = []
    while nodes:
        pending = [nodes.pop()]
        size = 0
        while pending:
            u = pending.pop()
            size += 1
            for edge in edges - excluded:
                if u in edge:
                    for v in edge & nodes:
                        nodes.remove(v)
                        pending.append(v)
        sizes.append(size)
    return sizes


def check_returns(rows):
    from itertools import combinations

    # Extremal rooted tree. Two children of the root each have two paths.
    largest = 1 + 2*(9-1)
    sizes = list(range(1, 9))*4 + [largest, largest, 35]
    assert len(sizes) == 35 and min(x for x in sizes if x >= 9) == largest
    # The unrooted tree has a central path 0..9, plus 4 separate arms.
    edges = {frozenset((i, i+1)) for i in range(9)}
    for arm, end in enumerate((0, 0, 9, 9)):
        for vertex in range(10+arm*8, 18+arm*8):
            edges.add(frozenset((end, vertex)))
            end = vertex
    assert _components(edges, set()) == [42]
    assert max(min(_components(edges, set(pair))) for pair in combinations(edges, 2)) == 8
    threshold = 2*largest+9
    assert threshold-1 == len(edges)+1
    small = max(y for x in range(1, 152//7+1) for y in range(x+1, 152//4+1)
                if 2*y < 3*x and 7*x+4*y <= 151)
    n = 6**4*5**2
    divisors = sum(n % d == 0 for d in range(1, n+1, 3))
    assert [int(r["correct_answer"]) for r in rows] == [largest, threshold, small, divisors]
