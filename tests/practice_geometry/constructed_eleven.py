"""Independent geometric calculations for fourteen plane problems (G11_T19)."""
from cmath import exp
from math import cos, isclose, pi, sin, sqrt


def verify(rows):
    assert len(rows) == 14

    def close(a, b):
        return isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)

    def check(i, value):
        answer = rows[i]['correct_answer']
        assert isinstance(answer, str) and answer.isdecimal() and int(answer) > 0
        assert close(value, int(answer)), (i + 1, value, answer)

    def dot(u, v):
        return (u.conjugate() * v).real

    def det(u, v):
        return (u.conjugate() * v).imag

    def area(*p):
        return abs(sum(det(p[i-1], v) for i, v in enumerate(p))) / 2

    def foot(p, a, b):
        return a + (b-a)*dot(p-a, b-a)/abs(b-a)**2

    def meet(a, b, c, d):
        return a + (b-a)*det(c-a, d-c)/det(b-a, d-c)

    def center(a, b, c):
        u, v = (a+b)/2, (a+c)/2
        return meet(u, u+1j*(a-b), v, v+1j*(a-c))

    def third(ab, ac, bc):
        x = (ab**2 + ac**2 - bc**2)/(2*ab)
        return x + 1j*sqrt(ac**2-x*x)

    def root(f, left, right):
        lower = f(left) < 0
        assert lower != (f(right) < 0)
        for _ in range(75):
            m = (left+right)/2
            if (f(m) < 0) == lower:
                left = m
            else:
                right = m
        return (left+right)/2

    def maximum(f, left, right):
        for _ in range(100):
            x, y = (2*left+right)/3, (left+2*right)/3
            if f(x) > f(y):
                right = y
            else:
                left = x
        return f((left+right)/2)

    # 1. Recover both circles, then reflect their first intersection in
    # their line of centers. Check the angles at the second intersection.
    m, p, e, d = 0j, 6, 10, 20
    def angular_sine(a, x, b):
        return abs(det(a-x, b-x))/(abs(a-x)*abs(b-x))

    def make_b(x):
        return x + 1j*sqrt((26/2)**2-x*x)

    def mismatch(x):
        b = make_b(x)
        return angular_sine(b, d, p) - angular_sine(-b, e, p)

    b = make_b(root(mismatch, -8, 8))
    c = -b
    u, v = center(b, p, d), center(c, p, e)
    a = 2*foot(p, u, v)-p
    assert abs(a-p) > 1e-6 and close(abs(a-u), abs(b-u)) and close(abs(a-v), abs(c-v))
    assert close(angular_sine(b, a, p), angular_sine(c, a, p))
    check(0, abs(b-p)**2)

    # 2. E is the origin. Parameterize C and D by opposite angles.
    # A and B are intersections of the horizontal bases with the diagonals.
    def trapezoid(t):
        c, d, o = 10*exp(1j*t), 15*exp(-1j*t), 24/5
        a = meet(d, d+1, c, o)
        b = meet(c, c+1, d, o)
        return a, b, c, d

    t = root(lambda t: det(*trapezoid(t)[:2]), .1, 1.4)
    check(1, area(*trapezoid(t)))

    # 3. Vary AC. Recover D as the other endpoint of a horizontal chord.
    def second(x):
        a, b, c = 0j, 8, third(8, x, 4*sqrt(7))
        o = center((a+b)/2, (b+c)/2, c)
        return c, c + 2*(o-c).real

    x = root(lambda t: abs(second(t)[0]-second(t)[1])-14, 7, 17)
    check(2, abs(second(x)[1])**2)

    # 4. Intersect the actual altitudes. Fit the angle and shorter side.
    def orthic(t, x):
        a, b, c = 0j, x, (44-x)*exp(1j*t)
        e, f = foot(b, a, c), foot(c, a, b)
        h = meet(b, e, c, f)
        return abs(e-f), abs(a-h), area(b, h, c)

    def residual(t):
        ef, ah, _ = orthic(t, 22)
        return 15*ef-12*ah

    t = root(residual, .4, 1.35)
    x = root(lambda x: orthic(t, x)[0]-12, 12, 22)
    ef, ah, target = orthic(t, x)
    assert close(ef, 12) and close(ah, 15)
    check(3, target)

    # 5. Work directly with the diameter circle, varying AX:CY.
    a, b, c = 13, 0j, 11*exp(1j*pi/3)
    def chord_sum(t):
        def error(length):
            x = a - length*cos(t)
            y = c*(1-length*sin(t)/abs(c))
            return abs(x+y-a-c)-abs(a-c)
        length = root(error, 0, 20)
        return length*(cos(t)+sin(t))

    check(4, maximum(chord_sum, 0, pi/2))

    # 6. Compute the circumcenter of each moving triangle by bisectors.
    vertices = (0j, 16, third(16, 14*sqrt(2), 10*sqrt(2)))
    def aw(t):
        return abs(center(*(v + 1j*(t-v) for v in vertices)))

    check(5, -maximum(lambda t: -aw(t), 0, 16))

    # 7. Normalize BC to one, then rescale the whole figure so AX = 8.
    b, c, x = 0j, 1, .8-.4j
    assert close(abs(x-b), 2*abs(x-c)) and close(abs(x-.5), .5)
    def scaled_area(t):
        a = .5 + .5*exp(1j*t)
        return area(a, b, c)*(8/abs(a-x))**2

    check(6, maximum(scaled_area, 0, pi))

    # 8. Vary A along its arc. Use barycentric coordinates of the incenter.
    b, c = -7.5, 7.5
    d = -1j*sqrt(10**2 - abs(b)**2)
    o = center(b, c, d)
    def incenter_data(t):
        a = o + abs(b-o)*exp(1j*t)
        u, v, w = abs(c-b), abs(a-c), abs(a-b)
        i = (u*a + v*b + w*c)/(u+v+w)
        assert abs(det(i-a, d-a)) < 1e-7
        return abs(i-a), v*w

    t = root(lambda t: incenter_data(t)[0]-4, 0, pi/2)
    check(7, incenter_data(t)[1])

    # 9. Construct one admissible triple of affine motions explicitly.
    def moving(t):
        a, b, c = 0j, 50, 45j
        return area(a + t*(b-a)/5, b + t*(c-b)/3, c + 2*t*(a-c)/5)

    assert all(close(moving(t), value) for t, value in enumerate((1125, 390, 285)))
    check(8, -maximum(lambda t: -moving(t), 0, 2))

    # 10. For fixed A optimize q = PB^2/AB^2 over B = V + r*e, |e|=1.
    # Tangency is equivalent to (n0-q*d0)^2 = |n-q*d|^2, so the larger
    # root is the extremal ratio. Optimize the remaining angle numerically.
    def ratio(angle):
        a, v, r = 15 + 9*exp(1j*angle), 20j, 12
        n0, n = abs(v)**2 + r*r, 2*r*v
        d0, d = abs(v-a)**2 + r*r, 2*r*(v-a)
        aa = d0**2-abs(d)**2
        bb = n0*d0-dot(n, d)
        cc = n0**2-abs(n)**2
        q = (bb + sqrt(bb**2-aa*cc)) / aa
        return abs(a)*sqrt(q)

    step = pi / 90
    best = max(range(180), key=lambda j: ratio(j*step))
    check(9, maximum(ratio, (best-1)*step, (best+1)*step))

    # 11. Weiszfeld iteration for the geometric median, with a stationary
    # point check on the sum of the three Euclidean distances.
    vertices = (0j, 7, third(7, sqrt(79), sqrt(109)))
    p = sum(vertices)/3
    for _ in range(160):
        weights = [1/abs(p-v) for v in vertices]
        p = sum(v*w for v, w in zip(vertices, weights))/sum(weights)
    assert abs(sum((p-v)/abs(p-v) for v in vertices)) < 1e-10
    check(10, sum(abs(p-v) for v in vertices))

    # 12. Draw the four exterior squares for non-similar realizations.
    for sign, t, s in [(1, .2, .7), (-1, .8, .3), (1, .5, .5)]:
        u, v = 10, 18*(sign*.6 + .8j)
        p = [-t*u, -s*v, (1-t)*u, (1-s)*v]
        assert close(area(*p), 72)
        centers = []
        for j, b in enumerate(p):
            a = p[j-1]
            c = b + (b-a)*exp(-1j*pi/2)
            centers.append((a+c)/2)
        midpoints = [(centers[j-1]+c)/2 for j, c in enumerate(centers)]
        check(11, area(*midpoints))

    # 13. Work in a different frame, with AB horizontal. Search directly
    # for internal tangency on the angular bisector.
    a, b, c = 0j, 120, third(120, 280, 272)
    o = center(a, b, c)
    direction = b/abs(b) + c/abs(c)
    direction /= abs(direction)
    def gap(t):
        p = direction*t
        return abs(p-o) + abs(p-foot(p, a, b)) - abs(o)

    p = direction*root(gap, 1, 200)
    for vertex in (b, c):
        q = foot(p, a, vertex)
        assert 0 < (q/vertex).real < 1
        check(12, abs(q-p))

    # 14. Construct chords in several directions, including AB. Optimize
    # using the three perpendicular projections at each sample point.
    a, b, c = 20j, -15, 15
    o = center(a, b, c)
    for direction in (1, exp(.31j), 1j, (b-a)/abs(b-a)):
        mid = o + 1j*direction*sqrt(abs(o-a)**2-(25/2)**2)
        def pedal(t):
            p = mid + t*direction
            return area(foot(p, b, c), foot(p, c, a), foot(p, a, b))

        assert close(pedal(-12.5), 0) and close(pedal(12.5), 0)
        check(13, maximum(pedal, -12.5, 12.5))
