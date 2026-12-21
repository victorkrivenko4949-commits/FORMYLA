"""Independent Cartesian checks for the ten grade 10 metric geometry exercises."""

from cmath import rect
from math import asin, atan, cos, isclose, pi, sin, sqrt


def _cross(a, b):
    return (a.conjugate() * b).imag


def _dot(a, b):
    return (a.conjugate() * b).real


def _area(*points):
    return abs(sum(_cross(a, b) for a, b in zip(points, points[1:] + points[:1]))) / 2


def _meet(a, b, c, d):
    return a + (b - a) * (_cross(c - a, d - c) / _cross(b - a, d - c))


def _unit(a):
    return a / abs(a)


def _distance(p, a, b):
    return abs(_cross(p - a, _unit(b - a)))


def _near(a, b):
    return isclose(a, b, abs_tol=1e-8, rel_tol=1e-10)


def _root(f, lo, hi):
    left, right = f(lo), f(hi)
    assert left * right < 0
    for _ in range(75):
        mid = (lo + hi) / 2
        fm = f(mid)
        if fm == 0:
            return mid
        if left * fm < 0:
            hi = mid
        else:
            lo, left = mid, fm
    assert _near(f(mid), 0)
    return mid


def _answer(row, value):
    assert isinstance(row["correct_answer"], str)
    expected = round(value)
    assert expected > 0 and _near(value, expected), (row["task_text"], value)
    assert row["correct_answer"] == str(expected), (row["task_text"], value)
    return expected

def _perimeter():
    # Project each leg onto a unit diameter using its slope, then scale by CD.
    a, b = 0j, 1 + 0j
    c = (3 + 4j) * 3 / (3**2 + 4**2)
    d = (5 - 12j) * 5 / (5**2 + 12**2)
    for z in (c, d):
        assert _near(abs(z - (a + b)/2), 0.5)
    scale = 28 / abs(c - d)
    return scale * (abs(a - c) + abs(c - b) + abs(b - d) + abs(d - a))


def _incenter_area():
    # Locate the incenter by intersection of the unit-vector bisectors at B,C.
    def construct(base):
        b, c = 0j, base + 0j
        x = (13**2 - 15**2 + base**2) / (2 * base)
        a = complex(x, sqrt(13**2 - x*x))
        i = _meet(b, b + _unit(a-b) + 1, c, c + _unit(a-c) - 1)
        d = _meet(a, i, b, c)
        return abs(a-i) / abs(i-d), _area(b, i, c)
    side = _root(lambda x: construct(x)[0] - 2, 3, 27)
    return construct(side)[1]


def _tangent_length():
    # Several different circles through A and B. Use the actual tangent point
    # and intersect the angle bisector with both segments.
    def construct(x, height):
        p, a, b = 0j, complex(x), complex(x+20)
        o = (a+b)/2 + height*1j
        r = abs(o-a)
        angle = asin(r / abs(o))
        t = _unit(o) * rect(abs(o)*cos(angle), angle)
        assert _near(abs(t-o), r) and _near(_dot(t-o, t), 0)
        ray = 1 + _unit(t)
        e, d = _meet(p, ray, a, t), _meet(p, ray, b, t)
        assert _near(abs(e)+abs(d-e), abs(d))
        return abs(e)/abs(d-e), abs(t)

    lengths = []
    for h in (-7, 0, 12):
        x = _root(lambda v: construct(v, h)[0] - 2, 1, 80)
        lengths.append(construct(x, h)[1])
    assert all(_near(t, lengths[0]) for t in lengths)
    return lengths[0]


def _two_positions():
    b, c = 0j, 20 + 0j
    totals = []
    for x in (-5, 6, 25):
        a = complex(x, 2 * 160 / abs(c-b))
        def ratio(t):
            d = b + t*(c-b)
            return 2*abs(d-b) - 3*abs(d-c)
        # On the three intervals cut out by B and C the equation is linear.
        assert ratio(-1) < ratio(0) < 0
        areas = []
        for lo, hi in [(0, 1), (1, 10)]:
            d = b + _root(ratio, lo, hi)*(c-b)
            f = _meet(b, (a+d)/2, a, c)
            assert _near(abs(a-f)+abs(f-c), abs(a-c))
            areas.append(_area(a, b, f))
        assert not _near(*areas)
        totals.append(sum(areas))
    assert all(_near(v, totals[0]) for v in totals)
    return totals[0]


def _cut_corner():
    a, b, c = 0j, 20+0j, 21j
    # Equal distances to both axes place I at (r,r).
    r = _root(lambda u: _distance(complex(u, u), b, c) - u, 1, 9)
    i = complex(r, r)
    def intercepts(t):
        normal = rect(1, t)
        contact = i - r*normal
        offset = _dot(contact, normal)
        m, n = complex(offset/normal.real), complex(0, offset/normal.imag)
        assert _near(abs(m-contact)+abs(contact-n), abs(m-n))
        return m, n
    areas = []
    for lo, hi in [(0.01, pi/4), (pi/4, pi/2-0.01)]:
        t = _root(lambda t: abs(intercepts(t)[0]-intercepts(t)[1])-5, lo, hi)
        m, n = intercepts(t)
        assert 0 < m.real < abs(b) and 0 < n.imag < abs(c)
        areas.append(_area(a, m, n))
    assert _near(*areas)
    return areas[0]


def _perpendiculars():
    # Vary AP. Directly project P onto the two rays and measure the
    # distance to the line of the feet, without using the sine rule.
    def residual(length):
        p = complex(length)
        u = rect(1, asin(6/length))
        v = rect(1, -asin(10/length))
        x = u * _dot(p, u)
        y = v * _dot(p, v)
        assert _near(abs(p-x), 6) and _near(abs(p-y), 10)
        return _distance(p, x, y) - 4
    return _root(residual, 10.01, 50)


def _sixty_degree_secant():
    p, ray = rect(5*sqrt(3), pi/6), rect(1, pi/3)
    def other(m):
        return _meet(complex(m), p, 0j, ray)
    perimeters = []
    for lo, hi in [(5.1, 10), (10, 50)]:
        m = _root(lambda x: abs(other(x)-x) - 18, lo, hi)
        n = other(m)
        assert _near(abs(m-p) + abs(n-p), 18)
        perimeters.append(abs(m)+abs(n)+abs(n-m))
    assert _near(*perimeters)
    return perimeters[0]


def _midpoints():
    k = complex(13/2)
    theta = _root(lambda t: 2*abs(k-rect(15/2, t))-14, 0, pi)
    ell = rect(15/2, theta)
    m, n = -k, -ell
    values = []
    for shift in (0j, 1+1j, -1.5j):
        a = k+n+shift
        b = 2*k-a
        c = 2*ell-b
        d = 2*m-c
        assert _near(abs((a+d)/2-n), 0) and _near(abs(c-a), 14)
        ring = a, b, c, d, a, b
        assert all(_cross(y-x,z-y)>0 for x,y,z in zip(ring, ring[1:], ring[2:]))
        values.append(_area(a,b,c,d))
    assert all(_near(v, values[0]) for v in values)
    return values[0]


def _parabola():
    # For fixed endpoints the signed determinant is quadratic in the
    # middle abscissa. Interpolate it, then use the exact vertex.
    def maximum(a, width):
        def point(x):
            return complex(x, x*x)
        first, last = point(a), point(a+width)
        def twice(t):
            return _cross(point(a+t)-first, last-first)
        quadratic = (twice(2)-2*twice(1)+twice(0))/2
        linear = twice(1)-twice(0)-quadratic
        t = -linear/(2*quadratic)
        assert quadratic < 0 and 0 < t < width
        return _area(first,point(a+t),last)
    widths = [_root(lambda d: maximum(a,d)-216, 1, 30) for a in (-9,0,13)]
    assert all(_near(v, widths[0]) for v in widths)
    return widths[0]


def _orthogonal_diagonals():
    # Adjacent central angles x,y determine the other two. Generate both
    # roots for each sum of chord lengths and use the shoelace area.
    def vertex(t):
        return rect(13, t)
    def arc_pair(total):
        def residual(t):
            return abs(vertex(t)-vertex(0))+abs(vertex(pi-t)-vertex(0))-total
        return _root(residual,0,pi/2), _root(residual,pi/2,pi)
    areas = []
    for x in arc_pair(34):
        for y in arc_pair(36):
            a, b, c, d = map(vertex, (0, x, x+y, pi+y))
            assert _near(_dot(c-a,d-b), 0)
            assert _near(abs(a-b)+abs(c-d), 34)
            assert _near(abs(b-c)+abs(a-d), 36)
            areas.append(_area(a,b,c,d))
    assert all(_near(v, areas[0]) for v in areas)
    return areas[0]


def verify(rows):
    checks = (
        _perimeter, _incenter_area, _tangent_length, _two_positions,
        _cut_corner, _perpendiculars, _sixty_degree_secant, _midpoints,
        _parabola, _orthogonal_diagonals,
    )
    assert len(rows) == len(checks)
    return [_answer(row, check()) for row, check in zip(rows, checks)]
