"""Sample five exercises from each canonical cell without reading a live database.

Run with python -m scripts.check_daily_selection. This checks the JSONL
fallback only. It cannot certify mathematical correctness or student outcomes.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from daily_tasks import formyla_bank as bank
from services.daily_bank_hold import is_deferred
from services.daily_bank_keys import _number_pattern, statement_key


def sample(seeds=16):
    titles = json.loads((Path(__file__).resolve().parents[1] / 'data/theme_titles.json').read_bytes())
    totals = Counter(sets=0, wrong_cell=0, duplicate_text=0, duplicate_pattern=0)
    failures = Counter()
    with patch.object(bank, '_from_main_bank', return_value=[]), \
            patch.object(bank, '_fallback_disabled', return_value=False):
        bank.load()
        for theme, title in titles.items():
            grade = int(theme[1:].split('_')[0])
            for level in range(1, 5):
                for seed in range(seeds):
                    rows = bank.get_tasks(grade, title, level, count=5, user_id=101+seed,
                                          day_seed=seed, use_plan_grade=True)
                    totals['sets'] += 1
                    reasons = []
                    if len(rows) != 5 or any(
                        r['grade'] != grade or r['level'] != level or r['topic'] != title
                        or is_deferred(grade, r['task_text']) for r in rows
                    ):
                        reasons.append('wrong_cell')
                    if len({statement_key(r['task_text']) for r in rows}) < len(rows):
                        reasons.append('duplicate_text')
                    if len({_number_pattern(r['task_text']) for r in rows}) < len(rows):
                        reasons.append('duplicate_pattern')
                    if reasons:
                        failures[f'{theme} L{level}'] += 1
                        totals.update(reasons)
    return dict(totals, seeds=seeds, affected_cells=dict(failures))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=16)
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error('seeds must be positive')
    result = sample(args.seeds)
    print(json.dumps(result, indent=2))
    if result['wrong_cell'] or result['duplicate_text']:
        raise SystemExit(1)
