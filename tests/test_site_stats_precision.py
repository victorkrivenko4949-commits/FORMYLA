"""Time credit regression on synthetic data. No app, real database or credentials."""
import struct
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from services import site_stats


def test_postgres_beat_ddl_uses_double_precision(monkeypatch):
    # Inspect the SQL selected by the real PostgreSQL branch without connecting.
    session = MagicMock()
    engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    monkeypatch.setattr(site_stats, "_db", lambda: SimpleNamespace(session=session, engine=engine))
    monkeypatch.setattr(site_stats, "_tables_ready", False)
    site_stats.ensure_tables()
    statements = [" ".join(str(c.args[0]).split()) for c in session.execute.call_args_list]
    ddl, = [s for s in statements if s.startswith("CREATE TABLE IF NOT EXISTS site_time_beat ")]
    assert "last_beat DOUBLE PRECISION NOT NULL DEFAULT 0" in ddl
    assert not any(s.startswith("ALTER TABLE") for s in statements)


@pytest.mark.parametrize(
    ("simulate_old_pg_real", "credits"),
    [(False, [20, 20, 20, 3]), (True, [20, 0, 0, 0])],
)
def test_credit_time_epoch_precision_and_elapsed_cap(monkeypatch, simulate_old_pg_real, credits):
    # PostgreSQL REAL is binary32. SQLite REAL and PostgreSQL DOUBLE PRECISION
    # preserve the binary64 timestamp. Emulate only the old column's rounding.
    engine = sa.create_engine("sqlite://")
    t0 = 1767261640.125
    clock = SimpleNamespace(time=lambda: t0)
    monkeypatch.setattr(site_stats, "time", clock)
    monkeypatch.setattr(site_stats, "_tables_ready", False)
    streak = SimpleNamespace(credit_streak_day=None, STREAK_TIME_MIN_SEC=1200)
    monkeypatch.setitem(sys.modules, "services.streak_service", streak)
    try:
        with Session(engine) as session:
            db = SimpleNamespace(engine=engine, session=session)
            monkeypatch.setattr(site_stats, "_db", lambda: db)
            session.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY, site_seconds_total INTEGER)"))
            session.execute(sa.text("INSERT INTO users VALUES (42, 0)"))
            site_stats.ensure_tables()
            columns = session.execute(sa.text("PRAGMA table_info(site_time_beat)")).all()
            assert {row[1]: row[2] for row in columns}["last_beat"] == "REAL"
            observed = []
            for delta in (0, 20, 40, 40.875):
                now = t0 + delta
                clock.time = lambda: now
                result = site_stats.credit_time(42, "daily", 20, "/daily_tasks/")
                observed.append(result["credited"])
                ts = session.scalar(sa.text("SELECT last_beat FROM site_time_beat WHERE user_id = 42"))
                assert ts == now
                if simulate_old_pg_real:
                    rounded, = struct.unpack("!f", struct.pack("!f", ts))
                    assert rounded == 1767261696.0
                    session.execute(sa.text("UPDATE site_time_beat SET last_beat = :ts"), {"ts": rounded})
                    session.commit()
            assert observed == credits
            # The last request is only 0.875 s later. Elapsed time + 3 s grace
            # still caps it at int(3.875) = 3 s, below the requested 20 s.
            totals = site_stats.user_totals(42)
            assert totals["general"] == totals["daily"] == sum(credits)
    finally:
        engine.dispose()


def test_failed_commit_never_confirms_unrecorded_seconds(monkeypatch):
    engine = sa.create_engine("sqlite://")
    monkeypatch.setattr(site_stats, "_tables_ready", False)
    monkeypatch.setitem(sys.modules, "services.streak_service",
                        SimpleNamespace(credit_streak_day=None, STREAK_TIME_MIN_SEC=1200))
    with Session(engine) as session:
        db = SimpleNamespace(engine=engine, session=session)
        monkeypatch.setattr(site_stats, "_db", lambda: db)
        session.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY, site_seconds_total INTEGER)"))
        session.execute(sa.text("INSERT INTO users VALUES (42, 0)"))
        site_stats.ensure_tables()
        with monkeypatch.context() as m:
            m.setattr(session, "commit", MagicMock(side_effect=RuntimeError("test rollback")))
            failed = site_stats.credit_time(42, "daily", 10)
        assert failed["credited"] == failed["totals"]["general"] == 0
        assert session.scalar(sa.text("SELECT COUNT(*) FROM site_time_sections")) == 0
        assert session.scalar(sa.text("SELECT COUNT(*) FROM site_time_beat")) == 0
        retry = site_stats.credit_time(42, "daily", 10)
        assert retry["credited"] == retry["totals"]["general"] == 10
    engine.dispose()
