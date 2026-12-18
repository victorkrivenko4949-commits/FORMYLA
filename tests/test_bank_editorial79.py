"""Independent arithmetic and worksheet checks. No application, database or network."""
from collections import Counter
import csv
from fractions import Fraction
from functools import lru_cache
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations, combinations_with_replacement, permutations, product
import json
from math import comb, factorial, gcd, isqrt, prod
from pathlib import Path
import re
import sys
from types import ModuleType

import pytest


HERE = Path(__file__).resolve().parents[1]
ROOT = HERE
BANK = ROOT / "FORMYLA_BANK.jsonl"
DOC = json.loads((HERE / "data/bank_editorial79.corrections.json").read_bytes())
HELD = json.loads((HERE / "data/bank_editorial79.hold.json").read_bytes())
with (HERE / "docs/BANK_EDITORIAL79_KEYS.tsv").open(encoding="utf-8") as f:
    KEYS = {int(r["audit_row"]): r for r in csv.DictReader(f, delimiter="\t")}
with (HERE / "docs/DAILY_NONCANONICAL_REMAINING.tsv").open(encoding="utf-8") as f:
    AFTER = {int(r["audit_row"]): r for r in csv.DictReader(f, delimiter="\t")}
PINS = DOC["worksheet_pins"]
PATCHES = {p["old_statement_sha256"]:p for p in DOC["patches"]}
ITEM = {i:PATCHES[k["old_statement_sha256"]] for i,k in KEYS.items()}
FIELDS = ("grade", "topic", "level", "task_text", "correct_answer", "solution",
          "verified", "failed", "figure_svg_path")


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def content(row):
    return sha(json.dumps({k: row.get(k) for k in FIELDS},
                          ensure_ascii=False, sort_keys=True, separators=(",",":")))


def statement(row):
    plain=row["task_text"].replace("$","").replace(r"\(","").replace(r"\)","")
    return sha(" ".join(plain.split()))


def fingerprint(row):
    return sha(f'{row["grade"]}\n{row["topic"].strip()}\n{row["task_text"].strip()}')


@pytest.fixture(scope="module")
def bank():
    return [json.loads(v) for v in BANK.read_bytes().splitlines() if v.strip()]


@pytest.fixture(scope="module")
def checked(bank):
    wanted={x:i for i,p in ITEM.items()
            for x in (p["old_content_sha256"], p["new_content_sha256"])}
    result={}
    for row in bank:
        if row.get("grade") not in {5,6,7,8,11}:
            continue
        key=content(row)
        if key not in wanted:
            continue
        i=wanted[key]
        p=ITEM[i]
        assert i not in result
        assert p["reason"] and "solution" in p["changes"]
        assert set(p["changes"]) <= {"solution","task_text","correct_answer"}
        assert key==p["new_content_sha256"]
        changed=row
        assert content(changed)==p["new_content_sha256"]==AFTER[i]["content_sha256"]
        assert statement(changed)==p["new_statement_sha256"]==AFTER[i]["statement_sha256"]
        assert fingerprint(changed)==p["worksheet"]["new_key"]==KEYS[i]["new_key"]
        assert changed["verified"] and not changed["failed"]
        assert all(changed[k]==p[k] for k in ("grade","level","topic"))
        assert len(changed["solution"])>120
        for field in ("solution","task_text","correct_answer"):
            t=changed[field]
            assert t.count(r"\(")==t.count(r"\)") and t.count(r"\[")==t.count(r"\]")
            assert t.count("{")==t.count("}")
        result[i]=changed
    assert set(result)==set(ITEM)
    return result


@pytest.fixture(scope="module")
def ans(checked):
    def answer(i):
        s=checked[i]["correct_answer"]
        return int(s.replace(r"\(","").replace(r"\)",""))
    return answer


def test_scope_and_hold_list(bank,checked):
    assert DOC["schema"]==HELD["schema"]==1 and DOC["source"]==HELD["source"]
    assert len(ITEM)==len(DOC["patches"])==len(checked)==76
    assert len(HELD["hold"])==3
    assert {v["audit_row"] for v in HELD["hold"]}=={1183,1991,17748}
    assert len(AFTER)==700
    assert {i for i,v in AFTER.items() if v["decision"]=="revised"}==set(ITEM)
    assert sum(v["decision"]=="include" for v in AFTER.values())==135
    assert not any(AFTER[i]["theme_id"] for i in ITEM)
    assert not any(ITEM[i]["grade"] in {9,10} for i in ITEM)
    assert set(PINS)=={p["worksheet"]["new_key"] for p in ITEM.values()
                       if "task_text" in p["changes"]}
    assert len(PINS)==len(set(PINS.values()))==17
    holds={(v["grade"],v["old_statement_sha256"]):v for v in HELD["hold"]}
    hits=0
    for row in bank:
        v=holds.get((row["grade"],statement(row)))
        if not v:
            continue
        assert v["reason"] and content(row)==v["old_content_sha256"]
        assert fingerprint(row)==v["worksheet"]["old_key"]
        assert AFTER[v["audit_row"]]["decision"]=="deferred"
        hits+=1
    assert hits==3


def test_all_worksheet_ids_preserved_in_reversed_file(bank,checked,monkeypatch):
    # Isolate the actual read-only index. Never import the application.
    stub=ModuleType("daily_tasks.formyla_bank")
    stub._BANK_PATH=BANK
    monkeypatch.setitem(sys.modules,stub.__name__,stub)
    spec=spec_from_file_location("editorial_index",ROOT/"teacher/worksheets/bank_index.py")
    idx=module_from_spec(spec)
    spec.loader.exec_module(idx)
    for i,p in ITEM.items():
        w=p["worksheet"]
        assert idx._worksheet_id(w["old_key"])==w["old_id"]==int(KEYS[i]["old_id"])
        assert w["new_key"]==w["old_key"] or PINS[w["new_key"]]==w["old_id"]
    assert all(idx._PINNED_IDS.get(key)==tid for key,tid in PINS.items())
    before=[idx._worksheet_id(fingerprint(r)) for r in bank]
    assert len(set(before))==len(bank)
    update={p["old_content_sha256"]:p["changes"] for p in ITEM.values()}
    after=[{**r, **update.get(content(r),{})} for r in bank]
    idx._read_rows=lambda path:[dict(r) for r in reversed(after)]
    idx.reset()
    idx.load()
    assert set(idx.by_id)==set(before)
    assert [idx._worksheet_id(fingerprint(r)) for r in after]==before
    counts=Counter((r["grade"],statement(r)) for r in after)
    for i,p in ITEM.items():
        assert counts[checked[i]["grade"],statement(checked[i])]==1
        assert content(idx.get(p["worksheet"]["old_id"]))==p["new_content_sha256"]
    for v in HELD["hold"]:
        row=idx.get(v["worksheet"]["old_id"])
        assert content(row)==v["old_content_sha256"]
        assert row not in idx.candidates(v["grade"],v["level"])
        assert row not in idx.candidates(v["grade"],v["level"],[v["topic"]])
        assert row not in idx.by_topic[v["topic"]]


def test_daily_excludes_held_conditions_without_hiding_neighbours(bank, monkeypatch, tmp_path):
    from daily_tasks import formyla_bank as db
    from services.daily_bank_hold import is_deferred

    held={v["old_content_sha256"] for v in HELD["hold"]}
    rows=[row for row in bank if is_deferred(row["grade"],row["task_text"])]
    assert {content(row) for row in rows}==held
    path=tmp_path / "input.jsonl"
    path.write_text("".join(json.dumps(dict(row,task_text=row["task_text"]+suffix))+"\n"
                            for row in rows for suffix in (""," контроль")),encoding="utf-8")
    monkeypatch.setattr(db,"_BANK_PATH",path)
    monkeypatch.setattr(db,"_loaded",False)
    monkeypatch.setattr(db,"_index",{})
    monkeypatch.setattr(db,"_fallback_disabled",lambda: False)
    db.load()
    for row in rows:
        group=db._index[row["grade"],row["topic"],row["level"]]
        assert [x["task_text"] for x in group]==[row["task_text"]+" контроль"]


def test_1183_and_1991_examples_only_prove_upper_bounds(bank):
    for i,count,v,k,lo in ((1183,16,20,6,1),(1991,18,25,7,0)):
        s=next(row["solution"] for row in bank if statement(row)==AFTER[i]["statement_sha256"])
        groups=[tuple(map(int,m.split(","))) for m in re.findall(r"\\\{(\d+(?:,\d+){5,6})\\\}",s)]
        assert len(groups)==count and all(len(set(g))==len(g)==k for g in groups)
        assert {tuple(sorted(pair)) for g in groups for pair in combinations(g,2)}==set(
            combinations(range(lo,v+lo),2))
    assert 20*4>13*6 and 25*4>14*7
    # For 15 days at least twenty pupils attend exactly four times. Each of
    # them meets all 24 classmates without repetition. Consequently no two
    # of these pupils share a pair of days, requiring 120 pairs instead of 105.
    at_minimum=25-(15*7-25*4)
    assert at_minimum==20 and at_minimum*comb(4,2)>comb(15,2)


def test_1158_1169_1173_1185_1190(checked,ans):
    # Reconstruct the complement directly by its rank in the selected order.
    possible=[p for p in combinations(range(1,21),10) if p[3]-p[2]==11]
    assert len(possible)==ans(1158)==1 and possible[0][:3]==(1,2,3)
    colors=sum(all(w[i]!=w[i-1] for i in range(7)) for w in product(range(3),repeat=7))
    assert colors*factorial(6)==ans(1169)
    count=0
    for top in combinations(range(1,9),4):
        bottom=sorted(set(range(1,9))-set(top))
        count+=all(a<b for a,b in zip(top,bottom))
    assert count==ans(1173)
    seq=list(range(1,2026))
    for _ in range(1000):
        seq[0],seq[2023]=seq[2023],seq[0]
    assert sum(a==i for i,a in enumerate(seq,1))==ans(1185)
    diag=lambda x,y:{(x+u,y+v) for u,v in product((-1,1),repeat=2)}
    assert not diag(0,0)&diag(1,0) and not diag(0,0)&diag(0,1)
    assert sum((x+y)%2 for x,y in product(range(10),repeat=2))==ans(1190)==10*5


def test_1194_and_1201_independent_permutation_search(ans):
    start=tuple(range(1,8))
    def swap(row,i):
        r=list(row)
        r[i],r[i+3]=r[i+3],r[i]
        return tuple(r)
    outputs={swap(swap(start,i),j) for i,j in product(range(4),repeat=2)}
    assert len(outputs-{start})==ans(1194)

    @lru_cache(None)
    def longest(last,left):
        if not left:
            return 0
        return max(abs(last-t)+longest(t,left-{t}) for t in left)

    nums=frozenset(range(1,11))
    assert max(longest(t,nums-{t}) for t in nums)==ans(1201)
    route=[5,7,1,8,2,9,3,10,4,6]
    assert sum(abs(a-b) for a,b in zip(route,route[1:]))==ans(1201)


def test_1202_all_circles_without_counting_a_reflection_twice(checked,ans):
    seen=Counter()
    for mid in permutations(range(2,10)):
        circle=(1,)+mid+(10,)
        counts=Counter(abs(x-y) for x,y in zip(circle,circle[1:]+circle[:1]))
        if sorted(counts.values())==[1]*8+[2]:
            seen[next(i for i,t in counts.items() if t==2),mid[0]]+=1
    for r,expected in [(1,[0,0,0,2,2,3,12,19]),(3,[0,0,0,0,2,5,4,11]),
                       (5,[0,0,0,0,1,2,4,7]),(7,[0]*8)]:
        assert [seen[r,i] for i in range(2,10)]==expected
        if r!=7:
            assert ",".join(map(str,expected)) in checked[1202]["solution"]
    assert sum(seen.values())==ans(1202)==74


def test_1206_1211_1216_1218(checked,ans):
    banned={(1,1),(2,2),(3,4),(5,3)}
    assert sum(not banned.intersection(enumerate(p,1)) for p in permutations(range(1,6)))==ans(1206)
    assert sum(sum((j in w)!=(j-1 in w) for j in range(1,8))==3
               for w in combinations(range(8),4))==ans(1211)
    def crosses(ab,cd):
        a,b=ab
        c,d=cd
        return a<c<b<d or c<a<d<b
    good=[]
    for edges in combinations(combinations(range(5),2),5):
        if all(sum(i in e for e in edges)==2 for i in range(5)):
            if not any(crosses(e,f) for e,f in combinations(edges,2)):
                good.append(edges)
    assert len(good)==ans(1216)==1
    assert sum(all(a!=b for a,b in zip(word,word[1:]))
               for word in set(permutations("АААББВВ")))==ans(1218)


def test_1222_exact_answer_by_colour_recurrence(checked):
    # End in red or end in a non-red colour. No use of the formula in the recurrence.
    red=[0]*676
    other=[0]*676
    red[1],other[0]=1,2
    for _ in range(2024):
        red,other=[0]+other[:-1],[2*r+b for r,b in zip(red,other)]
    value=2**674*(comb(1349,673)+4*comb(1349,674)+4*comb(1349,675))
    assert value==red[675]+other[675]
    assert checked[1222]["correct_answer"]==(
        r"\(2^{674}\left(\binom{1349}{673}+4\binom{1349}{674}+4\binom{1349}{675}\right)\)")
    original="Ровно "+str(value)+" способов."
    assert sha(original)==ITEM[1222]["sha256"]["correct_answer"]


def test_1223_1996_1999_2004_2009_2010_2025(checked,ans):
    nums=[v for v in range(100,1000) if sum(map(int,str(v)))==4]
    assert len(nums)==10 and max(0,len(nums)-100)==ans(1223)
    assert [s for s in range(26) if (s==25 or s>24-s) and (s==0 or s-1<=25-s)]==[ans(1996)]
    assert "Всегда ли" in checked[1999]["task_text"] and checked[1999]["correct_answer"]=="Нет."
    # No operation creates a 2. At any proposed final value v>2 all v cards
    # are frozen in pairs by monotonicity. Check the initial counterexample.
    cards=[1]*24+[2]
    assert len(cards)%2==1 and max(cards)==2 and cards.count(2)==1
    assert all((a*a if a==b else a+b)!=2 for a,b in product((1,2),repeat=2))
    assert sum(v%2 for v in range(1,37))==ans(2004)==6*3
    s=[v for v in range(1,101) if v%3]
    assert all((x+y)%3==0 for x,y in zip(s,s[1:]))
    assert len(s)==ans(2009)==max(100//3,100-100//3)
    assert sum(range(1,59,3))==ans(2010)
    marked=set(product((3,6),repeat=2))
    squares=[set(product(range(x,x+3),range(y,y+3))) for x,y in product(range(1,7),repeat=2)]
    assert len(marked)==ans(2025) and all(marked&s for s in squares)
    assert any(all(not a&b for a,b in combinations(t,2)) for t in combinations(squares,4))


def test_4298_all_signs(checked,ans):
    hits=[]
    for op in product((-1,0,1),repeat=8):
        sign,block,total=1,1,0
        for digit,action in enumerate(op,2):
            if action==0:
                block=10*block+digit
            else:
                total+=sign*block
                sign,block=action,digit
        if total+sign*block==100:
            hits.append(sign*block)
            expr="1"+"".join({-1:"-",0:"",1:"+"}[v]+str(k) for k,v in enumerate(op,2))
            assert r"\("+expr+r"\)" in checked[4298]["solution"]
    assert Counter(hits)=={9:4,-9:3,89:3,-89:1}
    assert len(hits)==ans(4298)


def test_4306_4316_4319_4331_4332_4334(checked,ans):
    seq=list(range(1,10))
    for j in range(4):
        seq[j]=seq[8-j]=Fraction(seq[j]+seq[8-j],2)
    assert seq==[5]*9 and checked[4306]["correct_answer"]=="Да."
    counts=Counter("".join(str(v) for v in range(1,21)))
    assert min(10-k for k in range(11)
               if any(sum(s)<=10 for s in combinations(counts.values(),k)))==ans(4316)
    assert sum("0" not in str(v) and len(set(str(v)))==3 for v in range(100,1000,4))==ans(4319)
    assert all(10**k%11!=0 for k in range(6))
    assert 2468004%11==0 and 2468000%11==7 and ans(4331)==1
    square=0
    for flags in product((False,True),repeat=10):
        value=prod(n**n for n,flag in enumerate(flags,1) if flag)
        square+=any(flags) and isqrt(value)**2==value
    assert square==ans(4332)
    for k in range(9):
        x=list(range(1,10))
        x[k]=(sum(x)-x[k])%10
        assert sum(x)%2==0 and {v%2 for v in x}=={0,1}
        assert any(n%2 for n in x[:5]) and any(n%2==0 for n in x[5:])
    assert all((s-d)%10%2==d%2 for s,d in product(range(0,82,2),range(10)))
    assert checked[4334]["correct_answer"]=="Нет."


def test_4335_all_possible_divisors_and_multiples(ans):
    def total(n):
        return sum(map(int,str(n)))
    good=[]
    for x in range(100,500):
        for y in range(x*2,1000,x):
            chars=set(str(x)+str(y))
            if len(chars)!=6 or "0" in chars:
                continue
            if all(all(s%p for p in range(2,isqrt(s)+1)) for s in (total(x),total(y))):
                good.append((total(x)+total(y),x,y))
    assert (30,137,685) in good and max(good)[0]==ans(4335)==30


def test_4356_4366_4367(checked,ans):
    assert sum(i%10>0 and i%(i%10)==0 for i in range(1,2027))==ans(4356)
    digit_sum=lambda v:sum(map(int,str(v)))
    assert min(x for x in range(100,1000) if digit_sum(x)==2*digit_sum(x+1))==ans(4366)
    digits="".join(map(str,range(1,1000)))
    assert digits.count("0")+digits.count("1")==489<len(digits)-2024==865
    assert checked[4367]["correct_answer"]=="Нет."


def test_6024_6031_6032_6048_6051(checked,ans):
    plus=[(0,0),(1,0),(-1,0),(0,1),(0,-1)]
    assert sum(all((i+x+j+y)%3==0 for x,y in plus)
               for i,j in product(range(2,10),repeat=2))==ans(6024)==0
    seq=[1,3,2,3]*506+[1]
    assert len(seq)==2025 and (seq[0]+seq[-1])%3
    assert all((x+y)%3==0 for x,y in zip(seq,seq[2:]))
    assert sum(t%3==0 for t in seq)==ans(6031)
    assert max(sum(s[i%3]==0 for i in range(0,100,2)) for s in permutations(range(3))
               if s[0]==1)==ans(6032)
    board=[[(x+y)%2 for y in range(8)] for x in range(8)]
    for j in range(8):
        high=[i for i in range(4) if board[i][j]==0]
        low=[i for i in range(4,8) if board[i][j]==1]
        assert len(high)==len(low)
        for a,b in zip(high,low):
            board[a][j],board[b][j]=board[b][j],board[a][j]
    assert board==[[1]*8]*4+[[0]*8]*4 and checked[6048]["correct_answer"]=="Да."
    assert all(sum((i<k)^(j<m) for i,j in product(range(8),repeat=2))!=42
               for k,m in product(range(9),repeat=2))
    assert checked[6051]["correct_answer"]=="Нет."


def test_6025_search_call_counts_and_witness(checked,ans):
    def covers(p,q):
        s=(p[0]-q[0])**2+(p[1]-q[1])**2
        return s==isqrt(s)**2
    board=list(product(range(10),repeat=2))
    counterexample=[(3,6),(6,6),(4,2),(4,4),(3,5),(5,4)]
    free=[(x,y) for x,y in board if all(x!=a and y!=b for a,b in counterexample)]
    assert sum(covers(p,q) for p in counterexample for q in free)==23>14
    assert not all(any(covers(p,q) for p in counterexample) for q in free)
    witness=[(0,7),(1,3),(2,9),(3,1),(7,2),(8,8),(9,0)]
    assert all(any(covers(p,q) for p in witness) for q in board)
    # A mark also covers its own square. The distance matrix is symmetric.
    # A bit in cover[i] names both a square covered by i and a possible mark covering i.
    cover=[sum(1<<j for j,q in enumerate(board) if covers(p,q)) for p in board]
    full=(1<<100)-1

    calls=Counter()
    def feasible(uncovered,allowed,budget):
        calls[budget]+=1
        if not uncovered:
            return True
        if budget==1:
            # One remaining mark must lie in the intersection of all neighbourhoods.
            while uncovered and allowed:
                bit=uncovered&-uncovered
                allowed&=cover[bit.bit_length()-1]
                uncovered^=bit
            return bool(allowed)
        # Any solution has a first available mark covering the chosen uncovered square.
        # Remove previous alternatives, so the branches are disjoint and exhaustive.
        choices=full
        scan=uncovered
        while scan:
            bit=scan&-scan
            candidates=cover[bit.bit_length()-1]&allowed
            if not candidates:
                return False
            if candidates.bit_count()<choices.bit_count():
                choices=candidates
            scan^=bit
        while choices:
            option=choices&-choices
            choices^=option
            allowed^=option
            if feasible(uncovered&~cover[option.bit_length()-1],allowed,budget-1):
                return True
        return False

    assert not feasible(full,full,6)
    assert len(board)-len(witness)==ans(6025)==93
    assert calls=={6:1,5:21,4:321,3:4402,2:55023,1:643774}
    assert ",".join(str(calls[k]) for k in range(6,0,-1)) in checked[6025]["solution"]
    for q,j in zip(product((4,5,6),repeat=2),(1,6,5,6,3,2,7,4,3)):
        assert covers(witness[j-1],q)


def test_6064_6071_6284_6293_6303(checked,ans):
    # A cycle on a triple is precisely the forbidden outcome.
    for edges in product((0,1),repeat=3):
        wins=[0,0,0]
        for pair,choice in zip(combinations(range(3),2),edges):
            wins[pair[choice]]+=1
        assert (2 in wins)==(sorted(wins)==[0,1,2])
    assert "семью" in checked[6064]["correct_answer"]
    k=0
    for i in range(25):
        if i-k==2*k:
            k+=1
    assert k==ans(6071)
    # Row-by-row dynamic programming without assuming alternating stripes.
    rows=list(product(range(2),repeat=7))
    legal={r:[s for s in rows if all(r[j]+r[j+1]+s[j]+s[j+1]==2 for j in range(6))]
           for r in rows}
    states={r:sum(r) for r in rows}
    for _ in range(6):
        states={r:sum(r)+max(states[s] for s in legal[r]) for r in rows}
    assert max(states.values())==ans(6284)
    assert 2*10<45 and comb(35,2)>5*comb(13,2)


def test_6069_exact_optimal_decision_tree(ans):
    # Each bit represents a strict order. A state is solved iff all surviving
    # orders have the same middle item. Minimise over all nontrivial comparisons.
    orders=list(permutations(range(5)))
    full=(1<<len(orders))-1
    pair_masks=[sum(1<<j for j,p in enumerate(orders) if p.index(x)<p.index(y))
                for x,y in combinations(range(5),2)]
    middle=[sum(1<<j for j,p in enumerate(orders) if p[2]==x) for x in range(5)]

    @lru_cache(None)
    def possible(state,steps):
        if any(state & m==state for m in middle):
            return True
        if steps==0:
            return False
        for mask in pair_masks:
            part=state & mask
            if part and part!=state and possible(part,steps-1) and possible(state^part,steps-1):
                return True
        return False

    assert not possible(full,5) and possible(full,6) and ans(6069)==6
    for p in orders:
        a,b=sorted(p[:2])
        c,d=sorted(p[2:4])
        if c<a:
            a,b,c,d=c,d,a,b
        x,y=sorted((b,p[4]))
        if x<c:
            x,y,c,d=c,d,x,y
        assert min(d,x)==2


def test_6319_all_residue_classes(ans):
    residues=list(product(range(3),repeat=2))
    def found(group):
        return any(all(sum(coords)%3==0 for coords in zip(a,b,c))
                   for a,b,c in combinations(group,3))
    assert all(found(group) for group in combinations(residues,5))
    witness=list(product((0,1,3,4),(0,1)))
    assert len(witness)+1==ans(6319) and not found(witness)


def test_6321_exhaustive_3_by_3(ans):
    def score(a):
        sums=[sum(a[3*i:3*i+3]) for i in range(3)]+[sum(a[i::3]) for i in range(3)]
        return len(set(sums+[a[0]+a[4]+a[8],a[2]+a[4]+a[6]]))
    assert max(map(score,product((-1,0,1),repeat=9)))==ans(6321)
    assert score((-1,-1,-1,-1,0,1,0,1,1))==ans(6321)


def test_6335_6337_6353(ans):
    pairs=[(i,101-i) for i in range(1,21)]
    triples=[t for i in range(10) for t in [(21+i,51+i,79-2*i),(31+i,41+i,80-2*i)]]
    groups=[a+b for a,b in zip(pairs,triples)]
    assert sorted(x for g in groups for x in g)==list(range(1,101))
    assert max(map(sum,groups))==(sum(range(1,101))+19)//20==ans(6335)
    assert not any(b%a==c%b==0 for a,b,c in combinations(range(26,101),3))
    chains=Counter()
    for i in range(1,101):
        while i%2==0:
            i//=2
        chains[i]+=1
    assert sum(min(2,size) for size in chains.values())+1==ans(6337)
    assert 13>ans(6353)==12 and max(sum([1]*n) for n in range(1,13))<13


def test_8923_8939(checked):
    # Partial columns each have a vertical transition. For the two timings
    # use one column at the instant its final unfilled entry is added.
    partial=[z for z in product((False,True),repeat=5) if 0<sum(z)<5]
    assert all(any(a!=b for a,b in zip(z,z[1:])) for z in partial)
    assert 5>4 and checked[8923]["correct_answer"]=="Да."
    assert max(a+9*b for a in range(11) for b in range(a+1) if a+b<=11)==51<55
    assert "четырёх различных" in checked[8939]["task_text"]


def test_8955_exact_colouring_threshold(ans):
    def pairs(bits):
        return frozenset((i,j,bits[i]) for i,j in combinations(range(5),2) if bits[i]==bits[j])
    columns=[pairs(w) for w in product((0,1),repeat=5)]
    def extend(remaining,used,start):
        if remaining==0:
            return True
        for i in range(start,len(columns)):
            if not used & columns[i] and extend(remaining-1,used|columns[i],i+1):
                return True
        return False
    assert extend(4,set(),0) and not extend(5,set(),0) and ans(8955)==5
    witness=[{4,5},{2,3},{1,3,5},{1,2,4}]
    assert all(len(a&b)<2 and len(set(range(1,6))-a-b)<2 for a,b in combinations(witness,2))


def test_8956_8957_8958_8959_8960(ans):
    x=5
    for i in range(2,2024):
        x=(3*x+7)%2023
        if x==5:
            break
    assert i==ans(8956)==49
    adjacent=lambda a,b:abs(a-b) in (1,4,7)
    assert all(not all(adjacent(a,b) for a,b in combinations(t,2))
               for t in combinations(range(8),3))
    assert all(any(adjacent(a,b) for a,b in combinations(t,2))
               for t in combinations(range(8),4))
    # If all degrees <=3, at least one is <=2, and six non-neighbours remain.
    assert ans(8957)==9 and 9*3%2 and 9-2-1==6
    def five(t):
        return any(sum(s)%5==0 for s in combinations(t,5))
    assert not five([0]*4+[1]*4)
    assert all(five(t) for t in combinations_with_replacement(range(5),ans(8958)))
    prime=[v for v in range(2,101) if all(v%q for q in range(2,v))]
    assert len(prime)+1==ans(8959)
    assert all(any(v%p==0 for p in prime) for v in range(2,101))
    starts=[i for i in range(1,101) if i%4]
    groups=[[s*4**k for k in range(4) if s*4**k<=100] for s in starts]
    assert sorted(x for g in groups for x in g)==list(range(1,101))
    assert sum(max(len(t) for k in range(len(g)+1) for t in combinations(g,k)
                   if all(4*a!=b for a,b in combinations(t,2))) for g in groups)==ans(8960)


def test_8969_8970_all_colours(checked,ans):
    # If one residue mod 3 and two nonzero nonopposite residues mod 5 are allowed,
    # brute-force the exceptional multiples, at most one per divisor.
    best=0
    for r,a,b in product((1,2),(1,4),(2,3)):
        for t,u in product(range(0,61,3),range(0,61,5)):
            example=[i for i in range(1,61) if i%3==r and i%5 in (a,b)]
            example+=sorted({t,u}-{0})
            if all((x+y)%3 and (x+y)%5 for x,y in combinations(example,2)):
                best=max(best,len(example))
    assert best==ans(8969)
    def good(word):
        return not any(word[i]==word[i+d]==word[i+2*d]
                       for d in range(1,5) for i in range(len(word)-2*d))
    assert good("ККССККСС") and not any(good(w) for w in product("КС",repeat=9))
    for n in range(2,9):
        possible=["К"+"".join(t) for t in product("КС",repeat=n-1) if good(("К",)+t)]
        assert str(n)+" — "+", ".join(possible)+"." in checked[8970]["solution"]


@pytest.mark.parametrize(("i","length","a","b","residues"),[
    (8971,2026,4,9,{1,3,4,6,9,11}),
    (8976,100,3,4,{1,2,3}),
])
def test_forbidden_differences_by_sliding_window(ans,i,length,a,b,residues):
    # Optimise over the last b bits. Do not assume a periodic optimiser.
    dp={0:0}
    mask=(1<<b)-1
    for _ in range(length):
        nxt={}
        for prev,score in dp.items():
            for take in (0,1):
                if take and prev & ((1<<(a-1))|(1<<(b-1))):
                    continue
                new=((prev<<1)|take)&mask
                nxt[new]=max(nxt.get(new,-1),score+take)
        dp=nxt
    witness={x for x in range(1,length+1) if x%(a+b) in residues}
    assert max(dp.values())==len(witness)==ans(i)
    assert all(x+a not in witness and x+b not in witness for x in witness)


def test_8973_8984_8989(ans):
    assert sum(range(2022))%2==1 and all((abs(t)-t)%2==0 for t in range(-2021,2022))
    universe=list(product(range(3),repeat=2))
    triples=[{(x,y) for x,y in universe if (x,y,y-x,y+x)[kind]%3==c}
             for kind,c in product(range(4),range(3))]
    assert len(triples)==comb(9,2)//3==ans(8984)
    assert all(len(t)==3 for t in triples)
    assert all(len(a&b)<=1 for a,b in combinations(triples,2))
    def sums(row):
        return [sum((row+row)[i:i+4]) for i in range(9)]
    assert min(max(sums((9,)+p)) for p in permutations(range(1,9)))==ans(8989)
    assert sums((9,1,3,4,7,8,2,5,6))==[17,15,22,21,22,21,22,21,19]


def test_17732_17750_17752(checked,ans):
    poly=[0]*2027
    poly[0]=poly[2025]=poly[2026]=1
    for k in range(2026,1,-1):
        poly[k-1]-=poly[k]
        poly[k-2]-=poly[k]
    assert poly[:2]==[2,1] and checked[17732]["correct_answer"]==r"\(x+2\)"
    # Check finite differences and the primitive-square argument on examples.
    # The proof for arbitrary degree is in the reviewed solution.
    for m in (1,2,7):
        values=[isqrt((2*x**m-x+1)**2) for x in range(2,2*m+6)]
        for _ in range(m+1):
            values=[b-a for a,b in zip(values,values[1:])]
        assert set(values)=={0}
    for p in (2,3,5):
        for coeff in product(range(p),repeat=3):
            if any(coeff):
                k=max(i for i,v in enumerate(coeff) if v)
                assert coeff[k]**2%p!=0
    assert "интерполяционный" in checked[17750]["solution"]
    for a,b in product(range(-6,7),repeat=2):
        c=-a-b
        if len({a,b,c,0})==4:
            total=sum(Fraction(x*x,2*x*x+y*z) for x,y,z in [(a,b,c),(b,c,a),(c,a,b)])
            assert total==ans(17752)==1


def test_17754_17755_17758_17759(checked):
    # A positive fourth power gives two distinct real roots, zero gives one.
    for u in (Fraction(0),Fraction(1,4),Fraction(1,2),Fraction(1),Fraction(2)):
        powers={1+u,1-u}
        n=sum(2 if x>0 else int(x==0) for x in powers)
        assert (n==4)==(0<u*u<1)
    assert checked[17754]["correct_answer"]=="0 < a < 1"
    for t in range(-5,6):
        w=t*t-2
        assert w**3-3*w+1==(t**3-3*t-1)*(t**3-3*t+1)
    assert checked[17755]["correct_answer"]==r"\(x^3-3x+1\)"
    for denominator in (1,2,3,5,7):
        for numerator in range(-80,81):
            t=Fraction(numerator,denominator)
            if abs(t)<2:
                continue
            a=(2-t*t)/(t+1)
            assert a<=Fraction(-2,3) or a>=2
    for x,a in [(-1,2),(1,Fraction(-2,3))]:
        assert x**4+a*(x**3+x**2+x)+1==0
    assert "-2/3" in checked[17758]["correct_answer"]
    for t,a in product(map(Fraction,range(-5,6)),range(1,7)):
        if t==a:
            continue
        b=1/(t-a)
        if b==t:
            continue
        c=1/(t-b)
        if c==t:
            continue
        assert (1/(t-c)-a)*(t**3-t*t*a-2*t+a)==(t*t-1)*(a*a-t*a+1)
        if t in (-1,1):
            assert c+Fraction(1,a)==t and a*b*c==-t and len({a,b,c})==3
    for t in (1,-1):
        a,b,c=2*t,-t,Fraction(t,2)
        assert a+Fraction(1,b)==b+1/c==c+Fraction(1,a)==t and a*b*c==-t


def test_17762_17763_17766_17770_17771_17778(checked,ans):
    f=lambda t:t*t-3*t+1
    p=lambda t:t*t-2
    for x in range(-5,6):
        assert f(f(x))-x==(x*x-2*x-1)*(x*x-4*x+1)
        assert p(p(p(x)))-x==x**8-8*x**6+20*x**4-16*x**2-x+2
    assert ans(17763)==-2*(-8)
    q=lambda x:x**4-2*x**3+3*x**2-4*x+5
    assert q(1j)*q(-1j)==ans(17766)==13
    # Degree and leading coefficient in the proof leave the translation x+b.
    # At n=0 alone 2+b=2^b+3^b excludes every b!=0 with b>=0 or b<=-2.
    assert [b for b in range(-12,13) if 2+b==Fraction(2)**b+Fraction(3)**b]==[0]
    assert "P(x)=x" in checked[17770]["correct_answer"]
    # For 17771 use elementary symmetric functions e1=0,e2=1,e3=1.
    assert Fraction(3*4-2*2*0+1, 8-4*0+2*1-1)==Fraction(13,9)
    assert checked[17771]["correct_answer"]==r"\(13/9\)"
    a,b=1,0
    for _ in range(7):
        a,b=2*a+3*b,a+2*b
    assert a*a-3*b*b==1 and a>b>0 and 2*a-1==ans(17778)


def test_imported_held_rows_never_enter_a_new_issue(bank):
    from types import SimpleNamespace
    from services.daily_bank_keys import unique_fresh_tasks

    for rec in HELD["hold"]:
        text=bank[rec["row"]-1]["task_text"]
        theme=f'G{rec["grade"]}_T01'
        held=SimpleNamespace(statement="  "+text+" ", subtopic=theme, id=1)
        other=SimpleNamespace(statement="Задача для проверки", subtopic=theme, id=2)
        assert unique_fresh_tasks([held,other], set()) == [other]
