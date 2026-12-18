"""Construction and transformation practice, checked independently of the written solutions."""
import csv
import json
from pathlib import Path
import re
import hashlib

import sympy as s


ROOT = Path(__file__).resolve().parents[1]
def integrated_exercises():
    with (ROOT / "docs/G9_T05_T18.tsv").open(encoding="utf-8") as file:
        expected = [r for r in csv.DictReader(file, delimiter="\t") if r["example"].startswith("new")]
    keys = {r["task_sha256"] for r in expected}
    selected = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        digest = hashlib.sha256(task["task_text"].encode()).hexdigest()
        if digest in keys:
            assert digest not in selected
            selected[digest] = task
    for row in expected:
        task = selected[row["task_sha256"]]
        assert hashlib.sha256(task["solution"].encode()).hexdigest() == row["solution_sha256"]
        assert task["correct_answer"] == row["answer"]
        yield task


ROWS = list(integrated_exercises())
V = lambda a, b: s.Matrix([a, b])
O = V(0,0)
Q, sqrt, r = s.Rational, s.sqrt, s.sqrt(3)


def norm2(v):
    return s.expand(v.dot(v))


def cross(u, v):
    return u[0]*v[1]-u[1]*v[0]


def check(i, value):
    assert s.simplify(value-Q(ROWS[i-1]["correct_answer"].replace(",",".")))==0


def test_format():
    assert len(ROWS) == 11
    normalize = lambda t: re.sub(r"\W+","",t.lower().replace("ё","е"))
    candidates = set()
    for i, rec in enumerate(ROWS, 1):
        assert rec["grade"]==9 and rec["topic"]=="Дополнительные построения и преобразования"
        assert rec["level"] == (2 if i == 7 else 3) and rec["verified"] and not rec["failed"]
        assert "position" not in rec and "figure_svg_path" not in rec
        assert re.fullmatch(r"\d+(,\d+)?", rec["correct_answer"])
        for key in ("task_text", "solution"):
            val = rec[key]
            assert len(val)>120 and val.count("$")%2==0 and val.count("{")==val.count("}")
        assert normalize(rec["task_text"]) not in candidates
        candidates.add(normalize(rec["task_text"]))


def test_01_both_orders():
    # X=(t,t), Y=(t+d,t+d). Each of the two norms has a positive second derivative.
    t=s.Symbol("t",real=True)
    results=[]
    for d in (-2,2):
        a,b = V(2,1),V(11,10)
        u,v = V(t,t)-a,V(t+d,t+d)-b
        for z in (u,v):
            f=sqrt(norm2(z))
            assert s.simplify(s.diff(f,t,2)*f**3)==1
        g=sqrt(norm2(u))+sqrt(norm2(v))
        test=Q(12-d,2)
        assert s.diff(g,t).subs(t,test)==0
        results.append(g.subs(t,test))
    check(1,min(results))


def test_02_two_equilateral_triangles():
    b,c,p,q=V(6,0),V(5,5*r),V(3,-3*r),V(-5,5*r)
    assert norm2(p)==norm2(p-b)==norm2(b)==36
    assert norm2(q)==norm2(q-c)==norm2(c)==100
    assert cross(b,c)*cross(b,p)<0 and cross(c,b)*cross(c,q)<0
    check(2,norm2((c+p-b-q)/2))


def test_03_second_intersection():
    x,y=s.symbols("x y")
    roots=s.solve([x*x+y*y-6*x-14*y,x*x+y*y-18*x-8*y],(x,y))
    assert len(roots)==2 and (0,0) in roots
    k=V(*next(a for a in roots if a!=(0,0)))
    m=(2*V(6,0)+V(18,0))/3
    n=(2*V(0,14)+V(0,8))/3
    twice_area=cross(m-k,n-k)
    assert twice_area!=0
    check(3,norm2(m-n)*norm2(m-k)*norm2(n-k)/(4*twice_area**2))


def test_04_two_circles_and_diagonals():
    b,c=V(8,0),V(12,12*r)
    m=V(16,16/r)
    center=V(4,20/r)
    assert all(norm2(pt-center)==norm2(center) for pt in (b,c,m))
    assert cross(c-b,m-b)*cross(c-b,-b)<0
    d,e=V(24,0),V(4,4*r)
    assert len({norm2(pt-m) for pt in (b,c,d,e)})==1
    t,u=s.symbols("t u")
    eq=b+t*(c-b)-d-u*(e-d)
    sol=s.solve(list(eq),[t,u])
    assert 0<sol[t]<1 and 0<sol[u]<1
    check(4,norm2((b+c)/2-(b+sol[t]*(c-b))))


def test_05_external_bisectors():
    b,c=V(10,0),V(8,8*r)
    i=(16*b+10*c)/40
    t=b+(i-b).dot(c-b)*(c-b)/norm2(c-b)
    assert norm2(t-i)==i[1]**2 and (t-b).dot(c-b)>0 and (t-c).dot(b-c)>0
    p=b*(t.dot(i-b)/b.dot(i-b))
    q=c*(t.dot(i-c)/c.dot(i-c))
    assert (p-t).dot(i-b)==(q-t).dot(i-c)==0
    check(5,norm2((p+b-q-c)/2))


def test_06_reflected_orthocenter():
    a,b,c=V(9,12),O,V(14,0)
    assert norm2(a-b)==225 and norm2(a-c)==169
    h=V(9,Q(15,4))
    assert (h-b).dot(c-a)==(h-c).dot(b-a)==0
    check(6,sqrt(norm2(a-(b+c-h))))


def test_07_integer_lattice():
    # Both absolute deviations are < 19.
    pts=[(x,y) for x in range(-12,25) for y in range(-12,25)
         if (x-6)**2+(y-6)**2==325 and x+y>12]
    assert len(pts)==12
    check(7,sum(x for x,y in pts))


def test_08_square_centers():
    # Generic A=(0,0), B=(b,0), C=(u,v) with b>0,v>0; the signed area has fixed sign.
    b,v=s.symbols("b v",positive=True)
    u=s.Symbol("u", real=True)
    p,q,m=V(b/2,-b/2),V((u-v)/2,(u+v)/2),V((b+u)/2,v/2)
    assert s.expand(2*cross(m-p,q-p)-norm2(p-q))==0
    check(8,Q(18**2,4))


def test_09_distance_sum():
    # Independent optimality by projection, no use of rotation.
    # |X-V| >= (X-V)·unit(P-V); summing removes X and equality holds at P.
    p=V(0,5)
    vertices=[V(0,9),V(-5*r,0),V(5*r,0)]
    units=[(p-v)/sqrt(norm2(p-v)) for v in vertices]
    assert sum(units,O)==O
    assert all(norm2(w)==1 for w in units)
    assert p==Q(5,9)*vertices[0]+Q(2,9)*(vertices[1]+vertices[2])
    check(9,-sum(v.dot(w) for v,w in zip(vertices,units)))


def test_10_midpoints():
    x,y=s.symbols("x y")
    a,b,c,p=V(6,12),O,V(14,0),V(x,y)
    m,n=(p+b)/2,(p+c)/2
    roots=s.solve([(m-a).dot(c-a),(n-a).dot(b-a)],(x,y),dict=True)
    assert len(roots)==1
    assert m.subs(roots[0])!=a and n.subs(roots[0])!=a
    check(10,abs(roots[0][y]))


def test_11_radical_axis():
    # Substitute a horizontal tangent y=0 into the difference of the two circle equations.
    a,b=V(0,9),V(12,25)
    assert norm2(a-b)==20**2 and 25-9<20<25+9
    x=s.Symbol("x")
    t=V(x,0)
    solutions=s.solve(norm2(a-t)-9**2-norm2(b-t)+25**2,x)
    assert len(solutions)==1
    t=t.subs(x,solutions[0])
    check(11,abs(cross(a-t,b-t))/2)
