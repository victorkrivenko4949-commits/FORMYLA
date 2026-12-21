"""Independent checks for the seven new grade 8 problems, in file order."""
from itertools import combinations, permutations, product
from math import hypot, isclose, sqrt


def _intersection(ab, ac, bc):
    """Put B and C on the x-axis. Construct D on the circle, then AD ∩ BC."""
    x = (ab**2 + bc**2 - ac**2) / (2 * bc)
    y = sqrt(ab**2 - x**2)
    u = bc / 2
    v = (ab**2 - 2 * u * x) / (2 * y)
    radius = hypot(u, v)
    # D is the point of the perpendicular bisector of BC below the x-axis.
    dy = v - radius
    assert dy < 0 and isclose(hypot(x - u, y - v), radius)
    m = x + (u - x) * y / (y - dy)
    assert 0 < m < bc
    return m


def _code_maximum():
    # Build every eight-digit number and check each pair of positions directly.
    places = [10**k for k in range(7, -1, -1)]
    swaps = [(i, j, places[i] - places[j]) for i, j in combinations(range(8), 2)]
    best = 0
    for digits in permutations(range(1, 9)):
        number = sum(x * m for x, m in zip(digits, places))
        if number % 11:
            valid = sum((number + (digits[j] - digits[i]) * delta) % 11 == 0
                        for i, j, delta in swaps)
            best = max(best, valid)
    return best


def verify(rows):
    assert len(rows) == 7
    answers = [int(row["correct_answer"]) for row in rows]

    def digit_sum(n):
        return sum(map(int, str(n)))

    count = sum(digit_sum(n) == 3 * digit_sum(4 * n) for n in range(1000, 10000))
    assert answers[0] == count

    # Store only the smallest prefix for each possible sum and length.
    smallest = {d: d for d in range(1, 10)}
    for _ in range(7):
        extended = {}
        for total, prefix in smallest.items():
            for d in range(10):
                value = 10 * prefix + d
                extended[total + d] = min(extended.get(total + d, value), value)
        smallest = extended
    assert set(smallest) == set(range(1, 73))
    assert answers[1] == sum((a - b) % 11 == 0
                             for a, b in combinations(smallest.values(), 2))

    # Project P onto two distinct rays and scale each construction to MA = 11.
    for px, py in [(1, 1), (2, 1), (5, 6), (7, 2)]:
        ux, uy = 0.5, sqrt(3) / 2
        assert 0 < py * ux < px * uy
        ax, ay = px, 0
        projection = px * ux + py * uy
        bx, by = ux * projection, uy * projection
        ma = hypot(ax - px / 2, ay - py / 2)
        mb = hypot(bx - px / 2, by - py / 2)
        assert isclose(ma, mb)
        assert isclose(answers[2], hypot(px, py) * 11 / ma)

    assert isclose(answers[3], _intersection(8, 12, 15))
    lengths = []
    for ab in range(55 - 16 + 1, 55 + 16):
        cm = 55 - _intersection(ab, 16, 55)
        if isclose(cm, round(cm), abs_tol=1e-8):
            lengths.append(ab)
    assert lengths == [answers[4]]

    # Choose the three participating schools independently for each section.
    groups = list(combinations(range(4), 3))
    assert answers[5] == min(
        max(sum(school in group for group in schedule) for school in range(4))
        for schedule in product(groups, repeat=6)
    )
    assert answers[6] == _code_maximum()
