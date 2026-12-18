"""Admin funnel reports over in-memory fixtures, without the application or its database."""
import csv
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
import io
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from flask import Flask
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
START, END = date(2026, 1, 2), date(2026, 1, 3)
URL = "/?p=custom&from=2026-01-02&to=2026-01-03"


def _module(path):
    spec = spec_from_file_location(Path(path).stem, ROOT / path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def report(monkeypatch):
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.connection.driver_connection.executescript("""
                CREATE TABLE funnel_events (
                    id INTEGER PRIMARY KEY, user_id INTEGER, anon_id TEXT,
                    event TEXT, created_at TIMESTAMP, props TEXT DEFAULT '{}');
                CREATE TABLE orders (
                    id TEXT PRIMARY KEY, payer_user_id INTEGER, beneficiary_user_id INTEGER,
                    yookassa_payment_id TEXT, paid_at TIMESTAMP, created_at TIMESTAMP,
                    status TEXT, is_test BOOLEAN, currency TEXT, plan_code TEXT, amount INTEGER);
                INSERT INTO funnel_events (user_id, anon_id, event, created_at) VALUES
                    (7, NULL, 'visit', '2026-01-02 07:00:00'),
                    (7, NULL, 'visit', '2026-01-02 07:30:00'),
                    (NULL, '7', 'visit', '2026-01-02 07:00:00'),
                    (NULL, '7', 'visit', '2026-01-02 21:00:00'),
                    (NULL, NULL, 'visit', '2026-01-02 07:00:00'),
                    (7, NULL, 'limit_hit', '2026-01-02 20:59:59.999999'),
                    (7, NULL, 'limit_shown', '2026-01-02 20:59:59'),
                    (1, NULL, 'signup', '2026-01-01 21:00:00'),
                    (1, NULL, 'intake_done', '2026-01-02 19:00:00'),
                    (1, NULL, 'first_task_solved', '2026-01-02 21:00:00'),
                    (2, NULL, 'signup', '2026-01-02 08:00:00'),
                    (2, NULL, 'intake_done', '2026-01-02 08:00:00'),
                    (2, NULL, 'first_task_solved', '2026-01-02 08:00:00'),
                    (3, NULL, 'intake_done', '2026-01-02 08:00:00'),
                    (3, NULL, 'signup', '2026-01-02 08:00:00'),
                    (3, NULL, 'first_task_solved', '2026-01-02 09:00:00'),
                    (4, NULL, 'signup', '2026-01-02 08:00:00'),
                    (4, NULL, 'intake_done', '2026-01-02 08:05:00'),
                    (4, NULL, 'first_task_solved', '2026-01-02 08:04:59.999999'),
                    (5, NULL, 'signup', '2026-01-01 20:59:59.999999'),
                    (5, NULL, 'intake_done', '2026-01-02 15:05:00'),
                    (5, NULL, 'first_task_solved', '2026-01-02 16:00:00'),
                    (6, NULL, 'signup', '2026-01-02 15:00:00'),
                    (6, NULL, 'intake_done', '2026-01-02 15:05:00'),
                    (6, NULL, 'first_task_solved', '2026-01-02 15:30:00'),
                    (7, NULL, 'intake_done', '2026-01-03 14:00:00'),
                    (8, NULL, 'signup', '2026-01-03 21:00:00');
                INSERT INTO orders (id, payer_user_id, beneficiary_user_id, paid_at, is_test, status, currency) VALUES
                    ('first', 1, 1, '2026-01-02 21:00:00.000001', 0, 'paid', 'RUB'),
                    ('again', 1, 1, '2026-01-03 11:00:00', 0, 'paid', 'RUB'),
                    ('tie', 2, 2, '2026-01-02 08:00:00.000000', 0, 'paid', 'RUB'),
                    ('family', 66, 6, '2026-01-02 15:40:00', 0, 'paid', 'RUB'),
                    ('test-order', 6, 6, '2026-01-02 15:50:00', 1, 'paid', 'RUB'),
                    ('unlinked', NULL, 6, '2026-01-02 15:50:00', 0, 'paid', 'RUB');
                PRAGMA query_only=ON;
            """)
        with Session(engine) as session:
            db = SimpleNamespace(session=session, engine=engine)
            monkeypatch.setitem(sys.modules, "models", SimpleNamespace(db=db))
            monkeypatch.setitem(sys.modules, "services.payment_stats", _module("services/payment_stats.py"))
            stats = _module("routes/admin_stats.py")
            app = Flask(__name__)
            app.testing = True
            app.jinja_loader = ChoiceLoader([
                DictLoader({"admin/stats_base.html": "{% block stats_content %}{% endblock %}"}),
                FileSystemLoader(str(ROOT / "templates")),
            ])
            app.add_url_rule("/", "report", lambda: stats.view_funnel({}))
            yield stats, app.test_client()
    finally:
        engine.dispose()


def test_ordered_steps_keep_same_signup_cohort_and_require_same_payer(report):
    stats, _ = report
    path = stats.funnel_transitions(START, END)
    assert [(s["event"], s["reached"], s["eligible"], s["pct"]) for s in path] == [
        ("signup", 5, None, None),
        ("intake_done", 4, 5, 80.0),
        ("first_task_solved", 3, 4, 75.0),
        ("payment_success", 1, 3, 33.3),
    ]
    # A different payer, a simultaneous payment and a test payment do not advance the path.
    assert stats.funnel_transitions(START, START)[-1]["reached"] == 0


def test_independent_audience_and_daily_counts_are_distinct(report):
    stats, _ = report
    totals = stats.funnel_counts(START, END)
    assert totals["visit"] == 2 and totals["signup"] == 5
    assert totals["intake_done"] == 7 and totals["first_task_solved"] == 6
    assert totals["payment_success"] == 4 and totals["limit_hit"] == 1
    days = stats.funnel_by_day(START, END)
    assert days[str(START)]["visit"] == 2 and days[str(END)]["visit"] == 1
    assert days[str(END)]["payment_success"] == 1
    assert days[str(START)]["limit_hit"] == 1 and not days[str(END)].get("limit_hit")


def test_csv_exports_same_totals_days_and_transition_denominators_as_html(report):
    stats, client = report
    html = client.get(URL).get_data(as_text=True)
    assert "Общий охват за период" in html and "Переходы после регистрации" in html
    assert "80.0%" in html and "75.0%" in html and "33.3%" in html
    assert "От посетителей" not in html and "140.0%" not in html
    legacy = client.get(URL + "&csv=1")
    days = list(csv.DictReader(io.StringIO(legacy.data.decode("utf-8-sig")), delimiter=";"))
    assert [r["day"] for r in days] == ["2026-01-02", "2026-01-03"]
    assert list(days[0]) == ["day", "visit", "signup", "intake_done", "first_task_solved", "payment_success"]
    csv_result = client.get(URL + "&csv=1&summary=1")
    assert csv_result.mimetype == "text/csv"
    rows = list(csv.DictReader(io.StringIO(csv_result.data.decode("utf-8-sig")), delimiter=";"))
    assert [r["scope"] for r in rows] == ["day", "day", "period"]
    total = rows[-1]
    assert (total["from_msk"], total["to_msk"]) == (str(START), str(END))
    assert "visit_pct" not in total and "signup_pct" not in total
    for key, n in stats.funnel_counts(START, END).items():
        assert int(total[key]) == n
    for row in rows[:-1]:
        assert row["intake_done_reached"] == row["payment_success_pct"] == ""
        for key, n in stats.funnel_by_day(START, END)[row["day"]].items():
            assert int(row[key]) == n
    for step in stats.funnel_transitions(START, END)[1:]:
        for field in ("reached", "eligible", "pct"):
            assert total[f"{step['event']}_{field}"] == str(step[field])


def test_empty_denominator_is_unknown_not_zero(report):
    stats, client = report
    path = stats.funnel_transitions(END, END)
    assert path[1]["eligible"] == 0 and path[1]["pct"] is None
    data = client.get("/?p=custom&from=2026-01-03&to=2026-01-03&csv=1&summary=1")
    row = list(csv.DictReader(io.StringIO(data.data.decode("utf-8-sig")), delimiter=";"))[-1]
    assert row["intake_done"] == "1"
    assert row["intake_done_eligible"] == "0" and row["intake_done_pct"] == ""
