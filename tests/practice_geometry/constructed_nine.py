"""Independent coordinate and numerical checks for G9_T18, level 4."""
from cmath import exp
from itertools import permutations
from math import floor, isclose, pi, sqrt


def _dot(a, b):
    return (a.conjugate() * b).real


def _cross(a, b):
    return (a.conjugate() * b).imag


def _intersect(a, b, c, d):
    den = _cross(b-a, d-c)
    assert abs(den) > 1e-10
    return a + (b-a)*(_cross(c-a, d-c)/den)


def _mirror(z, p, q):
    v = q-p
    assert abs(v) > 1e-10
    return p + v*((z-p)/v).conjugate()


def _center(a, b, c):
    m, n = (a+b)/2, (b+c)/2
    return _intersect(m, m+1j*(a-b), n, n+1j*(b-c))


def _other(p, a, b, c, d):
    u, v = _center(p, a, b), _center(p, c, d)
    k = _mirror(p, u, v)
    assert abs(p-k) > 1e-8
    for o in (u, v):
        assert abs(abs(k-o)-abs(p-o)) < 1e-8
    return k


def _unit(a):
    assert abs(a) > 1e-10
    return a/abs(a)


def _area(a, b, c):
    return abs(_cross(b-a, c-a))/2


def _roots(a, b, c):
    d = b*b-4*a*c
    assert d > 0 and a != 0
    return [(-b+sign*sqrt(d))/(2*a) for sign in (-1, 1)]


def _midpoint_circles():
    # Construct the two small circles directly, without identifying their
    # intersection as the circumcenter of ABC.
    a, b, c = 17+17j, 0j, 17+7
    d, e, f = (a+b)/2, (b+c)/2, (c+a)/2
    x = _other(e, b, d, c, f)
    return abs(a-_mirror(x, b, c))**2


def _contact_circles():
    ab, bc, ca = 104, 112, 120
    b, c = 0j, complex(bc)
    x = (ab**2+bc**2-ca**2)/(2*bc)
    a = complex(x, sqrt(ab**2-x*x))
    # Get the three feet from the intersection of the interior bisectors.
    i = _intersect(a, a+_unit(b-a)+_unit(c-a),
                   b, b+_unit(a-b)+_unit(c-b))
    d, e, f = [(i+_mirror(i, u, v))/2 for u, v in ((a,b), (b,c), (c,a))]
    x = _other(d, a, f, b, e)
    return abs(x-_center(a, b, c))**2


def _arc_midpoint():
    a, b, c = 30j, 0j, 72+0j
    assert abs(a-c) == 78
    o = _center(a, b, c)
    v = _unit((b-o)+(c-o))*abs(b-o)
    t, = [z for z in (o+v, o-v) if _cross(c-b, z-b)*_cross(c-b, a-b) < 0]
    s = _intersect(b, c, t, t+1j*(a-c))
    assert abs(s-c)+abs(s-b) <= abs(c-b)+1e-9
    return abs(s-c)


def _geometric_median():
    # The sum of distances is convex. A vanishing gradient certifies a
    # minimum independently of the 60-degree rotation in the solution.
    pts = (0j, 7+0j, 8*exp(1j*pi/3))
    p = sum(pts)/3
    for _ in range(500):
        weights = [1/abs(p-a) for a in pts]
        p = sum(w*a for w, a in zip(weights, pts))/sum(weights)
        if abs(sum(_unit(p-a) for a in pts)) < 1e-12:
            break
    assert abs(sum(_unit(p-a) for a in pts)) < 1e-10
    return sum(abs(p-a) for a in pts)


def _altitude_pair():
    ab, ac, am = 20, 34, 21
    u = (ab**2-ac**2+(2*am)**2)/(4*am)
    b = complex(u, sqrt(ab**2-u*u))
    c = 2*am-b
    # Solve both altitude conditions for X directly, with A at the origin.
    x = _intersect(b, b+1j*c, -c, -c+1j*b)
    y = -x
    assert abs(_dot(x-b,c))+abs(_dot(y-c,b)) < 1e-8
    return _area(b, x, y)


def _bisector_trapezoid():
    a, b, c = 0j, 21+0j, 28j

    def points(t):
        p, q = t*b, t*c
        u = _unit(b-p)+_unit(q-p)
        v = _unit(c-q)+_unit(p-q)
        return p, q, _intersect(p, p+u, q, q+v)

    # Locate the parallel cross-section whose two bisectors meet on BC.
    lo, hi = 1e-6, 1-1e-6
    for _ in range(60):
        m = (lo+hi)/2
        p, q, x = points(m)
        if _cross(c-b, x-b)*_cross(c-b, a-b) > 0:
            lo = m
        else:
            hi = m
    assert abs(_cross(c-b, x-b)) < 1e-8
    assert abs(x-b)+abs(x-c) < abs(b-c)+1e-8
    return _area(p, x, q)


def _two_secants():
    v = exp(1j*pi/3)
    a, c, b, d = 22+0j, -10+0j, 36*v, -6*v
    k = _other(0j, a, b, c, d)
    m, n = (a+c)/2, (b+d)/2
    return abs(k-_center(k, m, n))**2


def _four_sides():
    # Unfold the rectangles along every possible ordered sequence of edges.
    w, h, start = 20, 15, 4+3j
    corners = [0j, complex(w), complex(w, h), complex(0, h)]
    hits = []
    for order in permutations(range(4)):
        rect, end, gates = corners[:], start, []
        for i in order:
            a, b = rect[i], rect[(i+1) % 4]
            gates.append((a, b))
            rect = [_mirror(v, a, b) for v in rect]
            end = _mirror(end, a, b)
        if abs(end-start) < 1e-8:
            continue
        last = 0
        for a, b in gates:
            if abs(_cross(b-a, end-start)) < 1e-9:
                break
            p = _intersect(a, b, start, end)
            t = ((p-start)/(end-start)).real
            u = ((p-a)/(b-a)).real
            if not (last < t < 1 and 1e-9 < u < 1-1e-9):
                break
            last = t
        else:
            hits.append(abs(end-start))
    assert hits and isclose(min(hits), 2*abs(complex(w, h)))
    return min(hits)


def _square():
    # In a square of side s with A=(0,0), B=(s,0), C=(s,s), the three
    # measurements determine the projections of P for a given s.
    pa, pb, pc = 3, 4, 5
    u, v = pa**2-pb**2, pb**2-pc**2
    areas = _roots(2, 2*(u+v)-4*pa**2, u*u+v*v)
    for z in areas:
        s = sqrt(z)
        p = complex(z+u, z+v)/(2*s)
        for corner, radius in ((0j,pa), (s,pb), (s+1j*s,pc)):
            assert isclose(abs(p-corner), radius)
    return sum(areas)


def _tangent_circles():
    # Centers are (0,a), (d,b), (x,r). Subtracting the tangency
    # equations makes x affine in r.
    a, b = 16, 144
    d = sqrt((a+b)**2-(a-b)**2)
    slope, offset = 2*(a-b)/d, d/2
    rs = _roots(slope**2, 2*slope*offset-4*a, offset**2)
    for r in rs:
        assert r > 0
        center = complex(slope*r+offset, r)
        assert isclose(abs(center-1j*a), r+a)
        assert isclose(abs(center-complex(d, b)), r+b)
    return sum(rs)


def _moving_division_point():
    # Generate the locus by intersecting the moving line with both
    # circles and recover its center from three of the resulting points.
    a, b, u, v = 12j, -12j, -3+0j, 15+0j
    pts = []
    for i in range(360):
        direction = exp(1j*pi*i/360)
        p, q = (a+2*_dot(o-a, direction)*direction for o in (u,v))
        if min(abs(p-q), abs(p-a), abs(q-a)) < 1e-8:
            continue
        pts.append((p+2*q)/3)
    o = _center(pts[0], pts[len(pts)//3], pts[2*len(pts)//3])
    rad = abs(pts[0]-o)
    assert all(isclose(abs(p-o), rad) for p in pts)
    result = max(abs(p-b) for p in pts)
    assert isclose(result, abs(b-o)+rad)
    return result


def _inscribed_triangle():
    # A translated triangle fits precisely when both widths are at most
    # the side of the square. Between switches of its widest projection,
    # each possible positive width is concave in the angle. A minimum
    # can occur only where two projected lengths agree or at an endpoint.
    side = 12
    dirs = [exp(1j*pi*k/3) for k in range(3)]
    vectors = dirs+[1j*z for z in dirs]
    angles = {0.0, pi}
    from math import atan2
    for v in vectors:
        for w in vectors:
            for z in (v+w, v-w):
                if abs(z) > 1e-10:
                    angles.add(atan2(-z.real, z.imag) % pi)
    best = 0
    for angle in angles:
        axis = exp(1j*angle)
        width = max(abs(_dot(axis, v)) for v in vectors)
        best = max(best, _area(0j, dirs[0], dirs[1])*(side/width)**2)
    assert abs(best-round(best)) > 1e-5
    return floor(best)


def _cevians():
    # Use an oblique, non-normalized triangle of the specified area.
    a, b, c = 1+2j, 34+2j, 10+32j
    assert _area(a, b, c) == 495
    d, e, f = (2*b+c)/3, (c+2*a)/3, (a+3*b)/4
    p = _intersect(a, d, b, e)
    q = _intersect(b, e, c, f)
    r = _intersect(c, f, a, d)
    return _area(p, q, r)


def _weighted_distances():
    # Direct minimization in the polar angle, independent of inversion.
    def cost(t):
        p = 12*exp(1j*t)
        return 2*abs(p-6)+abs(p-7j)

    n = 2048
    step = 2*pi/n
    vals = [cost(i*step) for i in range(n)]
    mins = []
    for i, v in enumerate(vals):
        if v > min(vals[i-1], vals[(i+1) % n]):
            continue
        lo, hi = (i-1)*step, (i+1)*step
        for _ in range(70):
            u, w = (2*lo+hi)/3, (lo+2*hi)/3
            if cost(u) > cost(w):
                lo = u
            else:
                hi = w
        mins.append(cost((lo+hi)/2))
    return min(mins)


def verify(rows):
    checks = (
        _midpoint_circles, _contact_circles, _arc_midpoint, _geometric_median,
        _altitude_pair, _bisector_trapezoid, _two_secants, _four_sides,
        _square, _tangent_circles, _moving_division_point, _inscribed_triangle,
        _cevians, _weighted_distances,
    )
    assert len(rows) == len(checks)
    for row, check in zip(rows, checks):
        answer = row["correct_answer"]
        assert isinstance(answer, str) and answer.isdecimal() and int(answer) > 0
        value = check()
        assert isclose(value, int(answer), abs_tol=1e-7, rel_tol=0), (
            check.__name__, value, answer
        )
    return True
