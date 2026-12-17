"""Сопоставление локально распознанных условий V6 с каталогом без изменения задач.

Входной TSV содержит имя PNG и текст Windows OCR. Результат — подсказки
редактору. Даже точное совпадение букв не подтверждает формулы и чертежи.
"""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


def normalize(text):
    text = re.sub(r'^\s*\d+[.)]\s+', '', text.strip().lower())
    return re.sub(r'[^а-я0-9a-z]', '', text.replace('ё', 'е'))


def grams(text):
    return {text[i:i + 5] for i in range(len(text) - 4)}


def candidates(ocr_lines, tasks):
    by_gram = defaultdict(list)
    sizes = []
    normalized = []
    for i, t in enumerate(tasks):
        raw = normalize(t['text'])
        normalized.append(raw)
        g = grams(raw)
        sizes.append(len(g))
        for key in g:
            by_gram[key].append(i)
    for line in ocr_lines:
        filename, text = line.rstrip('\r\n').split('\t', 1)
        raw = normalize(text)
        g = grams(raw)
        hits = Counter(i for key in g for i in by_gram[key])
        ranked = sorted(((2 * n / (len(g) + sizes[i]), i)
                         for i, n in hits.items()), reverse=True)
        best, i = ranked[0] if ranked else (0, 0)
        second = ranked[1][0] if len(ranked) > 1 else 0
        task = tasks[i] if best >= .5 else {}
        yield {
            'file': filename, 'score': round(best, 3), 'second': round(second, 3),
            'same_text': int(bool(task) and raw == normalized[i]),
            'slug': task.get('slug', ''), 'uid': task.get('uid', ''),
            'year': task.get('year', ''), 'grade': task.get('grade', ''),
            'round': task.get('round', ''), 'num': task.get('num', ''),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ocr_tsv', type=Path)
    parser.add_argument('review_csv', type=Path)
    opts = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / 'data' / 'olymp_catalog'
    tasks = []
    for entry in json.loads((root / '_index.json').read_text(encoding='utf-8')):
        slug = entry['slug']
        data = json.loads((root / (slug + '.json')).read_text(encoding='utf-8'))
        tasks.extend(dict(t, slug=slug) for t in data)
    with opts.ocr_tsv.open(encoding='utf-8-sig') as source:
        rows = list(candidates(source, tasks))
    if not rows:
        raise SystemExit('Нет строк для проверки')
    with opts.review_csv.open('w', encoding='utf-8-sig', newline='') as dest:
        writer = csv.DictWriter(dest, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({
        'images': len(rows), 'same_text': sum(t['same_text'] for t in rows),
        'score_0.5_or_higher': sum(bool(t['uid']) for t in rows),
        'unique_high_similarity': sum(t['score'] >= .9 and t['second'] < .8 for t in rows),
    }))


if __name__ == '__main__':
    main()
