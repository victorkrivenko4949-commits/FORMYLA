"""Independent Cartesian constructions for seventeen optional geometry tasks.

The worksheet service, web app and database are never started here.
"""
import ast
from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from math import acos, cos, degrees, isclose, radians, sin, sqrt
from pathlib import Path
import re
import sys

import pytest

HERE=Path(__file__).resolve().parents[1]
ROOT=HERE
with (HERE/"docs/BANK_GRADE910_KEYS.tsv").open(encoding="utf-8") as f:
    KEYS={int(r["local_row"]):r for r in csv.DictReader(f,delimiter="\t")}
with (HERE/"docs/BANK_GRADE910_INVENTORY.tsv").open(encoding="utf-8") as f:
    CELLS={(r["theme_id"],int(r["level"])):r for r in csv.DictReader(f,delimiter="\t")}
BANK=ROOT/"FORMYLA_BANK.jsonl"


def sha(s):
    return sha256(s.encode("utf-8")).hexdigest()


def statement(r):
    text=r["task_text"].replace("$","").replace(r"\(","").replace(r"\)","")
    return sha(" ".join(text.split()))


def fp(r):
    return sha(f'{r["grade"]}\n{r["topic"].strip()}\n{r["task_text"].strip()}')


@pytest.fixture(scope="module")
def bank():
    return [json.loads(v) for v in BANK.read_bytes().splitlines() if v.strip()]


@pytest.fixture(scope="module")
def batch(bank):
    wanted={r["statement_sha256"]:i for i,r in KEYS.items()}
    items={}
    for r in bank:
        i=wanted.get(statement(r))
        if i is not None:
            assert i not in items
            items[i]=r
    assert len(items)==len(wanted)==len(KEYS)==17
    return items


@pytest.fixture(scope="module")
def answers(batch):
    return {i:int(r["correct_answer"]) for i,r in batch.items()}


def test_identity_without_collisions(bank,batch):
    titles=json.loads((ROOT/"data/theme_titles.json").read_bytes())
    original={(int(k.split("_")[0][1:]),s):k for k,s in titles.items()}
    module=ast.parse((ROOT/"teacher/worksheets/bank_index.py").read_text(encoding="utf-8-sig"))
    pins=next(ast.literal_eval(stmt.value) for stmt in module.body if isinstance(stmt,ast.Assign)
              and any(isinstance(t,ast.Name) and t.id=="_PINNED_IDS" for t in stmt.targets))
    def tid(r):
        return pins.get(fp(r),1000000+int(fp(r)[:8],16)%(2**31-1000000))
    def shape(r):
        s=re.sub("[0-9]+","#",r["task_text"].casefold())
        return " ".join(s.split())
    keys={statement(r) for r in batch.values()}
    old=[r for r in bank if statement(r) not in keys]
    assert len(bank)-len(old)==17
    assert len({tid(r) for r in old+list(batch.values())})==len(old)+17
    old_shapes={shape(r) for r in old}
    shapes={shape(r) for r in batch.values()}
    assert len(shapes)==17 and old_shapes.isdisjoint(shapes)
    counts=Counter()
    for i,r in batch.items():
        k=original[r["grade"],r["topic"]]
        counts[k]+=1
        assert k==KEYS[i]["theme_id"]
        assert fp(r)==KEYS[i]["worksheet_key"]
        assert tid(r)==int(KEYS[i]["worksheet_id"])
        assert sha(r["correct_answer"])==KEYS[i]["answer_sha256"]
        assert r["level"]==3 and r.get("verified") is True and not r["failed"]
        assert "position" not in r and not r.get("figure_svg_path")
        assert r["correct_answer"].isdigit() and len(r["correct_answer"])<=3
        assert len(r["solution"])>200
        for field in ("task_text","solution"):
            s=r[field]
            assert s.count("{")==s.count("}")
            assert s.count(r"\(")==s.count(r"\)") and s.count(r"\[")==s.count(r"\]")
            assert "$" not in s and "рисунк" not in s
    assert counts=={"G9_T16":5,"G9_T17":4,"G10_T16":5,"G10_T17":3}


def test_source_inventory_and_kurchatov():
    assert len(CELLS)==528
    assert sum(int(r["gap"])>0 for r in CELLS.values())==17
    assert sum(int(r["gap"]) for r in CELLS.values())==70
    assert sum(int(r["added"]) for r in CELLS.values())==17
    assert sum(int(r["gap_after"]) for r in CELLS.values())==53
    assert all(int(r["level"])==3 for r in CELLS.values() if int(r["gap"]))
    for k,target in {"G9_T16":4,"G9_T17":4,"G10_T16":5,"G10_T17":5}.items():
        row=CELLS[k,3]
        assert int(row["kurchatov_count"])==target
        assert int(row["distinct"])+int(row["added"])==int(row["after"])==10


def close(x,y):
    assert isclose(x,y,abs_tol=1e-7,rel_tol=1e-9), (x,y)


def unit(a):
    return complex(cos(radians(a)),sin(radians(a)))


def dot(a,b):
    return (a.conjugate()*b).real


def cross(a,b):
    return (a.conjugate()*b).imag


def angle(a,p,b):
    u,v=a-p,b-p
    assert min(abs(u),abs(v))>1e-9
    return degrees(acos(max(-1,min(1,dot(u,v)/(abs(u)*abs(v))))))


def line_angle(a,b,c,d):
    t=angle(b-a,0,d-c)
    return min(t,180-t)


def projection(p,a,b):
    return a+(b-a)*dot(p-a,b-a)/abs(b-a)**2


def meet(a,b,c,d):
    assert abs(cross(b-a,d-c))>1e-10
    return a+(b-a)*cross(c-a,d-c)/cross(b-a,d-c)


def center(a,b,c):
    x,y=(a+b)/2,(b+c)/2
    return meet(x,x+1j*(a-b),y,y+1j*(b-c))


def area(a,b,c):
    return abs(cross(b-a,c-a))/2


def incircle(a,b,c):
    s=abs(b-c)+abs(a-c)+abs(a-b)
    return (a*abs(b-c)+b*abs(a-c)+c*abs(a-b))/s,2*area(a,b,c)/s


def test_01_projected_feet(answers):
    # Check every integer candidate below 45 degrees by projecting the three feet.
    possible=[]
    for alpha in range(1,45):
        a,b=0,1
        c=cos(radians(alpha))*unit(alpha)
        d=projection(c,a,b)
        e,f=projection(d,a,c),projection(d,b,c)
        if abs(line_angle(e,f,a,b)-24)<1e-7:
            possible.append(alpha)
    assert possible==[answers[1]]


def test_02_contact_chord(answers):
    for ca,cb in [(3,7),(4,4),(9,2)]:
        c,b,a=0,cb,ca*unit(52)
        i,r=incircle(a,b,c)
        d,e,f=projection(i,b,c),projection(i,c,a),projection(i,a,b)
        for t in (d,e,f):
            close(abs(i-t),r)
        close(angle(b,d,e),116)
        close(line_angle(b,i,e,f),answers[2])


def test_03_external_tangencies(answers):
    a,b=0,2
    t=1+unit(106)
    o1=a+1j*abs(t-a)**2/(2*t.imag)
    o2=b+1j*abs(t-b)**2/(2*t.imag)
    close(abs(o1-t),abs(o1-a))
    close(abs(o2-t),abs(o2-b))
    close(abs(o2-o1),abs(o1-t)+abs(o2-t))
    close(angle(a,b,t),37)
    close(line_angle(a,b,o1,o2),answers[3])


def test_04_semicircle_and_two_heights(answers):
    a,b=0,1
    q=meet(a,unit(68),b,b+unit(129))
    c,d=projection(b,a,q),projection(a,b,q)
    assert 0<c.real<d.real<1 and 0<c.imag<q.imag and 0<d.imag<q.imag
    close(abs(c-.5),.5)
    close(abs(d-.5),.5)
    p=meet(a,d,b,c)
    close(angle(a,p,b),119)
    close(angle(a,b,q),51)
    close(angle(b,p,q),answers[4])


def test_05_two_chord_families(answers):
    solutions=[]
    for x in range(1,120):
        y=(360-3*x)/2
        a,b,c,d,e=map(unit,[0,x,2*x,3*x,3*x+y])
        p=meet(a,c,b,e)
        if abs(angle(a,p,b)-112)<1e-7:
            close(abs(a-b),abs(c-d))
            close(abs(e-d),abs(e-a))
            solutions.append(angle(a,e,d))
    assert len(solutions)==1
    close(solutions[0],answers[5])


def test_06_inradii(answers):
    c,a,b=0,15,20j
    h=projection(c,a,b)
    close(incircle(a,c,h)[1],3)
    close(incircle(b,c,h)[1],4)
    close(area(a,b,c),answers[6])


def test_07_tangential_trapezoid(answers):
    a,b,c,d,o=-5,5,20+20j,-20+20j,10j
    e,f=projection(o,a,d),projection(o,b,c)
    close(abs(o-e),10)
    close(abs(o-f),10)
    close(area(a,b,e)+area(b,f,e),answers[7])


def test_08_inside_square(answers):
    a,b,c,d=0,10,10+10j,10j
    p=3.6+4.8j
    close(angle(a,p,b),90)
    close(abs(p-a)/abs(p-b),.75)
    close(abs(p-c)**2-abs(p-d)**2,28)
    close(abs(b-a),answers[8])


def test_09_parallelogram_minimum(answers):
    # Exhaust a rational sample of area ratios, including a nonrectangular witness.
    vals=[]
    for n in range(1,501):
        x=Fraction(n,10)
        vals.append(6+24+x+Fraction(144,1)/x)
    assert min(vals)==answers[9]
    u,v=3,1+2j
    close(abs(cross(u,v)),6)
    close(abs(cross(2*u,2*v)),24)
    close(abs(cross(3*u,3*v)),answers[9])


def test_10_directed_angles_on_two_circles(answers):
    a,b=0,1
    c=sin(radians(78))/sin(radians(35))*unit(67)
    o=center(a,b,c)
    for d in (.1,.45,.83):
        e=d*sin(radians(59))/sin(radians(54))*unit(67)
        assert abs(e)<abs(c)
        u=center(a,d,e)
        # Both circles contain 0, so their radical axis passes through 0.
        x=2*projection(o,0,1j*(o-u))
        close(abs(x-o),abs(o))
        close(abs(x-u),abs(u))
        close(angle(b,a,c),67)
        close(angle(a,b,c),78)
        close(angle(a,e,d),54)
        close(line_angle(b,x,d,x),answers[10])


def test_11_tangent_secant_ratios(answers):
    a,b,c=0,1,sqrt(2)*unit(75)
    o=center(a,b,c)
    t=meet(b,b+1j*(b-o),c,c+1j*(c-o))
    k=2*projection(o,a,t)
    close(abs(t-b),abs(t-c))
    close(abs(k-o),abs(o))
    assert 0<abs(k)<abs(t) and cross(c-b,k-b)*cross(c-b,a-b)<0
    close(angle(b,a,k),30)
    close(angle(b,a,c),answers[11])


def test_12_all_triangles_at_a_vertex(answers):
    count=0
    for i,j in combinations(range(1,30),2):
        a,b,c=1,unit(i*12),unit(j*12)
        angles=angle(a,b,c),angle(b,c,a),angle(c,a,b)
        count+=max(angles)<90-1e-7 and any(abs(x-36)<1e-7 for x in angles)
    assert count==answers[12]


def test_13_rotated_vectors_both_orientations(answers):
    for alpha in (-168,-130,-77,-35,12,56,90,123,167):
        a,b,c=0,3,7*unit(alpha)
        side=1 if alpha>0 else -1
        p=b/2-side*1j*b/2
        q=c/2+side*1j*c/2
        assert cross(b,c)*cross(b,p)<0 and cross(c,b)*cross(c,q)<0
        close(angle(a,p,b),90)
        close(angle(a,q,c),90)
        close(abs(p-b),abs(p-a))
        close(abs(q-c),abs(q-a))
        close(angle(p,(b+c)/2,q),answers[13])


def test_14_perpendicular_diagonals(answers):
    for t in (17,42,76,108,140):
        b,c,d,a=map(unit,(0,t,152,332-t))
        h=meet(a,c,b,d)
        m,n=(c+d)/2,(b+c)/2
        close(angle(a,h,b),90)
        close(angle(m,h,n),104)
        close(line_angle(b,b+1j*b,d,d+1j*d),answers[14])


def test_15_area_ratio_on_a_circle(answers):
    for u in (.7,1,1.25):
        # AB=3, BC=4, AD=6u, CD=5u. Find AC using opposite angles.
        cos_b=(25-61*u*u)/(24+60*u*u)
        a,c=0,sqrt(25-24*cos_b)
        x,y=(c*c+9-16)/(2*c),(c*c+(36-25)*u*u)/(2*c)
        b=x+1j*sqrt(9-x*x)
        d=y-1j*sqrt(36*u*u-y*y)
        o=center(a,b,c)
        close(abs(d-o),abs(o))
        close(abs(a-b)/abs(b-c),.75)
        close(abs(a-d)/abs(c-d),1.2)
        p=meet(a,c,b,d)
        scale=sqrt(40/area(b,p,c))
        close(area(b*scale,p*scale,c*scale),40)
        close(area(a*scale,b*scale,p*scale),answers[15])


def test_16_areas_cut_by_parallels(answers):
    # Independent Cartesian examples, including an oblique triangle.
    for c in (20j,7+20j,-9+20j):
        a,b=0,40
        p=.4*a+.25*b+.35*c
        assert cross(b-a,p-a)>0 and cross(c-b,p-b)>0 and cross(a-c,p-c)>0
        for x,y,z,target in [(a,b,c,144),(b,c,a,225),(c,a,b,169)]:
            v=z-y
            d=meet(x,y,p,p+v)
            e=meet(x,z,p,p+v)
            close(area(x,d,e),target)
        close(area(a,b,c),answers[16])


def test_17_distances_in_equilateral_triangle(answers):
    side=sqrt(129)
    a,b,c=0,side,side*unit(60)
    p=105/(2*side)+1j*75/(2*side*sqrt(3))
    for x,y in [(a,b),(b,c),(c,a)]:
        assert cross(y-x,p-x)>0
    close(abs(p-a),5)
    close(abs(p-b),7)
    close(abs(p-c),8)
    # From the differences of squared distances, s=AB^2 gives
    # Px=(s-24)/(2*sqrt(s)), Py=(s-54)/(2*sqrt(3s)).
    # Enforcing PA=5 leaves two algebraic values but only one can contain P.
    assert [(s,(3*(s-24)**2+(s-54)**2)) for s in (9,129)]==[(9,300*9),(129,300*129)]
    assert [s for s in (9,129) if s>=64]==[answers[17]]
    close(side**2,answers[17])


def test_scalar_answers_require_the_exact_condition_and_reference(batch):
    from services.daily_scalar_answers import compare_daily_scalar
    for r in batch.values():
        a,t=r["correct_answer"],r["task_text"]
        assert compare_daily_scalar(a+",0", a, task_text=t) is True
        assert compare_daily_scalar(str(int(a)+1), a, task_text=t) is False
        assert compare_daily_scalar(a, a, task_text=t+"?") is None
        assert compare_daily_scalar(a, "1000", task_text=t) is None
