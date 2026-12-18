"""Launch and A/B reports on a read-only synthetic SQLite database, without app.py."""
from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
D7_END = datetime(2026, 1, 8, 21, tzinfo=UTC)  # 9 January midnight in Moscow


def _module(path):
    spec = spec_from_file_location(Path(path).stem, ROOT / path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def reports(monkeypatch):
    engine = sa.create_engine("sqlite://")
    try:
        with engine.connect() as conn:
            conn.connection.driver_connection.executescript("""
                CREATE TABLE ab_cohort (
                    experiment_id TEXT, user_id INTEGER, cohort TEXT,
                    assigned_at TIMESTAMP, first_limit_shown_at TIMESTAMP,
                    PRIMARY KEY (experiment_id, user_id));
                CREATE TABLE daily_task_sets (id INTEGER PRIMARY KEY, user_id INTEGER, target_date DATE);
                CREATE TABLE daily_task_items (
                    id INTEGER PRIMARY KEY, daily_set_id INTEGER, user_answer TEXT, answered_at TIMESTAMP);
                CREATE TABLE bank_issues (
                    id INTEGER PRIMARY KEY, user_id INTEGER, user_answer TEXT, answered_at TIMESTAMP);
                CREATE TABLE orders (
                    beneficiary_user_id INTEGER, paid_at TIMESTAMP, is_test BOOLEAN, status TEXT, created_at TIMESTAMP);
                CREATE TABLE funnel_events (user_id INTEGER, event TEXT, props TEXT, created_at TIMESTAMP);

                INSERT INTO ab_cohort VALUES
                    ('exp', 1, 'limits', '2026-01-01 09:00:00', NULL),
                    ('exp', 2, 'limits', '2026-01-01 09:00:00', NULL),
                    ('exp', 3, 'limits', '2026-01-01 09:00:00', NULL),
                    ('exp', 4, 'limits', '2026-01-01 20:59:59', NULL),
                    ('exp', 5, 'control', '2026-01-01 21:00:00', NULL),
                    ('other', 3, 'control', '2026-01-01 09:00:00', NULL),
                    ('other', 6, 'limits', '2026-01-01 09:00:00', NULL);
                INSERT INTO daily_task_sets VALUES
                    (102, 2, '2026-01-07'), (103, 3, '2026-01-08'),
                    (104, 4, '2026-01-08'), (105, 5, '2026-01-02');
                INSERT INTO daily_task_items VALUES
                    (1, 102, 'a', '2026-01-08 10:14:59.999999'),
                    (2, 103, 'b', '2026-01-08 10:00:00'),
                    (3, 103, 'c', '2026-01-08 10:05:00'),
                    (4, 104, NULL, '2026-01-08 10:00:00'),
                    (5, 104, 'before assignment', '2026-01-01 20:59:58.999999'),
                    (6, 105, 'at assignment', '2026-01-01 21:00:00');
                INSERT INTO bank_issues VALUES
                    (1, 1, 'direct', '2026-01-07 21:00:00'),
                    (2, 3, 'another task', '2026-01-08 10:00:00'),
                    (3, 4, NULL, '2026-01-08 09:05:00'),
                    (4, 4, 'incomplete', NULL),
                    (5, 4, 'D8', '2026-01-08 21:00:00'),
                    (6, 5, 'D7', '2026-01-09 20:59:59.999999'),
                    (7, 6, 'outside experiment', '2026-01-08 10:15:00'),
                    (8, 7, 'previous day', '2026-01-07 20:59:59.999999');
                PRAGMA query_only=ON;
            """)
            db = SimpleNamespace(session=conn, engine=engine, inspect=sa.inspect)
            monkeypatch.setitem(sys.modules, "models", SimpleNamespace(db=db))
            monkeypatch.setenv("PAYWALL_EXPERIMENT_ID", "exp")
            # No application model imports, auto-registration or network calls.
            routes = ModuleType("routes")
            routes.ab = _module("routes/ab.py")
            monkeypatch.setitem(sys.modules, "routes", routes)
            monkeypatch.setitem(sys.modules, "routes.ab", routes.ab)
            yield routes.ab, _module("services/launch_metrics.py")
    finally:
        engine.dispose()


def test_experiment_counts_all_answers_once_and_d7_only_when_mature(reports):
    ab, _ = reports
    report = ab.build_report("exp", D7_END)
    limits = report["groups"]["limits"]
    assert limits["assigned"] == 4 and limits["active_7d"] == 3
    # Direct bank, old debt, three distinct tasks for one student on the same day.
    assert limits["tasks_total_7d"] == 5 and limits["tasks_per_assigned"] == 1.25
    assert (limits["d7_retained"], limits["d7_eligible"]) == (3, 4)
    previous = ab.build_report("exp", D7_END - timedelta(microseconds=1))["groups"]["limits"]
    assert (previous["d7_retained"], previous["d7_eligible"]) == (None, 0)
    # D8 does not extend the existing D0–D7 activity window.
    later = ab.build_report("exp", D7_END + timedelta(days=1))["groups"]["limits"]
    assert later["tasks_total_7d"] == 5 and later["active_7d"] == 3


def test_assignment_dates_and_cohort_membership_unchanged(reports):
    ab, _ = reports
    report = ab.build_report("exp", D7_END)
    assert report["daily"] == [
        {"date": "2026-01-01", "limits": 4, "control": 0},
        {"date": "2026-01-02", "limits": 0, "control": 1},
    ]
    control = report["groups"]["control"]
    assert (control["active_7d"], control["tasks_total_7d"]) == (1, 1)
    assert (control["d7_retained"], control["d7_eligible"]) == (None, 0)
    later = ab.build_report("exp", D7_END + timedelta(days=1))["groups"]["control"]
    assert (later["d7_retained"], later["d7_eligible"]) == (1, 1)
    assert later["tasks_total_7d"] == 2


def test_global_dau_uses_answer_time_distinct_students_and_half_open_msk_window(reports):
    _, launch = reports
    as_of = datetime(2026, 1, 8, 10, 15, tzinfo=UTC)
    def dau(now):
        return launch.experiment(launch.msk_now(now))["dau_today"]
    assert dau(as_of) == 3  # direct bank + previous debt + one student answering three tasks
    assert dau(as_of + timedelta(microseconds=1)) == 4  # global DAU includes other experiments
    assert dau(D7_END) == 0
    assert dau(D7_END + timedelta(microseconds=1)) == 1


def test_answer_query_compiles_for_postgresql_without_connection(reports):
    ab, _ = reports
    sql = sa.text(ab.DAILY_ANSWERS_SQL).compile(dialect=postgresql.dialect())
    assert set(sql.params) == {"lo", "hi"}
    assert "UNION ALL" in str(sql)
