import json
import sqlite3

import pytest
from sqlalchemy.exc import OperationalError

from scripts.daily_bank_parity import audit
from scripts.daily_funnel import read_only


def exercise(text, level=1, position=None):
    return dict(grade=9, topic='G9_T07', task_text=text, level=level,
                position=position, correct_answer='4', solution='solve')


def compare(tmp_path, rows, db_rows):
    source = tmp_path / 'bank.jsonl'
    source.write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
    path = tmp_path / 'db.sqlite'
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE daily_task_bank(id INTEGER PRIMARY KEY, subtopic TEXT, '
                 'level INTEGER, position INTEGER, statement TEXT, answer TEXT, solution TEXT)')
    conn.executemany('INSERT INTO daily_task_bank VALUES (?,?,?,?,?,?,?)', db_rows)
    conn.commit()
    conn.close()
    with read_only(path) as session:
        result = audit(session, source)
        with pytest.raises(OperationalError):
            session.exec_driver_sql("UPDATE daily_task_bank SET position = 1")
        return result


def test_matches_text_with_no_position_and_reports_conflicts(tmp_path):
    result = compare(tmp_path, [exercise('2+2'), exercise('1+3'), exercise('0+4')], [
        (1, 'G9_T07', 1, None, '$2+2$', '4', 'solve'),
        (2, 'G9_T05', 3, 5, '1+3', '5', 'old proof'),
        (3, 'G10_T07', 1, None, '0+4', '4', 'solve'),
    ])
    counts = result['counts']
    assert counts['exact_file_lines'] == counts['db_rows_for_review'] == 1
    assert counts['file_lines_without_unique_match'] == 1
    assert counts['db_only'] == 1
    for field in ('answer', 'solution', 'level', 'theme'):
        assert result['examples']['different_' + field] == [{'bank_id': 2, 'file_lines': [2]}]
    assert 'old proof' not in json.dumps(result)


def test_does_not_guess_at_same_position_or_ambiguous_duplicates(tmp_path):
    result = compare(tmp_path, [exercise('a', position=1), exercise('b', position=1),
                                exercise('c'), exercise('c')], [
        (1, 'G9_T07', 1, 1, 'different', '4', 'solve'),
        (2, 'G9_T07', 1, None, 'c', '4', 'solve'),
    ])
    assert result['counts']['db_rows_for_review'] == 2
    assert result['counts']['file_colliding_slots'] == 1
    assert result['counts']['exact_file_lines'] == 0
    assert set(result['examples']) == {'different_text_at_slot', 'ambiguous'}


def test_distinguishes_reused_statements_and_skips_non_daily_rows(tmp_path):
    result = compare(tmp_path, [exercise('a'), exercise('a', level=2)], [
        (1, 'G9_T07', 2, None, 'a', '4', 'solve'),
        (2, 'G9_T07', 2, None, 'a', '4', 'solve'),
        (3, 'probnik:X', 1, None, 'a', '4', 'solve'),
        (4, 'G9_T07', 2, 1, 'empty', None, 'solve'),
    ])
    counts = result['counts']
    assert counts['db_outside_registry'] == 1
    assert counts['db_repeated_match'] == counts['incomplete'] == 1
    assert counts['matched_file_lines'] == 1


def test_math_delimiters_resolve_only_when_verbatim_row_is_unique(tmp_path):
    result = compare(tmp_path, [exercise('$x$'), exercise(r'\(x\)')], [
        (1, 'G9_T07', 1, None, '$x$', '4', 'solve'),
        (2, 'G9_T07', 1, None, r'\(x\)', '4', 'solve'),
        (3, 'G9_T07', 1, None, 'x', '4', 'solve'),
    ])
    counts = result['counts']
    assert counts['resolved_by_verbatim_text'] == counts['exact_file_lines'] == 2
    assert counts['ambiguous'] == 1
    assert result['examples']['ambiguous'] == [{'bank_id': 3, 'file_lines': [1, 2]}]
