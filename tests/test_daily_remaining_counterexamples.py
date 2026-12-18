"""Independent exact checks for nine excluded rows. No project imports."""
from fractions import Fraction
from itertools import combinations, product
from math import isqrt


def test_6025_bound_in_solution_fails_but_final_count_is_correct():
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

    def feasible(uncovered,allowed,budget):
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
    assert len(board)-len(witness)==93


def test_17758_17759_17778_algebra():
    # 17758, a=2 and x=-1. Verify P(-1)=P'(-1)=0, P''(-1) nonzero.
    assert 1-2+2-2+1==0 and -4+6-4+2==0 and 12-12+4!=0
    # 17759, iterate the map x -> 1/(t-x) three times.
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
    # 17778. Exact coefficients in (2+sqrt(3))^7.
    a,b=1,0
    for _ in range(7):
        a,b=2*a+3*b,a+2*b
    assert 2*a==10084 and a*a-3*b*b==1
    # 991669981/10^13 < 2−sqrt(3) to power 7 < 991669983/10^13
    lo,hi=Fraction(991669981,10**13),Fraction(991669983,10**13)
    assert (a-hi)**2<3*b*b<(a-lo)**2


def test_8955_8957_8958_gaps():
    # 8955. Every column uses at least four pairs tagged with their colour.
    # At width 5 all contributions must be minimal. Their black parts cannot sum to 10.
    q=lambda n:n*(n-1)//2
    assert min(q(k)+q(5-k) for k in range(6))==4
    assert all(sum(q(k) for k in col)!=10 for col in product((2,3),repeat=5))
    # 8957. A five-cycle has neither a triangle nor an independent triple.
    assert all({(b-a)%5 in (1,4) for a,b in combinations(t,2)}=={True,False}
               for t in combinations(range(5),3))
    # On nine vertices, degrees all equal to 3 would sum to an odd value.
    assert 9*3%2==1
    # 8958. Taking exactly one entry per unequal pair, each nonzero difference
    # enlarges a proper subset of residues modulo the prime 5 by at least 1.
    for shift in range(1,5):
        for size in range(1,5):
            for sub in combinations(range(5),size):
                assert len(set(sub)|{(x+shift)%5 for x in sub})>size


def test_8955_8957_8958_lower_bounds():
    # Black row indices by column for a 5 × 4 colouring.
    columns=[{4,5},{2,3},{1,3,5},{1,2,4}]
    for a,b in combinations(columns,2):
        assert len(a & b)<=1 and len(set(range(1,6))-a-b)<=1
    # The eight-cycle with opposite vertices also adjacent.
    def adjacent(pair):
        a,b=pair
        return (b-a)%8 in (1,4,7)
    assert all(not all(map(adjacent,combinations(s,2))) for s in combinations(range(8),3))
    assert all(any(map(adjacent,combinations(s,2))) for s in combinations(range(8),4))
    assert all(sum(s)%5 for s in combinations([0]*4+[1]*4,5))


def test_8969_and_8976_constructions_and_bounds():
    # Forbid a pair of different nonzero mod-3 residues.
    # Among the other 20 numbers, count at most four from each nonzero mod-5 pair.
    for r in (1,2):
        pool=[x for x in range(1,61) if x%3==r]
        assert [sum(x%5==j for x in pool) for j in range(5)]==[4]*5
    example=[6,10]+[x for x in range(1,61) if x%3==1 and x%5 in (1,2)]
    assert len(set(example))==10==1+1+2*4
    assert all((a+b)%3 and (a+b)%5 for a,b in combinations(example,2))
    # No four entries in any block of seven. Choose three consecutive residues.
    def fits(s):
        return all(abs(b-a) not in (3,4) for a,b in combinations(s,2))
    assert not any(map(fits,combinations(range(7),4)))
    witness=[v for v in range(1,101) if v%7 in (1,2,3)]
    assert len(witness)==14*3+2==44 and fits(witness)
