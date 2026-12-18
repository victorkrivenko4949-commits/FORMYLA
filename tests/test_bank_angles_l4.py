"""Independent Cartesian constructions for original geometry exercises.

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
with (HERE/"docs/BANK_ANGLES_L4_KEYS.tsv").open(encoding="utf-8") as f:
    KEYS={int(r["local_row"]):r for r in csv.DictReader(f,delimiter="\t")}
with (HERE/"docs/BANK_ANGLES_L4_INVENTORY.tsv").open(encoding="utf-8") as f:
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
    assert len(items)==len(wanted)==len(KEYS)==16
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
    assert len(bank)-len(old)==16
    assert len({tid(r) for r in old+list(batch.values())})==len(old)+16
    old_shapes={shape(r) for r in old}
    shapes={shape(r) for r in batch.values()}
    assert len(shapes)==16 and old_shapes.isdisjoint(shapes)
    counts=Counter()
    for i,r in batch.items():
        k=original[r["grade"],r["topic"]]
        counts[k]+=1
        assert k==KEYS[i]["theme_id"]
        assert fp(r)==KEYS[i]["worksheet_key"]
        assert tid(r)==int(KEYS[i]["worksheet_id"])
        assert sha(r["correct_answer"])==KEYS[i]["answer_sha256"]
        assert r["level"]==4 and r.get("verified") is True and not r["failed"]
        assert "position" not in r and not r.get("figure_svg_path")
        assert r["correct_answer"].isdigit() and len(r["correct_answer"])<=3
        assert len(r["solution"])>200
        for field in ("task_text","solution"):
            s=r[field]
            assert s.count("{")==s.count("}")
            assert s.count(r"\(")==s.count(r"\)") and s.count(r"\[")==s.count(r"\]")
            assert "$" not in s and "рисунк" not in s
    assert counts=={"G8_T16":4,"G9_T16":4,"G10_T16":4,"G11_T17":4}


def test_source_inventory():
    assert sum(int(r["added"]) for r in CELLS.values())==16
    assert all(int(r["level"])==4 and int(r["distinct"])==int(r["apb"])==35 and
               int(r["after"])==39 for r in CELLS.values())


def test_independent_apb_geometry_and_scope(bank,batch):
    # Map the four half-arcs to real points on the unit circle, reconstruct both
    # diagonals and measure the actual angle at their intersection for every row.
    with (HERE/"docs/APB_REVIEWED.tsv").open(encoding="utf-8") as f:
        reviewed={(int(r["grade"]),r["theme_id"],int(r["level"]),r["statement_sha256"])
                  for r in csv.DictReader(f,delimiter="\t")}
    assert len(reviewed)==140
    assert not {r[-1] for r in reviewed}&{statement(r) for r in batch.values()}
    titles=json.loads((ROOT/"data/theme_titles.json").read_bytes())
    original={(int(k.split("_")[0][1:]),s):k for k,s in titles.items()}
    checked=Counter()
    for r in bank:
        g=r["grade"]
        k=original.get((g,r["topic"]))
        if (g,k,r["level"],statement(r)) not in reviewed:
            continue
        checked[k]+=1
        assert r["level"]==4 and r["task_text"].endswith(r"Найдите $\angle APB$.")
        values={}
        for u,v,w,t in re.findall(r"\\angle ([ABCD])([ABCD])([ABCD]) = (\d+)°",r["task_text"]):
            side="".join(sorted((u,w)))
            assert v not in side and side not in values
            values[side]=int(t)
        arcs={"AB","BC","CD","AD"}
        absent,=arcs-set(values)
        values[absent]=180-sum(values.values())
        assert set(values)==arcs and min(values.values())>0
        a,b,c,d=1,unit(2*values["AB"]),unit(2*(values["AB"]+values["BC"])),unit(-2*values["AD"])
        p=meet(a,c,b,d)
        close(abs(p-a)+abs(p-c),abs(a-c))
        close(abs(p-b)+abs(p-d),abs(b-d))
        close(angle(a,p,b),int(r["correct_answer"].rstrip("°")))
    assert checked=={"G8_T16":35,"G9_T16":35,"G10_T16":35,"G11_T17":35}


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



def second(p,o,v):
    """Reflect a known common point of two circles in their line of centers."""
    return 2*projection(p,o,v)-p


def through_with_tangent(p,q,direction):
    # Center of the circle through p,q with tangent at p parallel to direction.
    m=(p+q)/2
    return meet(m,m+1j*(q-p),p,p+1j*direction)


def test_01_orthic_tangent(answers):
    b,c=0,1
    a=meet(b,unit(70),c,c+unit(132))
    d,e,f=projection(a,b,c),projection(b,a,c),projection(c,a,b)
    h=meet(a,d,b,e)
    o=center(d,e,f)
    close(angle(e,h,f),118)
    assert angle(a,b,c)>angle(a,c,b)
    close(line_angle(d,d+1j*(d-o),b,c),22)
    close(angle(d,e,f),answers[1])


def test_02_incenter_tangents(answers):
    for t in (19,42,71,98):
        b,c=0,1
        a=meet(b,unit(t),c,c+unit(112))
        i,_=incircle(a,b,c)
        o1,o2=center(b,i,c),center(a,i,c)
        close(line_angle(i,i+1j*(o1-i),i,i+1j*(o2-i)),56)
        close(angle(a,c,b),answers[2])


def test_03_external_tangent(answers):
    p,q=-1,1
    for x in (-.6,0,.4):
        b=x+1j*(cos(radians(62))/sin(radians(62))+sqrt(1/sin(radians(62))**2-x*x))
        a=b/abs(b)**2
        assert abs(a)<abs(b)
        for t in (p,q):
            o=center(t,a,b)
            close(dot(o-t,q-p),0)
            assert o.imag>0
        i,_=incircle(p,a,q)
        close(angle(p,i,q),149)
        close(angle(p,b,q),answers[3])


def test_04_median_and_tangents(answers):
    a,b,c=0,1,unit(80)*sin(radians(34))/sin(radians(46))
    m=(b+c)/2
    o=center(a,b,c)
    t=meet(b,b+1j*(o-b),c,c+1j*(o-c))
    k=meet(a,t,b,c)
    close(abs(k-b)+abs(k-c),abs(b-c))
    close(abs(k-a)+abs(k-t),abs(a-t))
    assert max(angle(x,y,z) for x,y,z in ((a,b,c),(b,c,a),(c,a,b)))<90
    close(angle(b,a,m),34)
    close(angle(m,a,t),answers[4])


def test_05_brocard_point_by_two_circles(answers):
    a,b,c=0,15,8.4+11.2j
    close(abs(b-c),13)
    close(abs(c-a),14)
    u=through_with_tangent(b,a,c-b)
    v=through_with_tangent(c,b,a-c)
    p=second(b,u,v)
    assert all(cross(y-x,p-x)>0 for x,y in ((a,b),(b,c),(c,a)))
    w=angle(p,a,b)
    close(w,angle(p,b,c))
    close(w,angle(p,c,a))
    close(168*dot(p-a,b-a)/abs(cross(p-a,b-a)),answers[5])


def test_06_extreme_angle_difference(answers):
    # Independent radii from coordinates of the maximizing configuration.
    alpha=degrees(acos(.75))
    beta=135-alpha/2
    a,b=0,1
    c=meet(a,unit(alpha),b,b+unit(180-beta))
    o=center(a,b,c)
    _,r=incircle(a,b,c)
    close(abs(o-a),4*r)
    angles=[angle(a,b,c),angle(b,c,a),angle(c,a,b)]
    close(max(angles)-min(angles),answers[6])
    # Other examples with the same radius ratio obtained by setting A first.
    for t in (16,25,40,47,63,78,95):
        s=sin(radians(t/2))
        u=s+1/(8*s)
        if u>1:
            continue
        diff=2*degrees(acos(u))
        beta=(180-t+diff)/2
        if not (0<beta<180-t):
            continue
        c=meet(a,unit(t),b,b+unit(180-beta))
        _,r=incircle(a,b,c)
        close(abs(center(a,b,c)-a),4*r)
        angles=[angle(a,b,c),angle(b,c,a),angle(c,a,b)]
        assert max(angles)-min(angles)<=answers[6]+1e-8


def test_07_outer_polygons(answers):
    def exterior(p,q,n):
        return center(p,q,q+(q-p)*unit(-360/n))
    for a,b,c,d in ((0,6,5+3j,2j),(0,3,4+4j,-1+1j)):
        assert abs(c-a)!=abs(d-b)
        opts=set()
        for n in range(3,19):
            for m in range(3,19):
                if n==m:
                    continue
                p,r=exterior(a,b,n),exterior(c,d,n)
                q,s=exterior(b,c,m),exterior(d,a,m)
                if abs(dot(p-r,q-s))<1e-8:
                    assert abs(p-r)>0 and abs(q-s)>0
                    opts.add((n,m))
        assert opts=={(3,6),(6,3)}
        assert {n+m for n,m in opts}=={answers[7]}


def test_08_second_intersection(answers):
    for alpha in (83,92,111,126):
        a,b=0,1
        gamma=360-73-82-alpha
        c=b+unit(107)
        d=meet(a,unit(alpha),c,c+unit(107+180-gamma))
        close(angle(a,b,c),73)
        close(angle(c,d,a),82)
        p,q=meet(a,b,c,d),meet(b,c,a,d)
        o1,o2=center(p,b,c),center(p,a,d)
        m=second(p,o1,o2)
        assert all(abs(m-x)>1e-7 for x in (a,b,c,d,p,q))
        close(abs(m-o1),abs(p-o1))
        close(abs(m-o2),abs(p-o2))
        close(line_angle(p,m,q,m),answers[8])

def test_09_power_and_division_of_base(answers):
    b,c=0,1
    for gamma in (22,40,58,70):
        a=meet(b,unit(gamma+24),c,c+unit(180-gamma))
        o=center(a,b,c)
        p=meet(b,c,a,a+1j*(a-o))
        assert p.real<0
        d=p+abs(p-a)
        assert 0<d.real<1
        close(angle(a,b,c)-angle(a,c,b),24)
        close(angle(a,d,c),answers[9])


def test_10_maximum_subtended_angle(answers):
    a,b,c,d=0,1,1+1j,1j
    o=.5-1j*sqrt(3)/2
    values=[]
    for t in range(61,120):
        p=o+unit(t)
        assert 0<p.real<1 and 0<p.imag<1
        close(angle(a,p,b),150)
        values.append((angle(d,p,c),t))
    best,t=max(values)
    assert t==90
    close(best,answers[10])


def test_11_midpoints_and_altitude(answers):
    b,c=0,1
    a=meet(b,unit(65),c,c+unit(133))
    d,e=projection(a,b,c),projection(b,a,c)
    h=meet(a,d,b,e)
    m,n=.5,(a+h)/2
    assert 90>angle(a,b,c)>angle(a,c,b)
    close(angle(b,h,c),112)
    close(angle(m,n,d),18)
    close(angle(a,c,b),answers[11])


def test_12_reflections_across_rays(answers):
    for t in (2,7,19,34,41):
        p=unit(t)
        x,y=1,unit(43)
        u=2*projection(p,0,x)-p
        v=2*projection(p,0,y)-p
        a,b=meet(u,v,0,x),meet(u,v,0,y)
        assert a.real>0 and b.real>0
        close(abs(p-a)+abs(a-b)+abs(b-p),abs(u-v))
        close(angle(a,p,b),answers[12])


def test_13_regular_polygon(answers):
    # Compute lengths by intersection of the actual diagonals.
    matches=[]
    prev=0
    for n in range(8,151):
        a,b,c,d=(unit(360*k/n) for k in (0,4,5,7))
        x=meet(a,c,b,d)
        ratio=abs(a-x)/abs(c-x)
        assert ratio>prev
        prev=ratio
        if isclose(ratio,3+2*sqrt(3)):
            matches.append(n)
    assert matches==[answers[13]]


def test_14_tangent_circles_in_an_angle(answers):
    t=degrees(acos(1/sqrt(3)))
    for u in (1,5):
        v=u*(1+sin(radians(t)))/(1-sin(radians(t)))
        p,r=projection(u,0,unit(t)),projection(u,0,unit(-t))
        q,s=projection(v,0,unit(t)),projection(v,0,unit(-t))
        close(abs(u-p),abs(u-r))
        close(abs(v-q),abs(v-s))
        close(abs(u-p)+abs(v-q),abs(v-u))
        close(abs(u-v),sqrt(3)*abs(q-p))
        close(line_angle(p,s,r,q),answers[14])


def test_15_sum_of_distances(answers):
    a,b,c=2,5*unit(120),6*unit(240)
    vertices=(a,b,c)
    assert all(cross(v,vertices[(i+1)%3])>0 for i,v in enumerate(vertices))
    # Global lower bound: project each displacement to the corresponding unit
    # vector. Those vectors sum to zero, so the bound is independent of X.
    uv=[v/abs(v) for v in vertices]
    close(abs(sum(uv)),0)
    for x in (0,a,b,c,3j,2-8j,-9-5j):
        projected=sum(dot(v-x,u) for v,u in zip(vertices,uv))
        close(projected,13)
        assert sum(abs(v-x) for v in vertices)>=13-1e-8
    close(sum(abs(v) for v in vertices),13)
    close(angle(b,a,c),answers[15])


def test_16_quarter_angles(answers):
    a,b,c=0,1,1j*(1+sqrt(2))
    h=projection(a,b,c)
    i,_=incircle(a,b,c)
    l=meet(a,i,b,c)
    m=(b+c)/2
    rays=(b,h,l,m,c)
    assert all(abs(q-b)<abs(r-b) for q,r in zip(rays,rays[1:]))
    for q,r in zip(rays,rays[1:]):
        close(angle(q,a,r),22.5)
    close(angle(b,a,c),answers[16])


def test_scalar_answers_require_the_exact_condition_and_reference(batch):
    from services.daily_scalar_answers import compare_daily_scalar
    for r in batch.values():
        a,t=r["correct_answer"],r["task_text"]
        assert compare_daily_scalar(a+",0", a, task_text=t) is True
        assert compare_daily_scalar(str(int(a)+1), a, task_text=t) is False
        assert compare_daily_scalar(a, a, task_text=t+"?") is None
        assert compare_daily_scalar(a, "1000", task_text=t) is None
