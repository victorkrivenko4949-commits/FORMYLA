"""Checks for the Rosatom grade 10 catalog. No app, server, DB or catalogue writes."""
from collections import Counter
import csv
from fractions import Fraction as F
import hashlib
from itertools import product
import json
import math
from pathlib import Path
import re
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
from services import real_probnik as probnik
from scripts import build_olympiad_topic_profiles as gen


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(s):
    return hashlib.sha256((s or "").encode("utf-8")).hexdigest()


FRAGMENT = ROOT / "data/olympiad_topic_overrides.json"
OVERRIDES = read(FRAGMENT)["rosatom"]["10"]
with (ROOT / "docs/ROSATOM_GRADE10_EVIDENCE.tsv").open(encoding="utf-8", newline="") as stream:
    EVIDENCE = list(csv.DictReader(stream, delimiter="\t"))
SOURCE = [t for t in read(ROOT / "data/olymp_catalog/rosatom.json") if str(t["grade"]) == "10"]
# Тему каждой из этих задач определили вручную. Новые карточки ждут разметки.
SOURCE = [t for t in SOURCE if t["uid"] in OVERRIDES]
FINAL = {t["uid"]: t for t in SOURCE}


def card(short):
    row, = [v for k,v in FINAL.items() if k.startswith(short)]
    return row


def test_exact_uid_coverage_and_field_integrity():
    assert len(SOURCE) == len(FINAL) == len(OVERRIDES) == len(EVIDENCE) == 375
    assert set(OVERRIDES) == set(FINAL) == {e["uid"] for e in EVIDENCE}
    assert Counter(t["status"] for t in FINAL.values())["needs_review"] == 22
    for e in EVIDENCE:
        t=FINAL[e["uid"]]
        for k in ("year","num","round","status","source"):
            assert e[k]==str(t[k])
        for k in ("text","answer","solution"):
            assert e[k+"_sha256"] == digest(t.get(k))
        rec=OVERRIDES[e["uid"]]
        assert rec["theme_id"] == (e["theme_id"] or None)
        assert e["approach"] in rec["method"]
        assert " ".join(t["text"].split()).startswith(e["excerpt"])
        if not e["theme_id"]:
            assert e["reason"] and e["reason"] in rec["method"]
        else:
            assert e["variant"] and e["status"]!="needs_review"
            assert not e["reason"]
            assert not re.search(r"@[a-z]\d@|�",t["text"])
            assert t["solution"].strip() and t["answer"].strip()
            assert not t["solution"].strip().startswith(("Ответ:", "Решение в источнике"))
            expr=t["text"].replace(r"\\"," ")
            assert expr.count(r"\(") == expr.count(r"\)")


def test_service_exposes_only_complete_variants_and_all_assets_exist():
    tickets=probnik.variant_codes("rosatom",10)
    assert len(tickets)==len(dict(tickets))==79
    actual={}
    for code,variant in tickets:
        assert sorted(int(t["num"]) for t in variant["tasks"])==[1,2,3,4,5]
        for t in variant["tasks"]:
            assert t["uid"] not in actual and t["status"]!="needs_review"
            assert t["text"].strip() and t["solution"].strip()
            actual[t["uid"]]=code
    assert len(actual)==395
    actual={uid:code for uid,code in actual.items() if uid in FINAL}
    assert len(actual)==310
    assert actual=={e["uid"]:e["variant"] for e in EVIDENCE if e["variant"]}
    for uid,t in FINAL.items():
        if uid not in actual:
            assert OVERRIDES[uid]["theme_id"] is None
        for file in (t.get("fig_statement",[]) + t.get("fig_solution",[]) + [t.get("statement_image")]):
            if file:
                image=ROOT/"static/olymp_figures"/file
                assert image.is_file() and image.stat().st_size>0
                if image.suffix.lower()==".png":
                    assert image.read_bytes()[:8]==b"\x89PNG\r\n\x1a\n"
    for prefix,num,filename in (("f4e9d6e3",5,"25c3e46b17500348ad20f1a2"),
                               ("b85affdd",4,"293271bd0cd6392959ded999"),
                               ("cd777257",1,"07c92ff9677b39b880ac0c2f")):
        row=card(prefix)
        assert int(row["num"].split()[0])==num and row["uid"] in actual
        assert row["statement_image"]=="v6/"+filename+".png"


def test_independent_profile_builder(tmp_path):
    (tmp_path/"rosatom.json").write_text(json.dumps(list(FINAL.values())),encoding="utf-8")
    with patch.object(gen,"CATALOG",str(tmp_path)),patch.object(gen,"OVERRIDES",str(FRAGMENT)):
        result=gen.build()["rosatom"]["10"]
    assert result["n_tasks"] == result["n_reviewed"] == 353
    assert result["n_classified"]==280
    expected=Counter(rec["theme_id"] for rec in OVERRIDES.values() if rec["theme_id"])
    assert expected==Counter({e["id"]:e["count"] for e in result["themes"]})
    assert expected.most_common(3)==[("G10_T07",52),("G10_T06",44),("G10_T17",37)]


def test_factorization_and_wrong_quadratic_key():
    for a,x in product(range(-7,8),repeat=2):
        assert 2*x**3-(a-4)*x*x-(a*a+2*a)*x-2*a*a==(x+2)*(2*x+a)*(x-a)
    assert {a for a in range(-10,11) if len({-2,-F(a,2),a})==2}=={-2,0,4}
    assert card("df1d3cc1")["status"]=="needs_review"
    a,x=-1,F(-1,2)
    assert 4*x*x+4*(a+2)*x+6*a+7==0 and 2*x*x==F(1,2)
    for a in (F(i,8) for i in range(-100,101)):
        if (a+2)**2>=6*a+7:
            assert (a+2)**2-(6*a+7)/2>=F(1,2)


def test_construction_and_walking():
    s=math.sqrt(2)+math.sqrt(3)
    qd=s*(s/2)/0.5
    assert math.isclose(((qd-5)/2)**2-1,5)
    assert "биссектрис" not in card("e89daad7")["solution"]
    condition=card("5cf8369b")["text"]
    assert "@" not in condition
    assert re.findall(r"\d+",condition)==["60","40","200","70","60","300"]
    # Independent distances in cm for each complete block of 6 seconds.
    dist,k=min((abs(20000-240*k)+abs(30000-420*k),k) for k in range(1000))
    assert (dist,6*k,7*k)==(2960,432,504)


def test_egyptian_fractions_and_integer_triangles():
    for total,expected in [(F(1,2),46),(F(2,3),39),(F(4,5),12),(F(3,4),25)]:
        count=0
        for a,b in product(range(1,50),repeat=2):
            rem=total-F(1,a)-F(1,b)
            if rem>0 and rem.numerator==1:
                count+=1
        assert count==expected
    for p,n in [(200,833),(150,469),(100,208),(50,52)]:
        assert sum(b<=p-a-b<a+b for a in range(1,p) for b in range(a,p))==n
    assert "(8,24)" in card("444069c4")["solution"]


def test_parallel_lines_and_medians():
    for n,k,diag,expected in [(10,7,136,5),(9,5,182,9),(8,6,91,4),(7,4,110,7)]:
        # In a unit square BM_i joins (0,1) and (i/n,0). AC is y=x.
        def x(i):
            return 1/(1+F(n,i))
        assert (x(k)-x(k-1))*diag==expected
    for ac,ab,p,q,bd2 in [(8,3,3,2,9),(6,4,2,3,F(7,4)),(8,6,2,5,F(13,9)),(8,5,4,3,F(196,25))]:
        # A=(0,0), B=(ab/2,h), C=(ac,0). Compare coordinates of D on both lines.
        mx=(q*ab+p*ac)/(2*(p+q))
        my=q*ab*math.sqrt(3)/(2*(p+q))
        k=ac/(mx+my*(ac-ab/2)/(ab*math.sqrt(3)/2))
        assert math.isclose((k*mx-ab/2)**2+(k*my-ab*math.sqrt(3)/2)**2,float(bd2))


def test_boat_route_contradictions():
    for a,b,factor in [(20,27,2),(10,7,3),(12,20,4)]:
        for c in (F(1,7),F(1),F(5),F(17),F(100)):
            u,d=F(factor+1),F(factor-1)
            if a>b:
                assert (b+c)/u+(a+c)/d>(a+c)/u+(b+c)/d
            else:
                assert a/u+b/d+(b+c)/u>b/u+a/d+(a+c)/u
    for short in ("951a23a3","ac0ca87a","4eabfb51"):
        assert card(short)["status"]=="needs_review"


def test_digit_and_floor_values():
    def remainder(m):
        value=0
        for digit in "7"*2023+str(m)+"9"*2022:
            value=(10*value+int(digit))%13
        return value
    assert [m for m in range(10) if remainder(m)==0]==[8]
    assert [n for n in range(-500,501) if n**3<=5+2*n<(n+1)**3]==[1,2]


def test_chips_reachable_without_extra_stock():
    for total,take,give,best in [(700,396,234,684),(503,105,110,500),(400,330,234,330)]:
        seen={0}
        queue=[0]
        for x in queue:
            for y in (x+take,x-give):
                if 0<=y<=total and y not in seen:
                    seen.add(y)
                    queue.append(y)
        assert max(seen)==best
    assert seen=={0,330,96}


def test_trig_equality_cases():
    # Coordinates are normalized by pi on the axis containing the angle.
    v2={(u,v) for u,v in product((F(i,4) for i in range(5)),(F(j,3) for j in range(7)))
        if (2*u)%1==F(1,2) and (2*u*v)%1==0}
    v3={(u,v) for u,v in product((F(i,2) for i in range(5)),(F(j,6) for j in range(4)))
        if (3*v)%1==F(1,2) and (4*u*v)%1==0}
    v4={(u,v) for u,v in product((F(i,12) for i in range(13)),range(3))
        if (3*u*v)%1==F(1,2)}
    assert sorted(Counter(u for u,v in v2).values())==[2,4]
    assert sorted(Counter(v for u,v in v3).values())==[2,5]
    assert Counter(v for u,v in v4)=={1:3,2:6}


def test_vieta_extrema_and_workers():
    for n,q,v in [(6,F(1,3),3),(6,F(1,2),4),(5,F(1,2),F(7,2))]:
        assert 1+n*q==v
    for k in range(2001):
        angle=k*math.pi/4000
        s,c=math.sin(angle),math.cos(angle)
        assert ((s-c)**2+3*(s-c)+2)>=-1e-14
        assert ((s+c)/3+s*c)/2 >= 1/6-1e-14
        assert -2*(s+c)-s*c <= -2+1e-14
    assert card("b0a1735e")["answer"]=="Таких действительных чисел нет."
    assert (-6)**2>4*4


def test_altitude_and_orthocenter():
    for B,A,C,ratio in [(72,30,78,math.sqrt(3)),(81,60,39,1/math.sqrt(3)),(83,30,67,math.sqrt(3))]:
        # AC horizontal, H=(0,0), B=(0,1). Orthocenter D=(0,AH*CH).
        a=1/math.tan(math.radians(A))
        c=1/math.tan(math.radians(C))
        y=a*c
        assert 0<y<1
        assert math.isclose(math.degrees(math.atan(a/y)+math.atan(c/y)),180-B)
        assert math.isclose(math.hypot(a,y)/math.hypot(c,1),ratio)
    for abc,h2 in [((2,3,5),3),((4,5,6),8),((3,4,5),5)]:
        assert math.isclose(sum(math.atan(math.sqrt(h2)/x) for x in abc),math.pi/2)


def test_minimal_divisible_cubics():
    for b,c,d,mod,n0,a0 in [(7,11,5,2025,44,99225),(5,8,4,3969,61,246078),
                           (4,5,2,1225,34,44100),(7,16,12,225,13,3600)]:
        values=[n**3+b*n*n+c*n+d for n in range(1,n0+1)]
        assert [x for x in values if x%mod==0]==[a0]


def test_first_final_2022_is_an_identifiable_working_ticket():
    prefixes=["cd777257","fd885731","c7f9d2e5","6708191e","3dffb9a6"]
    rows=[card(p) for p in prefixes]
    assert [r["num"] for r in rows]==[f"{i} (вар. 1)" for i in range(1,6)]
    assert {e["variant"] for e in EVIDENCE if e["uid"][:8] in prefixes}=={
        "real-rosatom-2022-finalpg9bei-g10"
    }
    assert [OVERRIDES[t["uid"]]["theme_id"] for t in rows]==[
        "G10_T07","G10_T05","G10_T05","G10_T06","G10_T16"
    ]
    assert [a for a in range(271) if sum(a+2*i for i in range(10))<=270 and a+18<=2*a]==[18]
    angles=[F(2*k, n) for n in (3,4,5) for k in range(1,n)]
    assert max(angles)==F(8,5)
    assert 0<7-4*math.sqrt(3)<1/10
    for sign in (-1,1):
        x=math.sqrt(2+sign*math.sqrt(3))/4
        v=math.sqrt(1-4*x*x)
        assert math.isclose(abs(2*x-v),4*math.sqrt(2)*x*v)
    # Construct non-symmetric cyclic quadrilaterals and compare circumradii numerically.
    def cross(a,b):
        return a.real*b.imag-a.imag*b.real
    def radius(a,b,c):
        return abs(a-b)*abs(a-c)*abs(b-c)/(2*abs(cross(b-a,c-a)))
    for angles in [(0.2,0.9,3.8,5.3),(0.7,1.9,3.2,5.9)]:
        a,b,c,d=[complex(math.cos(x),math.sin(x)) for x in angles]
        p=a+(c-a)*cross(b-a,d-b)/cross(c-a,d-b)
        k,l,m=(a+b)/2,(b+c)/2,(c+d)/2
        assert math.isclose(radius(k,l,p),radius(l,m,p))
    assert "LP" in rows[-1]["solution"]


def test_daily_archive_for_selected_goal():
    from services.daily_olympiad import archive_example, topic_stats

    ctx = dict(status="applied", slug="rosatom", grade=10, reviewed_tasks=353)
    stats = topic_stats("rosatom", 10)
    assert stats["n_classified"] == 280 and stats["n_reviewed"] == 353
    tasks = [{"subtopic": "G10_T07"}]
    sample = archive_example(ctx, tasks)
    assert sample and sample["image"]
    selected, = [r for r in FINAL.values() if r.get("statement_image")
                 and sample["image"].endswith("/" + r["statement_image"])]
    assert selected["text"] == sample["text"]
    assert OVERRIDES[selected["uid"]]["theme_id"] == "G10_T07"
    assert selected["status"] in {"official", "official_found"}
    options = dict(probnik.variant_codes("rosatom", 10))
    assert selected["uid"] in {r["uid"] for r in options[sample["code"]]["tasks"]}
    assert card("cd777257")["uid"] in {r["uid"] for r in options["real-rosatom-2022-finalpg9bei-g10"]["tasks"]}
    assert not archive_example(dict(ctx, status="pending"), tasks)
    assert not archive_example(ctx, [{"subtopic": "G9_T07"}])
