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
with (HERE/"docs/BANK_GRADE11_GEOMETRY_KEYS.tsv").open(encoding="utf-8") as f:
    KEYS={int(r["local_row"]):r for r in csv.DictReader(f,delimiter="\t")}
with (HERE/"docs/BANK_GRADE11_GEOMETRY_INVENTORY.tsv").open(encoding="utf-8") as f:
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
    assert len(items)==len(wanted)==len(KEYS)==11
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
    assert len(bank)-len(old)==11
    assert len({tid(r) for r in old+list(batch.values())})==len(old)+11
    old_shapes={shape(r) for r in old}
    shapes={shape(r) for r in batch.values()}
    assert len(shapes)==11 and old_shapes.isdisjoint(shapes)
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
    assert counts=={"G11_T17":5,"G11_T18":4,"G11_T20":2}


def test_source_inventory():
    assert sum(int(r["gap"]) for r in CELLS.values())==11
    assert sum(int(r["added"]) for r in CELLS.values())==11
    assert all(int(r["after"])>=10 for r in CELLS.values())
    assert all(int(r["level"])==3 for r in CELLS.values() if int(r["added"]))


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


def test_01_feet_for_arbitrary_arcs(answers):
    for verts in ((0,71,219),(12,170,292),(0,43,86)):
        a,b,c=map(unit,verts)
        for t in (23,93,176,345):
            for sign in (-1,1):
                p,q=unit(t),unit(t+sign*134)
                if min(min(abs(x-z),abs(x+z)) for x in (p,q) for z in (a,b,c))<1e-8:
                    continue
                d,e=projection(p,a,b),projection(p,a,c)
                f,g=projection(q,a,b),projection(q,b,c)
                close(line_angle(d,e,f,g),answers[1])


def test_02_incenter_excenter(answers):
    # Side lengths b,c determined independently from AI*AJ=b*c and b+c.
    for sign in (-1,1):
        a,b,c=0,(11*sqrt(3)+sign*sqrt(23))/2,(11*sqrt(3)-sign*sqrt(23))/2*unit(60)
        i,_=incircle(a,b,c)
        j=(-abs(b-c)*a+abs(c-a)*b+abs(a-b)*c)/(-abs(b-c)+abs(c-a)+abs(a-b))
        close(abs(i-a),5)
        close(abs(j-a),17)
        close(abs(c-b),6*sqrt(3))
        close(angle(i,b,j),90)
        close(angle(i,c,j),90)
        close(angle(b,a,c),answers[2])


def test_03_orthocenter(answers):
    o,a=0,sqrt(3)
    for reflected in (1,-1):
        h=reflected*1j
        m=(h-a)/2
        b,c=m+1j*sqrt(2)*m,m-1j*sqrt(2)*m
        close(abs(b),a)
        close(abs(c),a)
        close(dot(h-a,b-c),0)
        close(dot(h-b,c-a),0)
        close(dot(h-c,a-b),0)
        close(angle(h,o,a),90)
        close(abs(a-o)/abs(h-o),sqrt(3))
        assert all(t<90 for t in (angle(a,b,c),angle(b,c,a),angle(c,a,b)))
        close(abs(angle(a,b,c)-angle(b,c,a)),answers[3])


def test_04_product_of_diagonals(answers):
    a,c=0,sqrt(133)
    b=34/c+1j*sqrt(16-(34/c)**2)
    d=78/c-1j*sqrt(144-(78/c)**2)
    seq=(a,b,c,d)
    for i,side in enumerate((4,9,11,12)):
        close(abs(seq[(i+1)%4]-seq[i]),side)
    close(abs(c-a)*abs(b-d),152)
    close(angle(a,b,c),answers[4])


def test_05_centers_with_variable_base_point(answers):
    aa,bb,cc=0,10,14*unit(60)
    for t in (.11,.39,.66,.85):
        dd=bb+(cc-bb)*t
        factor=5/abs(center(aa,bb,dd)-aa)
        a,b,c,d=(factor*p for p in (aa,bb,cc,dd))
        u,v=center(a,b,d),center(a,c,d)
        close(abs(a-u),5)
        close(abs(a-v),7)
        close(abs(u-v),sqrt(39))
        assert max(angle(a,b,c),angle(b,c,a),angle(c,a,b))<90
        close(angle(b,a,c),answers[5])


def test_06_diagonals_and_midpoints(answers):
    for t in range(0,360,13):
        m=3*unit(t)
        a,c=-4,4
        b,d=m+8j,m-8j
        q=a,b,c,d
        close(sum(abs(v-q[i-1])**2 for i,v in enumerate(q)),356)
        close(abs((a+c-b-d)/2),3)
        close(area(a,b,c)+area(a,c,d),answers[6])


def test_07_side_distances(answers):
    a,b,c=0,5,12j
    i,r=incircle(a,b,c)
    close(r,2)
    vals=[]
    for p in (i,1+1j,3+1j,.25+9j,1.9+2.3j):
        pairs=((a,b),(a,c),(b,c))
        vals.append(sum(abs(x-y)/abs(p-projection(p,x,y)) for x,y in pairs))
    close(vals[0],answers[7])
    assert all(t>answers[7] for t in vals[1:])


def test_08_full_rotation_of_chords(answers):
    # Compute each endpoint from |P+t*u|=5. Sum triangle areas on four sectors.
    p=3
    def endpoint(u):
        s=dot(p,u)
        return p+(-s+sqrt(s*s+16))*u
    samples=[]
    for t in range(180):
        pts=[endpoint(unit(t+k*90)) for k in range(4)]
        assert all(isclose(abs(q),5) for q in pts)
        samples.append(sum(area(p,q,pts[i-1]) for i,q in enumerate(pts)))
    close(max(samples),answers[8])
    assert [i for i,v in enumerate(samples) if isclose(v,max(samples))]==[45,135]


def test_09_third_tangent_circle(answers):
    a,b,c=9j,64+25j,24+16j
    close(abs(a-c),9+c.imag)
    close(abs(b-c),25+c.imag)
    close(c.imag,answers[9])
    assert 0<c.real<64


def test_10_pyramid_section(answers):
    def sub(a,b):
        return tuple(x-y for x,y in zip(a,b))
    def cp(a,b):
        return tuple(a[i-2]*b[i-1]-a[i-1]*b[i-2] for i in range(3))
    def dp(a,b):
        return sum(x*y for x,y in zip(a,b))
    def halfway(a,b):
        return tuple((x+y)/2 for x,y in zip(a,b))
    def tri(a,b,c):
        n=cp(sub(b,a),sub(c,a))
        return sqrt(dp(n,n))/2
    a,b,c,d,s=(6,0,0),(0,6,0),(-6,0,0),(0,-6,0),(0,0,16)
    m,n=halfway(s,a),halfway(s,c)
    normal=cp(sub(m,b),sub(n,b))
    position=lambda x:dp(normal,sub(x,b))
    assert position(s)*position(d)<0
    assert position(d)*position(c)>0 and position(d)*position(a)>0
    t=position(s)/(position(s)-position(d))
    p=tuple(x+t*(y-x) for x,y in zip(s,d))
    close(position(p),0)
    close(t,1/3)
    close(tri(m,b,n)+tri(m,p,n),answers[10])


def test_11_two_spheres(answers):
    radii=(3-sqrt(2),3+sqrt(2))
    for r in radii:
        assert 0<2*r<10
        close(sum((t-r)**2 for t in (1,2,3)),r*r)
    close(sum(r*r for r in radii),answers[11])


def test_scalar_answers_require_the_exact_condition_and_reference(batch):
    from services.daily_scalar_answers import compare_daily_scalar
    for r in batch.values():
        a,t=r["correct_answer"],r["task_text"]
        assert compare_daily_scalar(a+",0", a, task_text=t) is True
        assert compare_daily_scalar(str(int(a)+1), a, task_text=t) is False
        assert compare_daily_scalar(a, a, task_text=t+"?") is None
        assert compare_daily_scalar(a, "1000", task_text=t) is None
