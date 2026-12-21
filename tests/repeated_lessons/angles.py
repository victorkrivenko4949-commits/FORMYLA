"""Independent coordinate checks for the 14 new G10_T16 level-4 exercises."""
from math import asin, atan2, cos, degrees, isclose, radians, sin, sqrt


def _rot(t):
    return complex(cos(radians(t)), sin(radians(t)))


def _cross(a, b):
    return (a.conjugate() * b).imag


def _angle(a, v, b):
    z = (a-v)/(b-v)
    return abs(degrees(atan2(z.imag, z.real)))


def _line(a, direction, b, other):
    return a + direction * (_cross(b-a, other) / _cross(direction, other))


def _foot(p, a, b):
    return a + (b-a)*((p-a)/(b-a)).real


def _center(a, b, c):
    return _line((a+b)/2, 1j*(a-b), (a+c)/2, 1j*(a-c))


def _inc(a, b, c, ex=False):
    x = abs(b-c)*(-1 if ex else 1)
    y, z = abs(c-a), abs(a-b)
    return (x*a+y*b+z*c)/(x+y+z)


def _zero(f, l, r):
    neg = f(l) < 0
    assert neg != (f(r) < 0), (f(l), f(r))
    for _ in range(70):
        t = (l+r)/2
        if (f(t) < 0) == neg:
            l = t
        else:
            r = t
    assert abs(f(t)) < 1e-7
    return t


def _unit(a):
    return a/abs(a)


def verify(rows):
    assert len(rows) == 14

    def check(i, x):
        assert isclose(float(rows[i-1]["correct_answer"]), x, rel_tol=1e-10, abs_tol=1e-8), (i, x)

    # 1. Locate M by the ratio of the two measured products, then scale the square.
    m = _rot(_zero(lambda t: abs(_rot(t)-1)*abs(_rot(t)-1j) /
                   (abs(_rot(t)+1)*abs(_rot(t)+1j)) - 3/28, 0, 45))
    scale2 = 3*sqrt(2)/(abs(m-1)*abs(m-1j))
    assert isclose(scale2*abs(m+1)*abs(m+1j), 28*sqrt(2))
    check(1, scale2*abs(1-1j)**2)

    # 2. Intersect the actual angle bisectors by the usual barycentric formula.
    for beta in (19.2, 33, 75.6, 88.8):
        a,b,c = _rot(beta), 0j, 1+0j
        d = _foot(a,b,c)
        i = _inc(a,b,d)
        assert abs(_cross(i-b,(a+c)/2-b)) < 1e-9
        check(2, (14*abs(_center(a,i,c)-a)/abs(c-i))**2)

    # 3. Parametrize the two perpendicular diagonals. The opposite right triangles
    # are similar in reverse order. Determine their shapes from the area.
    def quad(theta):
        x,y = _rot(theta).real,_rot(theta).imag
        return 20*x, 20j*y, -10*y, -10j*x

    def area(t):
        a,b,c,d = quad(t)
        return abs(_cross(a-c,b-d))/2

    a,b,c,d = quad(_zero(lambda t: area(t)-220, 0, 45))
    o = _center(a,b,c)
    assert isclose(abs(o-d), abs(o-a))
    check(3, abs(o)**2)

    # 4. Start with two adjacent sides, locate D by the chord length, and solve
    # for the missing angle. Independently test all four distances to the sides.
    def bicentric(t):
        a,b,c = 5*_rot(t),0j,12+0j
        o = _center(a,b,c)
        d = o+(c-o)*_rot(2*degrees(asin(15/(2*abs(c-o)))))
        return a,b,c,d

    def side(t):
        a,b,c,d = bicentric(t)
        return abs(d-a)

    a,b,c,d = bicentric(_zero(lambda t: side(t)-8, 108, 112))
    i = _line(b,_unit(a-b)+_unit(c-b),c,_unit(b-c)+_unit(d-c))
    distances = [abs(_foot(i,x,y)-i) for x,y in ((a,b),(b,c),(c,d),(d,a))]
    assert max(distances)-min(distances) < 1e-8
    check(4, distances[0]**2)

    # 5. Use actual intersections with the sides, including both mirror images.
    a,b,c = 0j,12+0j,12*_rot(60)
    o = _center(a,b,c)
    for endpoint in (b,c):
        dest = c if endpoint == b else b

        def chord(t):
            m = t*endpoint
            return m, _line(m,o-m,a,dest)
        t = _zero(lambda t: abs(chord(t)[0]-chord(t)[1])**2-85, .5, 2/3)
        m,n = chord(t)
        check(5, abs(m-endpoint)*abs(n-dest))

    # 6. Exhaust acute integer-angle triangles on the unit circle.
    possible = []
    for alpha in range(1,90):
        for beta in range(1,90):
            gamma = 180-alpha-beta
            if not 0 < gamma < beta:
                continue
            a,b,c = 1+0j, _rot(2*gamma), _rot(-2*beta)
            h = _line(a, 1j*(b-c), b, 1j*(a-c))
            if isclose(abs(a-h),1) and abs(h)>1e-9 and isclose(_angle(a,h,0j),71):
                possible.append(beta)
    assert len(possible)==1
    check(6, possible[0])

    # 7. Use only B,P,Q to compute the circumcenter.
    a,b,c = 12j,-6+0j,8+0j
    p,q = _foot(0j,a,b), _foot(0j,a,c)
    check(7, abs(_center(b,p,q)-b)**2)

    # 8. Model both tangent pairs with a common axis. Locate the centers as
    # intersections of their respective normals with that axis.
    def circles(t):
        p = 30*_rot(t)
        a = _line(p,1j*(p-50),0j,1)
        b = _line(p,1j*p,0j,1)
        return abs(a-b)-abs(p-b), abs(a-b)
    t = _zero(lambda t: circles(t)[0], 20, 45)
    check(8, circles(t)[1])

    # 9. Parametrize BC by its minor arc, ensuring AD is twice as long.
    def points(t):
        a,b,c,d = 1+0j, _rot(40), _rot(40+t), _rot(-2*degrees(asin(2*sin(radians(t/2)))))
        k = 4/abs(b-c)
        return k*abs(a+c-b-d)/2, _angle(c,a,d)
    t = _zero(lambda t: points(t)[0]-2*sqrt(3), 30, 59)
    check(9, points(t)[1])

    # 10. Evaluate the projected triangles over the major arc, including its
    # midpoint. Bound the areas via the distance from the center to the chord.
    a,b = 8*_rot(-60),8*_rot(60)
    areas = []
    for k in range(1,2400):
        p = 8*_rot(60+k/10)
        m,n = _foot(a,p,b),_foot(b,p,a)
        areas.append(abs(_cross(m-p,n-p))/2)
    assert isclose(max(areas), abs(a-b)*(8+abs(_foot(0j,a,b)))/8)
    check(10, max(areas)**2)

    # 11. Recover A from the three side lengths, varying the unknown tangent.
    def centers(x):
        b,c = 0j,8+0j
        u = ((3+x)**2+64-(5+x)**2)/16
        a = complex(u, sqrt((3+x)**2-u*u))
        m = (_inc(a,b,c)+_inc(a,b,c,ex=True))/2
        return abs(m-b), _angle(b,a,c)
    x = _zero(lambda x: centers(x)[0]-8, .03, 2)
    check(11, centers(x)[1])

    # 12. For n >= 18, six side steps turn by at most 120 degrees, so the
    # second circumradius 1/(2*cos(6*pi/n)) cannot exceed the first radius.
    candidates = []
    for n in range(13,18):
        p,q = _rot(1080/n),_rot(-1080/n)
        b = _center(0j,p,q)
        m = 360/_angle(p,b,q)
        if abs(b) > 1 and isclose(m,round(m)) and round(m) >= 3 and n != round(m):
            candidates.append(n)
    check(12, sum(candidates))

    # 13. Intersect the bisector and altitude with the original circle and
    # form the two pedal lines without using any auxiliary circle.
    c,a = 0j,1+0j
    b = _line(c,_rot(68),a,_rot(180-54))
    o = _center(c,a,b)
    p = 2*_foot(o,a,a+_unit(b-a)+_unit(c-a))-a
    q = 2*_foot(o,b,b+1j*(a-c))-b
    x,y = _foot(p,c,a),_foot(p,c,b)
    u,v = _foot(q,c,a),_foot(q,c,b)
    theta = _angle(y-x,0j,v-u)
    check(13,min(theta,180-theta))

    # 14. Determine the shape from tangent intersections, then rescale.
    def ratio(t):
        a,b,c = 0j,t+0j,_rot(60)
        o = _center(a,b,c)
        z = _line(b,1j*(b-o),c,1j*(c-o))
        k = _line(a,z-a,b,c-b)
        assert 0 < (k/z).real < 1 and 0 < ((k-b)/(c-b)).real < 1
        return abs(k-b)/abs(k-c)
    t = _zero(lambda t: ratio(t)-9/16, .6, .9)
    check(14,(1+t)*(2*sqrt(13))/abs(t-_rot(60)))
