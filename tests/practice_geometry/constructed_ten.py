"""Independent Cartesian checks for the twelve grade 10 construction exercises."""

from cmath import rect
from math import asin, cos, dist, isclose, pi, sin, sqrt
from itertools import combinations, combinations_with_replacement, permutations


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

def _square_centers():
    # Place the crossing at the origin and vary the positions of both
    # endpoints on each diagonal. Construct the far corners of the squares.
    values = []
    for sign in (-1, 1):
        vy = 2*72/10
        v = complex(sign * sqrt(18**2-vy**2), vy)
        for t in (0.25, 0.6):
            for s in (0.1, 0.5, 0.7):
                a, c = complex(-10*t), complex(10*(1-t))
                b, d = -s*v, (1-s)*v
                assert _near(_area(a,b,c,d),72)
                opposite_a = b - 1j*(b-a)
                opposite_c = d - 1j*(d-c)
                p = (a+opposite_a)/2
                q = (c+opposite_c)/2
                values.append(abs(q-p)**2)
    assert all(_near(d,values[0]) for d in values)
    return values[0]


def _minimum_distance_sum():
    # The sum of norms is convex. A vanishing gradient certifies a
    # global minimum. Find that point numerically by Weiszfeld iteration.
    x = (7**2 + 8**2 - 57)/(2*7)
    vertices = (0j, complex(7), complex(x,sqrt(8**2-x*x)))
    p = sum(vertices)/3
    for _ in range(250):
        weights = [1/abs(p-z) for z in vertices]
        p = sum(w*z for z,w in zip(vertices,weights))/sum(weights)
    assert _near(abs(sum(_unit(p-z) for z in vertices)),0)
    return sum(abs(p-z) for z in vertices)


def _inscribed_perimeter():
    # The perimeter is a sum of norms of affine differences of side points.
    # Stationarity in ALL three side directions gives the global minimum.
    b, c = -75+0j, 75+0j
    a = 1j*sqrt(125**2-abs(c)**2)
    def frame(t):
        return (b+c)/2, a+t*(c-a), a+t*(b-a)
    def derivative(t):
        x,y,z = frame(t)
        return _dot(_unit(y-x)+_unit(y-z), c-a)
    points = frame(_root(derivative,0.01,0.99))
    for k,direction in enumerate((c-b,a-c,b-a)):
        grad = sum(_unit(points[k]-v) for v in points if v!=points[k])
        assert _near(_dot(grad,direction),0)
    return sum(abs(u-v) for u,v in combinations(points,2))


def _mirror_incenter():
    # Compute O and I from their defining perpendicular and angle
    # bisectors, independent of any prediction about the opposite angle.
    def construct(x):
        y = 13-x
        b,c = 0j,7+0j
        u = (x*x-y*y+abs(c)**2)/(2*c.real)
        a = complex(u,sqrt(x*x-u*u))
        m, n = (a+b)/2, (b+c)/2
        o = _meet(m,m+1j*(a-b),n,n+1j*(c-b))
        i = _meet(b,b+_unit(a-b)+1,c,c+_unit(a-c)-1)
        return abs(i.conjugate()-o)-abs(o-b),abs(a-i)**2
    roots = [_root(lambda x: construct(x)[0],lo,hi)
             for lo,hi in ((3.1,6.5),(6.5,9.9))]
    values = [construct(x)[1] for x in roots]
    assert _near(*values)
    return values[0]


def _three_segments():
    # Use Heron's polynomial in the three squared side lengths, without
    # lifting the construction into space. It is an even quartic about
    # the midpoint. Both nonconstant coefficients must be positive.
    def sixteen_area_squared(t):
        x, y = 6+t, 6-t
        u,v,w = 12**2+x*x,12**2+y*y,x*x+y*y
        return 2*(u*v+v*w+w*u)-u*u-v*v-w*w
    constant = sixteen_area_squared(0)
    delta = sixteen_area_squared(1)-constant
    fourth = (sixteen_area_squared(2)-constant-4*delta)//12
    second = delta-fourth
    assert min(constant,second,fourth)>0
    for t in range(-6,7):
        assert sixteen_area_squared(t)==constant+second*t*t+fourth*t**4
    return sqrt(constant)/4


def _centroid():
    # Three distinct triangles for each ratio, constructed by median
    # intersection. The reflection is about the real axis.
    values = []
    for alpha in (pi/12,pi/4,pi/3):
        def construct(x):
            b,c = rect(x,alpha),rect(15-x,-alpha)
            g = _meet(0j,(b+c)/2,b,c/2)
            h = g.conjugate()
            return _cross(c-b,h-b),abs(b)*abs(c),abs(h-b)+abs(c-h)-abs(c-b)
        for lo,hi in ((0.1,7.5),(7.5,14.9)):
            x = _root(lambda v: construct(v)[0],lo,hi)
            _,product,error = construct(x)
            assert _near(error,0)
            values.append(product)
    assert all(_near(v,values[0]) for v in values)
    return values[0]


def _touching_circles():
    # MN is horizontal. Locate the contact point and the intersection
    # of the other external tangent with MN via the line of centers.
    def construct(r):
        first = 1j*r
        def separation(big):
            return abs(24+1j*big-first)-big-r
        big = _root(separation,r,2000)
        second = 24+1j*big
        t = first+r*_unit(second-first)
        p = _meet(first,second,0j,24+0j)
        assert _near(abs(t-second),big)
        return abs(p-t)-24,r*r+big*big
    radius = _root(lambda x: construct(x)[0],1,11)
    return construct(radius)[1]


def _polar_intersection():
    o,p = 0j,29+0j
    tangent_angle = asin(21/abs(p))
    a = p+_dot(-p,rect(1,pi-tangent_angle))*rect(1,pi-tangent_angle)
    b = a.conjugate()
    assert _near(abs(a),21) and _near(_dot(a,p-a),0)
    def chord(angle):
        direction = rect(1,pi+angle)
        m = p+_dot(o-p,direction)*direction
        half = sqrt(max(0,21**2-abs(m)**2))
        return m-half*direction,m+half*direction
    def difference(angle):
        x,y = chord(angle)
        return abs(y-x)-30
    values=[]
    for lo,hi in ((-tangent_angle,0),(0,tangent_angle)):
        x,y = chord(_root(difference,lo,hi))
        k = _meet(x,y,a,b)
        assert _near(abs(k-x)+abs(k-y),30)
        values.append(abs(k-p))
    assert _near(*values)
    return values[0]


def _cyclic_area():
    # Start with A,B on perpendicular axes, then solve for C,D using
    # PA*PC=PB*PD and the length of the second median.
    def first(angle):
        return 2*5*cos(angle)+0j,1j*2*5*sin(angle)
    areas=[]
    for lo,hi in ((0,pi/4),(pi/4,pi/2)):
        angle = _root(lambda t:_area(0j,*first(t))-24,lo,hi)
        a,b = first(angle)
        def last(t):
            return -t+0j,-1j*t*abs(a)/abs(b)
        x = _root(lambda t:abs(sum(last(t))/2)-10,0,50)
        c,d = last(x)
        o = (a+c)/2+(b+d)/2
        assert all(_near(abs(z-o),abs(a-o)) for z in (b,c,d))
        areas.append(_area(a,b,c,d))
    assert _near(*areas)
    return areas[0]


def _pyramid():
    # Two equal opposite edges per length force all lengths to be
    # half-integers at worst. Enumerate their doubled values and build a
    # disphenoid in 3D. Measure all cycles and all faces independently.
    target = [54,56,58]
    candidates = []
    for x,y,z in combinations_with_replacement(range(1,max(target)),3):
        if [x+y,x+z,y+z] != target:
            continue
        a,b,c = x/2,y/2,z/2
        u = sqrt((b*b+c*c-a*a)/8)
        v = sqrt((a*a+c*c-b*b)/8)
        w = sqrt((a*a+b*b-c*c)/8)
        vertices = ((u,v,w),(u,-v,-w),(-u,v,-w),(-u,-v,w))
        cycles = []
        for i,j,k in permutations(range(1,4)):
            if i>k:
                continue
            path = [vertices[n] for n in (0,i,j,k,0)]
            cycles.append(sum(dist(r,s) for r,s in zip(path,path[1:])))
        assert all(_near(r,s) for r,s in zip(sorted(cycles),target))
        surface = 0
        for p,q,r in combinations(vertices,3):
            u = [s-t for s,t in zip(q,p)]
            v = [s-t for s,t in zip(r,p)]
            cross = [u[i]*v[j]-u[j]*v[i] for i,j in ((1,2),(2,0),(0,1))]
            surface += sqrt(sum(s*s for s in cross))/2
        candidates.append(surface)
    assert len(candidates)==1
    return candidates[0]


def _pentagon():
    roots=[rect(1,2*pi*k/5) for k in range(5)]
    # Each distance from a point at angle 2t on the first arc is
    # 2|sin(k*pi/5-t)|. Signs are fixed throughout the open arc.
    weights=[1,-1,1,-1,1]
    assert _near(abs(sum(w*rect(1,k*pi/5) for k,w in enumerate(weights))),0)
    values=[]
    for k in range(1,21):
        p=rect(1,2*pi*k/105)
        distances=[abs(p-z) for z in roots]
        scale=80/sum(distances)
        values.append(scale*(distances[2]+distances[4]))
    assert all(_near(s,values[0]) for s in values)
    return values[0]


def _hexagon():
    # On a quarter-circle, sin is concave. For the other three arcs
    # use the bound sin <= 1. Check the sharp configuration by coordinates.
    vertices=[rect(10,t) for t in (0,pi/6,pi/3,pi/2,pi,3*pi/2)]
    assert _near(abs(vertices[0]-vertices[3]),10*sqrt(2))
    maximum = _area(*vertices)
    assert _near(maximum,10**2/2*(3*sin(pi/6)+3))
    # Check extreme noncentral hexagons as well as centered ones.
    for a,b in combinations(range(1,6),2):
        for c,d in combinations(range(7,24),2):
            test = [rect(10,k*pi/12) for k in (0,a,b,6,c,d)]
            assert _area(*test)<=maximum+1e-8
    return maximum


def verify(rows):
    checks=(
        _square_centers, _minimum_distance_sum, _inscribed_perimeter,
        _mirror_incenter, _three_segments, _centroid, _touching_circles,
        _polar_intersection, _cyclic_area, _pyramid, _pentagon, _hexagon,
    )
    assert len(rows)==len(checks)
    return [_answer(row,check()) for row,check in zip(rows,checks)]
