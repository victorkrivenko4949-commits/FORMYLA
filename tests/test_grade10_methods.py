"""Независимые проверки фрагмента десятого класса, без импорта приложения и БД."""
from collections import Counter
from fractions import Fraction as F
from hashlib import sha256
from itertools import combinations, product
import json
import math
from pathlib import Path
import re

from services.daily_bank_keys import statement_key

PROJECT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_bytes())


LINKS = read(PROJECT / "data/G10_METHOD_LINKS.json")
NOTES = list(LINKS.values())
BANK = (PROJECT / "FORMYLA_BANK.jsonl").read_bytes().splitlines()
KEYS = {sha256(raw).hexdigest(): raw for raw in BANK}
RAW = [KEYS[note["record_sha256"]] for note in NOTES]
CARDS = [json.loads(line) for line in RAW]
BY_ID={note["exercise"]:r for note,r in zip(NOTES,CARDS)}
ANS={k:int(r["correct_answer"]) for k,r in BY_ID.items()}


def test_complete_bank_format_and_all_checksums():
    assert len(RAW)==len(CARDS)==len(NOTES)==len(LINKS)==12
    titles=read(PROJECT/"data/theme_titles.json")
    assert Counter(n["theme_id"] for n in NOTES)=={"G10_T07":9,"G10_T09":1,"G10_T16":1,"G10_T17":1}
    assert Counter(r["level"] for r in CARDS)=={1:2,2:5,3:5}
    assert len(set(ANS.values())) == 12
    for raw,r,note in zip(RAW,CARDS,NOTES):
        assert set(r)=={"grade","topic","level","task_text","correct_answer","solution","verified","failed"}
        assert r["grade"]==10 and r["topic"]==titles[note["theme_id"]]
        assert r["verified"] is True and r["failed"] is False
        assert r["level"]==note["level"] and note["skill"] and note["method_transfer"]
        assert re.fullmatch(r"[1-9]\d*",r["correct_answer"])
        assert "олимпиад" not in r["task_text"].lower()
        assert len(r["solution"].split("\n\n")) in (3,4)
        for i,step in enumerate(r["solution"].split("\n\n"),1):
            assert step.startswith(f"{i}. ")
        key=sha256(statement_key(r["task_text"]).encode()).hexdigest()
        entry=LINKS[key]
        assert all(entry[k]==note[k] for k in note)
        assert entry["record_sha256"]==sha256(raw).hexdigest()
        assert entry["task_text_sha256"]==sha256(r["task_text"].encode()).hexdigest()
        assert entry["solution_sha256"]==sha256(r["solution"].encode()).hexdigest()
        assert entry["answer_sha256"]==sha256(r["correct_answer"].encode()).hexdigest()
        assert entry["canonical"]==r["correct_answer"]


def test_all_missing_families_exact_uids_and_real_cards():
    archive={x["uid"]:x for x in read(PROJECT/"docs/G10_T07_ARCHIVE.json")}
    catalog={slug:{r["uid"]:r for r in read(PROJECT/"data/olymp_catalog"/(slug+".json"))}
             for slug in ("kurchatov","rosatom")}
    matched=[r for note in NOTES for r in note["archive"]]
    assert len(matched)==len({r["uid"] for r in matched})==19
    assert {r["uid"] for r in matched if r["prior_coverage"]=="absent"} == {
        u for u,r in archive.items() if r["coverage"]=="absent"}
    assert Counter(x["prior_coverage"] for x in matched)=={"absent":12,"partial":7}
    for ref in matched:
        uid=ref["uid"]
        assert archive[uid]["coverage"]==ref["prior_coverage"]
        raw=catalog[ref["slug"]][uid]
        assert str(raw["grade"])=="10" and raw["solution"] and raw["text"]
        for key in ("year","num","round"):
            assert str(ref[key])==str(raw[key])
    assert len({note["skill"] for note in NOTES})==12


def test_no_duplicates_or_number_only_changes():
    def pattern(text):
        return re.sub(r"\d+", "#", statement_key(text).lower().replace("ё", "е"))

    counts = Counter(pattern(json.loads(line)["task_text"]) for line in BANK)
    assert all(counts[pattern(row["task_text"])] == 1 for row in CARDS)


def test_published_methods_control_short_answer_hints():
    from services.daily_scalar_answers import compare_daily_scalar
    for task in CARDS:
        a, t = task["correct_answer"], task["task_text"]
        assert compare_daily_scalar(a + ".0", a, task_text=t) is True
        assert compare_daily_scalar(str(int(a) + 1), a, task_text=t) is False
        assert compare_daily_scalar(a, a, task_text=t + "?") is None


def test_rounding_k1():
    # Только рациональные числа. Ни одна дробь не может быть полуцелой.
    score=lambda n:round(F(2*n,7))+round(F(n,5))
    assert next(n for n in range(1,100) if score(n)>22)==ANS["K1"]==48
    assert (score(47),score(48))==(22,24)
    assert all(score(n)<=score(n+1) for n in range(1,100))


def test_scores_r1():
    # Верхний возможный итог при заданных худшем и лучшем результатах.
    possible=[]
    for best in range(10,211):
        worst=best-10
        leftovers=210-worst-best
        if 8*worst<=leftovers<=8*best:
            possible.append(best)
    assert min(possible)==ANS["R1"]==22
    sample=[22]*9+[12]
    assert sum(sample)==210 and max(sample)-min(sample)==10


def test_grid_k2():
    # Все 40 положений приёмника и все возможные выборы девяти источников.
    totals=[]
    for r,c in product(range(5),range(8)):
        distances=[abs(i-r)+abs(j-c) for i,j in product(range(5),range(8))
                   if (i==r) != (j==c)]
        assert len(distances)==11
        totals.extend(map(sum, combinations(distances,9)))
    assert len(totals)==40*55 and max(totals)==ANS["K2"]==36


def test_isolated_point_r2():
    for k in range(-400,401):
        x=F(k,40)
        assert ((x*x-4)*(x-6)**2<=0)==(-2<=x<=2 or x==6)
        assert x*x-10*x+28==(x-5)**2+3
    # Корни производной и границы всех компонент допустимого множества.
    candidates=[x for x in (-2,2,5,6) if (x*x-4)*(x-6)**2<=0]
    assert min((x*x-10*x+28,x) for x in candidates)==(ANS["R2"],6)==(4,6)


def test_polygon_k3():
    # Внешний контур шести столбиков ориентирован против часовой стрелки.
    vertices=[(0,0),(6,0)]
    for i in range(6,0,-1):
        vertices.extend([(i,i),(i-1,i)])
    assert len(set(vertices))==len(vertices)==ANS["K3"]==14
    turns=[]
    for i,b in enumerate(vertices):
        a,c=vertices[i-1],vertices[(i+1)%len(vertices)]
        s,t=b[0]-a[0],b[1]-a[1]
        u,v=c[0]-b[0],c[1]-b[1]
        assert s*u+t*v==0
        turns.append(s*v-t*u)
    assert sum(t<0 for t in turns)==5 and sum(t>0 for t in turns)==9
    for b in range(6):
        assert 90*(b+4)+270*b==180*(2*b+4-2)
        assert 2*b+4<=ANS["K3"]


def test_three_groups_r3():
    triples=[(a,b,20-a-b) for a,b in product(range(1,20),repeat=2) if a+b<20]
    pairs=lambda t:sum(math.comb(n,2) for n in t)
    least=min(map(pairs,triples))
    assert least==ANS["R3"]==57
    assert {tuple(sorted(t)) for t in triples if pairs(t)==least}=={(6,7,7)}
    for n in range(1,21):
        assert 2*(math.comb(n,2)-6*n+21)==(n-6)*(n-7)>=0


def test_partition_k4():
    # Независимый полный перебор всех наборов с шагом в четверть килограмма.
    # Для произвольных вещественных масс доказательство дано в тексте.
    def partitions(left,max_part):
        yield ()
        for p in range(1,min(left,max_part)+1):
            for rest in partitions(left-p,p):
                yield (p,*rest)
    def optimum(parts):
        bits=1
        for p in parts:
            bits |= bits<<p
        total=sum(parts)
        return next(v for v in range((total+1)//2,total+1) if bits>>v&1)
    assert optimum((8,)*5)==24
    assert max(map(optimum,partitions(40,12)))==4*ANS["K4"]==24
    # Если остаток тяжелее 6, выбранная группа весит меньше 4.
    # Для каждого оставшегося предмета x: x > 6−4 = 2.
    assert 10-6==4 and 2*(6-4)==4 and 2*3==6


def test_supporting_line_r4():
    # Единственное пересечение возможно только в вершине. Перебираем прямые
    # через вершины и проверяем знак на остальных трёх вершинах.
    corners=[(6,0),(-6,0),(0,3),(0,-3)]
    result=[]
    for a,b in corners:
        slope=F(b-8,a-2)
        values=[8+slope*(x-2)-y for x,y in corners if (x,y)!=(a,b)]
        if min(values)>0 or max(values)<0:
            result.append(slope)
    assert sorted(result)==[-2,1] and sum(k*k for k in result)==ANS["R4"]==5


def test_two_counts_k5():
    # Для любого выбора трёх строк и столбцов четыре блока вмещают по 9 меток.
    largest=max(min(a+b,a+c) for a,b,c,d in product(range(10),repeat=4)
                if a+b+c+d==23)
    assert largest==ANS["K5"]==16
    marks={(r,c) for r,c in product(range(6),repeat=2) if r<3 or c<3}
    marks-={(0,3),(0,4),(3,0),(4,0)}
    assert len(marks)==23
    for axis in (0,1):
        assert max(sum(point[axis] in span for point in marks)
                   for span in combinations(range(6),3)) == largest


def test_angle_smoothing_r5():
    # Для вещественных углов работает доказательство усреднением.
    # Отдельно проверяем все 273819 целочисленных разбиений на положительные углы.
    area=[4.5*math.sin(math.radians(i)) for i in range(121)]
    best=(0,())
    count=0
    for a,b,c in combinations(range(1,120),3):
        angles=(a,b-a,c-b,120-c)
        best=max(best,(sum(area[t] for t in angles),angles))
        count+=1
    assert count==math.comb(119,3)
    assert best[1]==(30,30,30,30) and math.isclose(best[0],ANS["R5"]) and ANS["R5"]==9


def test_speeds_k6():
    # Координаты аффинны по времени. При v>2 проверяем момент встречи с A
    # и сохранение порядка ещё одну секунду. При v>40 за секунду уйдём дальше B.
    good=[]
    for v in range(1,41):
        if v<=2:
            continue
        t=F(15,v-2)
        if all(15+2*s <= v*s <= 40-3*s for s in (t,t+1)):
            good.append(v)
        assert 15*(v+3)+(v-2)*(v+3)-40*(v-2)==(v-7)*(v-17)
    assert good==list(range(7,18)) and len(good)==ANS["K6"]==11
    for v in (7,17):
        assert F(40,v+3)-F(15,v-2)==1


def test_sequence_r6():
    def term(n):
        return F(n*(n-1),(n+3)*(n+4)*(n+5))
    seq={n:term(n) for n in range(2,1001)}
    top=max(seq.values())
    indices=[n for n in seq if seq[n]==top]
    assert top==F(3,91) and indices==[9,10] and sum(indices)==ANS["R6"]==19
    for n in range(2,1000):
        assert term(n+1)/term(n)-1==F(9-n,(n-1)*(n+6))
