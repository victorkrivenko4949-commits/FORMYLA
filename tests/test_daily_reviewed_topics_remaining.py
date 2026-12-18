"""Independent checks for the additional noncanonical sample. No app or DB."""
from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha256
from itertools import combinations, permutations, product, combinations_with_replacement
import json
from math import comb, gcd, isclose, isqrt, lcm, log, prod, sqrt
from services.daily_reviewed_topics import reviewed_theme_id
from pathlib import Path
import re
import pytest


HERE = Path(__file__).resolve().parents[1]
ROOT = HERE
TITLES = json.loads((ROOT/"data/theme_titles.json").read_bytes())
CANDIDATES = json.loads((HERE/"data/daily_reviewed_topics.json").read_bytes())
with (HERE/"docs/DAILY_NONCANONICAL_REMAINING.tsv").open(encoding="utf-8") as stream:
    AUDIT = {int(r["audit_row"]):r for r in csv.DictReader(stream,delimiter="\t")}
CURRENT_IDS = {row["statement_sha256"] for row in AUDIT.values()}
ACTIVE = {k: v for k, v in CANDIDATES["tasks"].items() if k in CURRENT_IDS}
SAMPLE = [(1154,1223),(1985,2054),(4228,4367),(5950,6089),(6284,6353),(8920,8989),(17641,17780)]


def digest(s):
    return sha256(s.encode("utf-8")).hexdigest()


def statement(row):
    s=row["task_text"].replace("$","").replace(r"\(","").replace(r"\)","")
    return digest(" ".join(s.split()))


def content(row):
    fields=("grade","topic","level","task_text","correct_answer","solution","verified","failed","figure_svg_path")
    return digest(json.dumps({f:row.get(f) for f in fields},ensure_ascii=False,sort_keys=True,separators=(",",":")))


@pytest.fixture(scope="module")
def bank():
    return [json.loads(v) for v in (ROOT/"FORMYLA_BANK.jsonl").read_bytes().splitlines() if v.strip()]


@pytest.fixture(scope="module")
def rows(bank):
    found={}
    index={(r["statement_sha256"],int(r["grade"])):i for i,r in AUDIT.items()}
    for row in reversed(bank):
        i=index.get((statement(row),row["grade"]))
        if i is not None:
            assert i not in found
            assert content(row)==AUDIT[i]["content_sha256"]
            found[i]=row
    assert set(found)==set(AUDIT)
    return found


def test_recommendations_have_exact_grade_method_and_hash(rows):
    assert set(CANDIDATES)=={"schema","tasks"} and CANDIDATES["schema"]==1
    assert {statement(rows[i]) for i,r in AUDIT.items() if r["decision"]=="include"}==set(ACTIVE)
    for i,r in rows.items():
        review=AUDIT[i]
        assert int(review["level"])==r["level"] and review["topic"]==r["topic"]
        assert review["decision"] and review["reason"].strip()
        candidate=review["candidate"]
        if candidate:
            assert candidate in TITLES and candidate.startswith(f'G{r["grade"]}_T')
        sid=statement(r)
        if review["decision"]!="include":
            assert not review["theme_id"]
            assert sid not in ACTIVE or ACTIVE[sid]["grade"]!=r["grade"]
            continue
        assert review["theme_id"]==candidate
        assert r["verified"] is True and not r["failed"]
        assert ACTIVE[sid]=={"grade":r["grade"],"level":r["level"],"topic":r["topic"],
                             "theme_id":candidate,"target_title":TITLES[candidate],
                             "method":review["reason"],"content_sha256":content(r)}



def test_all_70_grade11_warmups(rows):
    for i in range(17641,17711):
        text = rows[i]["task_text"]
        nums = list(map(int,re.findall(r"\d+",text)))
        a,b = nums[:2]
        if "сумму" in text:
            degree = 3 if "³" in text else 1
            computed = sum(k**degree for k in range(1,nums[-1]+1))
        elif text.startswith("Раскройте"):
            computed = (a+b)**2
        elif "(a + b)" in text:
            computed = (a+b)**2-(a-b)**2
        elif "(a² + b²)" in text:
            computed = a*a+b*b-(a-b)**2
        elif "Упростите" in text:
            computed = nums[-1]**a * nums[-1]**b
        else:
            assert "² − 1" in text or "^2-1" in text
            computed = a*a-1
        assert int(rows[i]["correct_answer"])==computed
        assert AUDIT[i]["decision"]=="level"


def test_grade11_identities(rows):
    # Polynomials in two variables after substituting c = -a-b.
    # Eight distinct values per variable certify every coefficient through degree 7.
    for a,b in product(range(-4,4),repeat=2):
        c = -a-b
        def s(n):
            return a**n+b**n+c**n
        assert 2*s(4)==s(2)**2
        assert 10*s(7)==7*s(2)*s(5)
        if a*b*c:
            assert s(2)*s(5)!=0
    assert (1**2+1**2+(-2)**2)==6
    assert int(rows[17711]["correct_answer"])==6**2//2==18
    assert Fraction(rows[17730]["correct_answer"].split()[0])==Fraction(1+1-128,6*(1+1-32))
    # A monic quartic with arbitrary third symmetric function t has these
    # roots with multiplicities. Trace of its companion matrix to power 4
    # has degree at most four in t, hence five values suffice.
    for t in range(5):
        c=[[0,0,0,-1],[1,0,0,t],[0,1,0,2],[0,0,1,0]]
        def times(a,b):
            return [[sum(x*y for x,y in zip(row,col)) for col in zip(*b)] for row in a]
        c2=times(c,c)
        c4=times(c2,c2)
        assert sum(c4[k][k] for k in range(4))==4
    assert rows[17767]["correct_answer"].startswith(r"\(4\)")
    # a^3 = 7a-3 implies the desired pair sum is 49 e2 -42 e1 +27.
    assert rows[17737]["correct_answer"]==r"\(-316\)"
    assert 49*(-7)-42*0+27==-316


def test_grade11_polynomial_constraints(rows):
    # Degree d forces d^2=1 in 17713 and 2d=d+1 in 17739.
    for d in range(11):
        assert (d*d==1)==(2*d==d+1)==(d==1)
    assert [a+5 for a in [-1,1] if 5*a+5==0]==[int(rows[17713]["correct_answer"])]
    # At x=1 the relation forces P(1)=0, at x=2 we know P(2)=3.
    assert 2*0-3==int(rows[17739]["correct_answer"])
    # The only real monic quadratic factors of x^4-1 are x²-1 and x²+1,
    # since i and -i have to be in the same factor.
    assert int(rows[17740]["correct_answer"])==sum(x*x for x in [0,-1,0,1])
    # More test values than the degree determine the identity.
    assert r"\left(x^{2}+x+1\right)\left(x^{6}-x^{4}+x^{3}-x+1\right)" in rows[17742]["correct_answer"]
    for x in range(-4,5):
        assert (x*x+x+1)*(x**6-x**4+x**3-x+1)==x**8+x**7+1
    # Interpolate by finite differences, independent of the product proof.
    values=[k**11-1 for k in range(11)]
    tails=[]
    while values:
        tails.append(values[-1])
        values=[b-a for a,b in zip(values,values[1:])]
    assert tails[-1] and sum(tails)==int(rows[17745]["correct_answer"])==285271753810
    # Fixed-point construction forces infinitely many roots of P(x)-x.
    orbit=[0]
    for _ in range(10):
        orbit.append(orbit[-1]**2+1)
    assert all(b>a for a,b in zip(orbit,orbit[1:]))
    assert rows[17768]["correct_answer"].startswith("P(x) = x")
    assert rows[17768]["correct_answer"].endswith("P(2026) = 2026")


def test_grade11_sums_and_cyclotomic_factors(rows):
    assert sum(Fraction(k,4*k**4+1) for k in range(1,16))==Fraction(120,481)
    assert rows[17716]["correct_answer"]==r"\(\dfrac{120}{481}\)"
    assert sum(Fraction(k**3,k**3+(2025-k)**3) for k in range(1,2025))==1012
    assert rows[17723]["correct_answer"].startswith(r"\(1012\)")
    # a + b z in Z[z]/(z²+z+1) without complex rounding.
    def power(base,n):
        a,b=1,0
        c,d=base
        for _ in range(n):
            a,b=a*c-b*d,a*d+b*c-b*d
        return a,b
    assert tuple(map(sum,zip(power((1,1),2026),power((0,-1),2026))))==(-1,0)
    assert rows[17727]["correct_answer"].startswith(r"\(-1\)")
    assert sum(comb(2026,k) for k in range(0,2027,3))*3==2**2026-1
    assert rows[17756]["correct_answer"]==r"\(\dfrac{2^{2026}-1}{3}\)"
    f,g=2**1014+2**507+1,2**1014-2**507+1
    assert min(f,g)>1 and f*g==2**2028+2**1014+1
    assert rows[17734]["correct_answer"]==r"\(\left(2^{1014}+2^{507}+1\right)\left(2^{1014}-2^{507}+1\right)\)"
    # Expand the two powers directly. Odd powers of sqrt(5) cancel.
    number=sum(2*comb(10,2*j)*5**j for j in range(6))
    assert number==123*2**10 and rows[17728]["correct_answer"]==r"\(123\)"


def test_grade11_equations_and_parameters(rows):
    # u=y/x>0, u²-u-1=0 gives the unique positive root.
    u=(1+sqrt(5))/2
    t=log(u,4/3)
    x,y=9**t,12**t
    assert isclose(y/x,u) and isclose(log(x+y,16),t)
    assert rows[17733]["correct_answer"]==r"\(\dfrac{1+\sqrt5}{2}\)"
    # Four symmetric roots in arithmetic progression are ±q,±3q,
    # whence |a|=3q², 3a+2=10q². Solve separately for either sign.
    roots=set()
    for sign in (-1,1):
        a=Fraction(6,10*sign-9)
        q2=abs(a)/3
        assert 10*q2==3*a+2 and 9*q2*q2==a*a and q2>0
        roots.add(a)
    assert roots=={Fraction(-6,19),6}
    assert rows[17757]["correct_answer"]=="a=6 или a=-6/19"
    # Direct product of differences using roots 0, (1±sqrt(5))/2.
    abc=[0,(1+sqrt(5))/2,(1-sqrt(5))/2]
    for exponent,expected in enumerate([1,3,4],1):
        assert isclose(sum(v**exponent for v in abc),expected)
    assert isclose(prod((a-b)**2 for a,b in combinations(abc,2)),int(rows[17761]["correct_answer"]))



def digits(n):
    return [int(c) for c in str(n)]


def digit_sum(n):
    return sum(digits(n))


def test_grade6_70_warmups(rows):
    for i in range(4228,4298):
        t=rows[i]["task_text"]
        numbers=list(map(int,re.findall(r"\d+",t)))
        x=numbers[0]
        if "Сколько цифр" in t:
            answer=len(str(x))
        elif "сумму цифр" in t:
            answer=digit_sum(x)
        elif "натуральных" in t:
            answer=len(range(x,numbers[1]+1))
        elif "десятков" in t:
            answer=x//10
        elif "квадрате" in t:
            answer=x*x
        elif "кубе" in t:
            answer=x*x*x
        elif "кратное" in t:
            y=numbers[1]
            answer=next(n for n in range(1,x*y+1) if n%x==n%y==0)
        else:
            assert "двузначных" in t
            answer=sum(1 for n in range(10,100) if n%x==0)
        assert answer==int(rows[i]["correct_answer"]),i


def test_grade6_signed_expressions(rows):
    # Join each pair or insert a sign. Do not evaluate text as Python.
    values=[]
    for ops in product([-1,0,1],repeat=8):
        total,term,sign=0,1,1
        for d,op in enumerate(ops,2):
            if op==0:
                term=10*term+d
            else:
                total,term,sign=total+sign*term,d,op
        values.append(total+sign*term)
    assert values.count(100)==int(rows[4298]["correct_answer"])
    assert min(n for n in values if n>0)==int(rows[4310]["correct_answer"])
    # Minimum cardinality of a subset of {2,...,100} with given sum.
    target=(sum(range(1,101))-2024)//2
    dp=[0]+[101]*target
    for v in range(2,101):
        for k in range(target,v-1,-1):
            dp[k]=min(dp[k],dp[k-v]+1)
    assert dp[target]==int(rows[4308]["correct_answer"])
    choices={1378,*range(1433,2025)}
    assert len(choices)==int(rows[4336]["correct_answer"])
    assert 2*sum(choices)==sum(range(1,2025))>2*sum(range(1433,2025))


def test_grade6_digits_and_extremes(rows):
    check=lambda i:int(rows[i]["correct_answer"])
    assert sum(100<=7*y<=999 for y in range(100,1000))==check(4299)
    assert not any((45-a+b)%11==0 for a,b in product(range(1,10),range(10)) if abs(a-b)>=2)
    assert digit_sum(623956789)%11==0 and check(4307)==2
    assert 20252025%9==0 and 2024%9 and rows[4312]["correct_answer"].startswith("Нет")
    assert all((n+sign*digit_sum(n))%9==0 for n in range(0,10000,9) for sign in (-1,1))
    assert max(Counter(digit_sum(digit_sum(n)) for n in range(1,2026)).values())==check(4314)
    triples=range(100,1000)
    assert sum(n for n in triples if n==13*int(str(n)[::2]))==check(4315)
    assert sum(len(set(str(n)))==2 for n in triples)==check(4317)
    assert sum(len(set(str(n)))==3 and "0" not in str(n) and n%4==0 for n in triples)==check(4319)
    lengths=lambda n:len("".join(str(k) for k in range(1,n+1)))
    assert lengths(check(4318))<=1000<lengths(check(4318)+1)
    choices=[int("".join(t)) for t in combinations("20242025",4) if t[0]!="0"]
    for i,d in [(4302,9),(4321,11)]:
        assert max(n for n in choices if n%d==0)==check(i)
    assert rows[4322]["correct_answer"]=="нет" and sum(range(1,101))%100
    assert all((n+n+10)%2==0 and 2*(n+5)==n+n+10 for n in range(1,91))
    assert sum(n for n in range(1000,10000) if str(n)==str(n)[::-1])==check(4326)
    assert ((10**2026-1)//9)%7==check(4329)
    assert check(4330)==max(n for n in range(1000,10000) if n%36==0 and len(set(str(n)))==4)
    # Strictly from the initial position there is no immediate success.
    assert 2468004%11==0 and all((2468000+d*10**k)%11 for k in range(6) for d in (-1,1))
    assert AUDIT[4331]["initial_decision"]=="ambiguous" and AUDIT[4331]["decision"]=="revised"


def test_grade6_advanced_digit_counts(rows):
    check=lambda i:int(rows[i]["correct_answer"])
    squares=[prod(n**n for n in range(1,11) if bits & 1<<(n-1)) for bits in range(1,2**10)]
    assert sum(isqrt(n)**2==n for n in squares)==check(4332)
    good=[]
    for a in range(123,494):
        for b in range(2*a,988,a):
            six=str(a)+str(b)
            if "0" not in six and len(set(six))==6 and {digit_sum(a),digit_sum(b)}<={7,11,13,17,19,23}:
                good.append(digit_sum(a)+digit_sum(b))
    assert max(good)==check(4335) and digit_sum(289)==19 and 289<379
    source="".join(map(str,range(1,2026)))
    result="".join(map(str,range(2,1520)))
    assert result==source[1:-2024] and sum(map(int,result))%9==0
    assert result[:3]=="234" and result[-3:]=="519"
    assert re.findall(r"\d+",rows[4338]["correct_answer"])==["234","519"]
    assert next(n for p in permutations("123456789") if not (n:=int("".join(p)))%8)==check(4341)
    witness="55"*2+"66"*167
    assert sum(map(int,witness))==2024 and int(witness)%11==0
    assert len(witness)==check(4345) and all(6*n<2024 for n in range(len(witness)))
    assert sum(prod(digits(n))%10==0 for n in range(100,1000))==check(4349)
    assert sum(len(set(str(n)))==len(str(n)) for n in range(1,2027))==check(4351)
    assert sum(n for n in range(100,1000) if str(n)[0]<str(n)[1]<str(n)[2])==check(4352)
    solutions=[3*n for n in range(100,1000) if 3*n>=1000 and str(n)[1:]==str(3*n)[1:3]
               and len(set(str(n)+str(3*n)))==5]
    assert max(solutions)==check(4353)
    assert sum(n%(n%10)==0 for n in range(1,2027) if n%10)==check(4356)
    assert max(int("".join(map(str,reversed(t)))) for t in combinations_with_replacement(range(1,10),6)
               if prod(t)==1000)==check(4360)
    addends=[int("".join(t)) for t in permutations("123456789",3)]
    assert min(a+b for a,b in combinations(addends,2)
               if sorted(str(a)+str(b)+str(a+b))==list("123456789"))==check(4364)
    assert max(n for n in range(50000,60000,1) if str(n)[::2]=="572" and n%36==0)==check(4365)


def test_grade6_coin_tree(rows):
    outcomes=set()
    for coin,direction in product(range(1,8),(-1,1)):
        def compare(left,right):
            assert len(left)==len(right)
            return direction*((coin in left)-(coin in right))
        first=compare([1,2],[3,4])
        if first==0:
            second=compare([5],[6])
            third=compare([7] if second==0 else [5],[1])
        else:
            # Mirror the branches by exchanging the two pairs if left was heavier.
            a,b,c,d=(1,2,3,4) if first<0 else (3,4,1,2)
            second=compare([a,c],[b,5])
            third=compare([b],[5]) if second>0 else None
        outcomes.add((first,second,third))
    assert 3**2<len(outcomes)==14 and int(rows[4347]["correct_answer"])==3



def test_all_70_fixed_boolean_expressions(rows):
    for i in range(5950,6020):
        match=re.fullmatch(r"Дано: A = (истина|ложь), B = (истина|ложь)\. Вычислите значение логического выражения (.+)\.",rows[i]["task_text"])
        a,b,formula=match.groups()
        values={"A":a=="истина","B":b=="истина"}
        tokens=formula.replace("("," ( ").replace(")"," ) ").split()
        def parse():
            first=tokens.pop(0)
            if first in values:
                return values[first]
            assert first=="("
            if tokens[0]=="не":
                tokens.pop(0)
                value=not parse()
            else:
                x=parse()
                op=tokens.pop(0)
                assert op in {"и","или"}
                y=parse()
                value=x and y if op=="и" else x or y
            assert tokens.pop(0)==")"
            return value
        value=parse()
        assert not tokens
        assert rows[i]["correct_answer"]==("истина" if value else "ложь"),i
        assert AUDIT[i]["decision"]=="outside"


def test_grade7_boards_and_flips(rows):
    def ok(indices):
        return all((a-b)%2==0 for a,b in combinations(indices,2))
    possible=[sum(bits) for bits in product([0,1],repeat=8) if ok([i for i,b in enumerate(bits) if b])]
    assert max(possible)==int(rows[6020]["correct_answer"])
    witness=set(product([1,3,5],[1,3,5,7]))
    assert len(witness)==12 and ok({r for r,c in witness}) and ok({c for r,c in witness})
    # 6025: disprove the upper bound in the proposed lower-bound argument.
    marks=[(3,6),(6,6),(4,2),(4,4),(3,5),(5,4)]
    board=set(product(range(10),repeat=2))
    def integer_distance(p,q):
        d=(p[0]-q[0])**2+(p[1]-q[1])**2
        return isqrt(d)**2==d
    unused=[(a,b) for a,b in board if all(x!=a and y!=b for x,y in marks)]
    assert sum(integer_distance(p,q) for p in unused for q in marks)==23>14
    seven=[(0,7),(1,3),(2,9),(3,1),(7,2),(8,8),(9,0)]
    assert all(any(integer_distance(p,q) for q in seven) for p in board)
    # 6029: every pair of centrally symmetric cells receives opposite colors,
    # and adjacency is preserved on all 100 cells regardless of the choice.
    flip=lambda p:(9-p[0],9-p[1])
    adj=lambda p,q:abs(p[0]-q[0])+abs(p[1]-q[1])==1
    assert all(flip(p)!=p and flip(flip(p))==p for p in board)
    assert all(adj(p,q)==adj(flip(p),flip(q)) for p,q in combinations(board,2))
    assert rows[6029]["correct_answer"].startswith("Нет")
    # 6035: maximize number of marks subject to all adjacent two-row constraints.
    possible=list(product([0,1],repeat=5))
    states={row:sum(row) for row in possible}
    for _ in range(4):
        next_states={}
        for row,v in states.items():
            for new in possible:
                if all(sum(row[k:k+2])+sum(new[k:k+2])==1 for k in range(4)):
                    next_states[new]=max(v+sum(new),next_states.get(new,0))
        states=next_states
    assert max(states.values())==int(rows[6035]["correct_answer"])
    assert 42 not in {8*(r+c)-2*r*c for r,c in product(range(9),repeat=2)}
    lamps=list(product(range(3),repeat=2))
    valid=[]
    for mask in product([0,1],repeat=9):
        pressed={p for p,on in zip(lamps,mask) if on}
        if all(sum(q==p or adj(q,p) for q in pressed)%2==1 for p in lamps):
            valid.append(pressed)
    assert valid==[{(0,0),(0,2),(2,0),(2,2),(1,1)}]
    assert rows[6062]["correct_answer"].startswith(r"\(5\)")
    bits=[(7<<k) for k in range(8)]
    reachable={1023}
    for mask in bits:
        reachable|={b^mask for b in reachable}
    assert min(bin(b).count("1") for b in reachable)==1 and rows[6088]["correct_answer"].startswith(r"\(1\)")


def test_grade7_processes(rows):
    cards=list(range(1,2025))
    while len(cards)>1:
        cards=[abs(a-b) for a,b in zip(cards[::2],cards[1::2])]+(cards[-1:] if len(cards)%2 else [])
    assert cards==[0] and abs(2025-cards[0])==int(rows[6022]["correct_answer"])
    assert all(abs(a-b)<=max(a,b) for a,b in product(range(50),repeat=2))
    # Maximum subset without neighbors, computed by include/exclude recurrence.
    a,b=0,1
    for _ in range(2,2025):
        a,b=b,max(a+1,b)
    assert b==1012<2024-1000 and rows[6026]["correct_answer"]=="Петя"
    def merge(a,b):
        return a+b if (a+b)%2==0 else abs(a-b)
    values=list(range(1,101))
    while len(values)>1:
        values=[merge(x,y) for x,y in zip(values[::2],values[1::2])]+(values[-1:] if len(values)%2 else [])
    assert values==[50] and rows[6027]["correct_answer"].startswith("Да")
    assert all((1 if x==y else -1)==x*y for x,y in product([-1,1],repeat=2))
    assert (-1)**1000==1 and rows[6028]["correct_answer"].startswith("Плюс")
    # 6033: track the sum, number of multiples of three and previous parity.
    states={(0,0,-1):0}
    for pos in range(1,8):
        new={}
        for (total,k,parity),mid in states.items():
            for n in range(1,43-total):
                if n%2==parity or k+(n%3==0)>1:
                    continue
                key=total+n,k+(n%3==0),n%2
                new[key]=max(new.get(key,-1),n if pos==4 else mid)
        states=new
    assert max(v for (s,k,p),v in states.items() if s==42 and k==1)==int(rows[6033]["correct_answer"])
    assert all(((a&1)+((a+1)&1))==((2*a+1)&1) for a in range(1,2024))
    pairs=[a+(a+1) for a in range(1,2025,2)]
    assert len(pairs)==int(rows[6036]["correct_answer"]) and all(v%2 for v in pairs)
    # Odd digits can all be retained by deleting eight 8s and two 0s.
    word="".join(map(str,range(1,101)))
    edited=word.replace("8","",8).replace("0","",2)
    assert len(word)-len(edited)==10 and int(edited)%9==0 and edited[0]!="0"
    assert sum(int(d)%2 for d in word)==sum(int(d)%2 for d in edited)==int(rows[6042]["correct_answer"])
    triangles=[(i,j,k) for i,j,k in combinations(range(12),3) if j-i==k-j==i+12-k]
    assert Counter(n for tri in triangles for n in tri)==Counter(range(12))
    assert rows[6045]["correct_answer"].startswith("Нет")
    wins=[False]
    for n in range(1,2027):
        wins.append(any(not wins[n-k] for k in (1,3,4) if n>=k))
    assert all(win==(n%7 not in {0,2}) for n,win in enumerate(wins))
    assert [k for k in (1,3,4) if not wins[2026-k]]==[1,3]
    assert "взять 1" in rows[6063]["correct_answer"] and "взять 3" in rows[6063]["correct_answer"]
    good=[n for n in range(100,1000) if sum([n%6==0,digit_sum(n)==15,n//100>n%10,
                                             n%5==0,n%2==1,n%11==0])==5]
    assert good==[825] and "825" in rows[6079]["correct_answer"]



def test_grade7_sorting_and_costs(rows):
    costs=[]
    for a,b,c,d,e in permutations(range(5)):
        a,b=sorted([a,b])
        c,d=sorted([c,d])
        if b>d:
            a,b,c,d=c,d,a,b
        def put(arr,x,hi):
            lo=k=0
            while lo<hi:
                k+=1
                mid=(lo+hi)//2
                if x<arr[mid]:
                    hi=mid
                else:
                    lo=mid+1
            arr.insert(lo,x)
            return k
        arr=[a,b,d]
        cost=3+put(arr,e,len(arr))+put(arr,c,arr.index(d))
        assert arr==list(range(5))
        costs.append(cost)
    assert 2**6<len(costs) and max(costs)==7 and rows[6043]["correct_answer"].startswith("7 ")
    # Minimum swaps computed by breadth-first search of 10-bit words.
    distance={"0000011111":0}
    queue=list(distance)
    for word in queue:
        for i in range(9):
            new=word[:i]+word[i:i+2][::-1]+word[i+2:]
            if new not in distance:
                queue.append(new)
                distance[new]=distance[word]+1
    assert max(distance["10"*5],distance["01"*5])==int(rows[6052]["correct_answer"])
    # Maximize the smaller of two costs using displacements to the target
    # positions of the 50 zeros. For a fixed cost difference keep the
    # greatest first cost, as all future options are identical.
    states={(0,0):0}
    for pos in range(100):
        new={}
        for (used,diff),value in states.items():
            if pos-used<50:
                new[used,diff]=max(new.get((used,diff),-1),value)
            if used<50:
                a=abs(pos-2*used)
                b=abs(pos-(2*used+1))
                key=used+1,diff+a-b
                new[key]=max(new.get(key,-1),value+a)
        states=new
    assert max(min(v,v-diff) for (k,diff),v in states.items() if k==50)==int(rows[6054]["correct_answer"])


def test_grade7_graphs_and_tournaments(rows):
    assert (7*3)%2==1 and Counter(v for edge in combinations(range(4),2) for v in edge)=={i:3 for i in range(4)}
    assert "7 городов быть не может" in rows[6039]["correct_answer"]
    # Recover all 15 football results without assuming the prescribed number of draws.
    pairs=list(combinations(range(6),2))
    def solve(left,played):
        if len(played)==15:
            if not any(left):
                yield played
            return
        i,j=pairs[len(played)]
        for a,b in [(3,0),(1,1),(0,3)]:
            if a>left[i] or b>left[j]:
                continue
            remaining=left.copy()
            remaining[i]-=a
            remaining[j]-=b
            if j<5 or remaining[i]==0:
                yield from solve(remaining,played+[(a,b)])
    [matches]=list(solve([8,7,3,12,13,0],[]))
    labels="АБВГДЕ"
    for (i,j),(a,b) in zip(pairs,matches):
        outcome="ничья" if a==b else "победа "+labels[i if a>b else j]
        assert labels[i]+"–"+labels[j]+" "+outcome in rows[6074]["correct_answer"]
    chess=[0]*6
    for i,j in pairs:
        if (i,j)==(3,5):
            chess[i]+=0.5
            chess[j]+=0.5
        else:
            chess[i]+=1
    assert len(set(chess))==6 and min(chess)>0 and max(chess)==5
    assert rows[6078]["correct_answer"]=="5 очков."
    # Enumerate feasible sorted scores by adding each new team, without
    # retaining multiple copies of a state related by relabeling.
    states={(0,)}
    for k in range(1,6):
        new=set()
        for scores in states:
            for results in product((0,1,3),repeat=k):
                previous=[s+r for s,r in zip(scores,results)]
                new_team=sum({0:3,1:1,3:0}[r] for r in results)
                new.add(tuple(sorted(previous+[new_team])))
        states=new
    assert max(v[0] for v in states if len(set(v))==6)==4
    assert (4,5,6,7,9,12) in states
    assert rows[6087]["correct_answer"].startswith("4 очка")


def validate_numbers(rows, start, end, values):
    expected={i for i in range(start,end+1) if AUDIT[i]["decision"]=="include"}
    assert set(values)==expected
    for i,answer in values.items():
        key=rows[i]["correct_answer"].strip().strip("$").replace("\\(","").replace("\\)","")
        assert key==str(answer) or (i==1189 and key==f"{answer} способа."), (i,answer,key)


def test_grade5_counting_graphs_and_routes(rows):
    from functools import lru_cache

    v={}
    v[1154]=sum("C" in w and "AB" not in w and "BA" not in w for w in
                map("".join,product("ABC",repeat=5)))
    # 60 directed edges consume at least two per reciprocal pair.
    arcs={(x,(x+d)%10) for x in range(10) for d in (-3,-2,-1,1,2,3)}
    assert len(arcs)==60 and arcs=={(y,x) for x,y in arcs}
    assert all(sum(x==i for x,y in arcs)==6 for i in range(10))
    v[1157]=len({frozenset(edge) for edge in arcs})
    v[1161]=sum(all(a!=b for a,b in zip(p,p[2:])) for p in product(range(3),repeat=10))
    v[1163]=sum(sum(t)==12 and all(2*x<=sum(t) for x in t) for t in product(range(1,11),repeat=3))
    v[1165]=len({"123456789"[:a]+"123456789"[a:b][::-1]+"123456789"[b:]
                 for a in range(9) for b in range(a+1,10)})

    def match(left):
        if not left:
            return 1
        a=min(left)
        return sum(match(left-{a,b}) for b in left-{a} if {a,b} not in ({0,1},{2,3}))
    v[1166]=match(set(range(8)))
    v[1167]=sum(a+1<b and b+1<c and any(x%4==0 for x in (a,b,c))
                for a,b,c in combinations(range(1,13),3))
    v[1170]=sum(all(sum(j in row for row in grid)==2 for j in range(4))
                for grid in product(combinations(range(4),2),repeat=4))
    v[1174]=sum(min(p.index(1),p.index(2))<p.index(3)<max(p.index(1),p.index(2))
                for p in permutations(range(1,6)))
    v[1176]=sum(all(sum(x in edge for edge in graph)==2 for x in range(6))
                for graph in combinations(combinations(range(6),2),6))
    v[1177]=sum(all(x!=y for x,y in zip(p,p[1:])) for p in set(permutations("112233")))
    v[1178]=sum(all(p[i]//2!=p[i-1]//2 for i in range(6))
                for p in ((0,)+tail for tail in permutations(range(1,6))))
    def acyclic(p):
        for x in range(len(p)):
            y=x
            for _ in p:
                y=p[y]
                if x==y:
                    return False
        return True
    v[1182]=sum(acyclic(p) for p in permutations(range(5)))

    @lru_cache(None)
    def path(last,available):
        return max((int(last%x==0 or x%last==0)+path(x,available-{x}) for x in available),default=0)
    full=frozenset(range(1,11))
    v[1184]=max(path(x,full-{x}) for x in full)
    lengths={0:0}
    for x in range(1,101):
        for s,n in list(lengths.items()):
            if x>s:
                lengths[s+x]=max(lengths.get(s+x,0),n+1)
    v[1186]=max(lengths.values())
    v[1187]=sum(digit_sum(n)%5==0 and digits(n)==sorted(set(digits(n))) for n in range(1000,10000))
    v[1189]=sum((p[1]==1 or p[-1]==1) and p[p.index(2)-1] not in {3,4}
                and p[(p.index(2)+1)%7] not in {3,4} for p in ((0,)+tail for tail in permutations(range(1,7))))
    # Signatures of three weighings distinguish all ten pairs. Two have only nine possible outcomes.
    signatures={tuple(int(a in pair)-int(b in pair) for a,b in ((1,2),(3,4),(1,3)))
                for pair in combinations(range(1,6),2)}
    assert len(signatures)==10>3**2
    v[1192]=len(next(iter(signatures)))

    @lru_cache(None)
    def digit_perms(left,erased):
        if not left:
            return int(not erased)
        return sum(digit_perms(left-{d},erased and (len(left)%2==0 or d%2==1))
                   for d in left if len(left)<10 or d!=0)
    v[1193]=digit_perms(frozenset(range(10)),True)
    matches=list(combinations(range(5),2))
    def distinct_scores(outcomes):
        wins=Counter(pair[j] for pair,j in zip(matches,outcomes))
        return len({wins[i] for i in range(5)})==5
    v[1200]=sum(distinct_scores(p) for p in product((0,1),repeat=len(matches)))

    @lru_cache(None)
    def cards(last,left):
        if not left:
            return 1
        return sum(cards(x,left-{x}) for x in left if (last+x)%3!=0)
    v[1203]=sum(cards(x,full-{x}) for x in full)
    v[1204]=sum(all((x-y)%9 not in (1,8) for x,y in combinations(t,2))
                for t in combinations(range(9),3))
    v[1205]=sum(digit_sum(n)==10 and len(set(digits(n)))==4 for n in range(1000,10000))
    def walks(last,left):
        if not left:
            return 1
        return sum(walks(x,left-{x}) for x in left
                   if abs(last//3-x//3)+abs(last%3-x%3)==1)
    v[1208]=walks(0,set(range(1,9)))
    v[1209]=sum(p.count("A")==3 and all(a!=b for a,b in zip(p,p[1:])) for p in product("ABC",repeat=7))
    def tilings(left):
        if not left:
            return 1
        x,y=min(left)
        return sum(tilings(left-t) for t in (
            {(x,y),(x+1,y)}, {(x,y),(x,y+1)}, {(x,y),(x+1,y),(x,y+1),(x+1,y+1)}
        ) if t<=left)
    v[1210]=tilings(set(product(range(2),range(8))))
    v[1213]=sum(p[0]!=1 and all(abs(x-i)<=1 for i,x in enumerate(p,1))
                for p in permutations(range(1,9)))
    v[1214]=sum("1" in str(n) and "2" not in str(n) for n in range(1,2027))

    # Enumerate triangle-free labelled graphs by independently choosing neighbours of each new vertex.
    def max_edges(n,edges):
        if n==7:
            return len(edges)
        best=len(edges)
        for mask in range(1<<n):
            if any(mask>>a&1 and mask>>b&1 for a,b in edges):
                continue
            best=max(best,max_edges(n+1,edges+[(a,n) for a in range(n) if mask>>a&1]))
        return best
    v[1217]=max_edges(0,[])
    assert v.pop(1192)==3
    assert v.pop(1205)==96 and v.pop(1208)==8  # checked but excluded as template variants
    validate_numbers(rows,1154,1223,v)


def test_excluded_grade5_counting_examples(rows):
    # The revised reflection proof counts the increasing two-row tableaux.
    values=set(range(1,9))
    valid=sum(all(a<b for a,b in zip(first,sorted(values-set(first))))
              for first in combinations(sorted(values),4))
    assert valid==14 and "70-56=14" in rows[1173]["solution"]
    assert re.findall(r"\d+",rows[1173]["correct_answer"])==["14"]
    top={1,2,5,6}
    bottom=sorted(set(range(1,9))-top)
    assert bottom[2]==7 and all(a<b for a,b in zip(sorted(top),bottom))
    turns={sum(x!=y for x,y in zip(p,p[1:])) for p in set(permutations("EEEENNNN"))}
    assert min(turns)==1 and max(turns)==7
    assert sum(all(a!=b for a,b in zip(p,p[1:])) for p in set(permutations("AAABBCC")))==38
    assert sum(all(len(run)%2==0 for run in w.split("B"))
               for w in map("".join,product("AB",repeat=10)))==89


def validate_keyed_claims(rows,start,end,values):
    # These are known editorial keys. This helper never scores user submissions.
    assert set(values)=={i for i in range(start,end+1) if AUDIT[i]["decision"]=="include"}
    for i,want in values.items():
        key=rows[i]["correct_answer"].strip()
        if isinstance(want,str):
            assert key.startswith(want), (i,key,want)
        else:
            assert int(re.search(r"-?\d+",key)[0])==want, (i,key,want)


def worst(capacity,success):
    return 1+max(sum(p) for p in product(*(range(n+1) for n in capacity)) if not success(p))


def no_pair(n,conflict):
    # Maximum independent set with forbidden pairs, caching by remaining vertex mask.
    from functools import lru_cache

    adj=[sum(1<<j for j in range(n) if i!=j and conflict(i+1,j+1)) for i in range(n)]
    @lru_cache(None)
    def opt(left):
        if not left:
            return 0
        bit=left&-left
        rem=left^bit
        incl=1+opt(rem&~adj[bit.bit_length()-1])
        return incl if rem&adj[bit.bit_length()-1]==0 else max(incl,opt(rem))
    return opt((1<<n)-1)


def forbidden_gaps(n,gaps):
    state={0:0}
    mask=(1<<max(gaps))-1
    for _ in range(n):
        nxt={}
        for history,k in state.items():
            for take in (0,1):
                if take and any(history>>(gap-1)&1 for gap in gaps):
                    continue
                new=((history<<1)|take)&mask
                nxt[new]=max(nxt.get(new,0),k+take)
        state=nxt
    return max(state.values())


def round_windows(n,width):
    # Fix 1 at the origin and ignore reflections.
    def peak(p):
        seq=p+p[:width-1]
        return max(sum(seq[i:i+width]) for i in range(n))
    return min(peak((1,)+p) for p in permutations(range(2,n+1)) if p[0]<p[-1])


def test_grade5_extremal_and_pigeonhole(rows):
    v={}
    # 50 disjoint chains bound any antichain, with 51...100 attaining the bound.
    chains={i:set() for i in range(1,101,2)}
    for n in range(1,101):
        chains[n//(n&-n)].add(n)
    assert all(all(b%a==0 for a,b in combinations(sorted(c),2)) for c in chains.values())
    assert all(b%a for a,b in combinations(range(51,101),2))
    v[1986]=len(chains)
    v[1988]=max(30-2*a-3*b-4*c for a,b,c in product(range(7),repeat=3)
                if 2*a+6*b+12*c==12)
    marked={(i,j) for i,j in product(range(8),repeat=2) if i%2==j%2==0}
    assert all(sum((i+x,j+y) in marked for x,y in product(range(2),repeat=2))==1
               for i,j in product(range(7),repeat=2))
    v[1994]=len(marked)==64//4 and len(marked)
    v[1995]=no_pair(30,lambda a,b:(a+b)%31==0 and (a%5==1)==(b%5==1))
    v[1998]=min(sum(tuple(t)+(3*m,)) for m in range(1,7)
                for t in combinations(range(m,3*m),9) if t[0]==m)
    assert sum(range(7,17))>v[1998]
    # A packing of k with disjoint multiples certifies optimality of the independent cover.
    pack=[k for k in range(26,51) if k not in (39,42,45,48)]
    assert all(lcm(a,b)>100 for a,b in combinations(pack,2))
    cover=[78,84,90,96,27,29,31,33,34,35,36,37,38,40,41,43,44,46,47,49,50]
    assert len(cover)==len(pack) and all(any(x%k==0 for x in cover) for k in range(1,51))
    v[2001]=len(pack)
    v[2006]=worst((11,9,7,5),lambda p:any(a>=6 and b>=4 and c>=2 for a,b,c in permutations(p,3)))
    v[2007]=max(n for n in range(1,2026) if 2025%n==0 and 3*n+3<=2025)
    assert (404*3+2,404+2,404+1)==(1214,406,405)
    v[2011]=1+forbidden_gaps(50,[1])
    v[2015]=worst((10,10,10),lambda p:max(p)>=7 or min(p)>=4)
    # Any draw-free triple has at least one path of length two.
    arcs=list(combinations(range(3),2))
    counts=[]
    for flips in product((False,True),repeat=3):
        wins={pair[::-1] if f else pair for pair,f in zip(arcs,flips)}
        counts.append(sum((a,b) in wins and (b,c) in wins for a,b,c in permutations(range(3))))
    assert min(counts)*comb(12,3)>21
    decisive={(1,2),(2,3),(3,4),(5,6)}
    scores={i:Fraction(11+sum((i==x)-(i==y) for x,y in decisive),2) for i in range(1,13)}
    assert sum(scores[loser] for _,loser in decisive)==21
    v[2017]="Да, утверждение верно."
    v[2026]=no_pair(30,lambda a,b:abs(a-b)==4 or a+b==30)
    assert all(abs(a-b)!=4 and a+b!=30 for a,b in combinations([3,4,5,6,11,12,13,14,20,21,22,23,28,29,30],2))
    blocks=((1,2,3),(1,4,8),(1,6,7),(2,4,5),(2,6,8),(3,4,7),(3,5,6),(5,7,8))
    assert all(len(set(a)&set(b))<=1 for a,b in combinations(blocks,2))
    # For every task there are at most floor(7/2) triples containing it.
    assert len(blocks)==8*(7//2)//3
    v[2028]=len(blocks)
    v[2029]=min(max(a,b,c,d) for a,b,c,d in product(range(26),repeat=4)
                if a+b+c+d==25 and a+2*b+5*c+10*d==100)
    # Enumerate sets of allowed residue classes; 0 and 4 can each occur only once.
    v[2031]=1+max(sum(1 if r in {0,4} else sum(x%8==r for x in range(1,61)) for r in residues)
                  for k in range(9) for residues in combinations(range(8),k)
                  if all((a+b)%8 for a,b in combinations(residues,2)))
    v[2032]=round_windows(10,3)
    always=set(range(1,18))
    for mids in combinations(range(1,18),11):
        always.intersection_update(b-a for a,b in combinations((0,)+mids+(18,),2))
    v[2033]=max(always)
    assert always==set(range(1,13))
    v[2036]=max(min(p[i]+p[i+1]+p[i+3]+p[i+4] for i in (0,1,3,4))
                for p in permutations(range(1,10)))
    # Four one-win teams have capacity four, but their six matches use six wins.
    assert comb(4,2)>4
    wins=Counter((0 if (a,b)==(0,2) else b) for a,b in combinations(range(9),2))
    assert min(wins[i] for i in range(9))==1
    v[2043]=sum(wins[i]==1 for i in range(9))
    v[2044]=forbidden_gaps(25,[4,7])
    assert all(b-a not in {4,7} for a,b in combinations([1,2,4,7,10,12,13,15,18,21,23,24],2))
    def face_peak(p):
        return max(sum(x for i,x in enumerate(p) if (i>>axis)&1==bit)
                   for axis in range(3) for bit in (0,1))
    v[2047]=min(map(face_peak,permutations(range(1,9))))
    assert face_peak((1,4,6,7,8,5,3,2))==v[2047]
    v[2048]=worst((10,10,8,8,6,6),lambda p:sum(map(min,p[::2],p[1::2]))>=3)
    validate_keyed_claims(rows,1985,2054,v)


def isosceles(t,n):
    return len({min(abs(x-y),n-abs(x-y)) for x,y in combinations(t,2)})<3


def ramsay_min(n):
    edges=list(combinations(range(n),2))
    ts=[sum(1<<edges.index(e) for e in combinations(t,2)) for t in combinations(range(n),3)]
    return min(sum((mask&t) in (0,t) for t in ts) for mask in range(1<<len(edges)))


def mono_rect_height(rows):
    # States store the used pairs of rows separately by colour.
    pairs=list(combinations(range(rows),2))
    choices=[]
    for col in product(range(2),repeat=rows):
        labels=sum(1<<(2*k+col[i]) for k,(i,j) in enumerate(pairs) if col[i]==col[j])
        assert labels
        choices.append(labels)
    states={0:0}
    for x in choices:
        for used,n in list(states.items()):
            if used&x==0:
                states[used|x]=max(states.get(used|x,0),n+1)
    return max(states.values())


def monotonic_threshold(up,down,example):
    # Indices having the same longest increasing length must occur in decreasing value order.
    # Enumerate row capacities for all up-1 possible lengths.
    cap=max(sum(t) for t in product(range(down),repeat=up-1))
    assert len(example)==len(set(example))==cap
    assert all(list(t)!=sorted(t) for t in combinations(example,up))
    assert all(list(t)!=sorted(t,reverse=True) for t in combinations(example,down))
    return cap+1


def max_ratio_free(limit,multipliers):
    unused=set(range(1,limit+1))
    total=0
    while unused:
        comp={unused.pop()}
        todo=list(comp)
        while todo:
            x=todo.pop()
            for y in list(unused):
                if any(x*m==y or y*m==x for m in multipliers):
                    unused.remove(y)
                    comp.add(y)
                    todo.append(y)
        c=sorted(comp)
        total+=no_pair(len(c),lambda i,j:any(min(c[i-1],c[j-1])*m==max(c[i-1],c[j-1]) for m in multipliers))
    return total


def min_friend_edges(n):
    # Vertex of maximum degree d in the complement has independent neighbourhood.
    # Every complement edge is incident to one of the n-d other vertices, each of degree at most d.
    maximum=max(d*(n-d) for d in range(n))
    friends={(i,j) for i,j in combinations(range(n),2) if i%2==j%2}
    assert all(any(e in friends for e in combinations(t,2)) for t in combinations(range(n),3))
    assert len(friends)==comb(n,2)-maximum
    return len(friends)


def test_grade7_pigeonhole_constructions(rows):
    v={}
    # Including the empty set, there are more subset sums than the maximum number of slots.
    assert 2**10>1+sum(range(90,100))
    for sample in (range(90,100),[1,2,4,8,16,32,64,78,87,99]):
        seen={}
        for size in range(11):
            for subset in combinations(sample,size):
                s=sum(subset)
                if s in seen:
                    a=set(subset)-seen[s]
                    b=seen[s]-set(subset)
                    assert a and b and a.isdisjoint(b) and sum(a)==sum(b)
                    break
                seen[s]=set(subset)
            else:
                continue
            break
        else:
            assert False
    v[6285]="Доказано: такие два подмножества"
    jumps=re.findall(r"\((\d),(\d)\)→\((\d),(\d)\)",rows[6286]["solution"])
    jumps=[tuple(map(int,t)) for t in jumps]
    assert len(jumps)==25 and {j[:2] for j in jumps}==set(product(range(1,6),repeat=2))
    assert all(abs(a-c)+abs(b-d)==1 and 1<=c<=5 and 1<=d<=5 for a,b,c,d in jumps)
    assert [spot for spot,num in Counter(t[2:] for t in jumps).items() if num==1]==[(5,4)]
    v[6286]="Да, может."
    states={0:0}
    for _ in range(7):
        states={row:row.bit_count()+max(n for p,n in states.items() if not row&p)
                for row in range(128) if not row&(row>>1)}
    v[6288]=max(states.values())+1
    # Every row/column pair contains 15 cells. Every mark is counted exactly 15 times.
    # The average is below 9. Use the independent maxima of rows and columns instead.
    lines=min(l for l in range(9) if 8*l>=33)
    assert 2*lines-1>=9
    v[6289]="Всегда найдётся такая клетка."
    # pi > 3 suffices. The disjoint half-unit circles would already exceed area 36.
    assert 51*Fraction(3,4)>36
    v[6295]="Да, такая окружность всегда найдётся"
    cells=list(product(range(10),repeat=2))
    adj=[(p,q) for p,q in combinations(cells,2) if sum(abs(x-y) for x,y in zip(p,q))==1]
    connected={(0,0)}
    for _ in cells:
        connected.update(q for p,q in adj if p in connected)
    assert len(connected)==100
    assert sum((p[1]<5)!=(q[1]<5) for p,q in adj)==10
    v[6305]="а) Доказательство:"
    v[6308]=forbidden_gaps(1000,[5,8])
    example={x for x in range(1,1001) if x%13 in {1,2,5,8,11,12}}
    assert len(example)==v[6308] and all(x+5 not in example and x+8 not in example for x in example)
    assert all(any(sum(x<=j<x+4 for j in girls)==2 for x in range(11))
               for girls in combinations(range(14),7))
    v[6318]="Такая группа из 4 подряд стоящих детей всегда найдётся."
    v[6320]=mono_rect_height(4)+1

    def multiplicity(t):
        return max(Counter(b-a for a,b in combinations(t,2)).values())
    assert min(map(multiplicity,combinations(range(1,14),7)))>=3
    assert multiplicity([1,2,4,8,9,12,14])==2
    v[6322]="Верна лемма: у любых 7 точек"
    triangles=[t for t in combinations(range(7),3) if isosceles(t,7)]
    assert len(triangles)==21
    assert all(any(len({c[i] for i in t})==1 for t in triangles) for c in product(range(2),repeat=7))
    v[6323]="Больший цвет содержит не менее 4 вершин."
    assert ramsay_min(5)==0
    v[6346]=ramsay_min(6)
    assert v[6346]>0
    v[6327]=6
    degrees=[sum(x!=y and x+y>=31 for y in range(1,31)) for x in range(1,31)]
    assert len(set(degrees))==29 and not {0,29}<=set(degrees)
    v[6328]=len(set(degrees))

    def has_ap(t):
        return any(a+c==2*b for a,b,c in combinations(t,3))
    assert all(map(has_ap,combinations(range(1,13),7)))
    assert not has_ap([1,2,4,5,10,11,13])
    assert any(not has_ap(t) for t in combinations(range(1,13),6))
    v[6334]="Максимальный размер 3-AP-свободного подмножества"
    v[6342]=monotonic_threshold(4,5,(4,3,2,1,8,7,6,5,12,11,10,9))
    assert not any(isosceles(t,12) for t in combinations((0,1,3,4),3))
    assert all(any(isosceles(t,12) for t in combinations(group,3)) for group in combinations(range(12),5))
    v[6344]=5
    v[6347]=max_ratio_free(100,[2,3])
    v[6351]=min_friend_edges(25)
    # Direct backtracking on colours without using any of the case splits in the solution.
    def colourable(n,colour=(0,)):
        k=len(colour)+1
        if k>n:
            return True
        forbidden={colour[a-1] for a in range(1,k) if colour[a-1]==colour[k-a-1]}
        return any(colourable(n,colour+(c,)) for c in set(range(3))-forbidden)
    assert colourable(13) and not colourable(14)
    v[6340]=14
    for i,answer in ((6320,7),(6327,6),(6328,29),(6351,144)):
        assert v.pop(i)==answer and AUDIT[i]["decision"]=="duplicate"
    validate_keyed_claims(rows,6284,6353,v)


def test_grade7_excluded_extrema(rows):
    def max_blue():
        transitions={p:[q for q in product((0,1),repeat=7)
                        if all(sum(p[i:i+2])+sum(q[i:i+2])==2 for i in range(6))]
                     for p in product((0,1),repeat=7)}
        scores={p:sum(p) for p in transitions}
        for _ in range(6):
            scores={p:sum(p)+max(scores[q] for q in choices) for p,choices in transitions.items()}
        return max(scores.values())
    assert max_blue()==int(rows[6284]["correct_answer"])==28
    assert max_ratio_free(100,[3])==76
    assert max_ratio_free(100,[3,5])==71
    assert forbidden_gaps(2026,[4,7])==922
    assert forbidden_gaps(2024,[4,7])==920
    assert max(len(set(sum(t) for t in (p[:3],p[3:6],p[6:],p[::3],p[1::3],p[2::3],p[::4],p[2:7:2])))
               for p in product((-1,0,1),repeat=9))==6
    sets=[{k for k in range(1,101) if k//(k&-k)==d} for d in range(1,101,2)]
    assert sum(min(2,len(t)) for t in sets)==75
    assert all(not (b%a==c%b==0) for a,b,c in combinations(range(26,101),3))


def test_grade8_pigeonhole_constructions(rows):
    v={}
    # If two distinct unordered pairs share a midpoint, they are disjoint.
    # Their sums of coordinates range from 2 through 20, giving at most 19 squared possibilities.
    assert comb(50,2)>19**2
    v[8929]="Да, всегда найдётся"
    cells=list(product(range(10),repeat=2))
    diameter=max(abs(a-c)+abs(b-d) for (a,b),(c,d) in combinations(cells,2))
    assert 5*diameter+1<len(cells)
    v[8931]="Два равных числа обязательно найдутся."
    # Positive integer slopes 1..4951 avoid at most 4950 forbidden directions.
    # Test the construction on collinear, repeated-x and generic samples.
    assert 4951>comb(100,2)
    for points in (cells,[(i,i) for i in range(100)],[(x,x*x) for x in range(100)]):
        for slope in range(1,4952):
            levels=sorted({y-slope*x for x,y in points})
            if len(levels)==100:
                cut=Fraction(levels[49]+levels[50],2)
                assert cut not in levels and sum(y-slope*x<cut for x,y in points)==50
                break
        else:
            assert False
    v[8932]="Существует (доказательство приведено в решении)."
    # A full 2x2 forces each adjacent 2x2 sharing its edge to be full as well.
    full={(0,0)}
    for _ in range(17):
        full|={(x+dx,y+dy) for x,y in full for dx,dy in ((1,0),(0,1))
               if x+dx<9 and y+dy<9}
    assert len(full)==81 and 25*1<49<100
    v[8933]="Всегда найдётся квадрат"
    # Without a directed 3-cycle the win relation is transitive.
    for e in product((False,True),repeat=3):
        wins={(a,b) if f else (b,a) for (a,b),f in zip(combinations(range(3),2),e)}
        if not any((a,b) in wins and (b,c) in wins and (c,a) in wins for a,b,c in permutations(range(3))):
            assert all((a,c) in wins for a,b,c in permutations(range(3)) if (a,b) in wins and (b,c) in wins)
    # Building a maximum one vertex at a time gives a winner against all remaining vertices.
    assert sum(1 for _ in combinations(range(17),2))==136
    v[8942]="Такой цикл длины 3 обязательно существует."
    # Simpler witness than averaging over all permutations: ten disjoint cyclic transversals.
    transversals=[{(x,(x+d)%10) for x in range(10)} for d in range(10)]
    assert set.union(*transversals)==set(cells)
    assert all(len({x for x,y in line})==len({y for x,y in line})==10 for line in transversals)
    v[8946]=sum(range(1,101))//len(transversals)
    # Minimum covered lines per symbol follows by checking all possible positive row counts.
    assert min(n+(2025+n-1)//n for n in range(1,2026))==90
    assert 90*2025==45*(2025*2)
    # In the sharp 45x45 block construction each of 2025 constant blocks is a different symbol.
    assert len(set(product(range(45),repeat=2)))==2025
    v[8953]="Да, такая строка или столбец всегда найдётся"
    mark=({1,2},{1,3},{1,4},{1,5},{2,3,4,5})
    assert max(len(a&b) for a,b in combinations(mark,2))==1 and sum(map(len,mark))==12
    assert min(sum(comb(x,2) for x in col) for col in product(range(6),repeat=5) if sum(col)==13)>comb(5,2)
    v[8965]=13
    # Explicit, disjoint one-bit neighbourhoods with their full union as a packing certificate.
    words=[(a,b,c,d,a^b^d,a^c^d,b^c^d) for a,b,c,d in product(range(2),repeat=4)]
    space=set(product(range(2),repeat=7))
    balls=[{v for v in space if sum(x!=y for x,y in zip(v,w))<=1} for w in words]
    assert set.union(*balls)==space and all(len(ball)==8 for ball in balls)
    assert all(a.isdisjoint(b) for a,b in combinations(balls,2))
    v[8975]=len(space)//8+1
    assert max_ratio_free(200,[2])==int(rows[8985]['correct_answer'])==133
    validate_keyed_claims(rows,8920,8989,v)


def test_excluded_grade8_repairs(rows):
    assert mono_rect_height(5)==4
    a=5
    for n in range(2,2025):
        a=(3*a+7)%2023
        if a==5:
            break
    assert n==49
    # C5 has neither a triangle nor an independent triple.
    assert ramsay_min(5)==0
    assert all(any(sum(t)%5==0 for t in combinations(a,5))
               for a in combinations_with_replacement(range(5),9))
    assert not any(sum(t)%5==0 for t in combinations((0,)*4+(1,)*4,5))
    primes=[p for p in range(2,101) if all(p%d for d in range(2,isqrt(p)+1))]
    assert len(primes)==25 and all(gcd(a,b)==1 for a,b in combinations(primes,2))
    assert max_ratio_free(100,[4])==80
    # Modulo 3: one nonzero class and at most one multiple of 3.
    # Within either class 1 or 2 use residues modulo 5 to rule out one number from each complementary pair.
    for r in (1,2):
        sizes=Counter(n%5 for n in range(1,61) if n%3==r)
        assert 1+max(sizes[1],sizes[4])+max(sizes[2],sizes[3])+1==10
    assert all((a+b)%3 and (a+b)%5 for a,b in combinations([4,13,18,19,28,34,40,43,49,58],2))
    assert sum(range(2022))==2043231 and sum(range(2022))%2==1
    assert forbidden_gaps(2026,[4,9])==936
    assert forbidden_gaps(7,[3,4])==3 and forbidden_gaps(100,[3,4])==44
    lines=[{(x,y) for x,y in product(range(3),repeat=2) if (a*x+b*y)%3==c}
           for c in range(3) for a,b in ((1,0),(0,1),(1,1),(1,-1))]
    assert all(len(t)==3 for t in lines) and all(len(a&b)<=1 for a,b in combinations(lines,2))
    assert len(lines)==comb(9,2)//3==12
    assert round_windows(9,4)==22


def test_scope_and_previous_376_preserved(rows):
    previous=[(1084,1153),(1920,1984),(6230,6283),(8870,8919),(12947,13083)]
    old_ids={i for a,b in previous for i in range(a,b+1)}
    current_ids={i for a,b in SAMPLE for i in range(a,b+1)}
    assert len(current_ids)==700 and len(old_ids)==376 and current_ids.isdisjoint(old_ids)
    assert set(AUDIT)==set(rows)==current_ids
    assert len({(r['grade'],statement(r)) for r in rows.values()})==700
    assert not any(row["topic"]==title for row in rows.values() for k,title in TITLES.items()
                   if k.startswith(f'G{row["grade"]}_T'))
    assert Counter(item["initial_decision"] for item in AUDIT.values())=={
        "include":135, "level":291, "ambiguous":15, "duplicate":102,
        "repair":42, "proof":22, "outside":93,
    }
    assert Counter(t["grade"] for t in ACTIVE.values())=={5:48,6:24,7:35,8:9,11:19}
    with (ROOT / "docs/DAILY_NONCANONICAL_DECISIONS.tsv").open(encoding="utf-8") as file:
        previous_35 = {r["statement_sha256"] for r in csv.DictReader(file, delimiter="\t")
                       if r["decision"] == "include"}
    assert len(previous_35) == 35 and previous_35.isdisjoint(ACTIVE)
    assert set(CANDIDATES["tasks"]) == previous_35 | set(ACTIVE)


def test_no_false_positives_or_unreviewed_content(rows):
    lookup = reviewed_theme_id
    for row in rows.values():
        key=statement(row)
        if key not in ACTIVE:
            assert lookup(row) is None
            continue
        assert lookup(row)==ACTIVE[key]["theme_id"]
        assert lookup(dict(row,task_text="  "+row["task_text"])) is None
        assert lookup(dict(row,solution=row["solution"]+"!")) is None
        assert lookup(dict(row,correct_answer="другой ответ")) is None
        assert lookup(dict(row,grade=9)) is None
        assert lookup(dict(row,level=5)) is None
        assert lookup(dict(row,topic="произвольная тема")) is None
        assert lookup(dict(row,verified=False)) is None
    for i in (1192,1205,6043,6320,6327,6351,8949,8982,17749,17777):
        assert AUDIT[i]["decision"]=="duplicate"
    for i in (1999,6025,8957,8958,8959,8969,8976,17758,17759):
        assert AUDIT[i]["initial_decision"] in {"repair","proof"}
        assert AUDIT[i]["decision"]=="revised"
