"""Exercises for advanced first and second lessons. Check the answers independently."""
from collections import Counter
from fractions import Fraction
from functools import lru_cache
import hashlib
from itertools import combinations, combinations_with_replacement, permutations, product
import json
from math import acos, cos, degrees, isqrt, radians, sin
from pathlib import Path

import pytest

from services import daily_olympiad
from services.daily_bank_keys import statement_key
from services.theme_registry import theme_title

ROOT = Path(__file__).resolve().parents[2]

# Keep answer checks tied to statements even if the bank is reordered.
# Each row gives the exercise key, olympiad, theme, level and original problem.
EXERCISES = [
    ("2db003e1ea0e3c44", "euler", "G8_T01", 4, "807c97ad8971fca8"),
    ("36a5d9b46fcc647c", "phystech", "G11_T07", 4, "1bf6be73b9b1d1a9"),
    ("72ed5fc45ecf27d5", "formula-unity", "G6_T18", 4, "8c3a2babe555674d"),
    ("ab9b1f7ca0a14be7", "formula-unity", "G6_T19", 4, "35ec51ba5f3c1d92"),
    ("e529ef847168fa1e", "formula-unity", "G8_T17", 4, "acc48889fda675cf"),
    ("0e209f402b29b90d", "formula-unity", "G9_T07", 4, "d48bb32a3d2d8be2"),
    ("df33f3487d372c02", "formula-unity", "G10_T06", 4, "1b5c4e8c2e44c2b6"),
    ("1cbd0988d2f81108", "formula-unity", "G10_T17", 4, "0a4e1787b74852f2"),
    ("6f60a9415a03c729", "formula-unity", "G11_T06", 4, "57776ee94f884fca"),
    ("cd376767106e2a08", "kurchatov", "G6_T19", 4, "1d15fc31bdfe48a1"),
    ("0e7728146b2929e1", "kurchatov", "G7_T17", 4, "65a5f72737883b2a"),
    ("c189fee731d09bc5", "lomonosov", "G8_T03", 4, "7fed97b0bb7e8b70"),
    ("d8e13f8d64bcf3e2", "lomonosov", "G9_T04", 4, "3472dbdf3e4bbdc4"),
    ("54de22535793cf06", "lomonosov", "G10_T03", 4, "e64bc5d5e4befab5"),
    ("991cb859eddb6829", "lomonosov", "G10_T04", 4, "39bfd22943fc3c20"),
    ("8685c88aa8d72fe1", "lomonosov", "G11_T03", 4, "5a6185b3d825304e"),
    ("774cc25c85b7d1a7", "matprazdnik", "G6_T19", 4, "194200e6c122f392"),
    ("8a4f1d6160893f93", "matprazdnik", "G7_T03", 4, "5d32a743067c1d81"),
    ("934e2589e19a36ea", "mmo", "G10_T13", 4, "74e16f561b0458eb"),
    ("91c771313baf3ae0", "mmo", "G11_T14", 4, "fb3d2fb3db0968ae"),
    ("8539ad319bce9582", "rosatom", "G7_T03", 4, "d06c36bef1a70ad0"),
    ("9278b43343716ac1", "rosatom", "G11_T06", 4, "3a8eed421c8b4e99"),
    ("7e5bd26177dd92cb", "rosatom", "G11_T18", 4, "6437b82c92e55cb7"),
    ("0a84fa267be9a65c", "spbgu", "G6_T16", 4, "b6bc1ae034aa3c25"),
    ("8ca031a519c39d8c", "spbgu", "G7_T14", 4, "e528b79568d506b4"),
    ("9e4398bf70743658", "spbgu", "G8_T16", 4, "d960d7591ee18079"),
    ("772b6102a0fe7b4c", "spbgu", "G10_T07", 4, "dac70b99d4c49079"),
    ("84d948be6749751c", "spbgu", "G11_T06", 4, "bf2b8c9b62a26f95"),
    ("3ea231f3212f8bd4", "vsosh", "G5_T02", 3, "b71a2f669c79c7dc"),
    ("cae6f26eaa7905b6", "vsosh", "G5_T02", 4, "b71a2f669c79c7dc"),
    ("95ec263588df399d", "vsosh", "G7_T01", 4, "a1fcd7521079fb7a"),
    ("8925205b1fe360ce", "vsosh", "G9_T01", 4, "34f4799bc4487ee5"),
    ("3b5057f098872996", "vsosh", "G9_T05", 4, "e704ca1c046276b6"),
    ("00ac2d6fc474c844", "vsosh", "G10_T04", 4, "3ca641a5a3b64516"),
    ("0d161abf31650425", "vsosh", "G10_T09", 4, "44b984df06330a7b"),
    ("7d1c62184dea7bc6", "vsosh", "G11_T04", 4, "0df2c94723567090"),
    ("8b4a328973594af5", "vsosh", "G11_T10", 4, "b3bcdb049be18887"),
    ("a83117b1d3f3d0b6", "vysshaya-proba", "G11_T05", 4, "44b5fcc2dfae79f7"),
]


@pytest.fixture(scope="module")
def tasks():
    keys = {row[0] for row in EXERCISES}
    selected = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        digest = hashlib.sha256(statement_key(task["task_text"]).encode()).hexdigest()[:16]
        if digest in keys:
            assert digest not in selected
            selected[digest] = task
    assert set(selected) == keys
    return {i: selected[row[0]] for i, row in enumerate(EXERCISES)}


def test_advanced_links_keep_the_same_grade_topic_and_original(tasks):
    for i, (_, slug, theme, level, original) in enumerate(EXERCISES):
        task = tasks[i]
        grade = int(theme.split("_")[0][1:])
        assert (task["grade"], task["topic"], task["level"]) == (grade, theme_title(theme), level)
        assert task["verified"] and not task["failed"] and task["solution"].strip()
        match = daily_olympiad._related_exercise(slug, grade, theme, task["task_text"])
        assert match and match["skill"].strip()
        pool = daily_olympiad._reviewed_by_uid(slug, grade)
        [(topic, card)] = [v for k, v in pool.items() if k.startswith(original)]
        assert topic == theme
        assert daily_olympiad._exercise_id(match) == daily_olympiad._exercise_id(card)


def test_counting_games_and_recurrences(tasks):
    def answer(i):
        return int(tasks[i]["correct_answer"])

    # Every circular edge starting from 10..16 is defective. Build a sharp example.
    circle = sorted(range(10, 100), key=lambda x: (x % 7, -x))
    forced = sum(not any(a % b == 7 for b in circle) for a in circle)
    assert answer(0) == forced == sum(
        a % b != 7 for a, b in zip(circle, circle[1:] + circle[:1]))

    codes = set()
    for digits in combinations_with_replacement(range(7), 7):
        counts = Counter(digits)
        code = tuple(counts[i] for i in range(7))
        if tuple(sorted(code)) == digits:
            codes.add(int("".join(map(str, code))))
    assert codes == {answer(17)}

    # Enumerate divisor counts and solve the subtraction game backwards.
    divisors = [0] * 2027
    for d in range(1, 2027):
        for n in range(d, 2027, d):
            divisors[n] += 1
    wins = [False]
    for n in range(1, 2027):
        wins.append(any(divisors[d] <= 6 and not wins[n - d] for d in range(1, n + 1)))
    assert answer(18) == wins[1:].count(False)

    # Work backwards from a fixed deadline for the increasing-move game.
    # On a player's turn one winning child suffices. On the opponent's turn
    # every legal child has to be winning, including moving exactly to the end.
    def guaranteed(k):
        possible = [False] * 2068
        for turn in range(2 * k - 1, 0, -1):
            possible[0] = turn % 2 == 1
            combine = any if possible[0] else all
            possible = [False] + [combine(possible[max(0, n - turn - 2):n])
                                  for n in range(1, 2068)]
        return possible[2067]
    deadline = answer(19)
    assert 1 < deadline <= 100 and guaranteed(deadline) and not guaranteed(deadline - 1)

    def apartments(n, d):
        return sum(i % d == 0 for i in range(21, n + 1))
    assert [n for n in range(21, 101) if apartments(n, 5) == 15
            and apartments(n, 6) == 12] == [answer(28)]
    counts = Counter()
    total = 0
    for n in range(1, 97):
        counts[int(n % 4 == 0) + int(n % 6 == 0)] += 1
        if counts[1] == 22 and counts[2] == 7:
            total += n
    assert total == answer(29)
    initials = []
    for a in range(1, 100):
        for b in range(a + 1, 100):
            sequence = [a, b]
            for _ in range(6):
                sequence.append(sum(sequence[-2:]))
            if sum(sequence) == 2025:
                initials.append(a)
    assert sum(initials) == answer(34)


def test_digits_and_divisibility(tasks):
    """Independently recompute the numeric answers from the statements."""
    codes = [
        100*d + 10*x + y
        for d, x, y in combinations(range(1, 10), 3)
        if d + 1 < y and (d*y + (d+1)*x) % (x*y) == 0
    ]
    assert sum(codes) == int(tasks[11]["correct_answer"])

    deletion_total = 0
    for number in range(1000, 10000):
        digits = str(number)
        if len(set(digits)) == 4 and number - int(digits[1::2]) == 5270:
            deletion_total += number
    assert deletion_total == int(tasks[12]["correct_answer"])

    bound = 60  # The witnessed distance is < 8, making this search exhaustive.
    squared_distances = [
        (x-23)**2 + (y+10)**2
        for x in range(-bound, bound+1)
        for y in range(-bound, bound+1)
        if 13*x + 8*y == 137
    ]
    assert min(squared_distances) < 64
    assert min(squared_distances) == int(tasks[13]["correct_answer"])

    def digit_sum(number):
        return sum(map(int, str(number)))

    consecutive_total = sum(
        digit_sum(number) % 4 == digit_sum(number+2) % 4 == 0
        for number in range(1000, 10000)
    )
    assert consecutive_total == int(tasks[14]["correct_answer"])

    # Every congruence involved depends only on the residues of the three
    # positive counts modulo 21, represented exhaustively by 1 through 21.
    guarantee = 0
    for divisor in (1, 3, 7, 21):
        if all(
            (10*x + 15*y + 21*z) % divisor == 0
            for x, y, z in product(range(1, 22), repeat=3)
            if (6*x + 9*y + 14*z) % 21 == 0
        ):
            guarantee = divisor
    assert guarantee == int(tasks[15]["correct_answer"])

    valid_colors = 0
    for first_two in product(range(3), repeat=2):
        lights = [-1] * 18
        for start, color in enumerate(first_two):
            for step in range(9):
                lights[(start+4*step) % 18] = (color+step) % 3
        if (
            all(lights[j] != lights[(j+1) % 18] for j in range(18))
            and all((lights[j]+1) % 3 == lights[(j+4) % 18] for j in range(18))
        ):
            valid_colors += 1
    assert valid_colors == int(tasks[20]["correct_answer"])

    square_sums = 0
    for n in range(1, 13):
        total = 2 * (7**n + 7**(12-n))
        for x in range(1, isqrt(total//2) + 1):
            remainder = total - x*x
            if isqrt(remainder)**2 == remainder:
                square_sums += 1
                break
    assert square_sums == int(tasks[27]["correct_answer"])

    packing_total = 0
    for cards in range(1, 2027):
        full, _ = divmod(cards, 11)
        if cards % 7 == 3 and full % 5 == 2:
            packing_total += 1
    assert packing_total == int(tasks[30]["correct_answer"])

    edges = {*combinations((0, 1, 2, 3), 2), *combinations((0, 4, 5, 6), 2)}
    residue_lower_bound = min(
        residues.count(0)
        for residues in product(range(3), repeat=7)
        if all(residues[a] == 0 or residues[a] != residues[b] for a, b in edges)
    )
    numbers = (6, 1, 2, 3, 7, 8, 12)
    assert len(set(numbers)) == 7
    for a, b in edges:
        low, high = sorted((numbers[a], numbers[b]))
        assert high-low in (1, 2, 4, 5) or high == 2*low
    assert residue_lower_bound == sum(n % 3 == 0 for n in numbers)
    assert residue_lower_bound == int(tasks[31]["correct_answer"])

    proper_divisor = [0] * 2027
    for divisor in range(1, 2027):
        for multiple in range(2*divisor, 2027, divisor):
            proper_divisor[multiple] = divisor
    divisor_total = 0
    for number, divisor in enumerate(proper_divisor):
        if divisor <= 1:
            continue
        target = number + 2*divisor
        if isqrt(target)**2 != target or target % 6:
            continue
        for prime in (2, 3):
            while target % prime == 0:
                target //= prime
        divisor_total += target == 1
    assert divisor_total == int(tasks[33]["correct_answer"])

    max_product = [1] + [0] * 31
    for total in range(1, 32):
        max_product[total] = max(
            (term * max_product[total-term] for term in range(3, total+1, 2)),
            default=0,
        )
    assert max_product[31] == int(tasks[35]["correct_answer"])


def rectangle_pieces(rows, cols):
    pieces = set()
    for height in range(2, rows + 1):
        for width in range(2, cols + 1):
            for r, c in product(range(rows - height + 1), range(cols - width + 1)):
                whole = {(i, j) for i in range(r, r + height) for j in range(c, c + width)}
                for h, w, top, left in product(range(1, height), range(1, width), (True, False), (True, False)):
                    r0 = r if top else r + height - h
                    c0 = c if left else c + width - w
                    cut = {(i, j) for i in range(r0, r0 + h) for j in range(c0, c0 + w)}
                    mask = sum(1 << (i * cols + j) for i, j in whole - cut)
                    pieces.add(mask)
    return pieces


def partitions(rows, cols, pieces, limit=None):
    board = (1 << (rows * cols)) - 1
    through_cell = [[p for p in pieces if p & (1 << i)] for i in range(rows * cols)]

    def cover(mask, picked):
        if not mask and (limit is None or len(picked) == limit):
            yield picked
        elif mask and (limit is None or len(picked) < limit):
            idx = (mask & -mask).bit_length() - 1
            for piece in through_cell[idx]:
                if piece & mask == piece:
                    yield from cover(mask ^ piece, picked + (piece,))

    return cover(board, ())


def placement_masks(rows, cols, tile_sizes):
    return {
        sum(1 << (i * cols + j) for i in range(r, r + h) for j in range(c, c + w))
        for h, w in tile_sizes
        for r, c in product(range(rows - h + 1), range(cols - w + 1))
    }


def span_remainder(number, basis):
    while number and number.bit_length() in basis:
        number ^= basis[number.bit_length()]
    return number


def check_board_hole():
    rows, cols = 8, 12
    shapes = placement_masks(rows, cols, [(1, 8), (8, 1), (2, 2)])
    basis = {}
    for shape in shapes:
        remaining = span_remainder(shape, basis)
        if remaining:
            basis[remaining.bit_length()] = remaining
    board = ((1 << (rows * cols)) - 1) ^ ((1 << 7) - 1)
    viable = [board ^ (1 << (r * cols + c)) for r, c in product(range(4), range(7, 11))
              if not span_remainder(board ^ (1 << (r * cols + c)), basis)]

    @lru_cache(None)
    def cover(mask, bar, square):
        if not mask:
            return bar and square
        first = mask & -mask
        return any(cover(mask ^ piece, bar or piece.bit_count() == 8,
                         square or piece.bit_count() == 4)
                   for piece in shapes if piece & first and mask & piece == piece)

    return sum(cover(candidate, False, False) for candidate in viable)


def cross(p, q):
    return p[0] * q[1] - p[1] * q[0]


def diff(p, q):
    return tuple(a - b for a, b in zip(p, q))


def triangle_area():
    b, c = (15, 0), (0, 18)
    p, q = (10, 0), (0, 12)
    direction = diff(p, c)
    ray = diff(q, b)
    t = Fraction(cross(diff(b, c), ray), cross(direction, ray))
    m = tuple(a + t * d for a, d in zip(c, direction))
    return abs(cross(diff(c, b), diff(m, b))) / 2


def minimum_tromino_pairs():
    rows, cols = 2, 12
    trominoes = {p for p in rectangle_pieces(rows, cols) if p.bit_count() == 3}
    rectangles = placement_masks(rows, cols, [(2, 3)])
    return min(sum((a | b) in rectangles for a, b in combinations(cover, 2))
               for cover in partitions(rows, cols, trominoes))


def color_cards(size, order):
    colors = [None] * size
    for color, modulus, remainder in order:
        for i in range(1, size + 1):
            if i % modulus == remainder:
                colors[i - 1] = color
    return colors


def repainted_cards():
    spec = [('r', 4, 1), ('y', 6, 3), ('b', 7, 0)]
    changes = {sum(x != y for x, y in zip(initial, color_cards(84, order[::-1])))
               for order in permutations(spec, 2)
               if (initial := color_cards(84, order)).count(None) == 54}
    assert len(changes) == 1
    return changes.pop()


def equal_color_counts():
    spec = [('r', 4, 1), ('b', 6, 3), ('y', 5, 0)]
    return sum(colors.count('r') == colors.count('b')
               for order in permutations(spec) if (colors := color_cards(120, order)))


def reflected_angle():
    a, b, c = (-1, 0), (0, 1), (1, 0)
    q = (0, sin(radians(20)) / cos(radians(20)))

    def reflect(point, p, toward):
        direction = diff(toward, p)
        offset = diff(point, p)
        scale = 2 * sum(a * b for a, b in zip(direction, offset)) / sum(d * d for d in direction)
        return tuple(p_i + scale * d_i - o_i for p_i, d_i, o_i in zip(p, direction, offset))

    k, l = reflect(b, a, q), reflect(b, c, q)
    kq, lq = diff(k, q), diff(l, q)
    dot = sum(a * b for a, b in zip(kq, lq))
    norm = (sum(x * x for x in kq) * sum(y * y for y in lq)) ** 0.5
    return round(degrees(acos(dot / norm)))


def test_area_tilings_and_colorings(tasks):
    """Independently verify all ten numeric answers."""
    lengths = {
        2 * s for s in range(4, 72)
        if any(sum(a * (s - a) for a in selection) == 70
               for selection in combinations(range(2, s // 2 + 1), 3))
    }
    assert lengths == {20, 22}
    def can_tile(h, w):
        return any(len({piece.bit_count() for piece in cover}) == 3
                   for cover in partitions(h, w, rectangle_pieces(h, w), 3))

    perimeter = min(2 * (h + w) for h in range(2, 4) for w in range(h, 8 - h)
                    if can_tile(h, w))
    # AB = 48 - BH and AC = 8 + HC. Check both Pythagorean equations
    # without imposing an integer constraint on the altitude.
    x = Fraction(48**2 - 8**2 - 16 * 50, 2 * 48 - 16)
    y = 50 - x
    height_sq = (48 - x)**2 - x**2
    assert 0 < x < 50 and height_sq == (8 + y)**2 - y**2 == 24**2
    perimeters = set()
    for l, r, t, b, w in product(range(1, 13), repeat=5):
        h = w - 3
        if h > 0 and (w + r + t, h + b + r, w + l + b) == (12, 11, 12):
            perimeters.add(2 * (w + l + r + h + t + b))
    assert perimeters == {42}
    answers = {
        2: sum(lengths),
        3: perimeter,
        4: int(triangle_area()),
        7: 50 * 24 // 2,
        9: check_board_hole(),
        10: perimeters.pop(),
        16: minimum_tromino_pairs(),
        23: repainted_cards(),
        24: equal_color_counts(),
        25: reflected_angle(),
    }
    assert set(answers) <= set(tasks)
    for i, value in answers.items():
        assert tasks[i]['correct_answer'] == str(value), (i, tasks[i]['correct_answer'], value)


def test_algebra_and_bounds(tasks):
    """Check the ten answers against calculations independent of the written solutions."""
    answers = {}

    # Count by odd upper and lower bounds, then verify exponential domination.
    answers[1] = sum(
        max(0, (n * n + 3 * n - 4) // 2 - (2**n - 1) // 2)
        for n in range(32)
    )
    assert 2**6 > 6**2 + 3 * 6 - 3
    assert 2 * (6**2 + 3 * 6 - 3) > 7**2 + 3 * 7 - 3

    def rounded(count, total):
        return (200 * count + total) // (2 * total)

    for total in range(3, 100):
        if any(
            (rounded(a, total), rounded(b, total), rounded(total - a - b, total))
            == (2, 4, 94)
            for a in range(1, total - 1)
            for b in range(1, total - a)
        ):
            answers[5] = total
            break

    # Compare complete factorizations by exact evaluations and account for all real roots.
    def polynomial(x):
        return (x - 1) * (x - 2) * (x - 3)

    c = 2
    for x in range(-1, 6):
        u = x - 2
        assert polynomial(u**2 + c) == u**2 * (u**2 - 1) * (u**2 + 1)
    answers[6] = c + polynomial(0)

    # Increasing x forces y to decrease and z to increase; z**2*x is strictly increasing.
    x = Fraction(1)
    while True:
        y = 12 / x**2
        z = 45 / y**2
        if z**2 * x >= 50:
            assert z**2 * x == 50
            answers[8] = x + y + z
            break
        x += 1

    answers[21] = sum(
        sum(abs(2 * x + n - 4) == abs(5 * x + 3 * n - 6) for x in range(-100, 101)) == 2
        for n in range(-45, 71)
    )

    # A quadratic's exact integral by the midpoint-and-endpoint quadrature formula.
    def area(radius, half_width):
        heights = [3 * (radius**2 - x**2) for x in (-half_width, 0, half_width)]
        return Fraction(2 * half_width * (heights[0] + 4 * heights[1] + heights[2]), 6)

    lower, upper = Fraction(1), Fraction(5)
    target = Fraction(11, 16)
    for _ in range(40):
        radius = (lower + upper) / 2
        fraction = area(radius, 1) / area(radius, radius)
        if fraction == target:
            break
        if fraction > target:
            lower = radius
        else:
            upper = radius
    assert area(radius, 1) == target * area(radius, radius)
    answers[22] = area(radius, radius)

    programs = []
    for group, length in enumerate((1, 2, 2, 2, 2, 2, 2, 1)):
        program = {0, 1} | set(range(2 + 3 * group, 8 + 3 * group))
        programs.extend([program] * length)
    for length, limit in ((2, 11), (5, 14)):
        assert all(
            len(set.union(*programs[start:start + length])) <= limit
            for start in range(15 - length)
        )
    assert all(len(program) >= 8 for program in programs)
    # Cheapest cover by windows of length two and five, charging for an overlapping day.
    bound = [None] * 15
    bound[1] = 8
    for covered in range(1, 15):
        if bound[covered] is None:
            continue
        for gain, cost in ((1, 3), (4, 6)):
            end = covered + gain
            if end <= 14:
                candidate = bound[covered] + cost
                bound[end] = min(bound[end], candidate) if bound[end] is not None else candidate
    answers[26] = len(set.union(*programs))
    assert answers[26] == bound[14]

    # Find an integer witness independently of the common-factor solution.
    triples = []
    for a, b, c in product(range(1, 15), repeat=3):
        if ((a + b)**2 - c**2, (b + c)**2 - a**2, (c + a)**2 - b**2) == (15, 135, 75):
            triples.append((a, b, c))
    assert len(triples) == 1
    a, b, c = triples[0]
    answers[32] = a * b * c
    # Uniqueness over the reals: differences determine a-c and b-c given the sum.
    assert (a + b + c) * (c - a) == 60 and (a + b + c) * (c - b) == 30

    sin_a, cos_a, sin_b, cos_b = map(Fraction, ('3/5', '4/5', '5/13', '12/13'))
    assert sin_a**2 + cos_a**2 == sin_b**2 + cos_b**2 == 1
    assert (3 * sin_a + 4 * cos_a) * (5 * sin_b + 12 * cos_b) == 65
    # Use sin(C) and the obtuse sign, independently of the cosine addition formula.
    sin_c = sin_a * cos_b + cos_a * sin_b
    assert sin_a < cos_a and sin_b < cos_b
    candidate = Fraction(33, 65)
    assert candidate**2 == 1 - sin_c**2
    answers[36] = -candidate

    coefficients = [1]
    good = {}
    for n in range(1, 10):
        next_coefficients = [0] * (len(coefficients) + 6)
        for exponent, coefficient in enumerate(coefficients):
            for offset, factor in enumerate((1, 1, 1, -1, 1, 1, 1)):
                next_coefficients[exponent + offset] += coefficient * factor
        coefficients = next_coefficients
        good[n] = min(coefficients) >= 0
    assert good[2] and good[5] and all(good[n] for n in range(4, 10))
    answers[37] = 1 + max(n for n, ok in good.items() if not ok)

    for index, expected in answers.items():
        task = tasks[index]
        assert Fraction(task['correct_answer']) == expected, (index, task['correct_answer'], expected)
