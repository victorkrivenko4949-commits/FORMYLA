"""Independent geometric calculations for the ten spatial problems (G11_T20)."""
from itertools import combinations
from math import cos, dist, hypot, isclose, pi, sin, sqrt


def verify(rows):
    assert len(rows) == 10

    def close(a, b):
        return isclose(a, b, rel_tol=1e-10, abs_tol=1e-9)

    def check(i, value):
        answer = rows[i]['correct_answer']
        assert isinstance(answer, str) and answer.isdecimal() and int(answer) > 0
        assert close(value, int(answer)), (i + 1, value, answer)

    def sub(x, y):
        return tuple(a - b for a, b in zip(x, y))

    def at(x, u, t):
        return tuple(a + t * b for a, b in zip(x, u))

    def dot(u, v):
        return sum(a * b for a, b in zip(u, v))

    def cross(u, v):
        a, b, c = u
        x, y, z = v
        return (b*z-c*y, c*x-a*z, a*y-b*x)

    def norm(u):
        return sqrt(dot(u, u))

    def area(a, b, c):
        return norm(cross(sub(b, a), sub(c, a))) / 2

    def root(f, left, right):
        assert f(left) <= 0 <= f(right)
        for _ in range(90):
            mid = (left + right) / 2
            if f(mid) < 0:
                left = mid
            else:
                right = mid
        return (left + right) / 2

    def minimum(f, left, right):
        for _ in range(105):
            x = (2 * left + right) / 3
            y = (2 * right + left) / 3
            if f(x) > f(y):
                left = x
            else:
                right = y
        return f((left + right) / 2)

    # 1. Integrate the difference of two right triangular slices.
    o = (0, 0, 0)
    a, b, c = (12, 0, 0), (0, 12, 0), (0, 0, 6)
    m, n = at(o, a, .5), at(o, b, .5)
    face = cross(sub(b, a), sub(c, a))
    cut = cross(sub(m, n), face)

    def width(z, normal, point):
        assert normal[0] == normal[1] != 0
        return (dot(point, normal) - normal[2] * z) / normal[0]

    def outer(z):
        return width(z, face, a)

    def inner(z):
        return width(z, cut, m)

    def slice_area(z):
        return (outer(z)**2 - inner(z)**2) / 2

    top = root(lambda z: inner(z) - outer(z), 0, c[2])
    check(0, top * (slice_area(0) + 4*slice_area(top/2) + slice_area(top))/6)

    # 2. Search integer witnesses to the perpendicular-distance lower bound.
    s = (3, 8, 6)
    areas = [area(s, (x, 0, 0), (0, y, 0))
             for x in range(16) for y in range(16) if x*x + y*y == 15**2]
    assert close(min(areas), 15 * abs(s[2]) / 2)
    check(1, min(areas))

    # 3. Intersect the actual parametric line with the sphere.
    p = (0, 0, 20)
    a = (12, sqrt(20**2 - 10**2 - 12**2), 10)
    b = (-a[0], a[1], a[2])
    d = sub(at(a, sub(b, a), .5), p)
    t = -2 * dot(p, d) / dot(d, d)
    f = at(p, d, t)
    assert t > 1 and close(norm(f), 20)
    check(2, dist(p, f))

    # 4. Reconstruct the tetrahedron vertex by vertex, then solve three
    # linear equations for the circumcenter by forward substitution.
    a, b = o, (10, 0, 0)
    cx = (180 + b[0]**2 - 16**2) / (2*b[0])
    c = (cx, sqrt(180 - cx**2), 0)
    dx = (16**2 + b[0]**2 - 180) / (2*b[0])
    dy = ((16**2 + 180 - 14**2)/2 - dx*cx) / c[1]
    d = (dx, dy, sqrt(16**2 - dx**2 - dy**2))
    center = [0., 0., 0.]
    for j, v in enumerate([b, c, d]):
        center[j] = (.5*dot(v, v) - dot(center, v)) / v[j]
    assert all(close(dist(center, v), norm(center)) for v in [b, c, d])
    check(3, dot(center, center))

    # 5. Construct a compatible simplex, project onto every face and take
    # the determinant directly, independently of the surface-area identity.
    a, b, c = (18, 0, 0), (0, 12, 0), (0, 0, 6)
    center = (2, 2, 2)

    def contact(x, y, z):
        direction = cross(sub(y, x), sub(z, x))
        offset = dot(sub(x, center), direction) / dot(direction, direction)
        foot = at(center, direction, offset)
        assert close(dist(center, foot), 2)
        assert close(sum(area(p, q, foot) for p, q in combinations((x, y, z), 2)), area(x, y, z))
        return foot

    assert (area(o, a, b), area(o, b, c), area(o, a, c)) == (108, 36, 54)
    assert close(area(o, b, contact(o, a, b)), 12)
    assert close(area(a, c, contact(o, a, c)), 30)
    contact(o, b, c)
    contact(a, b, c)
    check(4, abs(dot(a, cross(b, c))) / 6)

    # 6. Optimize numerically over the base radius, using polygon vertices.
    def volume(r):
        vertices = [(r*cos(j*pi/3), r*sin(j*pi/3), 0) for j in range(6)]
        base = sum(area(o, vertices[i-1], v) for i, v in enumerate(vertices))
        return base * 2 * sqrt(4**2-r*r)

    check(5, -minimum(lambda r: -volume(r), 0, 4))

    # 7. A common perpendicular to two skew segments.
    m, c = (5, 0, 0), (10, 10, 0)
    n, b1 = (0, 5, 10), (10, 0, 10)
    u, v, w = sub(c, m), sub(b1, n), sub(n, m)
    normal = cross(u, v)
    t = dot(cross(w, v), normal) / dot(normal, normal)
    s = dot(cross(w, u), normal) / dot(normal, normal)
    p, q = at(m, u, t), at(n, v, s)
    assert 0 < t < 1 and 0 < s < 1
    assert close(dot(sub(p, q), u), 0) and close(dot(sub(p, q), v), 0)
    check(6, dot(p, p))

    # 8. Find the shorter side by solving the path minimization in 3D.
    def path_error(x):
        y = (35 - x**3)**(1/3)
        return minimum(lambda z: hypot(x, z) + hypot(y, 12-z), 0, 12) - 13

    x = root(path_error, .01, (35/2)**(1/3))
    y = (35 - x**3)**(1/3)
    check(7, 12*x*y)

    # 9. Count exposed faces in a witness attaining the graph upper bound.
    steps = [tuple(sign if j == axis else 0 for j in range(3))
             for sign in (-1, 1) for axis in range(3)]
    cubes = {at(o, v, k) for v in steps for k in range(5)}
    surface = sum(at(p, v, 1) not in cubes for p in cubes for v in steps)
    unused = cubes - {o}
    sizes = []
    while unused:
        stack, count = [unused.pop()], 0
        while stack:
            p = stack.pop()
            count += 1
            for v in steps:
                q = at(p, v, 1)
                if q in unused:
                    unused.remove(q)
                    stack.append(q)
        sizes.append(count)
    assert max(sizes) <= 4 and len(sizes) <= len(steps)
    upper = 1 + 4*len(steps)
    assert surface == 6*upper - 2*(upper - 1)
    check(8, surface)

    # 10. Put the tangency plane at z=0. The slant line passes through
    # (3,0) in the axial plane, at distances r, R from (0,r), (0,-R).
    ratio = 64**(1/3)
    def radii(slope):
        u = hypot(1, slope)
        return 3*slope/(u+1), 3*slope/(u-1)
    slope = root(lambda k: ratio-radii(k)[1]/radii(k)[0], .01, 10)
    small, large = radii(slope)
    assert close((large/small)**3, 64) and 2*small < 3*slope
    check(9, 3*slope + 2*large)
