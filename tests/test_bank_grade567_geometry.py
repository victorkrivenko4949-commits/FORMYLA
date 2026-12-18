"""Independent construction, enumeration and metric checks for original problems.

The worksheet service, web app and database are never started here.
"""
import ast
from collections import Counter, deque
from functools import lru_cache
import csv
from fractions import Fraction
from hashlib import sha256
from itertools import combinations, groupby, product
import json
from math import acos, cos, degrees, isclose, radians, sin, sqrt
from pathlib import Path
import re
import sys

import pytest

HERE=Path(__file__).resolve().parents[1]
ROOT=HERE
with (HERE/"docs/BANK_GRADE567_GEOMETRY_KEYS.tsv").open(encoding="utf-8") as f:
    KEYS={int(r["local_row"]):r for r in csv.DictReader(f,delimiter="\t")}
with (HERE/"docs/BANK_GRADE567_GEOMETRY_INVENTORY.tsv").open(encoding="utf-8") as f:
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
    assert len(items)==len(wanted)==len(KEYS)==28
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
    assert len(bank)-len(old)==28
    assert len({tid(r) for r in old+list(batch.values())})==len(old)+28
    old_shapes={shape(r) for r in old}
    shapes={shape(r) for r in batch.values()}
    assert len(shapes)==28 and old_shapes.isdisjoint(shapes)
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
    assert counts=={"G5_T18":4,"G6_T17":5,"G6_T18":3,"G6_T20":5,"G7_T16":5,"G7_T17":4,"G7_T19":2}


def test_source_inventory():
    assert sum(int(r["gap"]) for r in CELLS.values())==28
    assert sum(int(r["added"]) for r in CELLS.values())==28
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



def test_01_union_of_lines(answers):
    # Scan all row/column counts capable of holding six distinct pieces.
    candidates=[]
    for r,c in product(range(1,7),repeat=2):
        if r*c>=6 and (r<6 or c<6):
            candidates.append(7*r+7*c-r*c)
    example=list(enumerate((1,1,2,3,4,5),start=1))
    seen={(x,y) for x,y in product(range(1,8),repeat=2)
          if any(x==a or y==b for a,b in example)}
    assert len(seen)==max(candidates)==answers[1]


def test_02_shortest_closed_walk(answers):
    points={(1,6):1,(6,7):2,(8,4):4}
    queue=deque([(2,2,0,0)])
    seen=set()
    while queue:
        x,y,v,d=queue.popleft()
        if (x,y,v) in seen:
            continue
        seen.add((x,y,v))
        if (x,y,v)==(2,2,7):
            assert d==answers[2]
            return
        for a,b in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
            if 1<=a<=8 and 1<=b<=8:
                queue.append((a,b,v|points.get((a,b),0),d+1))
    pytest.fail("No route")


def test_03_stamps(answers):
    stamps=[sum(1<<(7*(r+i)+c+j) for i,j in product(range(2),repeat=2))
            for r in range(4) for c in range(6)]
    @lru_cache(None)
    def cover(mask):
        if not mask:
            return 0
        bit=mask&-mask
        return 1+min(cover(mask&~p) for p in stamps if p&bit)
    assert cover((1<<35)-1)==answers[3]


def test_04_cross_of_marked_cells(answers):
    cells=set(product(range(5),repeat=2))
    middle=sorted((r,c) for r,c in cells if (r==2)^(c==2))
    blocks=[set(product(range(i,i+3),range(j,j+3))) for i,j in product((0,2),repeat=2)]
    possible=set()
    # Outside the central cross, the four 2-by-2 parts can be filled independently.
    for flags in product((0,1),repeat=8):
        marked={p for p,v in zip(middle,flags) if v}|{(2,2)}
        required=[5-len(g&marked) for g in blocks]
        if all(0<=n<=4 for n in required) and len(marked)+sum(required)==12:
            possible.add(len(marked))
    assert possible=={answers[4]}


def test_05_clock(answers):
    # Crossings and angular separation in half-degree units.
    eq=Fraction(180,12-1)
    assert eq<answers[5]<60
    assert 180+answers[5]+84==12*answers[5]
    assert all(0<11*t-180<84 for t in range(int(eq)+1,answers[5]))


def test_06_adjacent_sectors(answers):
    candidates=[]
    for t in range(1,180):
        e=unit(t/2)
        f=unit(t+2*(180-t)/3)
        if isclose(angle(e,0,f),102):
            candidates.append(t)
    assert candidates==[answers[6]]


def test_07_first_turn(answers):
    hits=[]
    for a in range(91,180):
        if next(n for n in range(1,361) if n*a%360==0)==12:
            hits.append(a)
    assert hits==[answers[7]]


def test_08_isosceles_extension(answers):
    candidates=[]
    a,b=0,1
    for t in range(61,90):
        c=unit(t)
        d=meet(a,c,.5,.5+1j)
        assert abs(a-c)<abs(a-d)
        close(abs(a-d),abs(b-d))
        if isclose(angle(c,b,d),15):
            candidates.append(round(angle(a,d,b)))
    assert candidates==[answers[8]]


def test_09_equal_distances(answers):
    a,b,c,p=1,unit(134),unit(-118),0
    assert all(cross(v,w)>0 for v,w in ((a,b),(b,c),(c,a)))
    close(abs(a-p),abs(b-p))
    close(abs(c-p),abs(b-p))
    close(angle(a,b,p),23)
    close(angle(p,c,a),31)
    close(angle(p,b,c),answers[9])


def test_10_overlap(answers):
    solutions=[3*t+5*t-6 for t in range(3,120) if 5*t-6==2*(3*t-6)]
    assert solutions==[answers[10]]


def test_11_cut_lengths(answers):
    solutions=[]
    for side in range(5,105):
        strip=2*(side+4)
        other=2*(side-4)+side
        if strip+2*other==104:
            solutions.append(max(4*side,(side-4)*side//2))
    assert solutions==[answers[11]]


def test_12_area_ratios(answers):
    for w in (3,6,9,24,90):
        h=108/w
        d,p,q=h*1j,2*w/3,w+3j*h/4
        close(area(d,p,q),45)
        close(w*h,answers[12])


def test_13_flips(answers):
    # Each row and column need only be toggled at most once.
    hist=Counter()
    for r in range(8):
        for c in range(10):
            n=sum((i<r)^(j<c) for i in range(7) for j in range(9))
            if n==29:
                hist[r+c]+=1
    assert min(hist)==answers[13]
    assert hist[answers[13]]==2


def test_14_plank_ends(answers):
    cuts=Counter(x for step in (4,6,9) for x in range(step,108,step))
    assert sum(n==2 for n in cuts.values())==answers[14]


def test_15_direction_changes(answers):
    n=0
    for steps in combinations(range(12),7):
        runs=[len(list(group)) for _,group in groupby(i in steps for i in range(12))]
        if len(runs)==4 and min(runs)>=2:
            n+=1
    assert n==answers[15]


def test_16_row_ranges(answers):
    widths=(3,7,5,8,2)
    perimeters=[]
    for starts in product(*(range(9-w) for w in widths)):
        cells={(i,j) for i,(w,s) in enumerate(zip(widths,starts)) for j in range(s,s+w)}
        perimeters.append(sum((i+x,j+y) not in cells for i,j in cells
                              for x,y in ((1,0),(-1,0),(0,1),(0,-1))))
    assert len(perimeters)==336
    assert min(perimeters)==perimeters[0]==answers[16]


def test_17_lattice_triangles(answers):
    o=2+1j
    vertices=[x+y*1j for x in range(7) for y in range(6) if x+y*1j!=o]
    triangles=[(a,b) for a,b in combinations(vertices,2)
               if dot(a-o,b-o)==0 and abs(a-o)==abs(b-o)]
    assert len(triangles)==answers[17]

def test_18_external_equilateral_triangles(answers):
    for bc,cc,t in ((6,4,70),(3,3,60),(7,8,66),(3,4,85)):
        a,b,c=0,bc,cc*unit(t)
        assert max(angle(a,b,c),angle(a,c,b),angle(b,a,c))<90
        p,q=b*unit(-60),c*unit(60)
        close(abs(p-a),abs(p-b))
        close(abs(p-a),abs(a-b))
        close(abs(q-a),abs(q-c))
        close(abs(q-a),abs(a-c))
        x=meet(c,p,b,q)
        close(abs(x-c)+abs(x-p),abs(c-p))
        close(abs(x-b)+abs(x-q),abs(b-q))
        assert all(cross(v-u,x-u)>0 for u,v in ((a,b),(b,c),(c,a)))
        close(angle(b,x,c),answers[18])


def test_19_perpendicular_bisector(answers):
    for t in (15,23,30,38):
        b,c=0,2
        m=meet(1,1+1j,b,unit(t))
        a=meet(b,unit(3*t),c,m)
        assert abs(a-m)+abs(m-c)<=abs(a-c)+1e-8
        close(angle(a,b,m),2*angle(m,b,c))
        close(abs(m-b),abs(m-c))
        i,_=incircle(a,b,c)
        k=meet(a,i,b,m)
        close(angle(a,k,b),answers[19])


def test_20_pentagon(answers):
    # Unit vectors give the internal bisectors independent of the side lengths.
    def bis(a,b,c):
        return b+(a-b)/abs(a-b)+(c-b)/abs(c-b)
    for t in (45,54,59,68):
        a,b=0,5
        c=b+unit(t)
        d=c+unit(t+62)
        e=1j*d.imag
        k=meet(b,bis(a,b,c),d,bis(c,d,e))
        poly=(a,b,c,d,e)
        assert all(cross(v-poly[i-1],k-v)>0 for i,v in enumerate(poly))
        close(angle(b,c,d),118)
        close(angle(b,k,d),answers[20])


def test_21_folded_corner(answers):
    for w in (1,3,9):
        a,b,c,d=0,w,w+1j*w*sin(radians(62)),1j*w*sin(radians(62))
        e=meet(a,unit(31),b,c)
        f=2*projection(b,a,e)-b
        assert b.imag<e.imag<c.imag and d.real<f.real<c.real
        close(f.imag,d.imag)
        close(angle(c,f,e),28)
        close(angle(b,f,c),answers[21])


def test_22_polygon_options(answers):
    opts=[]
    for n in range(3,501):
        a,b=0,1
        c=b+unit(360/n)
        p=unit(-60)
        if isclose(angle(b,p,c),15):
            opts.append(n)
    assert opts==[4,12]
    assert sum(opts)==answers[22]


def test_23_fixed_point_on_hypotenuse(answers):
    # Let P be at fraction t of the way from A to B. The intercepts of its
    # line are 4/(1-t), 7/t. The area is 14/[t(1-t)], with t(1-t)<=1/4.
    for t in (Fraction(1,2),Fraction(1,12),Fraction(5,13),Fraction(9,10)):
        a,b=4/(1-t),7/t
        assert (1-t)*a==4 and t*b==7
        assert a*b/2>=answers[23]
        assert (a*b/2==answers[23])==(t==Fraction(1,2))
    assert 14/Fraction(1,4)==answers[23]


def test_24_sliding_segment(answers):
    # With y=x+step, the objective is piecewise linear. It suffices to inspect
    # the endpoints and its possible changes of slope for either direction.
    a,b,c,d=0,8,25,36
    minima=[]
    for step in (10,-10):
        lo,hi=max(a,a-step),min(d,d-step)
        candidates={lo,hi,a,b,c-step,d-step}
        minima.append(min(abs(x-a)+abs(x-b)+abs(x+step-c)+abs(x+step-d)
                          for x in candidates if lo<=x<=hi))
    assert min(minima)==answers[24] and minima[0]<minima[1]


def test_25_parallel_segments(answers):
    b,c,a=0,28,18+24j
    i,_=incircle(a,b,c)
    d=meet(a,i,b,c)
    e=meet(d,d+c-a,a,b)
    f=meet(d,d+b-a,a,c)
    close(abs(a-b)-abs(a-c),4)
    pb=abs(b-d)+abs(d-e)+abs(e-b)
    pc=abs(c-d)+abs(d-f)+abs(f-c)
    close(pb-pc,6)
    close(abs(b-d),answers[25])


def test_26_inner_quadrilateral(answers):
    options=[]
    for x in range(1,100):
        a=2*x+2
        k,l,m,n=x,a+1j*x,a-x+1j*a,1j*(a-x)
        if area(k,l,m)+area(k,m,n)==100:
            options.append(4*a)
    assert options==[answers[26]]


def test_27_corner_toggles(answers):
    # The first cell of each 2x2 mask is unique, so the 35 masks are independent.
    # Row-reduce against the target to recover the unique set of moves modulo 2.
    basis={i:771<<i for i in range(48) if i//8<5 and i%8<7}
    target=sum(1<<p for p in (0,7,40,47))
    used=0
    while target:
        i=(target&-target).bit_length()-1
        assert i in basis
        target^=basis[i]
        used+=1
    assert used==answers[27]


def test_28_l_trominoes(answers):
    # Enumerate placements from first uncovered cell. Track the number of desired
    # centers in every attainable tiling, using zero-based indices for enumeration.
    moves=[[] for _ in range(42)]
    for r in range(5):
        for c in range(6):
            block=set(product((r,r+1),(c,c+1)))
            for missing in block:
                cells=block-{missing}
                pivot=next((x,y) for x,y in cells
                           if all(abs(x-u)+abs(y-v)<=1 for u,v in cells))
                value=int(pivot[0]%2==pivot[1]%2==0)
                ids=sorted(x*7+y for x,y in cells)
                moves[ids[0]].append((sum(1<<i for i in ids),value))
    @lru_cache(None)
    def outcomes(rest):
        if not rest:
            return frozenset((0,))
        i=(rest&-rest).bit_length()-1
        result=set()
        for mask,value in moves[i]:
            if rest&mask==mask:
                result.update(t+value for t in outcomes(rest^mask))
        return frozenset(result)
    assert outcomes((1<<42)-1)=={answers[28]}


def test_scalar_answers_require_the_exact_condition_and_reference(batch):
    from services.daily_scalar_answers import compare_daily_scalar
    for r in batch.values():
        a,t=r["correct_answer"],r["task_text"]
        assert compare_daily_scalar(a+",0", a, task_text=t) is True
        assert compare_daily_scalar(str(int(a)+1), a, task_text=t) is False
        assert compare_daily_scalar(a, a, task_text=t+"?") is None
        assert compare_daily_scalar(a, "1000", task_text=t) is None
