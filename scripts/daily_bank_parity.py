"""Read-only comparison of daily_task_bank and the JSONL fallback used for practice.

Run from the checkout with python -m scripts.daily_bank_parity --postgres
or --sqlite PATH. No production app import, no student data, no updates.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from sqlalchemy import text

from scripts.daily_funnel import read_only
from services.daily_bank_hold import is_deferred
from services.daily_bank_keys import grade_of_theme, statement_key, is_known_theme
from services.daily_bank_source import theme_id_for
from services.daily_reviewed_topics import reviewed_theme_id


BANK = Path(__file__).resolve().parents[1] / "FORMYLA_BANK.jsonl"


def _value(value):
    # Preserve case, math notation and internal whitespace in answers/solutions.
    return str(value if value is not None else '').strip().replace('\r\n', '\n')


def _slot(theme, level, position):
    if type(position) is int and position > 0:
        return theme, level, position
    return None


def audit(conn, bank=BANK, *, examples=12):
    """Match by grade and statement. Position alone cannot identify a task."""
    counts = Counter()
    by_text = defaultdict(list)
    by_slot = defaultdict(list)
    cells = Counter()
    samples = defaultdict(list)
    with Path(bank).open(encoding='utf-8') as src:
        for line_num, line in enumerate(src, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            counts['file_rows'] += 1
            grade = int(row['grade'])
            body = row.get('task_text') or ''
            if is_deferred(grade, body):
                counts['file_deferred'] += 1
                continue
            theme = theme_id_for(grade, row['topic']) or reviewed_theme_id(row)
            if not theme or grade_of_theme(theme) != grade or not is_known_theme(theme):
                counts['file_unmapped'] += 1
                continue
            key = statement_key(body)
            if not key:
                raise ValueError(f'Empty statement on bank line {line_num}')
            level = int(row['level'])
            by_text[grade, key].append((line_num, theme, level, _value(row['correct_answer']),
                                        _value(row.get('solution')), body))
            slot = _slot(theme, level, row.get('position'))
            if slot:
                by_slot[slot].append(line_num)
            else:
                counts['file_unpositioned'] += 1
            cells[theme, level] += 1
            counts['file_eligible'] += 1

    counts['file_cells'] = len(cells)
    counts['file_colliding_slots'] = sum(len(v) > 1 for v in by_slot.values())
    counts['file_ambiguous_texts'] = sum(len(v) > 1 for v in by_text.values())
    seen = set()
    exact = set()
    issue_ids = set()
    table_cells = set()

    def mark(kind, row_id, candidates=()):
        counts[kind] += 1
        if len(samples[kind]) < examples:
            samples[kind].append({'bank_id': row_id, 'file_lines': list(candidates)[:5]})
        issue_ids.add(row_id)

    sql = text('SELECT id, subtopic, level, position, statement, answer, solution '
               'FROM daily_task_bank ORDER BY id')
    for rid, theme, level, pos, body, answer, solution in conn.execute(sql):
        counts['db_rows'] += 1
        grade = grade_of_theme(theme)
        if not grade or not is_known_theme(theme):
            counts['db_outside_registry'] += 1
            continue
        if not statement_key(body) or not _value(answer):
            mark('incomplete', rid)
            continue
        if is_deferred(grade, body):
            mark('deferred_in_db', rid)
            continue
        table_cells.add((theme, level))
        candidates = by_text.get((grade, statement_key(body)), ())
        if not candidates:
            # Distinct table exercises are valid. A shared position is only a review signal.
            slot = _slot(theme, level, pos)
            if slot and slot in by_slot:
                mark('different_text_at_slot', rid, by_slot[slot])
            else:
                counts['db_only'] += 1
            continue
        aligned = [c for c in candidates if c[1:3] == (theme, level)]
        if aligned:
            candidates = aligned
        if len(candidates) > 1:
            # Distinct TeX delimiters can share a normalized key. Never guess based
            # on order or position. Require one verbatim match in the same cell.
            verbatim = [c for c in aligned if c[5] == body]
            if len(verbatim) == 1:
                candidates = verbatim
                counts['resolved_by_verbatim_text'] += 1
        if len(candidates) != 1:
            mark('ambiguous', rid, (c[0] for c in candidates))
            continue
        line_num, other_theme, other_level, file_answer, file_solution, _ = candidates[0]
        if line_num in seen:
            mark('db_repeated_match', rid, [line_num])
        seen.add(line_num)
        diffs = [k for k, a, b in (
            ('theme', theme, other_theme), ('level', level, other_level),
            ('answer', _value(answer), file_answer), ('solution', _value(solution), file_solution),
        ) if a != b]
        for field in diffs:
            mark('different_' + field, rid, [line_num])
        if not diffs:
            counts['matching_db_rows'] += 1
            exact.add(line_num)

    counts['matched_file_lines'] = len(seen)
    counts['exact_file_lines'] = len(exact)
    counts['file_lines_without_unique_match'] = counts['file_eligible'] - len(seen)
    counts['file_cells_without_db_rows'] = len(cells.keys() - table_cells)
    counts['db_rows_for_review'] = len(issue_ids)
    return {'counts': dict(sorted(counts.items())), 'examples': dict(samples)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--postgres', action='store_true')
    source.add_argument('--sqlite', type=Path)
    parser.add_argument('--bank', type=Path, default=BANK)
    args = parser.parse_args()
    with read_only(args.sqlite) as conn:
        result = audit(conn, args.bank)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
