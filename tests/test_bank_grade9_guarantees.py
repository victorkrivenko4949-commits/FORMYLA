"""Independent arithmetic and worksheet identity checks. No app, database, or file writes."""
from collections import Counter
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations, permutations, product, accumulate
import json
from math import isqrt, lcm, prod
from pathlib import Path
import re
import sys
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "FORMYLA_BANK.jsonl"
DOC = json.loads((ROOT / "tests/fixtures/bank_grade9_guarantees.json").read_bytes())
PATCHES = {p["row"]:p for p in DOC["patches"]}
PINS = DOC["worksheet_pins"]
TEXT_FIELDS = {"task_text", "correct_answer", "solution"}


def module(name, path):
    spec = spec_from_file_location(name, path)
    result = module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def key(row):
    return digest(f'{row["grade"]}\n{row["topic"].strip()}\n{row["task_text"].strip()}')


def statement(row):
    text = row["task_text"].replace("$", "").replace(r"\(", "").replace(r"\)", "")
    return digest(" ".join(text.split()))


def content(row):
    fields = ("grade", "topic", "level", "task_text", "correct_answer", "solution",
              "verified", "failed", "figure_svg_path")
    return digest(json.dumps({f:row.get(f) for f in fields}, ensure_ascii=False,
                             sort_keys=True, separators=(",",":")))


@pytest.fixture(scope="module")
def bank():
    return [json.loads(line) for line in BANK.read_bytes().splitlines() if line.strip()]


@pytest.fixture(scope="module")
def merged(bank):
    source = {key(r):r for r in bank}
    fixed = {}
    seen = set()
    for i, patch in PATCHES.items():
        w = patch["worksheet"]
        actual = source[w["new_key"]]
        assert set(patch["changes"]) <= TEXT_FIELDS and "solution" in patch["changes"]
        assert content(actual) == patch["new_content_sha256"]
        assert statement(actual) == patch["new_statement_sha256"]
        assert all(actual[f] == patch[f] for f in ("grade","topic","level"))
        assert w["old_id"] not in seen
        seen.add(w["old_id"])
        fixed[i] = actual
    return fixed


def test_manifest_and_rollback_keys(merged):
    assert len(merged) == len(DOC["patches"]) == 109
    assert Counter(row["grade"] for row in merged.values()) == {5:30,7:25,8:14,9:40}
    assert set(i for i in merged if i>10000) == set(range(13031,13080)) - {
        13032,13033,13035,13036,13038,13040,13042,13043,13069}
    assert sum("correct_answer" in p["changes"] for p in PATCHES.values())==10
    assert len(PINS)==71
    for i, row in merged.items():
        w=PATCHES[i]["worksheet"]
        changed = w["old_key"] != w["new_key"]
        assert changed == ("task_text" in PATCHES[i]["changes"])
        assert changed == (i<10000 or i in {13034,13053})
        assert w["old_id"] == 10**6 + int(w["old_key"][:8],16)%(2**31-10**6)
        assert w["unmapped_id"] == 10**6 + int(w["new_key"][:8],16)%(2**31-10**6)
        if changed:
            assert PINS[w["new_key"]] == w["old_id"]
        for field in TEXT_FIELDS:
            text = row[field]
            assert text.count("$")%2 == 0
            assert text.count(r"\(") == text.count(r"\)")
            assert text.count("{") == text.count("}")
            assert not re.search(r"дополнить|для полноты нужно|нужно для всех делителей|компьютер|python",text,re.I)


def test_real_worksheet_index_after_reordering(monkeypatch,bank,merged):
    stub = ModuleType("daily_tasks.formyla_bank")
    stub._BANK_PATH = BANK
    monkeypatch.setitem(sys.modules,stub.__name__,stub)
    index = module("_checked_index", ROOT / "teacher/worksheets/bank_index.py")
    old = {key(row):row for row in bank}
    legacy = {key(row):index._worksheet_id(key(row)) for row in bank}
    assert len(legacy) == len(set(legacy.values())) == len(bank)
    patch_keys = {p["worksheet"]["old_key"] for p in PATCHES.values()}
    for p in PATCHES.values():
        w=p["worksheet"]
        assert index._worksheet_id(w["old_key"]) == w["old_id"]
        if w["new_key"] in index._PINNED_IDS:
            assert index._PINNED_IDS[w["new_key"]] == w["old_id"]
        old.pop(w["old_key"],None)
        old[w["new_key"]] = merged[p["row"]]
    assert len(old) == len(bank)
    assert len(patch_keys)==109
    assert all(index._PINNED_IDS.get(h) == old_id for h, old_id in PINS.items())
    # Keep every position as-is on the original dictionaries.
    monkeypatch.setattr(index,"_read_rows",lambda path:[r.copy() for r in reversed(list(old.values()))])
    index.load()
    assert len(index.by_id) == len(bank)
    for i, patch in PATCHES.items():
        actual = index.get(patch["worksheet"]["old_id"])
        assert content(actual) == content(merged[i])
    for prior_key, old_id in legacy.items():
        if prior_key not in patch_keys:
            assert key(index.get(old_id)) == prior_key
    counts = Counter((r["grade"],statement(r)) for r in old.values())
    assert all(counts[row["grade"],statement(row)] == 1 for row in merged.values())


def test_prior_review_remains_narrow(bank,merged):
    active = json.loads((ROOT / "data/daily_reviewed_topics.json").read_bytes())["tasks"]
    assert len(active) == 170
    assert not set(active).intersection(p["old_statement_sha256"] for p in PATCHES.values())
    assert not set(active).intersection(p["new_statement_sha256"] for p in PATCHES.values())
    tab = ROOT / "docs/DAILY_NONCANONICAL_DECISIONS.tsv"
    with tab.open(encoding="utf-8") as f:
        manifest = {int(r["audit_row"]):r for r in csv.DictReader(f,delimiter="\t")}
    assert len(manifest)==376
    sample = {v["statement_sha256"] for v in manifest.values()}
    active = {k: entry for k, entry in active.items() if k in sample}
    assert len(active) == 35
    assert {v["statement_sha256"] for v in manifest.values() if v["decision"]=="include"} == set(active)
    assert {i for i,v in manifest.items() if v["decision"]=="revised"} == set(merged)
    for i,row in merged.items():
        r=manifest[i]
        assert r["statement_sha256"]==statement(row) and r["content_sha256"]==content(row)
        assert not r["theme_id"]
    assert sum(1 for r in bank if statement(r) in active and content(r) == active[statement(r)]["content_sha256"]) == 35


def test_all_69_guarantees(merged):
    types = Counter()
    for i,row in merged.items():
        if row["grade"]==9:
            continue
        statement_text = row["task_text"].lower()
        solution_text = row["solution"]
        numbers = list(map(int,re.findall(r"\d+",statement_text)))
        answer = int(row["correct_answer"])
        if "носки" in statement_text:
            types["min_draw"]+=1
            assert "наименьшее" in statement_text
            colors,target=numbers
            # Maximum size of a draw with no matching group of required size.
            worst = max(sum(counts) for counts in product(range(target),repeat=colors))
            assert worst+1==answer
            assert str(worst) in solution_text and str(answer) in solution_text
            continue
        types["max_guarantee"]+=1
        assert "наибольшее число" in statement_text and "не менее" in statement_text
        n=numbers[0]
        if "месяц" in statement_text:
            bins=12
        elif "день недели" in statement_text:
            bins=7
        elif "сезон" in statement_text:
            bins=4
        else:
            assert "шар" in statement_text
            bins=numbers[1]
        # True minimax by dynamic programming: fix the size of the last group.
        best = list(range(n+1))
        for _ in range(bins-1):
            best = [min(max(last,best[k-last]) for last in range(k+1)) for k in range(n+1)]
        assert best[n]==answer
        example = re.search(r"\$(\d+(?:\+\d+)+)=(\d+)\$",solution_text)
        sizes = [int(x) for x in example[1].split("+")]
        assert len(sizes) == bins and sum(sizes) == int(example[2]) == n
        assert max(sizes)==answer and bins*(answer-1)<n
        assert f"{bins}\\cdot {answer-1}={bins*(answer-1)}" in solution_text
    assert types == {"min_draw":4,"max_guarantee":65}


def first_number(row):
    return int(re.search(r"\d+",row["correct_answer"])[0])


def is_prime(n):
    return n>1 and not any(n%d==0 for d in range(2,isqrt(n)+1))


def test_digit_sum_and_termination(merged):
    def digit_sum(n):
        return sum(map(int,str(n)))
    found = [n for n in range(1,1000) if n==4*digit_sum(n)]
    assert found==[12,24,36,48] and sum(found)==first_number(merged[13031])
    assert 10**3>36*4
    # Implement the operations on the original 2016 digits, stopping at two.
    board = [1]*2016
    def merge(pos):
        assert len(board)>2
        board[pos:pos+2] = list(map(int,str(sum(board[pos:pos+2]))))
    for group in range(224):
        for _ in range(8):
            merge(group)
    assert board==[9]*224
    for pos in [0,1]:
        for _ in range(111):
            merge(pos)
            merge(pos)
    assert board==[9,9] and int("".join(map(str,board)))==first_number(merged[13034])
    assert first_number(merged[13037])==0
    assert all(delta*pow(10,j,11)%11!=0 for delta in range(1,10) for j in range(2))


def test_small_sequences_and_number_theory(merged):
    first=next(n for n in range(1,66) if all(
        any(k%p==0 and is_prime(p) for p in range(11,k+1)) for k in range(n,n+5)))
    assert first==first_number(merged[13039])==65
    seq=list(range(1,2024))
    assert all(seq[i-1]+seq[i+1]==2*seq[i] for i in range(1,2022))
    assert len(set(seq))==first_number(merged[13041])
    assert sum(j*j for j in range(1,2026)) > 2025**2
    assert all((a+b)**2+(a-b)**2 >= a*a+b*b for a,b in product(range(20), repeat=2))
    assert merged[13044]["correct_answer"].startswith("Нет")
    v=[5,0,-5]*3
    assert all(sum(v[i:i+3])==0 for i in range(7)) and sum(v)==first_number(merged[13045])
    assert [sum(map(int,str(x))) for x in [1,2]]==[1,2] and "невозможно" in merged[13046]["correct_answer"]
    assert 2025%2 != 2026%2 and merged[13048]["correct_answer"].startswith("Нет")
    values=[n for n in range(1,5000) if (n*n+2026)%(n+45)==0]
    assert values==[first_number(merged[13049])] and 45**2+2026==values[0]+45


def test_explicit_30_move_lcm_construction(merged):
    board={i:i for i in range(1,26)}
    moves=[]
    def pair(a,b):
        assert a!=b
        moves.append((a,b))
        board[a]=board[b]=lcm(board[a],board[b])
    left=(16,9,25,7)
    right=(11,13,17,19,23)
    for group in [left,right]:
        for p in group[1:]:
            pair(group[0],p)
    pair(16,11)
    pair(7,23)
    for p in board:
        if p not in {16,7,11,23}:
            pair(16,p)
    assert len(moves)==30
    assert set(board.values())=={lcm(*range(1,26))}=={26771144400}
    assert "26771144400" in merged[13047]["correct_answer"].replace(" ","")


def test_binary_digit_multiples(merged):
    values=[int(bin(n)[2:]) for n in range(1,4096)]
    for i,divisor in [(13050,225),(13061,2026),(13072,2025)]:
        result=next(x for x in values if x%divisor==0)
        assert result==first_number(merged[i])
    assert 111111110100//2025==54869684
    assert 100001101010//2026==49358885
    t=[0,1,10,11,100,101,110,111]
    left = [(169*b-171*a)%1013 for a in (0,1) for b in t]
    assert left == [0,169,677,846,692,861,356,525,842,1011,506,675,521,690,185,354]
    assert [(13*c)%1013 for c in t]==[0,13,130,143,287,300,417,430]
    assert [(13*c-100)%1013 for c in t]==[913,926,30,43,187,200,317,330]
    assert [(c,d) for c,d in product(t,repeat=2) if (13*c-d)%1013 in set(left+[316])] == [(0,0),(110,101)]


def test_minimum_with_99_sum_of_digits(merged):
    # For each (sum, residue) keep the minimum positive prefix of this length.
    states = {(d,d):d for d in range(1,10)}
    for length in range(1,14):
        if (99,0) in states:
            break
        next_states = {}
        for (total,residue),prefix in states.items():
            for d in range(10):
                if total+d > 99:
                    continue
                new = (total+d,(10*residue+d)%99)
                n = 10*prefix+d
                next_states[new] = min(next_states.get(new,n), n)
        states = next_states
    assert length==13 and states[99,0]==first_number(merged[13051])==1098999999999


def test_primes_divisors_and_different_reciprocals(merged):
    assert next(n for n in range(12,200,12) if
                sum(n%k==0 for k in range(1,n+1))==14)==first_number(merged[13052])==192
    # Cover all initial primes 2,3,5. For larger primes a forbidden residue
    # among the six terms yields a proper multiple of 2, 3 or 5.
    assert "положительную" in merged[13053]["task_text"]
    for d in range(1,30):
        assert not any(all(is_prime(a+k*d) for k in range(6)) for a in [2,3,5])
        p=next(p for p in (2,3,5) if d%p)
        assert all(any((a+k*d)%p==0 for k in range(6)) for a in range(p))
    witness=[7+i*first_number(merged[13053]) for i in range(6)]
    assert witness==[7,37,67,97,127,157] and all(map(is_prime,witness))
    # Search all small increasing triples by integer arithmetic.
    found=[(a,b,c) for a,b,c in combinations(range(1,100),3)
           if 2*(a*b+b*c+a*c)==a*b*c]
    assert found==[(3,7,42),(3,8,24),(3,9,18),(3,10,15),(4,5,20),(4,6,12)]
    assert len(found)==first_number(merged[13054])


def test_digit_products_and_lower_bounds(merged):
    found=[list(map(int,str(n))) for n in range(1000,10000)]
    valid=[ds for ds in found if sum(ds)==prod(ds)]
    assert len(valid)==first_number(merged[13055])
    assert all(sorted(ds)==[1,1,2,4] for ds in valid)
    powers=sorted({b**k for b in (2,3) for k in range(1,11) if b**k<=2025})
    minimum=next(k for k in range(1,5) if any(sum(s)==2025 for s in combinations(powers,k)))
    assert minimum==first_number(merged[13057])==4
    assert {16,256,729,1024}<=set(powers) and sum([16,256,729,1024])==2025
    assert 1*2*3>4
    assert "не существует" in merged[13058]["correct_answer"]
    assert all(prod(s)>sum(s) for s in combinations(range(1,25),4))


def test_unique_perfect_matching(merged):
    def enumerate_pairs(remaining):
        if not remaining:
            yield ()
            return
        a=min(remaining)
        for b in remaining-{a}:
            if isqrt(a+b)**2==a+b:
                for pairs in enumerate_pairs(remaining-{a,b}):
                    yield ((a,b),)+pairs
    matchings=list(enumerate_pairs(set(range(1,17))))
    assert len(matchings)==first_number(merged[13056])==1
    assert (10,first_number(merged[13078])) in matchings[0]


def test_rotation_reverse_and_residue_classes(merged):
    n=next(n for n in range(1,150000) if int(str(n)[1:]+str(n)[0])==3*n)
    assert n==first_number(merged[13059])
    n=next(n for n in range(1,2300) if int(str(n)[::-1])==4*n)
    assert n==first_number(merged[13068])
    # Each nonzero class can be taken in full when all its opposite residues are absent.
    classes=Counter(n%5 for n in range(1,101))
    allowed=[]
    for mask in product([False,True],repeat=5):
        used=[i for i in classes if mask[i]]
        if all((a+b)%5 for a,b in combinations(used,2)):
            allowed.append(sum(classes[i] if i else 1 for i in used))
    assert max(allowed)==first_number(merged[13060])==41
    witness=[n for n in range(1,101) if n==5 or n%5 in [1,2]]
    assert len(witness)==max(allowed) and all((a+b)%5 for a,b in combinations(witness,2))


def test_digit_permutations_and_prime_adjacencies(merged):
    for i,digits,divisor in [(13062,"012345",24),(13066,"123456789",11)]:
        n=next(int("".join(p)) for p in permutations(digits)
               if p[0]!="0" and int("".join(p))%divisor==0)
        assert n==first_number(merged[i])
    assert 123475869==11*11225079
    def full_length(prefix,left):
        if not left:
            yield int("".join(map(str,prefix)))
        for d in left:
            if (not prefix and d>0) or (prefix and is_prime(prefix[-1]+d)):
                yield from full_length(prefix+[d],left-{d})
    assert max(full_length([],set(range(10))))==first_number(merged[13063])==9856743021


def test_squares_and_consecutive_sums(merged):
    def square(n):
        return isqrt(n)**2==n
    sums=list(accumulate(i*i for i in range(1,340)))
    first=next(n for n in range(2,340) if sums[n-1]%n==0 and square(sums[n-1]//n))
    assert first==first_number(merged[13064])==337
    assert sums[first-1]//first==195**2
    total=sum(range(1,2027))
    for start in range(1,3547):
        if square(total):
            break
        total += 2026
    assert start==3546 and total==first_number(merged[13065])==3039**2
    assert is_prime(1013)
    lengths={}
    for start in range(1,1090):
        s=start
        for end in range(start+1,2179):
            s+=end
            if s>2178:
                break
            lengths.setdefault(s,[]).append(end-start+1)
    assert min(n for n,v in lengths.items() if len(v)==6)==first_number(merged[13070])==729
    assert sorted(lengths[729])==[2,3,6,9,18,27]
    assert min(n for n,v in lengths.items() if len(v)==8 and n>2026)==first_number(merged[13076])==2178


def test_recurrences_and_distinct_residues(merged):
    seqs=[]
    for a,b in product(range(1,10),range(10)):
        ds=[a,b]
        while sum(ds[-2:])<10:
            ds.append(sum(ds[-2:]))
        if len(ds)>2:
            seqs.append(int("".join(map(str,ds))))
    assert max(seqs)==first_number(merged[13067])==10112358
    possible=[]
    for n in range(2,11):
        def exists(left,used,total):
            if not left:
                return True
            return any((total+x)%n not in used and
                       exists(left-{x}, used|{(total+x)%n}, total+x) for x in left)
        if exists(set(range(1,n+1)),set(),0):
            possible.append(n)
            sequence=[n]+[(k if k%2 else -k)%n for k in range(1,n)]
            assert set(sequence)==set(range(1,n+1))
            assert len({s%n for s in accumulate(sequence)})==n
    assert possible==[2,4,6,8,10] and len(possible)==first_number(merged[13071])


def test_non_square_free_run(merged):
    # Mark multiples of any square, including squares of composite numbers.
    marked={k for k in range(1,849) if any(k%(j*j)==0 for j in range(2,isqrt(k)+1))}
    pairs=[x for x in range(1,846,2) if {x,x+2}<=marked]
    assert pairs==[25,169,243,361,423,475,529,603,637,845]
    assert [x for x in pairs if x+1 in marked]==[243,423,475,603,845]
    first=next(n for n in range(1,845) if set(range(n,n+5))<=marked)
    assert list(map(int,re.findall(r"\d+",merged[13073]["correct_answer"])))==list(range(first,first+5))


def test_distinct_pair_sums_and_completed_square(merged):
    valid=[s for s in combinations(range(1,20),5) if len({a+b for a,b in combinations(s,2)})==10]
    assert (1,2,3,5,8) in valid and min(map(sum,valid))==first_number(merged[13074])==19
    def f(n):
        return n*n-19*n+99
    # For n>=19 the quantity lies strictly between (n-10)^2 and (n-9)^2
    # by the identities f(n)-(n-10)^2=n-1 and (n-9)^2-f(n)=n-18.
    assert f(19)-9**2==18 and 10**2-f(19)==1
    roots=[n for n in range(1,19) if isqrt(f(n))**2==f(n)]
    assert roots==[1,9,10,18] and sum(roots)==first_number(merged[13075])


def test_digit_sum_31_and_geometric_progressions(merged):
    values=[n for n in range(31,10000,31) if sum(map(int,str(n)))==31]
    assert values==[8959,9796] and min(values)==first_number(merged[13077])
    assert 1+45+45**2>2025
    results={a**3*q**3 for a in range(1,2026) for q in range(2,45) if a+a*q+a*q*q==2025}
    assert not results and sum(results)==first_number(merged[13079])==0
