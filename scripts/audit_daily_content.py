"""Проверка локальных данных без импорта Flask-приложения.

Из корня проекта запустите python -m scripts.audit_daily_content
"""
import json
from collections import Counter
from pathlib import Path
import re

from services.real_probnik import (
    ANSWER_IN_STATEMENT, damaged_content, statement_image_url, variant_codes,
)

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def bank_report():
    from services.daily_reviewed_topics import reviewed_theme_id
    aliases = Counter()
    titles = load("data/theme_titles.json")
    theme_ids = {(int(key[1:].split('_')[0]), name): key for key, name in titles.items()}
    sizes, unmatched, templates, texts = Counter(), Counter(), Counter(), Counter()
    missing = 0
    figures = 0
    missing_figures = 0
    with (ROOT / 'FORMYLA_BANK.jsonl').open(encoding='utf-8') as bank:
        for line in bank:
            if not line.strip():
                continue
            t = json.loads(line)
            name = t['topic']
            grade = t['grade']
            topic = theme_ids.get((grade, name))
            if not topic:
                topic = reviewed_theme_id(t)
                if topic:
                    aliases[topic] += 1
            level = int(t['level'])
            if not all(str(t.get(field) or '').strip()
                       for field in ('task_text', 'correct_answer', 'solution')):
                missing += 1
            if t.get('figure_svg_path'):
                figures += 1
                if not (ROOT / 'static' / t['figure_svg_path'].removeprefix('/static/')).is_file():
                    missing_figures += 1
            text = ' '.join(t['task_text'].replace('$', '').replace(r'\(', '').replace(r'\)', '').split())
            texts[grade, text] += 1
            if topic:
                sizes[topic, level] += 1
                templates[topic, level, re.sub(r'\d+', '#', text)] += 1
            else:
                unmatched[f'{grade} · {name}'] += 1
    cells = {f'{key} L{lv}': sizes[key, lv] for key in titles for lv in range(1, 5)}
    return {
        'rows': sum(texts.values()), 'missing_fields': missing,
        'rows_with_svg': figures, 'missing_svg': missing_figures,
        'extra_same_text_in_grade': sum(n - 1 for n in texts.values()),
        'extra_same_numeric_pattern_in_cell': sum(n - 1 for n in templates.values()),
        'reviewed_aliases': dict(aliases),
        'unmatched': dict(unmatched), 'cells': len(cells),
        'below_five': {k: v for k, v in cells.items() if v < 5},
        'needed_for_five': sum(max(0, 5 - n) for n in cells.values()),
        'needed_for_ten': sum(max(0, 10 - n) for n in cells.values()),
    }


def catalog_report():
    catalog = Path('data/olymp_catalog')
    rows, counts, flags = [], {}, Counter()
    for entry in load(catalog / '_index.json'):
        slug = entry['slug']
        items = load(catalog / f'{slug}.json')
        rows.extend(items)
        flags.update(t.get('status') for t in items)
        variants = [pair for g in range(5, 12) for pair in variant_codes(slug, g)]
        counts[slug] = {
            'tasks': len(items),
            'automatic_sets': len(variants),
            'max_set_size': max((len(v['tasks']) for _, v in variants), default=0),
            'duplicate_codes': len(variants) - len({code for code, _ in variants}),
            'sets_with_review_flag': sum(any(t.get('status') == 'needs_review'
                                             for t in v['tasks']) for _, v in variants),
        }
    return {
        'tasks': len(rows), 'unique_ids': len({t['uid'] for t in rows}),
        'statuses': dict(flags),
        'statement_images': sum(bool(t.get('statement_image')) for t in rows),
        'missing_statement_images': [t['uid'] for t in rows
                                     if t.get('statement_image') and not statement_image_url(t)],
        'leaked_answers': [t['uid'] for t in rows if ANSWER_IN_STATEMENT.search(t['text'])],
        'damaged_outside_review': [t['uid'] for t in rows
                                   if t['status'] != 'needs_review' and damaged_content(t)],
        'missing': {k: sum(not (t.get(k) or '').strip() for t in rows)
                    for k in ('text', 'answer', 'solution', 'source')},
        'competitions': counts,
    }


if __name__ == '__main__':
    print(json.dumps({'daily': bank_report(), 'catalog': catalog_report()},
                     ensure_ascii=False, indent=2))
