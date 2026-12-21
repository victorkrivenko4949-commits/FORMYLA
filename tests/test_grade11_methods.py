"""Independent arithmetic and geometry checks for the reviewed exercises.

No application imports. Run directly or collect with pytest.
"""
from fractions import Fraction as F
import json
from itertools import combinations
from math import factorial
from pathlib import Path
import unittest


BASE = Path(__file__).resolve().parents[1]
DATA = json.loads((BASE/"data/G11_METHOD_LINKS.json").read_bytes())
EX = {x["exercise"]:x for x in DATA.values()}
PAPER = json.loads((BASE/"docs/G11_PAPER_NOTES.json").read_bytes())


class MethodTests(unittest.TestCase):
    def answer(self, i, value, target):
        entry=EX[f"K11-{i:02}"]
        self.assertEqual(entry["canonical"], str(value))
        self.assertEqual(len(entry["archive"]),1)
        ref,=entry["archive"]
        self.assertEqual((ref["year"], int(ref["num"])), target)

    def test_am_gm_two_and_three_arguments(self):
        for x in (F(i,7) for i in range(1,100)):
            self.assertEqual(x+4/x-4, (x-2)**2/x)
        self.answer(1, 2+4//2, (2022,4))
        # For a=u^3,b=v^3,c=w^3, factor a+b+c-3uvw exactly.
        for u,v in ((F(1),F(2)),(F(1,3),F(2,5)),(F(3,4),F(2))):
            w=F(2)/(u*v)
            self.assertEqual(u**3+v**3+w**3-6,
                             (u+v+w)*((u-v)**2+(u-w)**2+(v-w)**2)/2)
        self.answer(2, sum([2]*3), (2022,4))
        self.assertEqual(2*3*6*36,6**4)
        self.assertEqual(43+4*6,67)

    def test_product_with_linear_constraint(self):
        for i in range(101):
            x=F(i,10)
            self.assertEqual(25-x*(10-x),(x-5)**2)
        self.answer(3,5*5,(2024,2))
        for i in range(101):
            u=F(i,100)
            x,y=6*u,8*(1-u)
            self.assertEqual(4*x+3*y,24)
            self.assertEqual(12-x*y,48*(u-F(1,2))**2)
        self.answer(4,3*4,(2024,2))
        self.assertEqual(max(l*r*b*(b-1)//2 for l in range(21)
                             for b in range(21-l) for r in [20-l-b]),1125)

    def test_cubic_signs(self):
        vals=[x**3-3*x+1 for x in (-2,-1,1,2)]
        self.assertEqual(vals,[-1,3,-1,3])
        self.answer(5,sum(a*b<0 for a,b in zip(vals,vals[1:])),(2015,2))
        # The signs in the target problem persist for every positive parameter.
        for x,sgn in zip((-3,0,3,5),(-1,1,-1,1)):
            a,b=x**3-9*x,x**3-5*x**2+1
            self.assertTrue(a*sgn>=0 and b*sgn>0)

    def test_two_secants_via_coordinates(self):
        # Store y/sqrt(3) as the second coordinate.
        center=(13,1)
        def d2(x,y):
            return (x-center[0])**2+3*(y-center[1])**2
        values={d2(x,y) for x,y in [(2,0),(24,0),(2,2),(6,6)]}
        self.assertEqual(len(values),1)
        self.answer(6,values.pop(),(2023,4))
        self.assertEqual(d2(0,0)-d2(2,0),2*24)
        self.assertEqual(2*24,4*12)

    def test_residues_graph_incidence_and_divisors(self):
        count=sum((i+j)%3==0 for i in range(1,11) for j in range(1,11))
        self.answer(7,count,(2018,5))
        self.answer(8,len(list(combinations(range(7),2))),(2022,2))
        self.assertLess(10*9//2,50)
        self.assertGreaterEqual(11*10//2,50)
        clubs=[set(range(8*(c//3),8*(c//3)+8)) for c in range(12)]
        students=set.union(*clubs)
        self.assertTrue(all(sum(i in c for c in clubs)==3 for i in students))
        self.answer(9,len(students),(2017,4))
        n=factorial(6)
        self.answer(10,sum(n%d==0 for d in range(1,n+1)),(2017,5))

    def test_three_proofs_are_not_missing_conditions(self):
        self.assertEqual({(n["year"],n["num"]) for n in PAPER if n["kind"]=="proof"},
                         {(2021,n) for n in ("3","4","6")})
        for a in (1,3):
            for b in (1,3):
                for c in (1,3):
                    for d in (1,3):
                        self.assertNotEqual(a*(d-c)%4,b*(d+c)%4)
        # Difference between the two x coordinates after reflecting EC to ED.
        for a in range(1,6):
            for b in range(1,6):
                t=F(b,a+b)
                for u in (-2,0,3):
                    diff=(1-t)*u+a-F(a,b)*(b-t*u)
                    self.assertEqual(diff,2*(1-t)*u)
                    self.assertEqual(diff==0,u==0)
        # The coefficients in the logarithmic identity are convex weights.
        for a,b,c in combinations(range(1,12),3):
            s,t=F(c-b,c-a),F(b-a,c-a)
            self.assertTrue(s>0 and t>0 and s+t==1)
            self.assertEqual(s*a+t*c,b)

    def test_two_altitudes_no_hidden_degeneracy(self):
        a,b,c,d,e,k,h=(18,8),(10,0),(0,0),(8,8),(5,5),(8,0),(8,2)
        def vec(p,q):
            return tuple(y-x for x,y in zip(p,q))
        def dot(u,v):
            return sum(x*y for x,y in zip(u,v))
        self.assertEqual(vec(a,b),vec(d,c))
        self.assertEqual(vec(a,d),vec(b,c))
        self.assertEqual(dot(vec(b,e),vec(c,d)),0)
        self.assertEqual(dot(vec(d,k),vec(c,b)),0)
        self.assertEqual(h[0],k[0])
        self.assertEqual(sum(h),sum(e))
        self.assertEqual(dot(vec(c,h),vec(k,e)),-14)
        s=F(3)/F(16,5)
        self.assertTrue(s>F(1,2))
        self.assertEqual(F(9)/(1-s*s),F(48**2,31))


def test_grade_eleven_review_drives_the_plan():
    from services.daily_olympiad import profile_for, topic_stats

    report = topic_stats("kurchatov", 11)
    assert report["n_reviewed"] == report["n_classified"] == 66
    assert len(report["themes"]) == 19
    assert profile_for("kurchatov", 11)["themes"][0] == "G11_T07"
    assert len({ref["uid"] for item in DATA.values() for ref in item["archive"]}) == 8


def test_reviews_use_actual_grade_and_level_and_exercise_identity():
    from hashlib import sha256
    from services.daily_bank_skills import applies_to, archive_method, order_practice
    from services.daily_olympiad import _related_exercise
    from services.daily_bank_keys import statement_key, title_of_theme
    from services.daily_scalar_answers import compare_daily_scalar

    found = set()
    for raw in (BASE/"FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        text = task["task_text"]
        key = sha256(statement_key(text).encode()).hexdigest()
        if key not in DATA:
            continue
        assert key not in found
        found.add(key)
        note = DATA[key]
        level, topic = note["level"], note["theme_id"]
        assert sha256(raw).hexdigest() == note["record_sha256"]
        assert task["grade"] == 11 and task["level"] == level
        assert title_of_theme(topic) == task["topic"]
        assert applies_to("kurchatov", 11, topic, level)
        # Both plans now cover G11_T02 at level 1, via different exercises.
        assert applies_to("rosatom", 11, topic, level) == ((topic, level) == ("G11_T02", 1))
        assert archive_method("rosatom", 11, topic, text) is None
        assert _related_exercise("rosatom", 11, topic, text) is None
        assert archive_method("kurchatov", 11, topic, text) == note
        assert archive_method("kurchatov", 10, topic, text) is None
        fake = dict(task, task_text=text+"?")
        assert order_practice([fake, task], (), olympiad_slug="kurchatov",
                              grade=11, level=level) == [task, fake]
        a = task["correct_answer"]
        assert compare_daily_scalar(note["canonical"] + ",0", a, task_text=text) is True
        assert compare_daily_scalar("0", a, task_text=text) is False
        assert compare_daily_scalar("0", a, task_text=text+"?") is None
    assert found == set(DATA)
