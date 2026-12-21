"""Independent checks for the new exercises in revisit11.json, in file order."""
from fractions import Fraction
from itertools import combinations
from math import dist, isclose, isqrt, sqrt


def verify(rows):
    assert len(rows) == 9

    def check(index, actual):
        answer = rows[index]["correct_answer"]
        assert isinstance(answer, str) and answer.isdecimal() and int(answer) > 0
        assert isclose(int(answer), actual, rel_tol=1e-10, abs_tol=1e-9), (index, actual, answer)

    # 1. Embed the regular tetrahedron as alternate corners of a cube.
    u = 10 / sqrt(2)
    a, b, c, d = (0, 0, 0), (u, u, 0), (u, 0, u), (0, u, u)
    assert all(isclose(dist(x, y), 10) for x, y in combinations((a, b, c, d), 2))
    m = tuple(.3*t for t in b)
    assert isclose(dist(a, m), 3)
    check(0, dist(c, m) * dist(d, m))

    # 2. Intersect the coordinate plane z=3 with the sphere and check
    # every distinct pair of integral points on that small circle.
    p = min([(0, 0, z) for z in (-5, 5)], key=lambda t: abs(t[2]-3))
    points = [(x, y, 3) for x in range(-5, 6) for y in range(-5, 6) if x*x+y*y+9 == 25]
    assert len(points) > 1
    for a, b in combinations(points, 2):
        check(1, dist(p, a)*dist(p, b))

    # 3. Enumerate local degree bounds, construct a witness in the grid,
    # then test all connected bipartitions by deleting every edge of its tree.
    upper = max(6-used + degree*(22-1) for used in range(7) for degree in range(used+1))
    steps = [tuple(sign if j == axis else 0 for j in range(3))
             for sign in (-1, 1) for axis in range(3)]
    cubes = {tuple(length*x for x in v) for v in steps for length in range(6)}
    edges = {p: {tuple(x+d for x, d in zip(p, v)) for v in steps} & cubes for p in cubes}
    assert sum(map(len, edges.values())) == 2*(len(cubes)-1)
    weights = {p: len(steps)-len(nbr) for p, nbr in edges.items()}
    surface = sum(weights.values())
    assert surface == upper
    for p, nbr in edges.items():
        for q in nbr:
            seen, stack = set(), [p]
            while stack:
                x = stack.pop()
                if x in seen:
                    continue
                seen.add(x)
                stack.extend(y for y in edges[x] if {x, y} != {p, q})
            assert q not in seen
            s = sum(weights[x] for x in seen)
            assert min(s, surface-s) < 22
    check(2, surface)

    # 4. Simpson's rule is exact for degree two. Recover the objective
    # from four direct area measurements, then check all critical points.
    def area(x):
        xs = (0, x, 7-x, 13)
        ys = tuple(6*t*t for t in xs)
        trapezoids = sum((b-a)*(c+d)/2 for a, b, c, d in zip(xs, xs[1:], ys, ys[1:]))
        return trapezoids - 13*(ys[0]+4*6*(13/2)**2+ys[-1])/6

    q0, q1, q2, q3 = [area(t) for t in range(4)]
    a3 = (q3-3*q2+3*q1-q0)/6
    a2 = (q2-2*q1+q0)/2-3*a3
    a1 = q1-q0-a2-a3
    roots = [(-a2+sign*sqrt(a2*a2-3*a3*a1))/(3*a3) for sign in (-1, 1)]
    values = [area(t) for t in roots if 0 < t < 3.5]
    assert values and min(values) < min(area(0), area(3.5))
    check(3, min(values))

    # 5. A nonnegative real monic quartic factors as the squared modulus
    # of a complex monic quadratic: (x^2+u*x+v)^2 + (s*x+t)^2.
    # Completing squares in this parametrization avoids point evaluations.
    A, B, C, D = 5, -7, -1, -4
    determinant = B*D-C*C
    assert B < 0 and determinant > 0  # both quadratic forms negative definite
    u = Fraction(C*B-D*A, determinant)
    v = Fraction(C*A-B*B, determinant)
    assert A + B*u + C*v == B + C*u + D*v == 0
    check(4, A*(2*u)+B*(u*u+2*v)+C*(2*u*v)+D*v*v)

    # 6. Compute all exact integer roots by bisection and intersect the sets.
    def bases(n):
        result = set()
        for exponent in range(1, n.bit_length()):
            lo, hi = 1, n
            while lo+1 < hi:
                m = (lo+hi)//2
                if m**exponent >= n:
                    hi = m
                else:
                    lo = m
            if hi**exponent == n:
                result.add(hi)
        return result

    check(5, len(bases(12**6) & bases(12**12)))

    # 7. Enumerate every perfect power up to the exponent bound, avoiding
    # inclusion-exclusion and retaining only distinct possible base exponents.
    exponent = 2**12 * 3**10
    exponents = set()
    for b in range(2, isqrt(exponent)+1):
        m = b*b
        while m <= exponent:
            if exponent % m == 0:
                exponents.add(exponent//m)
            m *= b
    check(6, len(exponents))

    def boundary(cells):
        edges = set()
        for x, y in cells:
            corners = [(x, y), (x+1, y), (x+1, y+1), (x, y+1)]
            for a, b in zip(corners, corners[1:]+corners[:1]):
                if (b, a) in edges:
                    edges.remove((b, a))
                else:
                    edges.add((a, b))
        return edges

    # 8. Different rectangular witnesses with the same count and readout.
    witnesses = []
    for h in range(1, 21):
        if 20 % h:
            continue
        for offset in range(-20, 21):
            cells = {(x, y+offset) for x in range(20//h) for y in range(h)}
            value = sum((x-u)*y*y for (x, y), (u, v) in boundary(cells))
            if value == 180:
                witnesses.append(sum(y for _, y in cells))
    assert len(witnesses) > 1
    for value in witnesses:
        check(7, value)

    # 9. Exhaust all bounding boxes, starting-column colors and admissible
    # color counts. Then check the perimeter and signed walk on an actual shape.
    best = 0
    for w in range(1, 24):
        for h in range(1, 25-w):
            for parity in (0, 1):
                positives = sum((x+parity)%2 == 0 for x in range(w))*h
                negatives = w*h-positives
                for n in range(negatives+1):
                    if n+7 <= positives:
                        best = max(best, 2*n+7)
    cells = {(x, y) for x in range(13) for y in range(11) if x or y < 7}
    edges = boundary(cells)
    score = sum((x-u)*(-1)**min(x, u)*y for (x, y), (u, v) in edges)
    assert len(edges) == 48 and score == 7 and len(cells) == best
    check(8, best)
