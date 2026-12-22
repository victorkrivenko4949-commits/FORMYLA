"""Isolated regression checks. SQLite in memory, no app import, no credentials or network.

Exercise the exact dashboard, source selection and empty rotation functions.
The surrounding Flask helpers and course data are artificial.
"""
from __future__ import annotations

import ast
import builtins
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock

from sqlalchemy import Column, Date, Integer, String, UniqueConstraint, create_engine
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

from services import daily_bank_source


ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 12, 18)
UID = 417
TOPIC = "G9_T05"


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 18, 12, tzinfo=tz)

    @classmethod
    def utcnow(cls):
        return cls(2026, 12, 18, 9)


def bind(path, methods, namespace):
    # The application imports production services on module import. Isolate
    # only these functions, leaving their local imports and control flow intact.
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8-sig"))
    chosen = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in methods]
    assert set(methods) == {n.name for n in chosen}
    for node in chosen:
        node.decorator_list = []
    exec(compile(ast.Module(body=chosen, type_ignores=[]), path, "exec"), namespace)


class NoSetTests(TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        session = scoped_session(sessionmaker(bind=engine, expire_on_commit=False))
        self.addCleanup(session.remove)
        self.session = session
        Base = declarative_base()
        Base.query = session.query_property()

        class DailySet(Base):
            __tablename__ = "daily_sets"
            id = Column(Integer, primary_key=True)
            user_id = Column(Integer, nullable=False)
            target_date = Column(Date, nullable=False)
            status = Column(String)
            olympiad_context = Column(String)
            class_level = Column(Integer)
            __table_args__ = (UniqueConstraint("user_id", "target_date"),)

            def __init__(self, **kw):
                for key, value in kw.items():
                    setattr(self, key, value)

        class Item(Base):
            __tablename__ = "daily_items"
            id = Column(Integer, primary_key=True)
            daily_set_id = Column(Integer, nullable=False)
            position = Column(Integer)
            task_text = Column(String)
            subject = Column(String)
            topic = Column(String)
            difficulty_level = Column(Integer)
            user_answer = Column(String)
            correct_answer = Column(String)
            solution = Column(String)
            gemini_spec_json = Column(String)

            def __init__(self, **kw):
                for key, value in kw.items():
                    setattr(self, key, value)

        class Task(Base):
            __tablename__ = "bank"
            id = Column(Integer, primary_key=True)
            subtopic = Column(String, default=TOPIC)

        class Issue(Base):
            __tablename__ = "issues"
            id = Column(Integer, primary_key=True)
            user_id = Column(Integer, nullable=False)
            task_id = Column(Integer, nullable=False)
            issued_date = Column(Date, nullable=False)
            user_answer = Column(String)
            __table_args__ = (UniqueConstraint("user_id", "task_id"),)

        Base.metadata.create_all(engine)
        self.sets, self.items, self.bank, self.issues = DailySet, Item, Task, Issue
        self.user = NS(id=UID, role="student", is_authenticated=True)
        self.context = {"status": "no_olympiad"}
        self.cycle = {"active": True, "current_theme": TOPIC}
        self.probe, self.rest, self.method, self.probnik = True, False, False, None
        self.grade = 9
        self.credit = dict(active=False, tasks_remaining=3, tasks_limit=3, usage_date=DAY.isoformat())
        self.limits = NS(daily_context=lambda _: self.credit.copy(), try_consume=Mock(return_value=True),
                         refund=Mock(), free_tasks_per_day=lambda: 3, free_ai_per_day=lambda: 1)
        self.direct = Mock(return_value={"items": [], "plan_missing": True})
        self.load = Mock(return_value=[])
        self.log = Mock()
        self.days = Mock(return_value=DAY)
        self.read = Mock(side_effect=lambda uid: dict(status="ready", daily_set_id=DailySet.query.first().id,
                                                     items=[dict(id=i.id) for i in Item.query.all()]))
        self.modules = {
            "flask": NS(render_template=lambda tpl, **kw: kw["data"]),
            "models": NS(BankIssue=Issue, User=NS(query=NS(get=lambda uid: self.user)),
                         ParentChildLink=NS(query=NS(filter_by=lambda **kw: NS(all=lambda: [])))),
            "models_curator": NS(CuratorState=NS(query=NS(filter_by=lambda **kw: NS(first=lambda: None)))),
            "curator.session_plan": NS(is_method_day=lambda uid: self.method),
            "curator.monthly_cycle": NS(apply_olympiad_cycle=lambda uid: None, get_cycle_info=lambda uid: self.cycle,
                                        build_or_get_cycle=Mock()),
            "daily_tasks.monthly_plan": NS(subtopic_title=lambda title: title),
            "daily_tasks.models": NS(DailyTaskSet=DailySet),
            "daily_tasks.formyla_bank": NS(get_tasks=self.load, has_rows=lambda: True),
            "services": NS(limits=self.limits, probnik_assign=NS(for_date=lambda *args: None)),
            "services.free_access": NS(free_access_for=lambda who: False, free_access_enabled=lambda: not self.credit["active"]),
            "services.probnik_daily": NS(get_probnik_day_data=lambda *args: self.probnik, PROBNIK_BANK_PREFIX="probnik:"),
            "services.security": NS(get_csrf_token=lambda: "fixture"),
            "services.ab": NS(log_limit_shown=lambda user: None),
            "services.daily_activity": NS(recent_daily_activity=lambda uid: {}),
            "services.daily_bank_source": daily_bank_source,
            "services.daily_debt": NS(refresh_debt_for_user=lambda uid: None),
            "services.daily_olympiad": NS(daily_context=lambda uid: self.context, focus_choices=lambda *args: [],
                                          practice_options=lambda *a: [], user_cycle_grade=lambda uid: self.grade),
            "services.theme_probe": NS(has_active_probe=lambda uid: False, get_active_probe_theme=lambda uid: None),
            "services.pilot": NS(can_take_theme_test=lambda user: self.probe),
            "services.level_engine": NS(get_state=lambda uid: {}, get_level_by_theme=lambda uid: {}),
            "services.theme_registry": NS(theme_title=lambda key: "Многочлены"),
            "services.daily_bank_link": NS(item_spec=lambda *args, **kw: "{}", lock_daily_issuance=Mock()),
        }

        def isolated_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name in self.modules:
                return self.modules[name]
            if name in ("json", "datetime"):
                return builtins.__import__(name, globals, locals, fromlist, level)
            raise AssertionError("Unexpected import " + name)

        env = dict(__builtins__=dict(vars(builtins), __import__=isolated_import), current_user=self.user,
                   json=json, db=NS(session=session), DailyTaskSet=DailySet, DailyTaskItem=Item, DailyTaskBank=Task,
                   BankIssue=Issue, datetime=FixedTime, MSK_TZ=timezone(timedelta(hours=3)), logger=self.log,
                   build_daily_set=self.direct, _current_context=lambda uid: None,
                   today_in_user_tz=self.days, _theme_for_day=lambda *args: TOPIC,
                   _session_plan_ctx=lambda uid: {"today_rest": self.rest},
                   _hide_unanswered_solutions=lambda data: None, _attach_debt=lambda *args: None,
                   check_streak_on_open=lambda *args: None, can_take_theme_test=lambda user: self.probe,
                   _bank_progress=lambda uid, tasks: {"completed": 0, "total": len(tasks)},
                   _serialize_bank_items=lambda uid, tasks: [{"id": t.id} for t in tasks],
                   _get_daily_tasks_count=lambda uid: 5, _get_route_ceiling=lambda uid: 3,
                   _get_level_state=lambda uid: {}, _get_allowed_difficulty=lambda *args: [3],
                   _get_seen_task_ids=lambda uid: set(), _get_onboarding=lambda uid: None,
                   _is_expired=lambda row: False, _set_expires_at=lambda row: None, DAILY_SET_TTL=timedelta(days=1),
                   _build_monthly_plan_data=lambda *args: None,
                   get_or_create_streak=lambda uid: NS(current_streak=0, max_streak=0, days_off_available=0),
                   services=NS(top_up_undersized_set_for_paid=lambda user: 0, get_daily_tasks=self.read))
        bind("services/bank_daily.py", ["dashboard_practice", "_issued_dashboard_tasks", "bank_issues_for_day"], env)
        bind("services/daily_task_rotation.py", ["_student_task", "_saved_bank_set", "_saved_daily_set", "pick_daily_set"], env)
        self.rotation = Mock(wraps=env["pick_daily_set"])
        self.modules.update({"services.bank_daily": NS(dashboard_practice=env["dashboard_practice"],
                                                     bank_issues_for_day=env["bank_issues_for_day"]),
                             "services.daily_task_rotation": NS(pick_daily_set=self.rotation)})
        bind("daily_tasks/routes.py", ["get_daily_tasks"], env)
        self.open = env["get_daily_tasks"]

    def issue(self, task=120, uid=UID, day=DAY, missing=False):
        if not missing:
            self.session.add(self.bank(id=task))
        self.session.add(self.issues(task_id=task, user_id=uid, issued_date=day, user_answer="7"))
        self.session.commit()

    def expect_failure(self, reason):
        data = self.open()
        self.assertEqual((data["status"], data["items"]), ("failed", []))
        self.assertNotIn("Сгенерировать", str(data))
        self.assertNotIn("PRIVATE", str(data))
        self.log.warning.assert_called_with("daily_tasks: no_set reason=%s", reason)
        return data

    def test_missed_cycle_no_active_theme_no_generation(self):
        self.cycle = {"active": False}
        self.expect_failure("missing_theme")
        self.load.assert_not_called()
        self.assertEqual(self.sets.query.count(), 0)
        self.rotation.assert_called_once_with(UID, force_regenerate=False, max_tasks=None)

    def test_applied_plan_can_be_empty_without_substituting_a_different_topic(self):
        self.context = {"status": "applied"}
        self.expect_failure("empty_topic")
        self.direct.assert_not_called()
        self.assertEqual([call.args[1] for call in self.load.call_args_list], ["Многочлены", TOPIC])
        self.assertEqual(self.issues.query.count(), 0)
        self.assertEqual(self.sets.query.count(), 0)

    def test_low_grade_is_not_forced_to_another_grade(self):
        self.grade = 4
        self.expect_failure("unsupported_grade")
        self.load.assert_not_called()

    def test_picker_exception_is_sanitized(self):
        self.load.side_effect = ValueError("PRIVATE")
        self.expect_failure("rotation_error")
        self.rotation.side_effect = ValueError("PRIVATE")
        self.expect_failure("rotation_exception")
        self.assertEqual(self.sets.query.count(), 0)

    def test_no_set_on_final_read_does_not_issue_another(self):
        self.session.add(self.sets(user_id=UID, target_date=DAY, status="ready"))
        self.session.commit()
        self.read.side_effect = lambda uid: {"status": "no_set", "daily_set_id": None}
        self.expect_failure("missing_on_read")
        self.rotation.assert_not_called()

    def test_missing_plan_reuses_bank_rows_in_issue_order(self):
        self.issue(48)
        self.issue(17)
        self.issue(11, uid=UID+1)
        self.issue(9, day=DAY-timedelta(days=1))
        for _ in range(2):
            data = self.open()
            self.assertEqual([i["id"] for i in data["items"]], [48,17])
            self.assertEqual(data["status"], "ready")
        self.rotation.assert_not_called()
        self.assertEqual(self.issues.query.filter_by(user_id=UID, issued_date=DAY).count(), 2)
        self.assertEqual(self.issues.query.filter_by(task_id=48).one().user_answer, "7")
        self.assertEqual(self.sets.query.count(), 0)

    def test_prior_issue_missing_task_does_not_issue_second_source(self):
        self.issue(missing=True)
        self.expect_failure("bank_already_issued")
        self.rotation.assert_not_called()

    def test_saved_bank_then_error_does_not_issue_other_source(self):
        def error_after_commit(*args, **kw):
            self.issue()
            raise ValueError("PRIVATE")

        self.direct.side_effect = error_after_commit
        self.expect_failure("bank_already_issued")
        self.rotation.assert_not_called()
        self.assertEqual(self.sets.query.count(), 0)
        self.assertEqual(self.issues.query.count(), 1)

    def test_original_gates_unchanged(self):
        self.user.role = "teacher"
        self.assertEqual(self.open()["status"], "teacher")
        self.user.role = "student"
        self.rest = True
        self.probnik = {"status": "ready", "probnik_code": "fixture"}
        self.assertEqual(self.open()["probnik_code"], "fixture")
        self.probnik = None
        self.assertEqual(self.open()["status"], "rest_day")
        self.rest = False
        self.cycle["blocked"] = True
        self.assertEqual(self.open()["status"], "blocked")
        self.method = True
        self.assertEqual(self.open()["status"], "method_day")
        self.direct.assert_not_called()
        self.rotation.assert_not_called()
        self.limits.try_consume.assert_not_called()

    def test_probe_requested_after_initial_checks(self):
        self.rotation.return_value = {"probe_required": True, "theme_id": TOPIC}
        self.assertEqual(self.open()["status"], "blocked")
        self.probe = False
        self.expect_failure("probe_required")
        self.assertEqual(self.sets.query.count(), 0)

    def test_empty_day_returns_single_unused_reservation(self):
        self.credit["active"] = True
        self.expect_failure("empty_topic")
        self.limits.try_consume.assert_called_once_with(UID, "free_tasks", 3, n=3, day=DAY.isoformat())
        self.limits.refund.assert_called_once_with(UID, "free_tasks", 3, day=DAY.isoformat())
        self.rotation.assert_called_once_with(UID, force_regenerate=False, max_tasks=3)

    def test_limit_rejected_before_both_sources(self):
        self.credit["active"] = True
        self.limits.try_consume.return_value = False
        data, status = self.open()
        self.assertEqual((data["status"],status), ("limit_reached",402))
        self.rotation.assert_not_called()
        self.direct.assert_not_called()

    def test_same_set_on_second_open(self):
        self.credit["active"] = True
        self.load.return_value = [{"task_text":"2+2","correct_answer":"4","level":2}]
        for _ in range(2):
            data = self.open()
            self.assertEqual((data["status"], len(data["items"])), ("ready", 1), self.log.mock_calls)
        self.limits.refund.assert_called_once_with(UID, "free_tasks", 2, day=DAY.isoformat())
        self.assertEqual(self.limits.try_consume.call_count,1)
        self.assertEqual(self.rotation.call_count,1)
        self.assertEqual((self.sets.query.count(),self.items.query.count(),self.issues.query.count()), (1,1,0))

    def test_date_rollover_before_rotation(self):
        self.credit["active"] = True
        self.days.side_effect = [DAY, DAY+timedelta(days=1)]
        self.expect_failure("date_changed")
        self.rotation.assert_not_called()
        self.limits.refund.assert_called_once_with(UID, "free_tasks", 3, day=DAY.isoformat())

    def test_missing_plan_does_not_convert_probnik_to_practice(self):
        self.issue(22)
        self.bank.query.filter_by(id=22).update({"subtopic": "probnik:fixture"})
        self.session.commit()
        self.expect_failure("bank_already_issued")
        self.rotation.assert_not_called()

    def test_recovery_requires_all_issued_bank_rows(self):
        self.issue(22)
        self.issue(28, missing=True)
        self.expect_failure("bank_already_issued")
        self.rotation.assert_not_called()

    def test_only_a_parent_does_not_get_a_student_error(self):
        self.user.role = "parent"
        self.assertEqual(self.open()["status"], "no_set")

    def test_incomplete_registration_of_earlier_source_never_disables_a_cap(self):
        self.credit.update(active=True, tasks_remaining=0)
        self.limits.try_consume.return_value = False
        data, status = self.open()
        self.assertEqual((data["status"], status), ("limit_reached", 402))
        self.direct.assert_not_called()
        self.rotation.assert_not_called()

    def test_second_blocked_check_releases_reservation(self):
        self.credit["active"] = True
        def cycle_changed(*args, **kwargs):
            self.cycle["blocked"] = True
            return {"items": [], "plan_missing": True}
        self.direct.side_effect = cycle_changed
        self.assertEqual(self.open()["status"], "blocked")
        self.rotation.assert_not_called()
        self.limits.refund.assert_called_once_with(UID, "free_tasks", 3, day=DAY.isoformat())

    def test_concurrent_writer_after_failed_selection_keeps_existing_result(self):
        def completed_elsewhere(*args, **kwargs):
            self.session.add(self.sets(user_id=UID, target_date=DAY, status="ready", id=11))
            self.session.add(self.items(daily_set_id=11, task_text="2 + 2", position=1))
            self.session.commit()
            raise ValueError("PRIVATE")
        self.rotation.side_effect = completed_elsewhere
        data = self.open()
        self.assertEqual((data["status"], data["daily_set_id"]), ("ready",11))
        self.assertEqual((len(data["items"]), self.rotation.call_count), (1,1))
