# -*- coding: utf-8 -*-
"""scripts/build_olympiad_topic_profiles.py — частоты тем олимпиад по классам.

Владелец (06.11.2026): «анализируешь олимпиаду (например, Росатом),
смотришь самое популярное и даёшь в первую очередь, а потом уже
оставшееся — для каждого класса и каждой из 11 олимпиад».

Для каждой подходящей задачи сначала проверяем редакционную разметку по
олимпиаде, классу и UID в data/olympiad_topic_overrides.json. Явный null
оставляет задачу без темы. Только для остальных задач тему определяют
ключевые слова условия. В частотах учитываются темы с заданиями в банке.
Результат записывается в data/olympiad_topic_profiles.json.

Запуск:  python scripts/build_olympiad_topic_profiles.py
"""
from __future__ import annotations

import collections
import glob
import json
import os
import re
from typing import Dict, List, Optional

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
OVERRIDES = os.path.join(ROOT, 'data', 'olympiad_topic_overrides.json')
CATALOG = os.path.join(ROOT, 'data', 'olymp_catalog')
OUT = os.path.join(ROOT, 'data', 'olympiad_topic_profiles.json')

SKIP_FILES = {'_index.json', 'quarantine.json', 'collision_survivors.json',
              'rawtex_leftovers.json', 'other.json'}

# Здесь разобраны вручную все задачи прежнего каталога. Порядок тем в плане
# считается только по ним: автоматическое определение темы у новых карточек
# не меняет сверенный план, пока их не разметит редакция.
FULLY_REVIEWED = {('kurchatov', 9), ('kurchatov', 10), ('kurchatov', 11), ('rosatom', 10)}

# Задачи есть в каталоге, но для плана на день редакция ещё не подобрала
# примеры из архива. Класс откроется, когда появятся записи в
# data/daily_archive_links.json.
CATALOG_ONLY = {('vysshaya-proba', 7)}

# Понятие → (регулярки по условию, регулярка по названию темы реестра).
# Порядок — приоритет при равных очках.
CONCEPTS = [
    ('stereo', [r'пирамид', r'\bкуб(а|е|ом)?\b', r'призм', r'тетраэдр', r'\bсфер', r'\bшар',
                r'конус', r'цилиндр', r'параллелепипед', r'пространств'],
     r'Пространствен|Отрезки|Длины'),
    ('cutting', [r'разреж', r'разрез', r'клетчат', r'клетк', r'доск', r'домино', r'замощ',
                 r'покры', r'фигурк', r'уголк'],
     r'Разрезан|Клетчат'),
    ('angles', [r'\bугол', r'\bугл', r'\\angle', r'∠', r'градус', r'вписан', r'окружност',
                r'касательн', r'описанн'],
     r'Углы'),
    ('lengths', [r'площад', r'отрез', r'длин', r'периметр', r'медиан', r'биссектрис',
                 r'высот', r'треугольник', r'трапец', r'параллелограмм', r'прямоугольник',
                 r'ромб', r'четырёхугольник', r'четырехугольник'],
     r'Отрезки|Длины|площад'),
    ('construct_geo', [r'постро(ение|йте|ить)', r'циркул', r'симметри', r'поворот',
                       r'гомотет'],
     r'Дополнительные построения'),
    ('games', [r'\bигр(а|у|ы|е|ок|оки|оков)\b', r'по очереди', r'выигр', r'первый игрок',
               r'стратеги', r'ходом', r'\bход\b'],
     r'игры'),
    ('weighing', [r'взвеш', r'чашечн', r'\bвес(ы|ах|ов)\b', r'фальшив', r'переливан',
                  r'\bлитр'],
     r'Взвешива'),
    ('logic', [r'рыцар', r'лжец', r'правду', r'лж[её]т', r'солгал', r'кто из них',
               r'утвержд(ение|ал)'],
     r'Логическ'),
    ('graphs', [r'граф', r'знаком', r'дорог', r'город', r'турнир', r'\bматч', r'сыграл',
                r'команд', r'рукопожат'],
     r'Граф'),
    ('invariants', [r'раскрас', r'покраш', r'покрас', r'цвет', r'инвариант', r'шахматн',
                    r'можно ли получить', r'можно ли добиться'],
     r'Инвариант'),
    ('dirichlet', [r'найдутся', r'хотя бы два', r'хотя бы две', r'дирихле',
                   r'обязательно найд'],
     r'Дирихле'),
    ('processes', [r'операци', r'за один ход', r'каждую минуту', r'каждую секунду',
                   r'процесс', r'алгоритм', r'робот', r'на каждом шаге', r'разрешается'],
     r'Процессы'),
    ('counting', [r'сколькими способами', r'сколько существует', r'сколько (различных|всего|разных)',
                  r'вероятност', r'количество (способов|вариантов)', r'перестановк'],
     r'Комбинаторный подсчёт|Перебор'),
    ('motion', [r'скорост', r'км/ч', r'поезд', r'пешеход', r'автомобил', r'велосипед',
                r'катер', r'догна', r'навстречу', r'\bпуть\b'],
     r'движени'),
    ('work', [r'производительн', r'бассейн', r'наполн', r'смес', r'концентрац', r'процент',
              r'сплав', r'раствор', r'бригад', r'\bработ'],
     r'Работа|Проценты|Части'),
    ('time', [r'возраст', r'лет назад', r'календар', r'часы показ', r'\bлет\b.*\bстарше'],
     r'Время'),
    ('trig', [r'\\sin', r'\\cos', r'\\tg', r'\\ctg', r'\bsin\b', r'\bcos\b', r'\btg\b',
              r'\\log', r'\blog', r'логарифм', r'производн', r'параметр',
              r'при каких значениях', r'\\arc', r'\barc'],
     r'Тригонометр|аналитическ|уравнения и системы|Уравнения и системы'),
    ('functional', [r'функциональн', r'f\s*\(\s*x', r'f\s*\(\s*\w\s*\+'],
     r'Функциональн'),
    ('sequences', [r'последовательност', r'прогресси', r'a_\{?n', r'рекуррент',
                   r'\bчлен(ов|ы)?\b'],
     r'Последовательност'),
    ('primes', [r'просто(е|го|му|м) числ', r'простых чис', r'простые чис', r'\bНОД\b',
                r'\bНОК\b', r'делител'],
     r'Простые'),
    ('diophantine', [r'в целых числах', r'в натуральных числах', r'натуральные решения',
                     r'целые решения', r'целочисленн'],
     r'Диофант|целых числах'),
    ('digits', [r'цифр', r'десятичн', r'систем[аеуы]? счисления', r'ребус', r'звёздочк',
                r'запис(ь|ано|ал|и)'],
     r'Цифр|ребус|систем'),
    ('divisibility', [r'дели(тся|мост|т\b)', r'кратн', r'остат', r'чётн', r'четн',
                      r'нечётн', r'нечетн', r'\\pmod', r'\bmod\b'],
     r'Делимость'),
    ('inequality', [r'неравенств', r'наибольш', r'наименьш', r'максимальн', r'минимальн',
                    r'\\geq?\b', r'\\leq?\b', r'≥', r'≤', r'оцени'],
     r'Неравенств|Оценка'),
    ('polynomial', [r'многочлен', r'трёхчлен', r'трехчлен', r'квадратн(ое|ый|ого)',
                    r'корн(и|ей|ям)', r'виет', r'x\^', r'тождеств', r'разложи'],
     r'Многочлен|тождеств|Алгебраические преобразования'),
    ('equations', [r'уравнени', r'систем[ау] уравнений', r'решите', r'найдите все'],
     r'уравнения и системы|Уравнения и системы|Алгебраические преобразования и уравнения|Алгебраические уравнения'),
    ('example', [r'приведите пример', r'существует ли', r'можно ли', r'пример'],
     r'Арифметические конструкции|Оценка и построение|Числа, цифры|Процессы'),
]

_COMPILED = [(name, [re.compile(p, re.I) for p in pats], re.compile(title_re, re.I))
             for name, pats, title_re in CONCEPTS]


def _load_titles() -> Dict[str, str]:
    with open(os.path.join(ROOT, 'data', 'theme_titles.json'), encoding='utf-8') as f:
        return json.load(f)


def _load_overrides(titles: Dict[str, str]) -> Dict:
    """Проверить структуру и класс каждой записи. Пустая тема допускается явно."""
    with open(OVERRIDES, encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError('Ожидался словарь олимпиад в файле разметки')
    for slug, grades in data.items():
        if not slug or not isinstance(grades, dict):
            raise ValueError(f'Некорректная разметка олимпиады {slug}')
        for grade, records in grades.items():
            if not isinstance(records, dict) or not re.fullmatch(r'[5-9]|1[01]', grade):
                raise ValueError(f'Некорректный класс {slug}/{grade}')
            for uid, record in records.items():
                key = f'{slug}/{grade}/{uid}'
                if (not re.fullmatch(r'[0-9a-f]{64}', uid)
                        or not isinstance(record, dict) or 'theme_id' not in record
                        or not isinstance(record.get('method'), str) or not record['method'].strip()):
                    raise ValueError(f'Некорректная редакционная запись {key}')
                tid = record['theme_id']
                if tid is not None and (not isinstance(tid, str) or tid not in titles
                                        or not tid.startswith(f'G{grade}_')):
                    raise ValueError(f'Тема {tid!r} не подходит для {key}')
    return data


def _bank_coverage() -> collections.Counter:
    c = collections.Counter()
    with open(os.path.join(ROOT, 'FORMYLA_BANK.jsonl'), encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                r = json.loads(line)
                c[(r.get('grade'), r.get('topic'))] += 1
    return c


def themes_for_grade(titles: Dict[str, str], grade: int) -> List[str]:
    pref = f'G{grade}_'
    return sorted((k for k in titles if k.startswith(pref)),
                  key=lambda k: int(k.split('_T')[1]))


def classify(text: str, grade: int, titles: Dict[str, str]) -> Optional[str]:
    """Тема реестра для условия задачи или None (не распознали)."""
    grade_themes = themes_for_grade(titles, grade)
    scored = []
    for order, (name, pats, title_re) in enumerate(_COMPILED):
        score = sum(len(p.findall(text)) for p in pats)
        if score:
            scored.append((-score, order, title_re))
    for _neg, _order, title_re in sorted(scored):
        for tid in grade_themes:
            if title_re.search(titles[tid]):
                return tid
    return None


def _grades_of(raw) -> List[int]:
    out = []
    for part in re.split(r'[-–,/ ]+', str(raw or '')):
        if part.isdigit() and 5 <= int(part) <= 11:
            out.append(int(part))
    if len(out) == 2 and out[1] - out[0] > 1:
        out = list(range(out[0], out[1] + 1))
    return out


def _skill_coverage():
    """Only break ties between equally frequent methods in reviewed catalogs."""
    path = os.path.join(ROOT, "data", "daily_bank_skills.json")
    with open(path, encoding="utf-8") as stream:
        skills = json.load(stream)
    return {
        theme for theme, tasks in skills.items()
        if {1, 2, 3} <= {item["level"] for item in tasks.values() if item.get("skills")}
    }


def _theme_order(counts, practice):
    return sorted(counts.items(), key=lambda pair: (
        -pair[1], pair[0] not in practice, int(pair[0].split("_T")[1])
    ))


def build() -> Dict:
    """n_reviewed включает явные null. Доли считаются только по темам с задачами банка."""
    titles = _load_titles()
    bank = _bank_coverage()
    overrides = _load_overrides(titles)
    practice = _skill_coverage()
    result: Dict[str, Dict] = {}
    for path in sorted(glob.glob(os.path.join(CATALOG, '*.json'))):
        name = os.path.basename(path)
        if name in SKIP_FILES or name.startswith('_') or 'log' in name:
            continue
        slug = name[:-5]
        with open(path, encoding='utf-8') as f:
            tasks = json.load(f)
        per_grade: Dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
        totals: Dict[int, int] = collections.Counter()
        reviewed = collections.Counter()
        by_grade = overrides.get(slug, {})
        for t in tasks:
            if (t.get('garbled') or t.get('status') == 'needs_review'
                    or not (t.get('text') or '').strip()
                    or (t.get('answer') or '').strip().casefold().startswith('критерии')):
                continue
            text = t.get('text') or ''
            for g in _grades_of(t.get('grade')):
                if (slug, g) in CATALOG_ONLY:
                    continue
                record = by_grade.get(str(g), {}).get(t.get('uid'))
                if record is None and (slug, g) in FULLY_REVIEWED:
                    continue
                totals[g] += 1
                if record is None:
                    tid = classify(text, g, titles)
                else:
                    reviewed[g] += 1
                    tid = record['theme_id']
                if tid and bank.get((g, titles[tid]), 0) > 0:
                    per_grade[g][tid] += 1
        grades_out = {}
        for g in sorted(totals):
            cnt = per_grade[g]
            classified = sum(cnt.values())
            if not classified and not reviewed[g]:
                continue
            grades_out[str(g)] = {
                'n_tasks': totals[g],
                'n_classified': classified,
                'themes': [
                    {'id': tid, 'title': titles[tid], 'count': n,
                     'share': round(n / classified, 3)}
                    for tid, n in _theme_order(cnt, practice if reviewed[g] else set())
                ],
            }
            if reviewed[g]:
                grades_out[str(g)]['n_reviewed'] = reviewed[g]
        if grades_out:
            result[slug] = grades_out
    return result


def main() -> None:
    data = build()
    titles = _load_titles()
    bank = _bank_coverage()
    bank_themes = {
        str(g): [tid for tid in themes_for_grade(titles, g) if bank.get((g, titles[tid]), 0) > 0]
        for g in range(5, 12)
    }
    payload = {
        '_about': ('Частоты тем реальных задач каталога олимпиад по классам. '
                   'Разметка по UID из data/olympiad_topic_overrides.json имеет приоритет. '
                   'Остальные задачи классифицируются по словам условия. '
                   'n_reviewed учитывает проверенные записи, включая явный отказ назначать тему. '
                   'Доли рассчитаны среди задач с темой, представленной в банке. '
                   'Генерируется scripts/build_olympiad_topic_profiles.py — руками не править.'),
        'olympiads': data,
        'bank_themes': bank_themes,
    }
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    for slug, grades in data.items():
        line = ', '.join(
            f"{g}кл: {v['n_classified']}/{v['n_tasks']} → "
            f"{v['themes'][0]['title'] if v['themes'] else 'нет подходящих тем'}"
            for g, v in grades.items()
        )
        print(f'{slug}: {line}')


if __name__ == '__main__':
    main()
