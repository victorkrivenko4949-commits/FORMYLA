# -*- coding: utf-8 -*-
"""
services/real_probnik.py — REAL_PROBNIK_V1 (28.10.2026): реальные пробники
из «Каталога задач олимпиад» (data/olymp_catalog/*.json).

Занятие-пробник в ротации 1-из-6 теперь — реальный вариант выбранной
олимпиады прошлых лет: (год, этап, класс). Порядок выдачи — «свежий год →
старый», внутри года этапы от простого к сложному (владелец, 28.10.2026).

Как устроено
------------
* олимпиада пользователя — slug активного prep-плана; slug → файл
  data/olymp_catalog/<slug>.json (для двух slug есть алиасы);
* варианты группируются по году, этапу и классу, с учётом документа
  и билета, если в одном документе даны разные варианты;
  класс берётся ТОЛЬКО точный: если класса пользователя нет в каталоге —
  пробника нет (без подмен классов); для grade=None (обход каталога) —
  ближайший к 9-му;
* код пробника real-<slug>-<год>-<этап+теги>-g<класс>: этап — слаг
  названия + хеш названия + хеш состава (номеров задач) — код зависит
  только от собственного идентификатора варианта и стабилен при
  пополнении каталога; параллельные комплекты различаются тегом
  состава. Для отдельных билетов «Физтеха» в код включены номер
  билета и версия его заданий;
* пробник создаётся ЛЕНИВО, в момент назначения занятия-пробника:
  Probnik(type='stage') + OlympiadTask из задач каталога. Повторный
  вызов — no-op (идемпотентно по code). Ничего не удаляет и НЕ делает
  commit — пробник коммитится транзакцией вызывающего кода;
* выданные варианты не повторяются (used_codes из curator_lessons);
  когда все годы пройдены — снова самый свежий (архив конечен, это
  задокументированное поведение пилота);
* длительность — только по регламенту ВсОШ (школьный/муниципальный
  120, региональный/заключительный 240 минут); для других олимпиад
  длительность не выдумываем: None — сдача без таймера (stage_active
  скрывает таймер). Пороги призёра/победителя НЕ выдумываем: None,
  пока не внесены официальные значения;
* всё работает через существующие страницы /olympiads/probnik/<code>,
  stage_start/stage_submit и maybe_complete_probnik — без нового UI.

Чертежи условий/решений — из полей fig_statement/fig_solution каталога
(static/olymp_figures/FINAL_FIGURES/...), отдаются с URL /static/...
(см. figures_for_task).
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from services.olympiad_scope import is_retired_olympiad
from services.reviewed_papers import REVIEWED_PAPERS

logger = logging.getLogger(__name__)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Источник пробников — очищенный каталог data/olymp_catalog_final
# (сборка run_all.py). Фолбэк на data/olymp_catalog, если его нет.
_DATA_DIR = os.path.join(_ROOT, 'data', 'olymp_catalog_final')
if not os.path.isfile(os.path.join(_DATA_DIR, '_index.json')):
    _DATA_DIR = os.path.join(_ROOT, 'data', 'olymp_catalog')

# slug prep-плана → имя файла каталога (без .json), где оно отличается.
_SLUG_ALIASES = {
    'turnir-gorodov': 'turgor',
    'pokori-vorobievy-gory': 'pvg',
    'fiztekh': 'phystech',  # одна олимпиада, разные исторические слаги
}

# РСОШ, «Физтех–2016», 10 класс. Билеты 5 и 6 находятся в одном PDF
# на страницах 1–3 и 4–6. Последний номер нельзя вывести из длины списка.
_PHYSTECH_2016_DOC = '5550804-ans-math-10-final-15-16.pdf'

_PHYSTECH_2016_PAGES = {'5': {'1', '2', '3'}, '6': {'4', '5', '6'}}

# Проверено по официальным PDF (РСОШ, tasks.olimpiada.ru): полный состав
# комплекта = (год, этап, класс, документ) → число задач. Если группа
# каталога меньше — она НЕПОЛНЫЙ фрагмент и пробником не выдаётся.
_VERIFIED_VARIANT_SIZES: Dict[str, Dict[Tuple[int, str, int, str], int]] = {
    'phystech': {
        (2016, 'Заключительный этап', 10, _PHYSTECH_2016_DOC): 6,
    },
    'kurchatov': {
        # Kurchatov_Math_2025.pdf и варианты № 1 отбора для 6–7, 8–9, 10–11.
        **{(2025, 'Заключительный этап', g, ''): 5 for g in range(6, 11)},
        (2025, 'Заключительный этап', 11, ''): 6,
        **{(2025, 'Отборочный этап', g, ''): 6 for g in range(6, 12)},
    },
}

# Ранг «сложности» этапа: меньше — проще (внутри года по возрастанию).
_ROUND_RANK = (
    ('школьн', 1),
    ('дистанционн', 2),
    ('заочн', 2),
    ('муниципальн', 3),
    ('отборочн', 4),
    ('осенн', 4),
    ('весенн', 5),
    ('базов', 5),
    ('региональн', 6),
    ('основной', 6),
    ('сложн', 7),
    ('заключительн', 8),
    ('финал', 8),
)

# Этап → однословный слаг для кода. Порядок: частные ключи раньше общих
# («базов»/«сложн» раньше «тур», иначе Турнир городов схлопнется в «tour»).
_ROUND_KEYWORDS = (
    ('школьн', 'school'),
    ('дистанционн', 'dist'),
    ('заочн', 'dist'),
    ('муниципальн', 'municipal'),
    ('отборочн', 'qual'),
    ('региональн', 'regional'),
    ('заключительн', 'final'),
    ('финал', 'final'),
    ('основной', 'main'),
    ('базов', 'basic'),
    ('сложн', 'advanced'),
    ('осенн', 'autumn'),
    ('весенн', 'spring'),
    ('тур', 'tour'),
)

# Длительность по регламенту ВсОШ по математике (Москва, vos.olimpiada.ru):
# школьный этап — 120 минут для 9–11 классов (90 для 5–8, 60 для 4);
# муниципальный — 120 минут для всех классов. Региональный и
# заключительный этапы — ДВУХДНЕВНЫЕ (235 и 300 минут за тур):
# единый таймер на весь комплект не задаём (multi_day -> None).
_DURATION_BY_ROUND = (
    ('муниципальн', 120),
)

_MIN_YEAR = 1930
_MIN_VARIANT_TASKS = 3


# ─── Каталог: загрузка и группировка вариантов ────────────────────────────

def _file_slug(slug: str) -> str:
    return _SLUG_ALIASES.get(slug, slug)


def _load_catalog(slug: str) -> Optional[List[Dict[str, Any]]]:
    """Задачи олимпиады из data/olymp_catalog/<file>.json (или None)."""
    if (not re.fullmatch(r'[a-z0-9-]+', slug or '')
            or is_retired_olympiad(slug) or _file_slug(slug) in {'quarantine', 'other'}):
        return None
    path = os.path.join(_DATA_DIR, f'{_file_slug(slug)}.json')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:  # noqa: BLE001
        logger.warning('[real_probnik] %s: %r', path, e)
        return None
    return data if isinstance(data, list) else None


def _round_rank(round_name: str) -> int:
    name = str(round_name or '').strip().lower()
    for key, rank in _ROUND_RANK:
        if key in name:
            return rank
    return 4  # нейтральный ранг для неизвестных этапов


_B36 = '0123456789abcdefghijklmnopqrstuvwxyz'


def _name_tag(round_name: str) -> str:
    """Короткий стабильный тег названия этапа (3 символа, base36).

    Детерминирован ТОЛЬКО от полного названия: добавление в каталог
    нового этапа/года не меняет теги существующих. Используется при
    коллизии слагов внутри одного года (разные названия -> один слаг).
    """
    h = hashlib.md5(str(round_name).strip().lower().encode('utf-8')).hexdigest()
    n = int(h[:8], 16) % (36 ** 3)
    out = ''
    for _ in range(3):
        out = _B36[n % 36] + out
        n //= 36
    return out


def _round_slug(round_name: str) -> str:
    """Однословный слаг этапа (без дефисов — код пробника должен
    однозначно разбираться обратно на части).

    Цифра из названия сохраняется («1 тур» -> tour1, «2 тур» -> tour2):
    слаг зависит от названия, а не от позиции в архиве."""
    name = str(round_name or '').strip().lower()
    for key, slug in _ROUND_KEYWORDS:
        if key in name:
            base = slug
            break
    else:
        base = 'round'
    import re as _re
    m = _re.search(r'\d+', name)
    if m:
        base += m.group(0)
    return base


def _duration_for(round_name: str, is_vsosh: bool,
                   grade: Optional[int] = None) -> Optional[int]:
    """Длительность этапа по регламенту ВсОШ (минуты) или None.

    Придумывать длительность для других олимпиад не можем: без
    подтверждённого регламента таймера нет — сдача без ограничения
    времени (stage_active скрывает таймер при duration_minutes=None).
    Школьный этап зависит от класса: 120 минут для 9–11, 90 для 5–8,
    60 для 4 (vos.olimpiada.ru, 2026/27).
    """
    if not is_vsosh:
        return None
    name = str(round_name or '').lower()
    if 'школьн' in name:
        if not grade:
            return None
        if grade <= 4:
            return 60
        if grade <= 8:
            return 90
        return 120
    for key, minutes in _DURATION_BY_ROUND:
        if key in name:
            return minutes
    return None  # региональный/заключительный — двухдневные: без таймера


def _stage_key(round_name: str) -> Optional[str]:
    name = str(round_name or '').lower()
    for key, slug in (('школьн', 'school'), ('муниципальн', 'municipal'),
                      ('региональн', 'regional'), ('заключительн', 'final')):
        if key in name:
            return slug
    return None


def _as_int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _source_doc(task: Dict[str, Any]) -> str:
    """Имя исходного документа задачи (PDF из source-URL, без якоря).

    Нужно, чтобы НЕ смешивать в один «вариант» задачи из РАЗНЫХ
    официальных документов (параллельные комплекты/классы,
    ошибочно сведённые в один класс каталогом).
    """
    src = str(task.get('source') or '')
    tail = src.split('#')[0].rstrip('/')
    return tail.rsplit('/', 1)[-1]


def statement_image_url(task: Dict[str, Any], *, fig_dir=None) -> Optional[str]:
    """Только явная привязка. По номеру и похожему тексту файлы не подбираем."""
    path = task.get('statement_image')
    if not isinstance(path, str) or not re.fullmatch(r'v6/[a-f0-9]{24}\.png', path):
        return None
    directory = fig_dir if fig_dir is not None else os.path.join(_ROOT, 'static', 'olymp_figures')
    if not os.path.isfile(os.path.join(directory, path)):
        return None
    return '/static/olymp_figures/' + path


# Сломанные управляющие знаки PDF и глифы из пользовательской области
# Юникода нечитаемы без шрифта-источника. Нельзя выдавать их как формулы.
DAMAGED_GLYPH = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd\uffff\ue000-\uf8ff]')
ANSWER_IN_STATEMENT = re.compile(r'(?:^|[\s.])(?:Решение|Ответ)\s*[.:]|\\begin\{solution\}')


def damaged_content(task):
    return any(DAMAGED_GLYPH.search(task.get(field) or '')
               for field in ('text', 'solution', 'answer'))


def _ticket(slug: str, task: Dict[str, Any]) -> str:
    """Номер билета из каталога, без вывода по номеру задачи или странице."""
    if _file_slug(slug) != 'phystech':
        return ''
    value = task.get('variant')
    return '' if value is None else str(value).strip()


def _matches_paper(task: Dict[str, Any], year: int, rnd: str, grade: int) -> bool:
    """Сверяем реквизиты до поиска проверенного комплекта по ключу."""
    return ((task.get('grade') is None or _as_int(task['grade']) == grade)
            and (task.get('year') is None or _as_int(task['year']) == year)
            and (not task.get('round') or task['round'] == rnd))


def usable_variant(slug: str, year: int, rnd: str, grade: int,
                   tasks: List[Dict[str, Any]], doc: str = '') -> bool:
    """Отбрасываем весь сомнительный вариант, сохраняя исходные номера."""
    if is_retired_olympiad(slug) or len(tasks) < _MIN_VARIANT_TASKS:
        return False
    if any(not _matches_paper(t, year, rnd, grade)
           or t.get('archive_only') or t.get('garbled') or t.get('status') == 'needs_review'
           or damaged_content(t) or ANSWER_IN_STATEMENT.search(t.get('text') or '')
           or not (t.get('text') or '').strip() or not (t.get('solution') or '').strip()
           or (t.get('answer') or '').strip().casefold().startswith('критерии')
           for t in tasks):
        return False
    nums = [str(t.get('num') or '').strip().split(' ', 1)[0] for t in tasks]
    if not all(nums) or len(set(nums)) != len(nums):
        return False
    # Для сверенного комплекта знаем и последний номер, и точное содержание.
    # Тем же списком пользуется отчёт о пропусках, в том числе в конце тура.
    key = (_file_slug(slug), year, rnd, grade)
    review = REVIEWED_PAPERS.get(key)
    if review:
        if doc and doc != review.get('document'):
            return False
        if set(nums) != {str(i) for i in range(1, review['size'] + 1)}:
            return False
        ordered = sorted(tasks, key=lambda t: _num_sort_key(str(t['num'])))
        raw = json.dumps(ordered, ensure_ascii=False, sort_keys=True).encode()
        if hashlib.sha256(raw).hexdigest() != review['digest']:
            return False
        from services.daily_olympiad import _complete_practice_paper
        return _complete_practice_paper(ordered, grade)
    if _file_slug(slug) == 'lomonosov':
        # В старом импорте есть фрагменты и задачи из соседних классов.
        return False
    if _file_slug(slug) == 'phystech':
        tickets = {_ticket(slug, t) for t in tasks}
        if len(tickets) != 1:
            return False
        ticket = next(iter(tickets))
        if ticket:
            # Прямые вызовы usable_variant тоже должны отсекать смесь PDF
            # и пропущенный первый номер. Для размеченных билетов нумерация с 1.
            docs = {_source_doc(t) for t in tasks}
            if len(docs) != 1 or '' in docs or (doc and doc not in docs):
                return False
            doc = next(iter(docs))
            if not re.fullmatch(r'[1-9][0-9]{0,3}', ticket):
                return False
            ticket_nums = {str(t.get('num')).strip() for t in tasks}
            if ticket_nums != {str(i) for i in range(1, len(tasks) + 1)}:
                return False
            if doc == _PHYSTECH_2016_DOC:
                pages = _PHYSTECH_2016_PAGES.get(ticket, set())
                if any(t['source'].partition('#page=')[2] not in pages for t in tasks):
                    return False
        elif any(_source_doc(t) == _PHYSTECH_2016_DOC for t in tasks):
            return False
    need = _VERIFIED_VARIANT_SIZES.get(_file_slug(slug), {}).get((year, rnd, grade, doc))
    if need is not None:
        return set(nums) == {str(i) for i in range(1, need + 1)}
    # Проверяем пропуски в простой нумерации. Подпункты и дни тура
    # (1а, 1б, 2.1) имеют собственные правила.
    if all(n.isdecimal() for n in nums):
        ordered = sorted(int(n) for n in nums)
        # Вариант «Росатома» с № 4–6 подряд не покрывает начало работы.
        # Для других олимпиад возможна сквозная нумерация по дням.
        if _file_slug(slug) == 'rosatom' and ordered[0] != 1:
            return False
        return ordered == list(range(ordered[0], ordered[0] + len(nums)))
    return True


# С 2013 года 11 класс ММО пишет два дня. Старые двухдневные туры ещё не сверены.
_DAY_SPLIT_FROM = 2013


def _split_by_day(tasks: List[Dict[str, Any]], by_doc: Dict[str, list]) -> Dict[str, list]:
    """Два дня тура с одинаковыми номерами: {'день 1': [...], 'день 2': [...]}.

    Если у каждого дня свой документ, остаётся обычное разделение по документам.
    Повтор номера внутри дня означает параллельные комплекты, день тут не поможет.
    """
    days: Dict[str, list] = {}
    for t in tasks:
        day = _as_int(t.get('day'))
        if not day:
            return {}
        days.setdefault(f'день {day}', []).append(t)
    if len(days) < 2 or any(len({str(t.get('num')) for t in vt}) != len(vt) for vt in days.values()):
        return {}
    by_uid = [{frozenset(id(t) for t in vt) for vt in split.values()} for split in (days, by_doc)]
    return {} if by_uid[0] == by_uid[1] else days


def _split_by_variant(tasks: List[Dict[str, Any]]) -> Dict[str, list]:
    """Параллельные варианты одного документа: {'': [...], 'вариант 2': [...]}.

    Задачи без поля variant — ранее выданный комплект, он сохраняет свой состав.
    """
    split: Dict[str, list] = {}
    for t in tasks:
        value = str(t.get('variant') or '').strip()
        if value and not re.fullmatch(r'[0-9А-Яа-яЁё ]{1,30}', value):
            return {}
        split.setdefault(f'вариант {value}' if value else '', []).append(t)
    if len(split) < 2 or any(len({str(t.get('num')) for t in vt}) != len(vt) for vt in split.values()):
        return {}
    return split


def _grouped_variants(tasks: List[Dict[str, Any]], slug: str = '') -> Dict[Tuple[int, str, str], Dict[int, list]]:
    """(год, этап, документ) → {класс: [задачи]}.

    Если внутри (год, этап, класс) есть задачи с ОДИНАКОВЫМИ номерами —
    это разные официальные комплекты (параллельные варианты или задачи
    из чужого класса, ошибочно попавшие в этот): разбиваем по исходному
    документу, чтобы пробник был ОДНИМ официальным комплектом, а не
    склейкой (ревью 28.10.2026). Задачи без source приписываются к
    документу, если он один; иначе отбрасываются (неатрибуируемы).
    """
    raw: Dict[Tuple[int, str], Dict[int, list]] = {}
    for t in tasks:
        if not isinstance(t, dict) or t.get('archive_only'):
            continue
        year = _as_int(t.get('year'))
        rnd = t.get('round')
        grade = _as_int(t.get('grade'))
        if year is None or year < _MIN_YEAR or not rnd or grade is None:
            continue
        raw.setdefault((year, str(rnd)), {}).setdefault(grade, []).append(t)

    groups: Dict[Tuple[int, str, str], Dict[int, list]] = {}
    for (year, rnd), per_grade in raw.items():
        for grade, vt in per_grade.items():
            nums = [str(t.get('num') or '') for t in vt]
            if len(set(nums)) == len(nums):
                # номера уникальны — один комплект, документ не нужен
                groups.setdefault((year, rnd, ''), {}).setdefault(grade, []).extend(vt)
                continue
            # Билеты «Физтеха» дальше делит ordered_variants.
            split = {} if _file_slug(slug) == 'phystech' else _split_by_variant(vt)
            if split:
                for label, label_tasks in split.items():
                    groups.setdefault((year, rnd, label), {}).setdefault(grade, []).extend(label_tasks)
                continue
            # дубликаты номеров: разбиваем по исходному документу
            by_doc: Dict[str, list] = {}
            no_src: list = []
            for t in vt:
                doc = _source_doc(t)
                if doc:
                    by_doc.setdefault(doc, []).append(t)
                else:
                    no_src.append(t)
            if len(by_doc) == 1 and no_src:
                # единственный документ — приписываем безsource-задачи к нему
                only = next(iter(by_doc))
                by_doc[only].extend(no_src)
            split = (year >= _DAY_SPLIT_FROM and _split_by_day(vt, by_doc)) or by_doc
            for doc, doc_tasks in split.items():
                groups.setdefault((year, rnd, doc), {}).setdefault(grade, []).extend(doc_tasks)
    return groups


# (year, recorded grade, other eligible grade, document). The 2022
# collection identifies grades 8–9 on page 11 and 10–11 on page 19.
# The remaining papers identify both grades on page 1.
_SHARED_QUALIFIERS = (
    (2022, 9, 8, 'https://old.olimpiadakurchatov.ru/upload/files/Kurchatov_2022_1_Math_11.pdf'),
    (2022, 10, 11, 'https://old.olimpiadakurchatov.ru/upload/files/Kurchatov_2022_1_Math_11.pdf'),
    (2024, 8, 9, 'https://tasks.olimpiada.ru/upload/files/tasks/389/2023/389-taskssol-math-8-9-otbor-23-24.pdf'),
    (2024, 10, 11, 'https://tasks.olimpiada.ru/upload/files/tasks/389/2023/389-taskssol-math-10-11-otbor-23-24.pdf'),
    (2025, 9, 8, 'https://old.olimpiadakurchatov.ru/upload/files/2025/math_8-9_2025_1.pdf'),
    (2025, 10, 11, 'https://old.olimpiadakurchatov.ru/upload/files/2025/math_10-11_2025_0.pdf'),
)


def _include_shared_papers(slug, groups):
    """Keep one record per problem and an independent mock code per eligible grade."""
    if _file_slug(slug) != 'kurchatov':
        return
    for year, source, target, doc in _SHARED_QUALIFIERS:
        by_grade = groups.get((year, 'Отборочный этап', ''), {})
        tasks = by_grade.get(source, ())
        if (target not in by_grade and len(tasks) == 6
                and {t.get('num') for t in tasks} == set('123456')
                and all((t.get('source') or '').partition('#')[0] == doc for t in tasks)):
            by_grade[target] = [dict(t, grade=str(target)) for t in tasks]


def ordered_variants(slug: str, grade: Optional[int]) -> List[Dict[str, Any]]:
    """Доступные варианты (год, этап, класс) по порядку выдачи.

    Порядок: год по убыванию (свежий → старый), внутри года — этапы от
    простого к сложному. Класс — ТОЛЬКО точный: нет класса в каталоге —
    нет пробника (подмен классов не бывает; grade=None — обход каталога,
    берём ближайший к 9-му). Для «Ломоносова» требуется явный выбор класса.
    """
    if _file_slug(slug) == 'lomonosov' and grade is None:
        return []
    tasks = _load_catalog(slug)
    if not tasks:
        return []
    groups = _grouped_variants(tasks, slug)
    _include_shared_papers(slug, groups)
    if not groups:
        return []
    grades_avail = sorted({g for per_round in groups.values() for g in per_round})
    if not grades_avail:
        return []
    if grade is None:
        target = min(grades_avail, key=lambda g: abs(g - 9))
    elif grade in grades_avail:
        target = grade
    else:
        return []
    out: List[Dict[str, Any]] = []
    for key in sorted(
        groups,
        key=lambda k: (-k[0], _round_rank(k[1]), k[1], k[2]),
    ):
        vt = groups[key].get(target)
        if not vt or len(vt) < _MIN_VARIANT_TASKS:
            continue
        year, rnd, doc = key
        # В Росатоме номер хранит ещё вариант и площадку. Без разделения
        # соединялись десятки разных работ одного года в один пробник.
        variants: Dict[Tuple[str, str], list] = {}
        if _file_slug(slug) == 'phystech':
            vt = sorted(vt, key=lambda t: _as_int(_ticket(slug, t)) or 0)
        for task in vt:
            task_doc, label = ('', doc) if re.fullmatch(r'день \d+|вариант .+', doc) else (doc, '')
            if _file_slug(slug) == 'rosatom':
                num, _, label = str(task.get('num') or '').strip().partition(' ')
                task = dict(task, num=num)
            elif ticket := _ticket(slug, task):
                # Один PDF «Физтеха» содержит несколько самостоятельных билетов.
                task_doc, label = _source_doc(task), f'билет {ticket}'
            variants.setdefault((task_doc, label), []).append(task)
        for (task_doc, label), tasks_in_variant in variants.items():
            if not usable_variant(slug, year, rnd, target, tasks_in_variant, task_doc):
                continue
            if label.startswith('вариант ') and '1' not in {str(t.get('num')) for t in tasks_in_variant}:
                continue  # начало параллельного варианта не найдено
            out.append({'year': year, 'round': rnd, 'grade': target,
                        'tasks': tasks_in_variant, 'doc': task_doc, 'label': label})
    return out


# ─── Коды пробников (детерминированные, без коллизий) ─────────────────────

def variant_codes(slug: str, grade: Optional[int]) -> List[Tuple[str, Dict[str, Any]]]:
    """[(код, вариант)] по порядку выдачи; коды уникальны и СТАБИЛЬНЫ.

    Каждому этапу соответствует тег полного названия (_name_tag).
    Прежние комплекты различаются по хешу UID задач (_set_tag), а
    билеты «Физтеха» с полем variant — по номеру и версии заданий.
    Добавление в каталог других комплектов, лет и этапов не меняет
    существующие коды в curator_lessons."""
    variants = ordered_variants(slug, grade)
    out: List[Tuple[str, Dict[str, Any]]] = []
    for v in variants:
        out.append((_variant_code(slug, v), v))
    return out


def _ticket_revision(tasks: List[Dict[str, Any]]) -> str:
    """Версия билета для ручных назначений и автоматической выдачи."""
    fields = ('num', 'uid', 'text', 'solution', 'answer')
    contents = sorted(tuple(str(t.get(k) or '') for k in fields) for t in tasks)
    return hashlib.sha256(json.dumps(contents, ensure_ascii=False).encode()).hexdigest()[:10]


def _variant_code(slug: str, variant: Dict[str, Any]) -> str:
    rnd, tasks = variant['round'], variant['tasks']
    part = _round_slug(rnd) + _name_tag(rnd)
    ticket = _ticket(slug, tasks[0])
    if ticket:
        # В старой выдаче комплект хранится по коду. У переиздания новый
        # код даже при сохранённых UID и перестановке номеров внутри билета.
        part += f'-v{ticket}-{_ticket_revision(tasks)}'
    elif any(t.get('paper_revision') == 'content' for t in tasks):
        # У исправленного ответа тот же UID. Меняем только трёхзначный
        # тег, чтобы прежние выдачи не пересоздавались и учитывались
        # в истории. Ранее опубликованные коды с датой остаются прежними.
        part += _name_tag(_ticket_revision(tasks))
    else:
        part += _set_tag(tasks)
    return f'real-{_file_slug(slug)}-{variant["year"]}-{part}-g{variant["grade"]}'[:50]


def _set_tag(vt: List[Dict[str, Any]]) -> str:
    """Стабильный идентификатор СОСТАВА комплекта: хеш uid задач.

    Зависит только от набора задач самого варианта (uid, а не номера:
    параллельные комплекты могут иметь одинаковую нумерацию — как
    «Ломоносов»-2023). Добавление в каталог новых документов/этапов
    код не меняет; разные комплекты получают разные теги.
    """
    uids = sorted(str(t.get('uid') or t.get('num') or '') for t in vt)
    return _name_tag(','.join(uids))


def _competition_name(slug: str) -> str:
    """Название олимпиады из индекса каталога (для Probnik.competition)."""
    try:
        with open(os.path.join(_DATA_DIR, '_index.json'),
                  encoding='utf-8') as f:
            index = json.load(f)
        for row in index:
            if row.get('slug') == slug:
                return str(row.get('name') or slug)[:50]
    except Exception as e:  # noqa: BLE001
        logger.warning('[real_probnik] index read failed: %r', e)
    return _file_slug(slug)[:50]


def _variant_title(slug: str, v: Dict[str, Any]) -> str:
    title = f'{_competition_name(slug)} {v["year"]}, {v["round"]}, {v["grade"]} класс'
    if v.get('label'):
        title += ' ' + v['label']
    return title[:200]


def _num_sort_key(v: Any) -> Tuple[int, str]:
    """Сортировка '1' < '2' < ... < '10' < '2a': (число, суффикс)."""
    s = str(v or '').strip()
    head, tail = '', s
    for i, ch in enumerate(s):
        if ch.isdigit():
            head += ch
        else:
            tail = s[i:]
            break
    return (_as_int(head) or 0, tail)


def _variant_task_numbers(vt: List[Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    """Единая нумерация задач варианта: [(номер, задача)] по порядку.

    Используется и при создании OlympiadTask, и при поиске чертежей
    (figures_for_task) — гарантия, что номер в БД соответствует задаче
    каталога, включая случаи дублей номеров (день.номер).
    """
    used: set = set()
    out: List[Tuple[str, Dict[str, Any]]] = []
    for t in sorted(vt, key=lambda x: ((x.get('day') or 0),
                                      _num_sort_key(x.get('num')))):
        num = _task_number(t, used)
        used.add(num)
        out.append((num, t))
    return out


def _difficulty_at(i: int, n: int) -> str:
    if n <= 1:
        return 'green'
    frac = i / max(n - 1, 1)
    if frac < 0.3:
        return 'green'
    if frac < 0.6:
        return 'yellow'
    if frac < 0.85:
        return 'orange'
    return 'red'


def _task_number(t: Dict[str, Any], used: set) -> str:
    """Номер задачи внутри варианта; при дубле — 'день.номер'."""
    num = str(t.get('num') or '').strip()[:10]
    if num and num not in used:
        return num
    day = str(t.get('day') or 1)
    alt = f'{day}.{num}'[:10]
    if alt and alt not in used:
        return alt
    return str(len(used) + 1)  # крайний случай: нумеруем по порядку


def _idea_from_solution(solution: str) -> str:
    """Первая фраза решения как «идея» (максимум 300 символов)."""
    s = (solution or '').strip()
    if not s:
        return ''
    for sep in ('. ', '! ', '? '):
        idx = s.find(sep)
        if 0 < idx < 300:
            return s[:idx + 1].strip()
    return s[:300].strip()


# ─── Ленивое создание пробника ────────────────────────────────────────────

def ensure_real_probnik(code: str, variant: Dict[str, Any], slug: str,
                        number: int = 1) -> Optional[Dict[str, str]]:
    """Создать Probnik + OlympiadTask из варианта каталога (идемпотентно).

    НЕ делает commit — только flush: пробник попадает в БД транзакцией
    вызывающего кода (атомарность _insert_lesson/_advance_stale).
    Создание обёрнуто в SAVEPOINT (begin_nested): при ошибке откатывается
    только создание пробника, а не вся транзакция вызывающего кода.
    Возвращает {'code': ..., 'title': ...} или None.
    """
    try:
        from models import db
        from models_olympiad import Probnik, OlympiadTask
    except Exception as e:  # noqa: BLE001
        logger.warning('[real_probnik] models import failed: %r', e)
        return None

    try:
        existing = Probnik.query.filter_by(code=code).first()
        if existing is not None:
            return {'code': existing.code, 'title': existing.title or code}

        year, rnd, grade = variant['year'], variant['round'], variant['grade']
        vt = variant['tasks']
        if is_retired_olympiad(slug) or any(
                t.get('archive_only') or not _matches_paper(t, year, rnd, grade)
                for t in vt):
            return None
        guarded = (_file_slug(slug), year, rnd, grade) in REVIEWED_PAPERS
        if (guarded or _file_slug(slug) in ('lomonosov', 'euler')) and (
                not usable_variant(slug, year, rnd, grade, vt, variant.get('doc', ''))
                or code != _variant_code(slug, variant)):
            return None
        if (vt and (_ticket(slug, vt[0]) or any(t.get('paper_revision') for t in vt))
                and code != _variant_code(slug, variant)):
            # Сохранённое назначение выше не меняем. Под чужим или старым
            # кодом создавать новую редакцию билета нельзя.
            return None
        is_vsosh = _file_slug(slug) == 'vsosh'
        # вариант в несколько дней (двухдневный региональный и т.п.) —
        # НЕ одна сессия: выдумывать единый таймер нельзя, длительность
        # не задаём (без таймера), границы дней отмечаем в описании
        days = sorted({(t.get('day') or 0) for t in vt} - {0})
        multi_day = len(days) > 1
        duration = (None if multi_day
                    else _duration_for(rnd, is_vsosh, grade))
        max_score = 7 * len(vt)
        # Номер слота: если занят (смена класса ученика и т.п.) — следующий.
        slot_number = number
        taken = {r[0] for r in db.session.execute(
            db.text('SELECT number FROM olympiad_probniks '
                    'WHERE competition = :c AND grade = :g '
                    'AND season_year = :y AND type = :t'),
            {'c': _competition_name(slug), 'g': grade, 'y': year,
             't': 'stage'}).fetchall()}
        while slot_number in taken:
            slot_number += 1

        # SAVEPOINT: при сбое создания откатывается только пробник,
        # а не вся транзакция вызывающего кода (долги и т.п.)
        with db.session.begin_nested():
            p = Probnik(
                code=code,
                type='stage',
                number=slot_number,
                title=_variant_title(slug, variant),
                description=(
                    f'Реальный вариант олимпиады ({year}, {rnd}). '
                    f'Источник: каталог задач олимпиад. '
                    + (f'Вариант проходит в {len(days)} дня '
                       f'(дни: {days[0]}–{days[-1]}); задачи идут по дням '
                       'подряд — сдавайте по дню за сессию. ' if multi_day
                       else '')
                    + ('Длительность — по регламенту этапа. '
                       if duration else 'Сдача без ограничения времени '
                       '(регламент этапа не подтверждён). ')
                    + 'Самооценка 0–7 за задачу — шкала платформы.'
                ),
                competition=_competition_name(slug),
                grade=grade,
                season_year=year,
                duration_minutes=duration,
                max_score=max_score,
                # Пороги призёра/победителя не выдумываем — вносятся,
                # когда появятся официальные значения (real values TBD).
                threshold_prize=None,
                threshold_winner=None,
                sort_order=0,
                is_published=True,
            )
            db.session.add(p)
            db.session.flush()

            from services.olymp_solution_origin import source_link

            for i, (num, t) in enumerate(_variant_task_numbers(vt), start=1):
                text = (t.get('text') or '').strip()
                if not text:
                    continue
                solution = (t.get('solution') or '').strip()
                db.session.add(OlympiadTask(
                    probnik_id=p.id,
                    number=num,
                    sort_order=i,
                    difficulty=_difficulty_at(i - 1, len(vt)),
                    method_primary='A1',
                    method_secondary=None,
                    condition_md=text,
                    idea_md=_idea_from_solution(solution),
                    solution_md=solution,
                    answer=str(t.get('answer') or '').strip()[:500] or None,
                    source_prototype=str(source_link(t) or t.get('source') or '').strip()[:200] or None,
                    estimated_minutes=None,
                    max_score=7,
                    year=year,
                    stage=_stage_key(rnd),
                ))
            db.session.flush()
        logger.info('[real_probnik] staged %s: %d tasks', code, len(vt))
        return {'code': code, 'title': _variant_title(slug, variant)}
    except Exception as e:  # noqa: BLE001
        logger.warning('[real_probnik] create %s failed: %r', code, e)
        return None


# ─── Выбор следующего пробника ────────────────────────────────────────────

_CODE_RE = re.compile(r'^(.*)[0-9a-z]{3}(-g\d+)$')
_TICKET_CODE_RE = re.compile(r'^(real-phystech-\d{4}-[a-z0-9]+)-v(\d+)-[0-9a-f]{10}(-g\d+)$')


@lru_cache(maxsize=1)
def _prior_variants():
    """Only explicit predecessors. Old assignments keep their original task numbers."""
    with open(os.path.join(_ROOT, 'data', 'olympiad_variant_history.json'),
              encoding='utf-8') as stream:
        return json.load(stream)


def _code_key(code: str) -> str:
    """Код без хеша состава (_set_tag): real-<slug>-<год>-<этап+тег>-g<класс>.

    Переход на очищенный каталог поменял uid задач, а с ними хеш состава
    у уже выданных кодов. Выданность сверяем по ключу без этого хеша,
    чтобы ученики не получили повторно тот же (год, этап, класс).
    У билетов «Физтеха» номер входит в ключ. Для старого кода без
    номера билета выданным по-прежнему считается весь этап."""
    code = re.sub(r'^real-fiztekh-', 'real-phystech-', code or '')
    code = _prior_variants().get(code, {}).get('current', code)
    ticket = _TICKET_CODE_RE.match(code)
    if ticket:
        return ticket[1] + '-v' + ticket[2] + ticket[3]
    m = _CODE_RE.match(code)
    return (m.group(1) + m.group(2)) if m else (code or '')


def _is_used(code: str, used_codes: set, used_keys: set) -> bool:
    if code in used_codes or _code_key(code) in used_keys:
        return True
    ticket = _TICKET_CODE_RE.match(code)
    return bool(ticket and ticket[1] + ticket[3] in used_keys)

def stage_codes(slug: str, grade: Optional[int],
                stage: Optional[str] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """variant_codes, отфильтрованные по этапу ('school', 'municipal', …).

    stage=None — все этапы (прежнее поведение). Порядок выдачи сохраняется.
    """
    pairs = variant_codes(slug, grade)
    if stage is None:
        return pairs
    return [(c, v) for c, v in pairs if _stage_key(v['round']) == stage]


def has_unused(slug: str, grade: Optional[int], used_codes: set,
               stage: Optional[str] = None) -> bool:
    """Остался ли невыданный вариант (с учётом смены хеша состава)."""
    used_keys = {_code_key(c) for c in used_codes}
    return any(not _is_used(c, used_codes, used_keys)
               for c, _ in stage_codes(slug, grade, stage))


_CODE_STAGES = ('school', 'municipal', 'regional', 'final')


def parse_code(code: str) -> Optional[Dict[str, Any]]:
    """real-<slug>-<год>-<этап+теги>-g<класс> → {'slug','year','stage','grade'}.

    stage — 'school'/'municipal'/'regional'/'final' для этапов ВсОШ-типа,
    иначе None. Не реальный код → None.
    """
    if not code or not code.startswith('real-'):
        return None
    parts = code.split('-')
    if len(parts) < 5 or not parts[-1].startswith('g'):
        return None
    for idx in range(2, len(parts) - 1):
        cand = _as_int(parts[idx])
        if cand is not None and len(parts[idx]) == 4 and _MIN_YEAR <= cand <= 2100:
            part = parts[idx + 1] if idx + 1 < len(parts) - 1 else ''
            stage = next((s for s in _CODE_STAGES if part.startswith(s)), None)
            return {'slug': '-'.join(parts[1:idx]), 'year': cand,
                    'stage': stage, 'grade': _as_int(parts[-1][1:])}
    return None


def next_real_probnik(slug: str, grade: Optional[int],
                      used_codes: set,
                      stage: Optional[str] = None) -> Optional[Dict[str, str]]:
    """Следующий реальный вариант по порядку (свежий год → старый).

    Сначала ОДНОЗНАЧНО определяем следующий вариант (первый
    неиспользованный; когда все выданы — снова самый свежий: архив
    конечен, поведение задокументировано для пилота), затем создаём
    именно его. Порядок не «перепрыгивается» при сбое создания:
    следующий вариант выдавался бы вне очереди и разошёлся бы с
    peek_next_probnik (контекст куратора). Если создание не удалось и
    пробника нет в БД — возвращаем None (занятие-пробник без кода).
    """
    pairs = stage_codes(slug, grade, stage)
    if not pairs:
        return None
    used_keys = {_code_key(c) for c in used_codes}
    choice = next(((i, c, v) for i, (c, v) in enumerate(pairs, start=1)
                  if not _is_used(c, used_codes, used_keys)), None)
    if choice is None:  # все варианты уже выдавались — снова самый свежий
        choice = (1, pairs[0][0], pairs[0][1])
    idx, code, v = choice
    made = ensure_real_probnik(code, v, slug, number=idx)
    if made:
        return made
    # создание не удалось, но пробник мог существовать раньше
    try:
        from models_olympiad import Probnik
        p = Probnik.query.filter_by(code=code).first()
        if p is not None:
            return {'code': p.code, 'title': p.title or p.code}
    except Exception as e:  # noqa: BLE001
        logger.warning('[real_probnik] fallback lookup failed: %r', e)
    return None


def peek_next_probnik(slug: str, grade: Optional[int],
                      used_codes: set,
                      stage: Optional[str] = None) -> Optional[Dict[str, str]]:
    """Ближайший реальный вариант БЕЗ записи в БД (для контекста куратора).

    Порядок тот же, что и у next_real_probnik — куратор видит заранее,
    какой вариант олимпиады ждёт ученика на занятии-пробнике.
    """
    used_keys = {_code_key(c) for c in used_codes}
    pairs = stage_codes(slug, grade, stage)
    for code, v in pairs:
        if _is_used(code, used_codes, used_keys):
            continue
        return {'code': code, 'title': _variant_title(slug, v)}
    if pairs:
        code, v = pairs[0]
        return {'code': code, 'title': _variant_title(slug, v)}
    return None


# ─── Чертежи к задачам реального пробника ─────────────────────────────────

# В отборе «Росатома» 2012 года у варианта 1 сохранились только № 4–6.
# По уже выданному коду рисунки ищем по UID, без назначения этого набора заново.
_RETIRED_MEDIA = {
    'real-rosatom-2012-qual9x7fcd-g11': {
        '4': '9ecf27f2351cae566abbf1b6ff5352125569af567e58e1c5e4904713f9b1338d',
        '5': 'e97a7079b6fcf3c7f97871457ec3cd357411d70e8df0e06053444740cf128fc9',
        '6': '4da81588d05e4589824d202d434b440a253143790def8e708bf49637d821ba67',
    },
}


def _figures_by_number(numbered):
    return {
        number: {
            'statement_image': statement_image_url(task),
            'condition': [_fig(f) for f in (task.get('fig_statement') or [])],
            'solution': [_fig(f) for f in (task.get('fig_solution') or [])],
        }
        for number, task in numbered
    }


def figures_for_variant(probnik_code: str) -> Dict[str, Dict[str, list]]:
    """Один поиск на вариант. Используем ту же нумерацию, что в OlympiadTask."""
    info = parse_code(probnik_code)
    if not info or not info['grade']:
        return {}
    retired = _RETIRED_MEDIA.get(probnik_code)
    if retired:
        indexed = {t['uid']: t for t in _load_catalog(info['slug']) or [] if t.get('uid')}
        return _figures_by_number(
            (number, indexed[uid]) for number, uid in retired.items() if uid in indexed
        )
    prior = _prior_variants().get(probnik_code)
    current_code = prior['current'] if prior else probnik_code
    for code, variant in variant_codes(info['slug'], info['grade']):
        if code == current_code:
            if prior:
                indexed = {task['uid']: task for task in variant['tasks']}
                # A corrected grade may move an older task out of the current paper.
                if not set(prior['tasks'].values()).issubset(indexed):
                    indexed.update({t['uid']: t for t in _load_catalog(info['slug']) or []})
                numbered = [(n, indexed[uid]) for n, uid in prior['tasks'].items() if uid in indexed]
            else:
                numbered = _variant_task_numbers(variant['tasks'])
            return _figures_by_number(numbered)
    return {}


def figures_for_task(probnik_code: str, task_number: str) -> Dict[str, list]:
    """Чертежи только своего комплекта, включая многодневные варианты."""
    return figures_for_variant(probnik_code).get(
        str(task_number or '').strip(), {'condition': [], 'solution': []})


def _fig(path: str) -> Dict[str, str]:
    """Чертёж каталога: и файл, и публичный URL (/static/olymp_figures/...)."""
    return {'file': path, 'url': f'/static/olymp_figures/{path}'}
