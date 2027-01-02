"""Only synthetic SQLite data. Run with python -m pytest --noconftest tests/test_daily_funnel.py."""
import sqlite3
from datetime import date, datetime, timezone

import pytest
from sqlalchemy.exc import OperationalError

from scripts.daily_funnel import read_only, report, weekly_summary


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / 'students.db'
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE users(id INTEGER, created_at TIMESTAMP, role TEXT, is_guest BOOLEAN);
        CREATE TABLE daily_task_sets(id INTEGER, user_id INTEGER, generated_at TIMESTAMP);
        CREATE TABLE daily_task_items(daily_set_id INTEGER, answered_at TIMESTAMP, is_correct BOOLEAN);
        CREATE TABLE bank_issues(user_id INTEGER, created_at TIMESTAMP, answered_at TIMESTAMP, is_correct BOOLEAN);
        CREATE TABLE page_views(user_id INTEGER, path TEXT, created_at TIMESTAMP);
        CREATE TABLE funnel_events(id INTEGER PRIMARY KEY, user_id INTEGER, event TEXT, created_at TIMESTAMP);
        CREATE TABLE site_time_sections(user_id INTEGER, section TEXT, day DATE, seconds INTEGER);
        INSERT INTO users VALUES
            (1, '2026-12-01 10:00:00', 'student', 0),
            (2, '2026-11-30 21:00:00', 'student', 0),
            (3, '2026-12-01 21:40:00', 'student', 0),
            (4, '2026-12-07 21:00:00', 'student', 0),
            (5, '2026-12-08 19:00:00', 'student', 0),
            (6, '2026-12-01 10:00:00', 'student', 1),
            (7, '2026-12-01 10:00:00', 'teacher', 0),
            (8, '2026-11-30 20:59:59', 'student', 0),
            (9, '2026-12-08 21:00:00', 'student', 0),
            (10, '2026-12-01 10:00:00', 'student', 0);
        ALTER TABLE users ADD COLUMN last_login TIMESTAMP;
        UPDATE users SET last_login = created_at WHERE id <> 10;
        INSERT INTO bank_issues VALUES
            (2, '2026-11-30 22:00:00', '2026-11-30 22:10:00', 0),
            (2, '2026-11-30 22:00:00', '2026-12-01 21:00:00', 1),
            (5, '2026-12-08 20:00:00', '2026-12-08 20:05:00', 1);
        INSERT INTO daily_task_sets VALUES
            (20, 2, '2026-11-30 22:05:00'),
            (30, 3, '2026-12-02 00:01:00'),
            (40, 4, '2026-12-08 02:00:00');
        INSERT INTO daily_task_items VALUES
            (20, NULL, NULL), (30, '2026-12-02 01:05:00', 1), (30, '2026-12-02 01:10:00', 1);
        INSERT INTO page_views VALUES
            (2, '/daily_tasks/calendar', '2026-12-01 01:00:00'),
            (3, '/daily_tasks', '2026-12-01 21:39:59'),
            (4, '/daily_tasks/', '2026-12-08 00:30:00'),
            (4, '/daily_tasks', '2026-12-08 00:32:00');
        INSERT INTO funnel_events (user_id, event, created_at) VALUES
            (2, 'intake_done', '2026-11-30 21:30:00'),
            (2, 'daily_tasks_start_shown', '2026-11-30 21:30:01'),
            (2, 'daily_tasks_start_yes', '2026-11-30 21:30:01'),
            (2, 'daily_tasks_start_yes', '2026-11-30 21:30:02'),
            (3, 'daily_tasks_start_yes', '2026-12-01 21:41:00'),
            (3, 'daily_tasks_start_shown', '2026-12-01 21:42:00'),
            (3, 'daily_tasks_start_later', '2026-12-01 21:43:00'),
            (4, 'daily_tasks_start_yes', '2026-12-07 21:02:00');
        INSERT INTO site_time_sections VALUES
            (2, 'general', '2026-12-01', 10),
            (2, 'general', '2026-12-02', 0),
            (2, 'other', '2026-12-02', 12),
            (2, 'general', '2026-12-03', 20),
            (3, 'general', '2026-12-02', 30),
            (3, 'general', '2026-12-03', 30),
            (4, 'general', '2026-12-08', 40),
            (5, 'general', '2026-12-08', 10),
            (2, 'general', '2026-12-08', 20),
            (3, 'general', '2026-12-09', 40);
    """)
    db.close()
    return path


def stats(snapshot, **kwargs):
    with read_only(snapshot) as conn:
        return report(conn, date(2026, 12, 1), date(2026, 12, 8),
                      as_of=datetime(2026, 12, 9, 6, tzinfo=timezone.utc), **kwargs)


@pytest.mark.parametrize('steps,expected', [
    ('accepted view request', (0, 0, 0, 0, 0, 0)),
    ('success request accepted view', (1, 1, 0, 0, 0, 0)),
    ('request accepted request failed view', (1, 0, 0, 0, 1, 0)),
    ('request accepted request unavailable view', (1, 0, 0, 0, 1, 0)),
    ('request accepted request view', (1, 0, 0, 0, 0, 0)),
    ('request accepted request cooldown view success', (1, 1, 1, 1, 0, 1)),
    ('request failed view request accepted view success', (1, 1, 1, 1, 1, 0)),
    ('request accepted view request accepted success', (1, 1, 0, 1, 0, 0)),
    ('request accepted view:other success:other', (1, 0, 0, 1, 0, 0)),
    ('request accepted request:other failed:other view success', (1, 1, 1, 1, 1, 0)),
    ('request cooldown view', (0, 0, 0, 0, 0, 1)),
])
def test_mail_request_outcomes_and_same_session_order(snapshot, steps, expected):
    with sqlite3.connect(snapshot) as db:
        db.execute('ALTER TABLE funnel_events ADD COLUMN anon_id TEXT')
        for item in steps.split():
            name, _, marker = item.partition(':')
            # Equal timestamps use insertion order (event id).
            db.execute("INSERT INTO funnel_events(user_id,event,created_at,anon_id) "
                       "VALUES (2,?,'2026-11-30 22:00:00',?)",
                       (f'login_code_{name}_v1', marker or 'main'))
    mail = stats(snapshot)['activation_24h']['email_code_24h_v1']
    assert mail['requested']['n'] == 1
    assert tuple(mail[k]['n'] for k in (
        'provider_accepted', 'viewed_in_sending_session', 'signed_in_after_view',
        'signed_in_among_requesters', 'had_send_failure', 'had_cooldown')) == expected
    assert mail['viewed_in_sending_session']['eligible'] == expected[0]
    assert mail['signed_in_after_view']['eligible'] == expected[1]


def test_unrelated_site_activity_does_not_confirm_tracking(snapshot):
    with sqlite3.connect(snapshot) as db:
        db.executescript("""
            DELETE FROM site_time_sections;
            INSERT INTO site_time_sections VALUES
                (2, 'general', '2026-11-30', 1),
                (2, 'general', '2026-12-09', 1),
                (2, 'general', '2026-12-16', 1);
        """)
    assert stats(snapshot)['returns_among_d0_active_msk'] == {'d1': None, 'd7': None}


def test_issued_before_window_answered_at_start_and_last_d7_second(snapshot):
    with sqlite3.connect(snapshot) as db:
        db.executescript("""
            DELETE FROM bank_issues;
            DELETE FROM daily_task_items;
            INSERT INTO bank_issues VALUES
                (2, '2026-11-29 12:00:00', '2026-11-30 21:00:00', 1);
            INSERT INTO daily_task_sets VALUES (50, 2, '2026-11-29 13:00:00');
            INSERT INTO daily_task_items VALUES (50, '2026-12-08 20:59:59', 1);
        """)
    with read_only(snapshot) as conn:
        result = report(conn, date(2026, 12, 1), date(2026, 12, 1),
                        as_of=datetime(2026, 12, 20, tzinfo=timezone.utc))
    assert result['activation_24h']['either_source']['n'] == 0
    assert result['activation_24h']['solved']['n'] == 1
    assert result['answer_returns_among_d0_answerers_msk']['d7']['n'] == 1
    assert result['returns_among_d0_active_msk']['d7']['n'] == 1


def test_different_signals_and_complete_activation_window(snapshot):
    result = stats(snapshot)
    assert result['created_student_accounts'] == 5
    assert result['with_recorded_login'] == 4
    a = result['activation_24h']
    assert a['eligible'] == 3
    assert a['bank_issued']['n'] == 1
    assert a['set_generated_with_items']['n'] == 2
    assert a['either_source']['n'] == 2
    assert a['daily_page_opened'] == {'n': 1, 'eligible': 3, 'pct': 33.33}
    assert a['answered']['n'] == 2
    assert a['solved']['n'] == 1
    assert a['solved_among_answerers'] == {'n': 1, 'eligible': 2, 'pct': 50.0}
    assert stats(snapshot, exclude_ids=[2])['activation_24h']['bank_issued']['n'] == 0


def test_only_count_clicks_after_impression_per_student(snapshot):
    a = stats(snapshot)['activation_24h']
    assert a['intake_done']['n'] == 1
    assert a['cta_shown']['n'] == 2
    for name in ('cta_yes_among_shown', 'cta_later_among_shown'):
        assert a[name] == {'n': 1, 'eligible': 2, 'pct': 50.0}


def test_exact_moscow_date_and_only_complete_days(snapshot):
    retention = stats(snapshot)['returns_among_d0_active_msk']
    assert retention['d1'] == {'n': 1, 'eligible': 2, 'pct': 50.0}
    assert retention['d7'] == {'n': 1, 'eligible': 1, 'pct': 100.0}
    result = stats(snapshot, exclude_ids=[2, 3, 4])
    assert result['returns_among_d0_active_msk']['d1']['pct'] is None
    assert result['activation_24h']['answered']['pct'] is None


def test_first_activity_after_day_zero_is_not_a_return(snapshot):
    db = sqlite3.connect(snapshot)
    db.executescript("DELETE FROM site_time_sections WHERE user_id = 2 AND day = '2026-12-01';")
    db.close()
    d7 = stats(snapshot)['returns_among_d0_active_msk']['d7']
    assert d7 == {'n': 0, 'eligible': 0, 'pct': None}


def test_missing_tracking_is_not_zero(snapshot):
    db = sqlite3.connect(snapshot)
    db.executescript("DROP TABLE page_views; DELETE FROM site_time_sections; DROP TABLE funnel_events;")
    db.close()
    result = stats(snapshot)
    assert result['returns_among_d0_active_msk']['d7'] is None
    assert result['activation_24h']['daily_page_opened'] is None
    assert result['activation_24h']['cta_yes_among_shown'] is None
    assert result['activation_24h']['answered']['n'] == 2


def test_no_writes_or_database_creation(snapshot):
    with read_only(snapshot) as conn, pytest.raises(OperationalError):
        conn.exec_driver_sql('DELETE FROM users')
    missing = snapshot.with_name('absent.db')
    with pytest.raises(FileNotFoundError), read_only(missing):
        pass
    assert not missing.exists()

def test_answer_returns_are_not_page_visits(snapshot):
    result = stats(snapshot)
    returned = result['answer_returns_among_d0_answerers_msk']
    # Student 2 answered on D1 at midnight MSK, 3 only viewed the site.
    assert returned['d1'] == {'n': 1, 'eligible': 2, 'pct': 50.0}
    assert returned['d7'] == {'n': 0, 'eligible': 1, 'pct': 0.0}
    assert result['returns_among_d0_active_msk']['d7']['n'] == 1
    assert stats(snapshot, exclude_ids=[2])['answer_returns_among_d0_answerers_msk']['d1']['n'] == 0


def test_cross_storage_answer_returns_deduplicate_and_cover_last_cohort_day(snapshot):
    db = sqlite3.connect(snapshot)
    db.executescript("""
        DELETE FROM site_time_sections;
        INSERT INTO daily_task_items VALUES
            (20, '2026-12-07 21:00:00', 0), (20, '2026-12-08 02:00:00', 1);
        INSERT INTO bank_issues VALUES
            (2, '2026-12-07 23:00:00', '2026-12-07 23:10:00', 1);
    """)
    db.close()
    with read_only(snapshot) as conn:
        def through(ts):
            return report(conn, date(2026, 12, 1), date(2026, 12, 1), as_of=ts)
        pending = through(datetime(2026, 12, 8, 20, 59, tzinfo=timezone.utc))
        final = through(datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc))
    key = 'answer_returns_among_d0_answerers_msk'
    assert pending[key]['d7'] == {'n': 0, 'eligible': 0, 'pct': None}
    assert final[key]['d7'] == {'n': 1, 'eligible': 1, 'pct': 100.0}
    assert final['returns_among_d0_active_msk']['d7'] is None
    assert final['activation_24h']['solved']['n'] == 0


def test_dashboard_controls_deduplicate_and_respect_action_order(snapshot):
    assert stats(snapshot)['activation_24h']['daily_controls_v1'] is None
    db = sqlite3.connect(snapshot)
    db.executescript("""
        INSERT INTO funnel_events (user_id,event,created_at) VALUES
        (2,'daily_next_v1_shown','2026-11-30 22:00:00'),
        (2,'daily_next_v1_open','2026-11-30 22:00:01'),
        (2,'daily_next_v1_open','2026-11-30 22:00:02'),
        (2,'daily_week_v1_shown','2026-11-30 22:00:03'),
        (2,'daily_archive_v1_open','2026-11-30 22:00:04'),
        (3,'daily_next_v1_shown','2026-12-02 01:11:12'),
        (3,'daily_next_v1_open','2026-12-02 01:11:13'),
        (4,'daily_next_v1_open','2026-12-08 01:00:01'),
        (4,'daily_next_v1_shown','2026-12-08 01:00:02'),
        (4,'daily_next_v1_open','2026-12-08 21:00:00'),
        (5,'daily_next_v1_shown','2026-12-08 21:00:00');
    """)
    db.close()
    controls = stats(snapshot)['activation_24h']['daily_controls_v1']
    assert controls['next']['opened_among_shown'] == {'n': 2, 'eligible': 3, 'pct': 66.67}
    assert controls['next']['answered_after_open'] == {'n': 1, 'eligible': 2, 'pct': 50.0}
    assert controls['archive'] is None
    assert controls['week']['opened_among_shown'] == {'n': 0, 'eligible': 1, 'pct': 0.0}
    assert stats(snapshot, exclude_ids=[2])['activation_24h']['daily_controls_v1']['week'] is None


def test_marked_click_carries_its_impression_even_when_delivered_first(snapshot):
    from scripts.daily_funnel import _after_view
    assert _after_view({'after_view': True})
    assert not any(_after_view(value) for value in (None, '', 'not json', 'true', [], {'after_view': 1}))
    db = sqlite3.connect(snapshot)
    db.executescript("""
        ALTER TABLE funnel_events ADD COLUMN props TEXT;
        DELETE FROM funnel_events;
        INSERT INTO funnel_events (user_id,event,created_at,props) VALUES
        (2,'daily_card_v1_open','2026-11-30 22:00:00','{"after_view":true}'),
        (2,'daily_card_v1_shown','2026-11-30 22:00:01',NULL),
        (2,'daily_tasks_start_later','2026-11-30 22:00:02','{"after_view":true}'),
        (2,'daily_tasks_start_shown','2026-11-30 22:00:03',NULL),
        (3,'daily_tasks_start_yes','2026-12-01 22:00:03','{"after_view":true}'),
        (3,'daily_tasks_start_yes','2026-12-01 22:00:05','{"after_view":true}'),
        (4,'daily_card_v1_open','2026-12-08 01:00:00','{"after_view":"true"}'),
        (4,'daily_tasks_start_yes','2026-12-08 01:00:00','{}'),
        (4,'daily_tasks_start_shown','2026-12-08 01:00:01',NULL);
    """)
    db.close()
    result = stats(snapshot)['activation_24h']
    assert result['cta_shown']['n'] == 3
    for name in ('cta_yes_among_shown', 'cta_later_among_shown'):
        assert result[name] == {'n': 1, 'eligible': 3, 'pct': 33.33}
    assert result['daily_controls_v1']['card']['opened_among_shown'] == {
        'n': 1, 'eligible': 1, 'pct': 100.0
    }


def test_unrelated_events_do_not_imply_observed_zero(snapshot):
    db = sqlite3.connect(snapshot)
    db.executescript("""
        DELETE FROM funnel_events;
        INSERT INTO funnel_events (user_id,event,created_at)
        VALUES (2,'visit','2026-11-30 22:00:00');
    """)
    db.close()
    a = stats(snapshot)['activation_24h']
    assert a['intake_done'] is None and a['cta_shown'] is None
    assert a['cta_yes_among_shown'] is None and a['daily_controls_v1'] is None


@pytest.mark.parametrize("event_time,expected", [
    ("2026-11-30 22:10:00", 0),            # Legacy SQLite truncated a later click to seconds.
    ("2026-11-30 22:10:00.499999", 1),
    ("2026-11-30 22:10:00.500000", 0),     # Equal stamps say nothing about order.
    ("2026-11-30 22:10:00.500001", 0),
    ("2026-11-30 22:09:59", 1),
])
def test_action_must_be_provably_earlier_than_the_answer(snapshot, event_time, expected):
    db = sqlite3.connect(snapshot)
    db.execute("UPDATE bank_issues SET answered_at='2026-11-30 22:10:00.500000' "
               "WHERE user_id=2 AND is_correct=0")
    db.execute("INSERT INTO funnel_events (user_id,event,created_at) VALUES "
               "(2,'daily_next_v1_shown','2026-11-30 22:09:58')")
    db.executemany("INSERT INTO funnel_events (user_id,event,created_at) VALUES (2,?,?)",
                   [(name, event_time) for name in ("daily_next_v1_open", "daily_olympiad_saved_v1",
                                                   "daily_probe_completed_v1")])
    db.commit()
    db.close()
    result = stats(snapshot)
    next_button = result["activation_24h"]["daily_controls_v1"]["next"]
    assert next_button["opened_among_shown"]["n"] == 1
    assert next_button["answered_after_open"]["n"] == expected
    steps = result["optional_steps_24h_v1"]
    for name in ("olympiad_saved", "probe_completed"):
        assert steps[name]["observed"]["n"] == 1
        assert steps[name]["first_answer_after"]["n"] == expected


def test_cta_steps_follow_the_same_students_and_show_existing_assignments(snapshot):
    db = sqlite3.connect(snapshot)
    db.executescript("""
        DELETE FROM funnel_events;
        INSERT INTO funnel_events (user_id,event,created_at) VALUES
            (2, 'daily_tasks_start_shown', '2026-11-30 21:30:01'),
            (2, 'daily_tasks_start_yes', '2026-11-30 21:30:02'),
            (2, 'daily_tasks_start_yes', '2026-11-30 22:30:00'),
            (3, 'daily_tasks_start_shown', '2026-12-02 00:01:01'),
            (3, 'daily_tasks_start_yes', '2026-12-02 00:01:02'),
            (4, 'daily_tasks_start_shown', '2026-12-08 00:01:01'),
            (4, 'daily_tasks_start_yes', '2026-12-08 00:01:02');
    """)
    db.close()
    key = "cta_path_24h_v1"
    path = stats(snapshot)["activation_24h"][key]
    assert path["issued_among_yes"] == {"n": 2, "eligible": 3, "pct": 66.67}
    assert path["already_issued_among_issued"] == {"n": 1, "eligible": 2, "pct": 50.0}
    assert path["first_answer_after_yes_among_issued"] == {"n": 2, "eligible": 2, "pct": 100.0}
    assert path["solved_among_path_answerers"] == {"n": 1, "eligible": 2, "pct": 50.0}
    # A click after the first answer must not take credit for a later solution.
    db = sqlite3.connect(snapshot)
    db.execute("UPDATE funnel_events SET created_at='2026-12-02 01:06:00' "
               "WHERE user_id=3 AND event='daily_tasks_start_yes'")
    db.commit()
    db.close()
    a = stats(snapshot)["activation_24h"]
    assert a["solved"]["n"] == 1
    assert a[key]["solved_among_path_answerers"] == {"n": 0, "eligible": 1, "pct": 0.0}
    assert stats(snapshot, exclude_ids=[2, 3])["activation_24h"][key][
        "first_answer_after_yes_among_issued"] == {"n": 0, "eligible": 0, "pct": None}


def test_missing_cta_and_first_result_of_a_tied_or_ungraded_answer(snapshot):
    db = sqlite3.connect(snapshot)
    db.executescript("""
        DROP TABLE funnel_events;
        INSERT INTO bank_issues VALUES
            (3, '2026-12-02 00:01:01', '2026-12-02 01:05:00', 0),
            (4, '2026-12-08 00:02:01', '2026-12-08 00:03:00', NULL);
        INSERT INTO daily_task_items VALUES
            (20, '2026-11-30 22:12:00', 1);
    """)
    db.close()
    a = stats(snapshot)["activation_24h"]
    assert a["cta_path_24h_v1"] is None
    assert a["answered"]["n"] == 3 and a["solved"]["n"] == 2
    first = a["first_answer_v1"]
    assert first["unknown_among_answerers"] == {"n": 2, "eligible": 3, "pct": 66.67}
    assert first["correct_among_known"] == {"n": 0, "eligible": 1, "pct": 0.0}
    assert first["solved_after_incorrect"] == {"n": 1, "eligible": 1, "pct": 100.0}
    only_unknown = stats(snapshot, exclude_ids=[2])["activation_24h"]["first_answer_v1"]
    assert only_unknown["correct_among_known"]["pct"] is None


def test_a_background_issue_after_the_answer_does_not_confirm_the_path(snapshot):
    db = sqlite3.connect(snapshot)
    db.execute("UPDATE bank_issues SET created_at='2026-11-30 22:13:00' WHERE user_id=2")
    db.execute("UPDATE daily_task_sets SET generated_at='2026-11-30 22:12:00' WHERE user_id=2")
    db.commit()
    db.close()
    a = stats(snapshot)["activation_24h"]
    assert a["cta_path_24h_v1"]["first_answer_after_yes_among_issued"]["n"] == 0
    assert a["first_answer_v1"]["correct_among_known"] == {"n": 1, "eligible": 2, "pct": 50.0}


def test_console_summary_keeps_small_cohorts_and_unknown_events(snapshot):
    with read_only(snapshot) as conn:
        lines = list(weekly_summary(conn, date(2026, 12, 1), date(2026, 12, 8),
                                    as_of=datetime(2026, 12, 17, tzinfo=timezone.utc)))
    assert len(lines) == 11
    assert lines[1].startswith('2026-12-01..2026-12-07 |')
    assert lines[6].startswith('2026-12-08..2026-12-08 |')
    assert 'goal -' in lines[3] and 'test -' in lines[3]
    assert 'answered again D1 ' in lines[5] and 'D7 ' in lines[5]
    assert all(len(line) < 80 for line in lines)


def test_logic_retry_preserves_first_miss_and_later_solution(snapshot):
    with sqlite3.connect(snapshot) as conn:
        conn.executescript("""
            ALTER TABLE daily_task_items ADD COLUMN id INTEGER;
            UPDATE daily_task_items SET id = rowid;
            CREATE TABLE logic_retries(item_id INTEGER, attempted_at TIMESTAMP);
            INSERT INTO logic_retries VALUES (2, '2026-12-02 00:15:00');
        """)
    first = stats(snapshot)['activation_24h']['first_answer_v1']
    assert first['correct_among_known']['n'] == 0
    assert first['solved_after_incorrect']['n'] == 1


def test_guest_sessions_are_distinct_per_step_and_separate_from_students(snapshot):
    before = stats(snapshot)
    assert before['guest_sessions_v1'] is None
    with sqlite3.connect(snapshot) as db:
        db.executescript("""
            ALTER TABLE funnel_events ADD COLUMN anon_id TEXT;
            INSERT INTO funnel_events (user_id, anon_id, event, created_at) VALUES
                (NULL, 'outside', 'guest_start_shown_v1', '2026-11-30 20:59:59'),
                (NULL, 'a', 'guest_start_shown_v1', '2026-11-30 21:00:00'),
                (NULL, 'b', 'guest_start_shown_v1', '2026-12-01 15:00:00'),
                (NULL, 'a', 'guest_start_attempt_v1', '2026-12-01 12:00:00'),
                (NULL, 'a', 'guest_start_attempt_v1', '2026-12-02 13:10:00'),
                (NULL, '', 'guest_start_done_v1', '2026-12-02 13:20:00'),
                (2, 'x', 'guest_start_done_v1', '2026-12-02 13:20:00'),
                (NULL, 'a', 'guest_start_save_v1', '2026-12-08 20:59:59.999999'),
                (NULL, 'a', 'guest_start_saved_v1', '2026-12-08 21:00:00');
        """)
    result = stats(snapshot)
    assert result['guest_sessions_v1'] == {'shown': 2, 'attempt': 1, 'done': 0, 'save': 1, 'saved': 0}
    assert result['activation_24h'] == before['activation_24h']
    assert stats(snapshot, exclude_ids=[2, 3, 4])['guest_sessions_v1'] == result['guest_sessions_v1']
    with read_only(snapshot) as conn:
        lines = list(weekly_summary(conn, date(2026, 12, 1), date(2026, 12, 8),
                                    as_of=datetime(2026, 12, 9, 6)))
    assert any('shown 2  tried 1  done 0' in line for line in lines)
    assert any('guest save requests 1  saved 0' in line for line in lines)


def test_quick_start_does_not_assume_click_or_count_answers_before_selection(snapshot):
    with sqlite3.connect(snapshot) as db:
        db.executescript("""
            DELETE FROM funnel_events;
            ALTER TABLE funnel_events ADD COLUMN props TEXT;
            INSERT INTO funnel_events (user_id, event, created_at, props) VALUES
                (2, 'intake_done', '2026-11-30 22:10:00', '{"quick_start":true}'),
                (3, 'intake_done', '2026-12-02 00:02:00', '{"quick_start":true}'),
                (3, 'intake_done', '2026-12-02 01:08:00', '{"quick_start":true}'),
                (4, 'intake_done', '2026-12-07 23:00:00', '{"quick_start":"true"}'),
                (5, 'intake_done', '2026-12-08 19:00:00', '{"quick_start":true}');
        """)
    metrics = stats(snapshot)['activation_24h']
    assert metrics['cta_shown'] is metrics['cta_path_24h_v1'] is None
    assert metrics['intake_done']['n'] == 3
    assert metrics['quick_start_24h_v1'] == {
        'selected_class': {'n': 2, 'eligible': 3, 'pct': 66.67},
        'issued': {'n': 2, 'eligible': 2, 'pct': 100.0},
        'answered': {'n': 1, 'eligible': 2, 'pct': 50.0},
        'solved': {'n': 1, 'eligible': 1, 'pct': 100.0},
    }
    assert 'quick_start_24h_v1' not in stats(snapshot, exclude_ids=[2, 3])['activation_24h']
