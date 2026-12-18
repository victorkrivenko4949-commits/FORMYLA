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
with (HERE/"docs/BANK_GRADE8_GEOMETRY_KEYS.tsv").open(encoding="utf-8") as f:
    KEYS={int(r["local_row"]):r for r in csv.DictReader(f,delimiter="\t")}
with (HERE/"docs/BANK_GRADE8_GEOMETRY_INVENTORY.tsv").open(encoding="utf-8") as f:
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
    assert len(items)==len(wanted)==len(KEYS)==14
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
    assert len(bank)-len(old)==14
    assert len({tid(r) for r in old+list(batch.values())})==len(old)+14
    old_shapes={shape(r) for r in old}
    shapes={shape(r) for r in batch.values()}
    assert len(shapes)==14 and old_shapes.isdisjoint(shapes)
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
    assert counts=={"G8_T16":5,"G8_T17":5,"G8_T19":4}


def test_source_inventory():
    assert sum(int(r["gap"]) for r in CELLS.values())==14
    assert sum(int(r["added"]) for r in CELLS.values())==14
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



def test_01_feet(answers):
    o=0
    for p in (unit(26),13*unit(26)):
        d=projection(p,o,1)
        e=projection(p,o,unit(74))
        k=meet(o,p,d,e)
        close(abs(k-o)+abs(k-p),abs(p-o))
        close(abs(k-d)+abs(k-e),abs(d-e))
        close(line_angle(d,e,o,p),answers[1])


def test_02_three_tangents(answers):
    i=1
    r=sin(radians(38))
    a,b=projection(i,0,unit(38)),projection(i,0,unit(-38))
    for t in (129,131,152,180,212,227,231):
        p=i+r*unit(t)
        x=meet(0,a,p,p+1j*(p-i))
        y=meet(0,b,p,p+1j*(p-i))
        close(abs(x)+abs(a-x),abs(a))
        close(abs(y)+abs(b-y),abs(b))
        close(abs(x-p)+abs(p-y),abs(x-y))
        close(abs(projection(i,x,y)-i),r)
        close(angle(x,i,y),answers[2])


def test_03_distance_condition_orders_sides(answers):
    possible=[]
    for t in range(1,90):
        a,b,c=0,cos(radians(t)),1j*sin(radians(t))
        m=(b+c)/2
        h=projection(a,b,c)
        close(abs(a-m),abs(b-m))
        if abs(a-b)<abs(a-c) and isclose(angle(h,a,m),28):
            possible.append(round(angle(a,b,c)))
    assert possible==[answers[3]]


def test_04_center_inside(answers):
    o=0
    # Intersect the ray from B, making the given angle with BO, with the unit circle.
    a,b=unit(-60),unit(0)
    ray=unit(180-17)
    c=b-2*dot(b,ray)*ray
    d=c*unit(60)
    seq=(a,b,c,d)
    assert all(cross(x,seq[(k+1)%4])>0 for k,x in enumerate(seq))
    close(abs(c),1)
    close(abs(b-a),1)
    close(abs(d-c),1)
    close(angle(o,b,c),17)
    close(angle(a,b,d),answers[4])


def test_05_two_intersecting_circles(answers):
    for ac,ab,ad in ((1,1,2),(4,7,8),(9,2,1)):
        a,b,c,d=0,ab*unit(126),-ac,ad
        o1,o2=center(a,b,c),center(a,b,d)
        v1,v2=(c+b)/2-o1,(d+b)/2-o2
        e=o1+abs(o1)*v1/abs(v1)
        f=o2-abs(o2)*v2/abs(v2)
        close(abs(e-o1),abs(a-o1))
        close(abs(f-o2),abs(a-o2))
        close(abs(b-f),abs(d-f))
        assert cross(b-c,e-c)*cross(b-c,a-c)<0
        assert cross(b-d,f-d)*cross(b-d,a-d)<0
        close(angle(c,e,b),126)
        close(angle(d,b,f),answers[5])


def test_06_rhombus(answers):
    a,b,c,d=12,5j,-12,-5j
    r=abs(projection(0,a,b))
    for x,y in ((b,c),(c,d),(d,a)):
        close(abs(projection(0,x,y)),r)
    e,f=meet(a,b,r,r+1j),meet(a,d,r,r+1j)
    close(dot(f-e,a-c),0)
    close(abs(projection(0,e,f)),r)
    close(abs(e-a),answers[6])


def test_07_area_after_shear(answers):
    for t in (-28,-5,0,5,21):
        a,b,d=5j,12+5j,t-10j
        c=d+24
        o=meet(a,c,b,d)
        e,f=meet(a,d,o,o+1),meet(b,c,o,o+1)
        close(abs(f-e),16)
        close(area(a,o,b),30)
        close(area(a,b,d)+area(d,b,c),answers[7])


def test_08_fold(answers):
    a,b,c,d=0,20,20+16j,16j
    # Reflect D across CH and test the signed displacement from AB.
    def fold(x):
        h=1j*x
        return 2*projection(d,c,h)-d
    lo,hi=0,16
    assert fold(lo).imag<0<fold(hi).imag
    for _ in range(60):
        mid=(lo+hi)/2
        if fold(mid).imag>0:
            hi=mid
        else:
            lo=mid
    h,t=1j*mid,fold(mid)
    close(t.imag,0)
    assert a<t.real<b and 0<h.imag<16
    close(abs(c-t),abs(c-d))
    close(abs(h-t),abs(h-d))
    close(area(c,h,t),answers[8])
    close(area(c,h,d),answers[8])


def test_09_bisector_and_tangency(answers):
    a,b,c=5+12j,0,14
    close(abs(a-b),13)
    close(abs(a-c),15)
    i,r=incircle(a,b,c)
    d=meet(a,i,b,c)
    e=projection(i,b,c)
    close(angle(b,a,d),angle(d,a,c))
    close(abs(i-e),r)
    close(area(a,d,e),answers[9])


def test_10_minimum_broken_line(answers):
    p,q=7+5j,5+11j
    def length(x,y):
        return abs(x-p)+abs(y-x)+abs(q-y)
    x,y=13/4,13j/3
    close(length(x,y),answers[10])
    # Norms dominate the projection on any unit vector. The x and y coefficients
    # cancel in this bound for all points of the two axes.
    u=(-3-4j)/5
    v=(-3+4j)/5
    w=(3+4j)/5
    assert u.real==v.real and v.imag==w.imag
    for t in (u,v,w):
        close(abs(t),1)
    close(-dot(u,p)+dot(w,q),answers[10])
    for a in range(22):
        for b in range(22):
            assert length(a,1j*b)>answers[10]


def test_11_domino_column_dp(answers):
    # Bits mark cells already reserved by a horizontal domino in the previous column.
    def next_masks(filled):
        free=(~filled)&511
        if not free:
            yield 0
            return
        bit=free&-free
        for mask in next_masks(filled|bit):
            yield bit|mask
        if free&(bit<<1):
            yield from next_masks(filled|bit|(bit<<1))
    steps={m:list(next_masks(m)) for m in range(512)}
    dp={0:0}
    for col in range(10):
        after={}
        for mask,count in dp.items():
            for new in steps[mask]:
                if (new!=0)==(col<9):
                    after[new]=min(after.get(new,100),count+bin(new).count('1'))
        dp=after
    assert dp=={0:answers[11]}


def test_12_cut_edges(answers):
    grid={(x,y) for x in range(1,10) for y in range(1,10)}
    first={(row,col) for row in (2,3) for col in range(2,6)}
    second={(row,col) for row in (5,6,7) for col in range(2,7)}-{(5,2),(7,6)}
    assert len(first)==8 and len(second)==13
    def nb(p):
        x,y=p
        return {(x-1,y),(x+1,y),(x,y-1),(x,y+1)}
    assert all(nb(p)<=grid for p in first|second)
    assert all(max(abs(x-u),abs(y-v))>=2 for x,y in first for u,v in second)
    def bound(n):
        return min(2*(rows+cols) for rows in range(1,8) for cols in range(1,8)
                   if rows*cols>=n)
    for missing in (first,second):
        grown={min(missing)}
        while grown!=missing:
            frontier=set.union(*(nb(p) for p in grown))&(missing-grown)
            assert frontier
            grown.add(min(frontier))
        assert sum(len(nb(p)-missing) for p in missing)==bound(len(missing))
    rest=grid-first-second
    perimeter=sum(len(nb(p)-rest) for p in rest)
    assert perimeter==answers[12]==36+bound(8)+bound(13)


def test_13_crosses_exhaustive(answers):
    # Exhaust all compatible subsets of crosses using their actual occupied cells.
    masks=[]
    for x in range(1,6):
        for y in range(1,6):
            pos=7*x+y
            masks.append(sum(1<<(pos+shift) for shift in (-7,-1,0,1,7)))
    counts=Counter()
    def visit(occupied,first,n):
        counts[n]+=1
        for k in range(first,len(masks)):
            if not (occupied&masks[k]):
                visit(occupied|masks[k],k+1,n+1)
    visit(0,0,0)
    assert counts[6]==answers[13]
    assert max(counts)==6


def test_14_square_tilings(answers):
    # Enumerate all multisets satisfying the total area and the necessary condition
    # that at least one tile touching the short side has odd side length.
    lower=min(a+b for c in range(12) for b in range(20)
              if (a:=176-16*c-9*b)>=0 and a+b>0)
    assert lower==answers[14]
    occupied=set()
    counts=Counter()
    def tile(x,y,l):
        patch={(x+i,y+j) for i in range(l) for j in range(l)}
        assert not occupied&patch
        occupied.update(patch)
        counts[l]+=1
    for y in (0,4):
        for x in range(0,16,4):
            tile(x,y,4)
    for x in range(0,15,3):
        tile(x,8,3)
    for y in range(8,11):
        tile(15,y,1)
    assert occupied=={(x,y) for x in range(16) for y in range(11)}
    assert counts[1]+counts[3]==answers[14]


def test_scalar_answers_require_the_exact_condition_and_reference(batch):
    from services.daily_scalar_answers import compare_daily_scalar
    for r in batch.values():
        a,t=r["correct_answer"],r["task_text"]
        assert compare_daily_scalar(a+",0", a, task_text=t) is True
        assert compare_daily_scalar(str(int(a)+1), a, task_text=t) is False
        assert compare_daily_scalar(a, a, task_text=t+"?") is None
        assert compare_daily_scalar(a, "1000", task_text=t) is None
