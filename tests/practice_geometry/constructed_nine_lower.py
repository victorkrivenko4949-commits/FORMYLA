"""Independent verification of six grade-nine level-three geometry tasks."""
from cmath import exp
from math import acos, degrees, isclose, pi, sqrt


def _dot(a, b):
    return (a.conjugate()*b).real


def _cross(a, b):
    return (a.conjugate()*b).imag


def _foot(p, a, b):
    return a+(b-a)*((p-a)/(b-a)).real


def _altitude_feet():
    a, b, c = 0j, complex(28), 42*exp(1j*pi/3)
    h = _foot(a, b, c)
    p, q = _foot(h, a, b), _foot(h, a, c)
    return abs(p-q)**2


def _equilateral_angle():
    # Place A=(0,0), B=(s,0), C=(s/2,s*sqrt(3)/2). Subtract the
    # squared-distance equations to express P in terms of z=s^2.
    pa, pb, pc = 3, 4, 5
    u = pa**2-pb**2
    v = 2*(pa**2-pc**2)-u
    # (z+u)^2 + (z+v)^2/3 = 4*z*pa^2
    a, b, c = 4, 6*u+2*v-12*pa**2, 3*u*u+v*v
    candidates = []
    for sign in (-1, 1):
        z = (-b+sign*sqrt(b*b-4*a*c))/(2*a)
        if z <= 0:
            continue
        s = sqrt(z)
        p = complex(z+u, (z+v)/sqrt(3))/(2*s)
        vertices = (0j, complex(s), s*exp(1j*pi/3))
        if min(_cross(vertices[(i+1) % 3]-pt, p-pt)
               for i, pt in enumerate(vertices)) <= 0:
            continue
        assert all(isclose(abs(p-pt), distance)
                   for pt, distance in zip(vertices, (pa, pb, pc)))
        candidates.append(degrees(acos(_dot(-p, s-p)/(pa*pb))))
    angle, = candidates
    return angle


def _integer_distances():
    # For each possible distance from the horizontal base and the left
    # side, intersect the two offset lines and test the right side.
    height = 20
    a, b, c = height*1j, complex(-height/sqrt(3)), complex(height/sqrt(3))
    total = 0
    for d in range(1, height):
        for e in range(1, height):
            x = b.real+(d+2*e)/sqrt(3)
            p = complex(x, d)
            if _cross(c-b, p-b) <= 0 or _cross(a-c, p-c) <= 1e-8:
                continue
            distances = [abs(p-_foot(p, u, v)) for u, v in ((b,c), (a,b), (a,c))]
            assert isclose(distances[0], d) and isclose(distances[1], e)
            nearest = [round(x) for x in distances]
            if (min(nearest) > 0 and len(set(nearest)) == 3
                    and all(isclose(x, y) for x, y in zip(nearest, distances))):
                total += distances[0]
    return total


def _bisector_trapezoid():
    ab, ad, bc = 14, 13, 15

    def trial(x, sign=1):
        # x is the horizontal component from D to A. Since BC>AD,
        # the two possible signs of the projection of BC are distinct.
        h = sqrt(ad*ad-x*x)
        a, b = complex(x, h), complex(x+ab, h)
        d, c = 0j, complex(b.real+sign*sqrt(bc*bc-h*h))
        u = (d-a)/ad+(b-a)/ab
        v = (c-b)/bc+(a-b)/ab
        left = a-u*(h/u.imag)
        right = b-v*(h/v.imag)
        return left.real-right.real, a, b, c, d, left

    # The base length x+ab +/- sqrt(x*x+bc*bc-ad*ad) increases strictly
    # with x for either sign. Check which branch can have coinciding cuts.
    lo, hi = -ad+1e-6, ad-1e-6
    assert trial(lo, -1)[0] > 0 and trial(hi, -1)[0] > 0
    assert trial(lo)[0] > 0 > trial(hi)[0]
    for _ in range(60):
        x = (lo+hi)/2
        if trial(x)[0] > 0:
            lo = x
        else:
            hi = x
    error, a, b, c, d, p = trial(x)
    assert abs(error) < 1e-9 and 0 < p.real < c.real
    assert isclose(abs(a-d), ad) and isclose(abs(b-c), bc)
    return (abs(_cross(b-a, c-a))+abs(_cross(c-a, d-a)))/2


def _moving_midpoint():
    # Intersect a rotating ray from the origin with circles whose
    # centers are on the positive real axis. Optimize the distance
    # directly, without using the locus of M.
    p = 12j

    def objective(t):
        v = exp(1j*t)
        a, b = [v*(2*r*v.real) for r in (4, 14)]
        assert isclose(abs(a-4), 4) and isclose(abs(b-14), 14)
        return abs(p-(a+b)/2)

    n = 1024
    step = pi/n
    scores = [objective(-pi/2+i*step) for i in range(n+1)]
    k = max(range(n+1), key=scores.__getitem__)
    assert 0 < k < n
    lo, hi = -pi/2+(k-1)*step, -pi/2+(k+1)*step
    for _ in range(60):
        u, v = (2*lo+hi)/3, (lo+2*hi)/3
        if objective(u) < objective(v):
            lo = u
        else:
            hi = v
    return objective((lo+hi)/2)


def _median():
    ab, ac, am = 13, 15, 7
    a, b = 0j, complex(ab)
    x = ((2*am)**2-ab**2-ac**2)/(2*ab)
    c = complex(x, sqrt(ac**2-x*x))
    m = (b+c)/2
    assert isclose(abs(a-m), am)
    return abs(_foot(b, a, m)-_foot(c, a, m))


def verify(rows):
    checks = (_altitude_feet, _equilateral_angle, _integer_distances,
              _bisector_trapezoid, _moving_midpoint, _median)
    assert len(rows) == len(checks)
    for row, check in zip(rows, checks):
        answer = row["correct_answer"]
        assert isinstance(answer, str) and answer.isdecimal() and int(answer) > 0
        value = check()
        assert isclose(value, int(answer), abs_tol=1e-7, rel_tol=0), (
            check.__name__, value, answer
        )
    return True
