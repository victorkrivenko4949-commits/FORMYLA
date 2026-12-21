"""Independent Cartesian constructions for the new grade 10 revisit exercises."""
import math


def verify(rows):
    assert len(rows) == 2

    # Start with AB horizontal. MD^2=AD*DB ensures that MB is normal to AM.
    a, d, b = 0j, 9 + 0j, 9 + 7 + 0j
    m = d + 1j * math.sqrt(abs(d-a) * abs(d-b))
    c = 2*m - b
    e = c * (m / c).real
    assert 0 < (e/c).real < 1 and math.isclose(abs(e-m), abs(d-m))
    # Circumdiameter from the three side lengths and twice the area of ADE.
    twice_area = abs((d.conjugate()*e).imag)
    diameter = abs(d)*abs(e)*abs(d-e)/twice_area
    assert math.isclose(float(rows[0]["correct_answer"]), diameter, abs_tol=1e-10)

    # AC and CB lie on the two coordinate axes. Construct a ray from A to D
    # by rotating AB counterclockwise through the acute angle with tangent 4/3.
    a, c, b = -7+0j, 0j, 24j
    d = a + (b-a)*3/(3-4j)
    assert ((c-a)/(b-a)).imag * ((d-a)/(b-a)).imag < 0
    assert math.isclose(abs(d-a)/abs(d-b), 3/4)
    assert abs(((a-d)/(b-d)).real) < 1e-10
    assert math.isclose(float(rows[1]["correct_answer"]), abs(d-c), abs_tol=1e-10)
