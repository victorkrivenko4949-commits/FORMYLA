"""Numerical checks of 200 reviewed bank tasks, keyed by statement rather than file order."""
from collections import Counter
import hashlib
import json
from math import atan2, cos, degrees, dist, isclose, radians, sin
from pathlib import Path
import re
import csv

import sympy as s



BASE = Path(__file__).resolve().parents[1]
Q, sqrt, x = s.Rational, s.sqrt, s.Symbol("x")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reviewed_rows():
    with (BASE / "docs/G9_T05_T18.tsv").open(encoding="utf-8") as file:
        audit = {int(r["example"]): r for r in csv.DictReader(file, delimiter="\t")
                 if r["example"].isdigit()}
    keys = {r["task_sha256"]: n for n, r in audit.items()}
    snapshot = {}
    with (BASE / "FORMYLA_BANK.jsonl").open(encoding="utf-8") as file:
        for line in file:
            task = json.loads(line)
            if task["grade"] == 9:
                n = keys.get(digest(task["task_text"]))
                if n is not None:
                    assert n not in snapshot
                    snapshot[n] = task
    return audit, snapshot


AUDIT, SNAP = reviewed_rows()


def test_integrity():
    assert set(SNAP) == set(AUDIT) == {*range(11923, 12021), *range(13084, 13186)}
    for n, row in AUDIT.items():
        rec = SNAP[n]
        assert rec["level"] == int(row["level"])
        assert digest(rec["solution"]) == row["solution_sha256"]
        assert row["answer"] == rec["correct_answer"]
    assert SNAP[13180]["correct_answer"] == "60"
    methods = json.loads((BASE / "docs/G9_T05_T18_METHODS.json").read_bytes())
    assert Counter(m["theme_id"] for m in methods) == {"G9_T18": 6, "G9_T05": 6}
    assert len({m["uid"] for m in methods}) == 12
    assert all(AUDIT[n]["theme"] == m["theme_id"] for m in methods for n in m["bank_lines"])


def scalar(n):
    v = AUDIT[n]["answer"].strip().strip(".")
    for delimiter in ("$", r"\(", r"\)", r"^\circ", "°"):
        v = v.replace(delimiter, "")
    v = re.sub("^[abcpkn]=", "", v.replace("{,}", ".").replace(",", ".").strip())
    v = v.replace(":", "/")
    v = re.sub(r"\\dfrac\{(\d+)\}\{(\d+)\}", r"\1/\2", v)
    m = re.fullmatch(r"(\d*)\\sqrt\{(\d+)\}", v)
    if m:
        return int(m[1] or "1") * sqrt(int(m[2]))
    return Q(v)


def compare_series(first, exprs, final):
    assert first + len(exprs) == final + 1
    for n, expr in enumerate(exprs, first):
        if isinstance(expr, tuple):
            correct, prefix = expr
            assert correct and AUDIT[n]["answer"].startswith(prefix), (n, prefix)
        elif isinstance(expr, float):
            assert isclose(expr, float(scalar(n)), abs_tol=1e-8), n
        else:
            assert s.simplify(expr - scalar(n)) == 0, (n, expr, scalar(n))


def test_geometry_l1():
    # 11932: the leg projections differ in squares by 15²−13² and sum to 14.
    u = Q(14**2 + 13**2 - 15**2, 28)
    compare_series(11923, [
        6*(4-1), sqrt(100-36), Q(6*8, 10), sqrt(25-9), 90-30-30, 15*20//2,
        10+14, 48//2, Q(10*8, 12-8), sqrt(13**2-u**2), sqrt(2*(7**2+9**2)-4*7**2),
        sqrt(3**2+5**2-4**2), (17-9)//2, sqrt(10**2+24**2)/2, sqrt(16**2+12**2),
        Q(10*14, 4), Q(14*9, 21), Q(12*16,20), sqrt(2*36+36), sqrt(2*(4**2+7**2)-49),
        7+11-9, sqrt(25**2-7**2)-sqrt(25**2-24**2), 2*(180-40-75), (6+8-10)//2,
        sqrt(13**2-12**2), sqrt(18*9*6*3), Q(6+14, 2)*Q(14-6, 2), 60*3//4, 13-8,
        Q(8*5, 2), Q(20**2-15**2, 2*25), Q(10+6, 2), sqrt(36+100-64), Q(4*9, 6),
        sqrt((8+2)**2-(8-2)**2)
    ], 11957)


def test_geometry_l2():
    # Independent distances for 11970 and 11971. t=AB². B at the origin and BA horizontal.
    t = s.Symbol("t", real=True)
    square = [v for v in s.solve((t+3)**2+(t-5)**2-16*t,t) if v > 5]
    equilateral = [v for v in s.solve(3*(t+7)**2+(t-25)**2-192*t,t) if v > 25]
    assert len(square) == len(equilateral) == 1
    apb1 = s.acos((5-square[0])/4) * 180/s.pi
    apb2 = s.acos((25-equilateral[0])/24) * 180/s.pi
    # 11967,11977: tan(sum)=1. 11975: barycentrics M=(1/2,1/3,1/6).
    def side(a,b):
        return (a+b + sqrt((a+b)**2+4*a*b))/2

    alpha = radians(20)
    compare_series(11958, [
        sqrt(25-2**2), sqrt(2*(5**2+12**2)-13**2),
        degrees(atan2(1-sin(radians(60)),.5)), Q(6*8,10), sqrt(10**2-3**2+7**2),
        Q(8+14,2)**2, sqrt(16+144-9), 20*Q(2,5)*2, Q(20*15,25), side(2,3),
        sqrt(Q(5,2)**2+Q(15,2)**2*3), sqrt(Q(6**2+8**2, 5)), apb1, apb2,
        3+5, Q(64*6*10,16**2), 48*Q(1,3)*Q(3,4), Q(1,6)/Q(1,2), sqrt(36+100+60),
        side(4,6), sqrt(2*100*(1-Q(1,2))), sqrt(Q(2**2+14**2,2)),
        12/(sqrt(3)+1/sqrt(3)), 4*(4*Q(3,4)**2-1), Q(2*12*24,36),
        3*Q(6*8,2), 16*Q(8+12,8)**2, 25+sqrt(25**2+2*25*12),
        Q(12*8,20), Q(8**2,4)-4, degrees(atan2(sin(alpha),cos(alpha)-2*sin(alpha/2))),
        Q(9*12,15), 6+Q(4*9,6), Q(4+9,2)*sqrt(4*9), Q(4,2+4)**2
    ],11992)


def test_28_warmups():
    operations = Counter()
    for n in range(11993,12021):
        assert AUDIT[n]["before"] == "3" and SNAP[n]["level"] == 1
        rec = SNAP[n]
        text = rec["task_text"].replace("$","")
        xy = re.search(r"(-?\d+)\s*;\s*(-?\d+)",text)
        a,b = map(int,xy.groups())
        if "OX" in text:
            pair = a,-b
            operations["OX"] += 1
        elif "OY" in text:
            pair = -a,b
            operations["OY"] += 1
        else:
            k = int(re.search(r"коэффициентом\D+([234])",text)[1])
            pair = k*a,k*b
            operations["homothety"] += 1
        assert tuple(map(int,re.findall(r"-?\d+",rec["correct_answer"]))) == pair, n
    assert sum(operations.values()) == 28 and len(operations) == 3


def coeff(poly, power):
    return s.expand(poly).coeff(x,power)


def test_algebra_l1():
    f = (x**2-x+1)*(x**2+x+1)
    g = (x**2-x+2)*(2*x**2+3*x-1)
    compare_series(13084, [
        Q(1,2)+Q(1,5), 2**3+3**3, Q(1,2)+3+1, 3**2-2, 3**2+2,
        s.rem(x**3+2*x**2+3,x**2+x-1), coeff(f,2), Q(2026**3+1,2026**2-2026+1),
        5**3-3*6*5,Q(2026**3-2026,2025*2027), 2**3-4+5, (2-3)**4, coeff(g,2),
        sqrt(10+2*3), 6-1, 6-2, Q(12,4), 25-2*3, 36-2*11,
        (s.rem(x**4,x**2-x-1)==3*x+2,"$x^4=3x+2$"),
        (s.cancel((x**2-9)/(x**2-x-6))==(x+3)/(x+2) and Q(7**2-9,7**2-7-6)==Q(10,9),
         r"$\dfrac{x+3}{x+2}=\dfrac{10}{9}$"),
        sqrt(4*16), 10**2//4,
        (s.expand((x-5)*(x+3))==x**2-2*x-15,"Второй корень равен $-3$, $b=-2$"),
        s.degree((x**3+1)**4*(x**2-1)**3,x), (2-1)*(2+1)*(4+1)*(16+1),
        13*(25-13)//2, -(2-5)*(2*(-5)), 3*4, (3-1)*(3-2)*(3+1+2),
        1+3*2025*2026, sum(coeff((1+x)**6,i) for i in (1,3,5)),
        len(s.real_roots(x**4+2*x**2-3)), Q(34**3+16**3,34**2-34*16+16**2), s.factorial(6)
    ],13118)


def test_algebra_l2():
    a,b,c = s.symbols("a b c")
    assert s.expand(a**4+b**4+(a+b)**4-2*(a*a+a*b+b*b)**2)==0
    assert (2**32-1)==3*5*17*257*65537 and s.isprime(65537)
    assert [divmod(65537,p) for p in (97,193)] == [(675,62),(339,110)]
    assert all((n**5-n)%30==0 for n in range(30)) and 2**5-2==30
    compare_series(13119, [
        3**2+7**2, (2-3+1)**10, coeff((x-2)*(x-3)*(x-1),1)-6,
        4**3-3*4*2, Q(3**3-9,3*3), coeff((2*x+1)**5,3),
        (s.div(x**3+5*x**2+8*x+4,x+2)[0] - x**2).subs(x,1),
        (s.interpolate([(1,2),(2,3)],x)==x+1,"$x+1$"),
        (s.expand((x**2+x+1)*(x**2-x+1))==x**4+x**2+1,"$x^4+x^2+1=(x^2+x+1)(x^2-x+1)$"),
        Q(6**2,2), (s.rem(x**2026+x+1,x**2-1)==x+2,"$x+2$"),
        3**5-5*3**3+5*3,
        (all((a*a-b*b-2026)%4 for a in range(4) for b in range(4)),"$0$"),
        2*5**2,(s.rem(x**9,x**3-x-1)==3*x**2+4*x+2,"$x^9=3x^2+4x+2$"),
        sum(r for r in s.real_roots(x**4-5*x**2+4) if r>0), 2**2-2*Q(1-2,2)**2,
        sum(set(s.real_roots((x**2+x)**2-14*(x**2+x)+24))),Q(10**2,2),
        coeff((1+x+x**2)**3,2), max(s.factorint(2**32-1)), s.gcd_list([n**5-n for n in range(1,31)]),
        Q(2026**4+2026**2+1,2026**2+2026+1), (6**2-36)//2,
        s.interpolate([(1,1),(2,2),(3,3),(4,5)],x).subs(x,5), coeff((x-1)*(x-2)*(x-3)*(x-4),2),
        (s.expand((x**2-2*x+2)*(x**2+2*x+2))==x**4+4,"$x^4+4=(x^2-2x+2)(x^2+2x+2)$"),
        sum(k**2 for k in s.Poly((x**2-2*x+3)**2,x).all_coeffs()),
        sum(coeff((1+x)**6,i) for i in (0,2,4,6)), 15-3**2-2**2,
        ((8-3)%(4-1)!=0,"Нет"), Q(6**2,2)
    ],13150)


def monic(values):
    # Interpolate P−x^4, not the particular expression used by the proposed correction.
    return x**4+s.interpolate([(i,v-i**4) for i,v in enumerate(values,1)],x)


def test_algebra_l3():
    f = x**4+x**3-1
    g = x**3-2*x**2+3*x-4
    h = x**6+x**3+1
    roots = set(s.real_roots(x**4+x**3-4*x**2+x+1))
    assert s.expand((x-1)*(x-2)*(x-3)*(x-4)+1-(x**2-5*x+5)**2)==0
    assert s.Poly(x**3-6*x-6).is_irreducible
    assert s.expand((x**2-2*x+2)*(x**2+2*x+2)) == x**4+4
    assert s.expand((x-2)*(x-1)*x*(x+1)*(x+2)) == x**5-5*x**3+4*x
    assert all((n**5-5*n**3+4*n)%120==0 for n in range(120))
    assert len(s.real_roots(g)) == 1
    assert s.expand((x-1)*(x-2)*(x+2)) == x**3-x**2-4*x+4
    compare_series(13151, [
        (s.simplify(sum(roots)) == -2 and len(roots)==3,r"\(-2\)"),
        coeff((1+x+x*x)**10,10), s.resultant(f,x**2+1,x),
        (s.expand((x-1)*(x-2)*(x+3))==x**3-7*x+6,r"\(p=-7\), \(q=6\)"),
        (s.expand((x*x-2)**2+5*(x*x-2)+3)==x**4+x*x-3,r"\(x^{4}+x^{2}-3\)"),
        s.discriminant(x**3-3*x+1,x),monic([10,20,30,40]).subs(x,5),
        (all(sum(u**k for k in range(2027))==1013*u+1014 for u in (-1,1)),"$1013x+1014$"),
        1+sum(4*i+2 for i in range(5)),
        (s.rem(x**100,(x-1)*(x-2))==(2**100-1)*x-(2**100-2),"$(2^{100} - 1)x - (2^{100} - 2)$"),
        s.resultant(x**3-2*x*x-4*x+1,2-2*x,x),
        (sqrt(9*8*7*6+1)==55,"55 "),
        (s.rem(x**5,x**3-6*x-6)==6*x*x+36*x+36,r"\(a=6,\ b=36,\ c=36\)"),
        (all(s.expand((x*x+x/2+z)**2)==x**4+x**3+y*x*x+z*x+1 for y,z in [(Q(9,4),1),(-Q(7,4),-1)]),
         r"Две пары: \((a,b)=\bigl(\tfrac94,1\bigr)\) и \((a,b)=\bigl(-\tfrac74,-1\bigr)\)"),
        (s.isprime(1**4+4) and s.expand((x+2)**2-2*(x+2)+2)==x**2+2*x+2,"n = 1 "),
        sum(range(2024,2027))**3-sum(i**3 for i in range(2024,2027)),
        (s.rem(x**81+x**49+x**25+x**9+x,x**3-x)==5*x,r"\(5x\)"),
        (set(s.real_roots(1+x**3+(-1-x)**3+18))=={2,-3},r"\(b-c=2\) или \(b-c=-3\)"),
        3-2*s.diff(g,x).subs(x,1)/g.subs(x,1),
        (set(s.real_roots(x**4+(3-x)**4-17))=={1,2},r"\((1;2)\) и \((2;1)\)"),
        (s.rem(x**3+s.Symbol("a")*x**2+x+1,x**2-1,x).coeff(x,1)==2,"Таких значений"),
        1**4+2**4+(-2)**4,
        (6**2 % 30) if 5*4*3%30==0 else -1, s.gcd_list([n**5-5*n**3+4*n for n in range(120)]),
        next(n for n in range(1,10) if not s.rem(x**n-1,h)),
        sum(Q(1,i*(i+1)) for i in range(1,100)),s.rem(x**10+1-123*x**5,x**2-3*x+1)+123,
        2**3+3**3,5**2-2*6,monic([4,9,16,25]).subs(x,5),(5**2-2*3)**2-2*3**2,
        (s.rem(x**2026+x+1,x**2-1)==x+2,"x+2"),
        (s.rem(x**2025+x**2024+1,x**2+x+1)==1-x,"1-x"),
        4*3*2 + 40, sum(1**i for i in range(2025))
    ],13185)
    # P(0)+P(4) = fourth finite difference −6P(2)+4(P(1)+P(3)).
    assert scalar(13184)==s.factorial(4)-6*20+4*(10+30)
    # x^2025−1=(x−1)P(x), so every power of x^2025 has remainder 1.
    assert s.expand((x-1)*sum(x**i for i in range(2025)))==x**2025-1
