"""Two parallel student requests, with independent sessions on a disposable DB.

SQLite always runs. Set FORMYLA_TEST_PGBIN to a directory with initdb and
pg_ctl to run the same checks against a temporary loopback PostgreSQL instance.
No existing database credentials, tables or application server are used.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime
import os
from pathlib import Path
import secrets
import shutil
import socket
import tempfile
import subprocess
import threading
from types import SimpleNamespace

import pytest
from flask import Flask
from sqlalchemy import event
from sqlalchemy.engine import URL

from models import BankIssue, DailyTaskBank, User, db
from models_curator import CuratorState
from daily_tasks.models import DailyTaskItem, DailyTaskSet
from services import bank_daily
from services.daily_bank_link import claim_bank_answer, claim_set_answer, credit_answer


@contextmanager
def pg_directory():
    # Windows initdb starts a restricted subprocess. A pytest directory
    # created with mode 0700 can be unreadable by that subprocess.
    parent = Path(tempfile.gettempdir()).resolve()
    name = "formyla-db-" + secrets.token_hex(16)
    root = parent / name
    if os.name == "nt":
        root.mkdir()
    else:
        root.mkdir(mode=0o700)
    try:
        yield root
    finally:
        if root.resolve() != parent / name or root.is_symlink():
            raise RuntimeError("The temporary database path changed")
        shutil.rmtree(root)


@contextmanager
def temporary_pg(root):
    """Only start an explicitly configured local server on an ephemeral port."""
    bin_dir = Path(os.environ["FORMYLA_TEST_PGBIN"]).resolve(strict=True)
    data = root / "cluster"
    pwfile = root / "pw"
    password = secrets.token_hex(24)
    pwfile.write_text(password + "\n", encoding="ascii")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}

    def run(program, *args):
        executable = bin_dir / (program + (".exe" if os.name == "nt" else ""))
        # A long-lived postgres process can inherit pipes on Windows.
        # Keep the launcher's output in a temporary file instead.
        output = root / "startup.log"
        with output.open("ab") as log:
            result = subprocess.run([executable, "-D", data, *args], cwd=bin_dir,
                                    env=env, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=60)
        if result.returncode:
            raise RuntimeError(output.read_text(errors="replace")[-1200:])

    try:
        run("initdb", "--username=fmtest", "--auth=scram-sha-256",
            "--pwfile=" + str(pwfile), "--locale=C", "--encoding=UTF8", "--no-sync")
    finally:
        pwfile.unlink(missing_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    options = (f"-h 127.0.0.1 -p {port} -c unix_socket_directories= "
               "-c statement_timeout=15000 -c lock_timeout=10000")
    try:
        run("pg_ctl", "-l", root / "pg.log", "-t", "30", "-w", "-o", options, "start")
        yield URL.create("postgresql+psycopg2", "fmtest", password, "127.0.0.1", port, "postgres")
    finally:
        if (data / "postmaster.pid").exists():
            run("pg_ctl", "-t", "30", "-w", "-m", "fast", "stop")


@contextmanager
def isolated_app(uri):
    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI=uri,
                      SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    with app.app_context():
        models = [User, CuratorState, DailyTaskBank, BankIssue, DailyTaskSet, DailyTaskItem]
        engine = db.engine
        tables = {m.__table__ for m in models}
        pending = list(tables)
        while pending:
            for fk in pending.pop().foreign_keys:
                if fk.column.table not in tables:
                    tables.add(fk.column.table)
                    pending.append(fk.column.table)
        db.metadata.create_all(engine, tables=list(tables))
    try:
        yield app
    finally:
        engine.dispose()


@pytest.fixture(scope="module", params=("sqlite", "postgresql"))
def isolated(request, tmp_path_factory):
    root = tmp_path_factory.mktemp("parallel_daily")
    if request.param == "postgresql":
        if not os.environ.get("FORMYLA_TEST_PGBIN"):
            pytest.skip("Set FORMYLA_TEST_PGBIN to opt in to local PostgreSQL")
        with pg_directory() as folder, temporary_pg(folder) as uri, isolated_app(uri) as app:
            yield app
    else:
        with isolated_app("sqlite:///" + (root / "db.sqlite").as_posix()) as app:
            yield app


def student(app):
    with app.app_context():
        user = User(email=f"parallel-{secrets.token_hex(6)}@example.invalid",
                    nickname=f"parallel-{secrets.token_hex(4)}", role="student", experience_points=8,
                    total_problems_solved=2)
        db.session.add(user)
        db.session.commit()
        return user.id


def bank_tasks(topic, count):
    tasks = [DailyTaskBank(subtopic=topic, section="algebra", level=3, position=i,
                           statement=f"Задача {i} о многочлене", answer="4",
                           solution="Разложим на множители.", source_model="test")
             for i in range(1, count + 1)]
    db.session.add_all(tasks)
    db.session.flush()
    return tasks


def parallel(app, action):
    def run(number):
        with app.app_context():
            return action(number)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, i) for i in range(2)]
        return [f.result(timeout=30) for f in futures]


def test_last_chat_slot_cannot_be_used_twice(isolated):
    from threading import Barrier
    from models import CuratorChatMessage
    from services.curator_limits import ChatLimit, reserve_message

    uid = student(isolated)
    with isolated.app_context():
        CuratorChatMessage.__table__.create(db.engine, checkfirst=True)
        db.session.add_all(CuratorChatMessage(user_id=uid, role="user", content="test")
                           for _ in range(199))
        db.session.commit()

    barrier = Barrier(2)

    def send(number):
        barrier.wait(timeout=10)
        try:
            reserve_message(uid, "test", image=bool(number))
        except ChatLimit:
            return False
        return True

    assert sorted(parallel(isolated, send)) == [False, True]
    with isolated.app_context():
        assert CuratorChatMessage.query.filter_by(user_id=uid).count() == 200


DAY = date(2026, 12, 19)


@pytest.mark.parametrize("source", ["bank", "set"])
@pytest.mark.parametrize("same_task", [True, False])
def test_parallel_answers(isolated, source, same_task):
    uid = student(isolated)
    with isolated.app_context():
        if source == "bank":
            model, claim = BankIssue, claim_bank_answer
            rows = [BankIssue(user_id=uid, task_id=t.id, issued_date=DAY,
                              subtopic=t.subtopic, level=3)
                    for t in bank_tasks(f"topic-{uid}", 2)]
        else:
            model, claim = DailyTaskItem, claim_set_answer
            daily = DailyTaskSet(user_id=uid, target_date=DAY, status="ready")
            db.session.add(daily)
            db.session.flush()
            rows = [DailyTaskItem(daily_set_id=daily.id, position=i,
                                  task_text=f"Пример {i}", correct_answer="4")
                    for i in (1, 2)]
        db.session.add_all(rows)
        db.session.commit()
        ids = [r.id for r in rows]

    ready = threading.Barrier(2, timeout=10)

    def answer(n):
        row = db.session.get(model, ids[0 if same_task else n])
        user = db.session.get(User, uid)
        assert user.experience_points == 8 and row.user_answer is None
        ready.wait()
        value = ("4", "4.0")[n]
        if not claim(row, value):
            db.session.rollback()
            return None
        row.is_correct = True
        row.answered_at = datetime.utcnow()
        credit_answer(row, uid)
        db.session.commit()
        return value

    outcomes = parallel(isolated, answer)
    winners = [v for v in outcomes if v]
    expected = 1 if same_task else 2
    assert len(winners) == expected
    with isolated.app_context():
        user = db.session.get(User, uid)
        assert user.experience_points == 8 + 5 * expected
        assert user.total_problems_solved == 2 + expected
        saved = [db.session.get(model, pk) for pk in ids]
        assert [row.user_answer for row in saved if row.xp_awarded] == winners
        if same_task:
            assert saved[1].user_answer is None


@pytest.mark.parametrize("top_up", [False, True])
def test_parallel_first_assignment(isolated, monkeypatch, top_up):
    uid = student(isolated)
    topic = f"practice-{uid}"
    with isolated.app_context():
        tasks = bank_tasks(topic, 14)
        if top_up:
            first = tasks[0].id
            db.session.add(BankIssue(user_id=uid, task_id=first, subtopic=topic,
                                     level=3, issued_date=DAY, user_answer="4", is_correct=True))
        db.session.commit()
        engine = db.engine
    monkeypatch.setenv("FORMYLA_FREE_ACCESS", "1")
    monkeypatch.setattr(bank_daily, "get_active_subtopics",
                        lambda user: ([SimpleNamespace(subtopic=topic)], {}))
    monkeypatch.setattr(bank_daily, "user_level", lambda user, title: 3)
    monkeypatch.setattr("services.daily_task_rotation._context_json", lambda user: None)
    ready = threading.Barrier(2, timeout=10)
    local = threading.local()

    def before_lock(conn, cursor, statement, params, context, many):
        sql = statement.upper()
        if ("FOR UPDATE" in sql or "BEGIN IMMEDIATE" in sql) and not getattr(local, "seen", False):
            local.seen = True
            ready.wait()

    def issue(n):
        result = bank_daily.build_daily_set(uid, DAY, max_items=None if top_up else 5)
        assert getattr(local, "seen", False)
        return [row.id for row in result["items"]]

    event.listen(engine, "before_cursor_execute", before_lock)
    try:
        left, right = parallel(isolated, issue)
    finally:
        event.remove(engine, "before_cursor_execute", before_lock)
    assert ready.n_waiting == 0 and not ready.broken
    assert len(left) == 5 and left == right
    with isolated.app_context():
        assigned = BankIssue.query.filter_by(user_id=uid, issued_date=DAY).order_by(BankIssue.id)
        assert [row.task_id for row in assigned] == left
        if top_up:
            assert left[0] == first and assigned.first().user_answer == "4"


@pytest.mark.parametrize("curator_tab", [False, True])
def test_parallel_rotation(isolated, monkeypatch, curator_tab):
    """Simultaneous first visits, including a concurrent curator assignment."""
    from curator import monthly_cycle
    from daily_tasks import formyla_bank
    from services import daily_olympiad, daily_task_rotation as rotation, level_engine

    uid = student(isolated)
    ready = threading.Barrier(2, timeout=10)

    def task_count(user_id):
        # Both sessions saw no set before either session could save it.
        ready.wait()
        return 2

    today = rotation.datetime.now(rotation.MSK_TZ).date()
    if curator_tab:
        topic = f"parallel-plan-{uid}"
        with isolated.app_context():
            bank_tasks(topic, 8)
            db.session.commit()

        def assignments(user):
            ready.wait()
            return [SimpleNamespace(subtopic=topic)], {}

        monkeypatch.setattr(bank_daily, "get_active_subtopics", assignments)
        monkeypatch.setattr(bank_daily, "user_level", lambda user, title: 3)
        monkeypatch.setattr(rotation, "_context_json", lambda user: None)
    monkeypatch.setattr(monthly_cycle, "get_cycle_info",
                        lambda user: {"active": True, "current_theme": "G9_T07"})
    monkeypatch.setattr(rotation, "_get_daily_tasks_count", task_count)
    monkeypatch.setattr(rotation, "_get_route_ceiling", lambda user: 3)
    monkeypatch.setattr(rotation, "_get_level_state", lambda user: {})
    monkeypatch.setattr(rotation, "_get_allowed_difficulty", lambda *args: [3])
    monkeypatch.setattr(rotation, "_get_seen_task_ids", lambda user: set())
    monkeypatch.setattr(rotation, "_get_onboarding", lambda user: {"grade": 9})
    monkeypatch.setattr(rotation, "_current_context", lambda user: None)
    monkeypatch.setattr(daily_olympiad, "user_cycle_grade", lambda user: 9)
    monkeypatch.setattr(level_engine, "get_level_by_theme", lambda user: {})
    monkeypatch.setattr(level_engine, "get_state", lambda user: {"mu": 3})
    monkeypatch.setattr(formyla_bank, "has_rows", lambda: True)
    monkeypatch.setattr(formyla_bank, "get_tasks", lambda *a, **k: [
        {"task_text": f"Пример {i}", "correct_answer": "4", "solution": "2 + 2 = 4",
         "level": 3, "position": i} for i in [3, 5]
    ])

    def issue(n):
        if curator_tab and n == 1:
            built = bank_daily.build_daily_set(uid, today)
            if built["items"]:
                return [("bank", item.id) for item in built["items"]]
            assert built["plan_missing"]
        return [(t["task_source"], t["task_id"]) for t in rotation.pick_daily_set(uid)["tasks"]]

    left, right = parallel(isolated, issue)
    assert left and left == right
    with isolated.app_context():
        saved = DailyTaskSet.query.filter_by(user_id=uid).one_or_none()
        direct = BankIssue.query.filter_by(user_id=uid).order_by(BankIssue.id).all()
        if direct:
            assert curator_tab and saved is None and len(direct) == 5
            assert left == [("bank", row.task_id) for row in direct]
        else:
            assert saved and len(left) == 2
            assert left == [("set", item.id) for item in saved.items.all()]
