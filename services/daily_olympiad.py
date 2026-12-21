# services/daily_olympiad.py — профили олимпиад для «Задач дня» (пункты 5-8).
#
# Задачи дня выдаются по месячному циклу куратора (curator/monthly_cycle):
# 7 тем месяца → тема дня → задачи из FORMYLA_BANK.jsonl по (класс, тема,
# уровень). До этого модуля выбор тем не зависел от выбранной учеником
# олимпиады. Здесь — редакционные профили «что популярно в каждой
# олимпиаде», выраженные точными theme_id из theme_registry (G{grade}_T{n}).
#
# Принципы (согласованы с ревью 2026-10-28):
# * профили — это РЕДАКЦИОННЫЕ ПРИОРИТЕТЫ ПОДГОТОВКИ, а не проценты
#   популярности: база — официальные программы и реальные варианты;
# * слабость ученика первична, редакционный порядок задаёт пул и порядок
#   при отсутствии измерений;
# * точные theme_id (не названия): неизвестный ID должен выявляться
#   тестом, а не молча пропускаться;
# * профили покрывают только реально поддерживаемые классы (пересечение
#   каталога приложения и верифицированных материалов олимпиады);
# * непокрытая олимпиада НЕ подменяется молча общим пулом: статус
#   no_profile возвращается явно (в UI — честная пометка).
#
# Профили покрывают действующий прод-каталог олимпиад (olympiad_prep):
# vsosh, turnir-gorodov, lomonosov, vysshaya-proba, matprazdnik, mmo,
# euler, pokori-vorobievy-gory.

from __future__ import annotations

from functools import lru_cache
import json
import logging
import os
from typing import Dict, List, Optional

from services.reviewed_papers import REVIEWED_CODES

logger = logging.getLogger(__name__)

# Версия профилей: инкрементируется при изменении приоритетов — тогда
# месячные циклы помечаются устаревшими и пересобираются, а выданные
# ранее сеты сверяются по ключу контекста.
PROFILE_VERSION = 1
# Частоты пересчитаны по каталогу после восстановления комплектов.
FREQ_PROFILE_VERSION = 3
# Отдельная версия меняет план только для классов с проверкой тем.
REVIEWED_PROFILE_VERSION = 4

# ── Редакционные профили ────────────────────────────────────────────────
# Каждый профиль: класс → УПОРЯДОЧЕННЫЙ список theme_id (приоритет убывает).
# Первые темы попадают в первый месяц цикла, хвост — в последующие.
# Порядок внутри профиля — редакционный; слабость ученика (level_engine)
# переупорядочивает выборку внутри пула при наличии измерений.

OLYMPIAD_PROFILES: Dict[str, Dict] = {

    # Всероссийская олимпиада школьников по математике — школьный и
    # муниципальный этапы. База: методические рекомендации
    # (Санкт-Петербург, с. 28-29 — темы по классам 5-11) и архив
    # vos.olimpiada.ru.
    'vsosh': {
        'name': 'Всероссийская олимпиада школьников',
        'basis': [
            'https://vos.olimpiada.ru/archive — архив заданий школьного этапа',
            'Методические рекомендации по проведению школьного этапа (СПб, 5-11 классы): '
            'https://mon.tatarstan.ru/file/2529446/',
        ],
        'grade_plans': {
            5: ['G5_T03', 'G5_T02', 'G5_T17', 'G5_T08', 'G5_T07',
                'G5_T04', 'G5_T05', 'G5_T12', 'G5_T14', 'G5_T15',
                'G5_T18', 'G5_T11'],
            6: ['G6_T03', 'G6_T01', 'G6_T08', 'G6_T18', 'G6_T04',
                'G6_T06', 'G6_T09', 'G6_T13', 'G6_T19', 'G6_T12',
                'G6_T15', 'G6_T16'],
            7: ['G7_T03', 'G7_T01', 'G7_T05', 'G7_T07', 'G7_T12',
                'G7_T10', 'G7_T13', 'G7_T14', 'G7_T19', 'G7_T16',
                'G7_T02', 'G7_T04'],
            8: ['G8_T01', 'G8_T05', 'G8_T06', 'G8_T16', 'G8_T03',
                'G8_T14', 'G8_T07', 'G8_T17', 'G8_T11', 'G8_T12',
                'G8_T19', 'G8_T04'],
            9: ['G9_T01', 'G9_T05', 'G9_T16', 'G9_T07', 'G9_T06',
                'G9_T03', 'G9_T10', 'G9_T11', 'G9_T17', 'G9_T14',
                'G9_T04', 'G9_T12'],
            10: ['G10_T04', 'G10_T09', 'G10_T17', 'G10_T06', 'G10_T10',
                 'G10_T01', 'G10_T05', 'G10_T16', 'G10_T12', 'G10_T07',
                 'G10_T11', 'G10_T03'],
            11: ['G11_T04', 'G11_T10', 'G11_T17', 'G11_T05', 'G11_T11',
                 'G11_T01', 'G11_T06', 'G11_T16', 'G11_T13', 'G11_T07',
                 'G11_T19', 'G11_T02'],
        },
    },

    # Турнир городов. База: Википедия (самая частая тема — комбинаторика,
    # далее алгебра/геометрия/алгебра-ЧТ), архив www.turgor.ru.
    'turnir-gorodov': {
        'name': 'Турнир городов',
        'basis': [
            'https://www.turgor.ru/ — архив заданий (осенний/весенний туры)',
            'https://ru.wikipedia.org/wiki/Турнир_городов — статистика тем: '
            'комбинаторика чаще всего, далее алгебра/ЧТ/геометрия',
        ],
        'grade_plans': {
            8: ['G8_T10', 'G8_T14', 'G8_T15', 'G8_T12', 'G8_T11',
                'G8_T07', 'G8_T17', 'G8_T01', 'G8_T18', 'G8_T19',
                'G8_T13', 'G8_T04'],
            9: ['G9_T10', 'G9_T14', 'G9_T15', 'G9_T12', 'G9_T11',
                'G9_T07', 'G9_T17', 'G9_T01', 'G9_T18', 'G9_T03',
                'G9_T13', 'G9_T16'],
            10: ['G10_T10', 'G10_T14', 'G10_T15', 'G10_T12', 'G10_T11',
                 'G10_T07', 'G10_T17', 'G10_T01', 'G10_T18', 'G10_T04',
                 'G10_T13', 'G10_T05'],
            11: ['G11_T11', 'G11_T15', 'G11_T16', 'G11_T13', 'G11_T12',
                 'G11_T07', 'G11_T17', 'G11_T01', 'G11_T19', 'G11_T04',
                 'G11_T14', 'G11_T05'],
        },
    },

    # Олимпиада «Ломоносов». База: реальные варианты (mathus.ru PDF):
    # арифметика/ребусы, ЧТ, геометрия, комбинаторика, игры, текстовые.
    'lomonosov': {
        'name': 'Олимпиада «Ломоносов»',
        'basis': [
            'https://olimpiada.ru/activity/348/tasks — архив заданий',
            'Реальные варианты: https://mathus.ru/olympiads/lomonosov25_5-6.pdf, '
            'lomonosov25_9.pdf, lomonosov25_10-11.pdf — арифметика, ЧТ, геометрия',
        ],
        'grade_plans': {
            5: ['G5_T03', 'G5_T01', 'G5_T02', 'G5_T17', 'G5_T11',
                'G5_T07', 'G5_T08', 'G5_T04', 'G5_T10', 'G5_T14',
                'G5_T16', 'G5_T12'],
            6: ['G6_T03', 'G6_T01', 'G6_T02', 'G6_T18', 'G6_T12',
                'G6_T08', 'G6_T04', 'G6_T10', 'G6_T15', 'G6_T19',
                'G6_T16', 'G6_T13'],
            7: ['G7_T03', 'G7_T04', 'G7_T01', 'G7_T12', 'G7_T16',
                'G7_T07', 'G7_T10', 'G7_T13', 'G7_T18', 'G7_T05',
                'G7_T11', 'G7_T19'],
            8: ['G8_T03', 'G8_T04', 'G8_T01', 'G8_T12', 'G8_T16',
                'G8_T06', 'G8_T10', 'G8_T13', 'G8_T18', 'G8_T09',
                'G8_T11', 'G8_T17'],
            9: ['G9_T04', 'G9_T03', 'G9_T01', 'G9_T12', 'G9_T16',
                'G9_T06', 'G9_T10', 'G9_T13', 'G9_T18', 'G9_T05',
                'G9_T11', 'G9_T17'],
            10: ['G10_T03', 'G10_T04', 'G10_T01', 'G10_T12', 'G10_T16',
                 'G10_T06', 'G10_T10', 'G10_T13', 'G10_T18', 'G10_T05',
                 'G10_T11', 'G10_T17'],
            11: ['G11_T04', 'G11_T03', 'G11_T01', 'G11_T13', 'G11_T17',
                 'G11_T06', 'G11_T11', 'G11_T14', 'G11_T19', 'G11_T05',
                 'G11_T12', 'G11_T18'],
        },
    },

    # «Высшая проба» (НИУ ВШЭ). База: официальные списки тем по классам
    # (olymp.hse.ru PDFs): функции/графики, уравнения, неравенства,
    # системы, комбинаторика и логика, ЧТ, геометрия.
    'vysshaya-proba': {
        'name': 'Высшая проба (НИУ ВШЭ)',
        'basis': [
            'https://olymp.hse.ru/data/2018/03/23/1149612685/vp-matematika-topics.pdf — '
            'официальные списки тем по классам 7-11',
            'https://olymp.hse.ru/data/2024/09/24/2104834895/ — программа '
            '«Комбинаторика и логика» (ноябрь 2024): перебор, Дирихле, графы, игры',
        ],
        'grade_plans': {
            8: ['G8_T06', 'G8_T05', 'G8_T07', 'G8_T10', 'G8_T01',
                'G8_T16', 'G8_T11', 'G8_T03', 'G8_T14', 'G8_T12',
                'G8_T17', 'G8_T08'],
            9: ['G9_T06', 'G9_T05', 'G9_T07', 'G9_T10', 'G9_T01',
                'G9_T16', 'G9_T11', 'G9_T04', 'G9_T14', 'G9_T12',
                'G9_T17', 'G9_T09'],
            10: ['G10_T06', 'G10_T05', 'G10_T07', 'G10_T10', 'G10_T01',
                 'G10_T16', 'G10_T11', 'G10_T03', 'G10_T14', 'G10_T12',
                 'G10_T17', 'G10_T09'],
            11: ['G11_T06', 'G11_T05', 'G11_T07', 'G11_T11', 'G11_T01',
                 'G11_T17', 'G11_T12', 'G11_T03', 'G11_T15', 'G11_T13',
                 'G11_T16', 'G11_T10'],
        },
    },

    # «Покори Воробьёвы горы!» (МГУ). База: ключи и варианты (mathus.ru,
    # pvg.mk.ru): текстовые задачи, ЧТ, инварианты, последовательности,
    # игры, геометрия; 10-11 — функции и параметры.
    'pokori-vorobievy-gory': {
        'name': '«Покори Воробьёвы горы!»',
        'basis': [
            'https://pvg.mk.ru/ — официальная страница олимпиады',
            'Реальные варианты и ключи: https://mathus.ru/olympiads/pvg23_10-11.pdf, '
            'pvg23_5-6_keys.pdf — текстовые, ЧТ, геометрия, параметры',
        ],
        'grade_plans': {
            5: ['G5_T04', 'G5_T05', 'G5_T02', 'G5_T09', 'G5_T11',
                'G5_T07', 'G5_T15', 'G5_T17', 'G5_T14', 'G5_T01',
                'G5_T10', 'G5_T16'],
            6: ['G6_T04', 'G6_T05', 'G6_T01', 'G6_T10', 'G6_T12',
                'G6_T08', 'G6_T16', 'G6_T19', 'G6_T15', 'G6_T02',
                'G6_T11', 'G6_T18'],
            7: ['G7_T05', 'G7_T06', 'G7_T01', 'G7_T09', 'G7_T10',
                'G7_T08', 'G7_T13', 'G7_T19', 'G7_T14', 'G7_T02',
                'G7_T11', 'G7_T17'],
            8: ['G8_T09', 'G8_T01', 'G8_T08', 'G8_T10', 'G8_T14',
                'G8_T13', 'G8_T18', 'G8_T19', 'G8_T04', 'G8_T12',
                'G8_T11', 'G8_T16'],
            9: ['G9_T01', 'G9_T09', 'G9_T10', 'G9_T14', 'G9_T13',
                'G9_T18', 'G9_T16', 'G9_T03', 'G9_T12', 'G9_T11',
                'G9_T05', 'G9_T06'],
            10: ['G10_T01', 'G10_T09', 'G10_T10', 'G10_T14', 'G10_T13',
                 'G10_T18', 'G10_T16', 'G10_T03', 'G10_T12', 'G10_T11',
                 'G10_T05', 'G10_T06'],
            11: ['G11_T01', 'G11_T09', 'G11_T11', 'G11_T15', 'G11_T14',
                 'G11_T19', 'G11_T17', 'G11_T03', 'G11_T13', 'G11_T12',
                 'G11_T05', 'G11_T06'],
        },
    },

    # Московская математическая олимпиада (ММО/МОШ). База: архив
    # olympiads.mccme.ru/mmo — ЧТ, игры, геометрия, комбинаторика,
    # конструкции, неравенства.
    'mmo': {
        'name': 'Московская математическая олимпиада',
        'basis': [
            'https://olympiads.mccme.ru/mmo/ — архив заданий и решений 8-11 классов',
            'https://mos.olimpiada.ru/upload/files/olympiad/Gorodsik/6-7/2019-20/otvety_i_resheniya.pdf '
            '— типовые темы: ЧТ, игры, конструкции',
        ],
        'grade_plans': {
            8: ['G8_T01', 'G8_T13', 'G8_T16', 'G8_T10', 'G8_T14',
                'G8_T03', 'G8_T11', 'G8_T17', 'G8_T07', 'G8_T15',
                'G8_T19', 'G8_T12'],
            9: ['G9_T01', 'G9_T13', 'G9_T16', 'G9_T10', 'G9_T14',
                'G9_T04', 'G9_T11', 'G9_T17', 'G9_T07', 'G9_T15',
                'G9_T12', 'G9_T03'],
            10: ['G10_T01', 'G10_T13', 'G10_T16', 'G10_T10', 'G10_T14',
                 'G10_T04', 'G10_T11', 'G10_T17', 'G10_T07', 'G10_T15',
                 'G10_T12', 'G10_T03'],
            11: ['G11_T01', 'G11_T14', 'G11_T17', 'G11_T11', 'G11_T15',
                 'G11_T04', 'G11_T12', 'G11_T18', 'G11_T07', 'G11_T16',
                 'G11_T13', 'G11_T03'],
        },
    },

    # Олимпиада имени Леонарда Эйлера — 8 класс (региональный уровень
    # ВсОШ для восьмиклассников). База: matol.ru — делимость, неравенства,
    # графы, игры, геометрия.
    'euler': {
        'name': 'Олимпиада имени Леонарда Эйлера',
        'basis': [
            'https://olimpiada.ru/activity/29 — олимпиада для 8 класса',
            'https://matol.ru/ — решения регионального этапа: '
            'делимость, неравенства, графы, игры, геометрия',
        ],
        'grade_plans': {
            8: ['G8_T01', 'G8_T07', 'G8_T12', 'G8_T13', 'G8_T16',
                'G8_T03', 'G8_T14', 'G8_T11', 'G8_T17', 'G8_T10',
                'G8_T18', 'G8_T04'],
        },
    },

    # Математический праздник — 6-7 классы. База: архив
    # olympiads.mccme.ru/matprazdnik — разрезания, конструкции, ребусы,
    # логика, взвешивания, делимость.
    'matprazdnik': {
        'name': 'Математический праздник',
        'basis': [
            'https://olympiads.mccme.ru/matprazdnik/ — задачи и решения 6-7 классов',
            'https://olympiads.mccme.ru/matprazdnik/2016/66-17%20(1).pdf — типовые темы: '
            'разрезания, ребусы, логика, весы',
        ],
        'grade_plans': {
            6: ['G6_T03', 'G6_T19', 'G6_T08', 'G6_T16', 'G6_T12',
                'G6_T01', 'G6_T10', 'G6_T11', 'G6_T15', 'G6_T17',
                'G6_T13', 'G6_T18'],
            7: ['G7_T03', 'G7_T19', 'G7_T08', 'G7_T12', 'G7_T10',
                'G7_T01', 'G7_T09', 'G7_T11', 'G7_T14', 'G7_T18',
                'G7_T13', 'G7_T16'],
        },
    },
}


# ── Частотные профили из реальных вариантов (OLYMPIAD_FREQ_V1) ──────────
# Владелец (06.11.2026): «анализируешь олимпиаду (например, Росатом),
# смотришь самое популярное и даёшь в первую очередь, а потом уже
# оставшееся — для каждого класса и каждой из 11 олимпиад».
# data/olympiad_topic_profiles.json строит
# scripts/build_olympiad_topic_profiles.py по каталогу data/olymp_catalog:
# сколько задач каждой темы было на олимпиаде в этом классе.
# Профиль = популярные темы (по убыванию частоты) → остальные темы.
# Класс, в котором олимпиады нет в каталоге, профиля не получает
# (не каждая олимпиада есть в каждом классе).

_FREQ_PATH = os.path.join(os.path.dirname(__file__), '..', 'data',
                          'olympiad_topic_profiles.json')
_FREQ_CACHE: Optional[Dict] = None

# Минимум распознанных задач, чтобы верить частотам (иначе — редакционный)
FREQ_MIN_TASKS = 5
# Тема с такой долей задач олимпиады попадает в КАЖДЫЙ месяц цикла
# (популярное повторяется чаще, хвост ротируется)
PIN_SHARE = 0.20
MAX_PINNED = 2

# Slug плана подготовки (olympiad_prep) → slug каталога
_PREP_TO_CATALOG = {
    'fiztekh': 'phystech',
    'fizteh': 'phystech',
    'spbu': 'spbgu',
    'formula-edinstva': 'formula-unity',
    'tretye-tysyacheletie': 'formula-unity',
    'mosh': 'mmo',
}

# Названия олимпиад, у которых нет редакционного профиля
_FREQ_NAMES = {
    'rosatom': 'Олимпиада «Росатом»',
    'kurchatov': 'Олимпиада «Курчатов»',
    'phystech': 'Олимпиада «Физтех»',
    'spbgu': 'Олимпиада СПбГУ',
    'formula-unity': '«Формула Единства» / «Третье тысячелетие»',
}


def _freq_data() -> Dict:
    global _FREQ_CACHE
    if _FREQ_CACHE is None:
        try:
            with open(_FREQ_PATH, encoding='utf-8') as f:
                _FREQ_CACHE = json.load(f)
        except Exception:
            logger.exception('daily_olympiad: не прочитан %s', _FREQ_PATH)
            _FREQ_CACHE = {}
    return _FREQ_CACHE


def _prefer_frequency(user_id: Optional[int]) -> bool:
    if not user_id:
        return False
    try:
        from models import User
        u = User.query.get(int(user_id))
        return bool(u is not None and u.is_admin)
    except Exception:
        return False


def catalog_slug(slug: Optional[str]) -> Optional[str]:
    if not slug:
        return None
    return _PREP_TO_CATALOG.get(slug, slug)


def topic_stats(slug: str, grade: int) -> Optional[Dict]:
    """Частоты тем олимпиады в классе (или None — олимпиады нет в классе)."""
    olymp = (_freq_data().get('olympiads') or {}).get(catalog_slug(slug) or '')
    if not olymp:
        return None
    return olymp.get(str(grade))


def profile_for(slug: str, grade: Optional[int], user_id: Optional[int] = None,
                freq: Optional[bool] = None) -> Optional[Dict]:
    """Профиль олимпиады для класса.

    {'slug', 'name', 'version', 'themes', 'pinned', 'source'}:
    themes — сначала популярные на этой олимпиаде темы (по убыванию
    частоты в реальных вариантах), затем оставшиеся; pinned — самые
    частые темы, которые идут в каждый месяц цикла.

    Возвращает None, если олимпиада не поддерживается или её нет в этом
    классе (не молча подменяя общим пулом).

    Для олимпиад без редакционного плана частоты доступны всем.
    Готовые редакционные планы учеников сохраняются. Явный freq=False
    выбирает только редакционный план.
    """
    if not slug or grade is None:
        return None
    try:
        grade = int(grade)
    except (TypeError, ValueError):
        return None
    prof = OLYMPIAD_PROFILES.get(slug) or {}
    editorial = list((prof.get('grade_plans') or {}).get(grade) or [])
    if freq is None:
        freq = not editorial or _prefer_frequency(user_id)
    stats = topic_stats(slug, grade)
    if freq and stats and int(stats.get('n_classified') or 0) >= FREQ_MIN_TASKS:
        bank = list((_freq_data().get('bank_themes') or {}).get(str(grade)) or [])
        popular = [t['id'] for t in stats.get('themes') or []]
        themes: List[str] = []
        for t in popular + editorial + bank:
            if t not in themes:
                themes.append(t)
        pinned = [t['id'] for t in (stats.get('themes') or [])
                  if float(t.get('share') or 0) >= PIN_SHARE][:MAX_PINNED]
        return {
            'slug': slug,
            'name': prof.get('name') or _FREQ_NAMES.get(catalog_slug(slug), slug),
            'version': (REVIEWED_PROFILE_VERSION if stats.get('n_reviewed')
                        else FREQ_PROFILE_VERSION),
            'themes': themes,
            'pinned': pinned,
            'source': 'catalog_frequency',
        }
    if not editorial:
        return None
    return {
        'slug': slug,
        'name': prof['name'],
        'version': PROFILE_VERSION,
        'themes': editorial,
        'pinned': [],
        'source': 'editorial',
    }


def _active_plan(user_id: int):
    from models import PrepPlan
    return (PrepPlan.query.filter_by(user_id=user_id, status='active')
            .order_by(PrepPlan.id.desc()).first())


def focus_choices(grade: Optional[int], user_id: int) -> list:
    """Только активные олимпиады с планом для текущего класса."""
    from models import OlympiadPrep
    if not grade:
        return []
    choices = []
    seen = set()
    for row in (OlympiadPrep.query.filter_by(is_active=True)
                .order_by(OlympiadPrep.sort_order, OlympiadPrep.id)):
        key = catalog_slug(row.slug)
        if key in seen or not profile_for(row.slug, grade, user_id=user_id):
            continue
        choices.append({'slug': row.slug, 'name': row.short_name or row.name})
        seen.add(key)
    return choices


def set_daily_focus(user_id: int, slug: str) -> bool:
    """Меняем предпочтение, сохраняя занятия, ответы и исходный план."""
    from models import db
    from models_curator import CuratorState
    from curator.monthly_cycle import _prep_state_dict

    grade = user_cycle_grade(user_id)
    if not grade or (slug and slug not in {o['slug'] for o in focus_choices(grade, user_id)}):
        return False
    cs = CuratorState.query.filter_by(user_id=user_id).first()
    if not cs:
        cs = CuratorState(user_id=user_id, grade=grade)
        db.session.add(cs)
    plan = _active_plan(user_id)
    # Смена плана куратором отменяет прежний локальный выбор.
    state = dict(_prep_state_dict(cs))
    state['daily_focus'] = {
        'slug': slug, 'plan_id': plan.id if plan else None,
        'olympiad_id': plan.olympiad_id if plan else None,
    }
    cs.prep_state = state
    db.session.commit()
    return True


def configure_daily_focus(user_id: int, slug: str) -> Optional[Dict]:
    """Общий путь анкеты, куратора и страницы задач. При сбое цикл повторят при входе."""
    from curator.monthly_cycle import apply_olympiad_cycle

    if not set_daily_focus(user_id, slug):
        return None
    return apply_olympiad_cycle(user_id)


def user_olympiad(user_id: int) -> Optional[Dict]:
    """Выбор ученика для тренировок, по умолчанию — активный план."""
    try:
        from models import OlympiadPrep
        from models_curator import CuratorState
        from curator.monthly_cycle import _prep_state_dict

        plan = _active_plan(user_id)
        plan_id = plan.id if plan else None
        olympiad_id = plan.olympiad_id if plan else None
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        focus = _prep_state_dict(cs).get('daily_focus')
        if (isinstance(focus, dict) and focus.get('plan_id') == plan_id
                and focus.get('olympiad_id') == olympiad_id):
            if not focus.get('slug'):
                return None
            olympiad = OlympiadPrep.query.filter_by(slug=focus['slug'], is_active=True).first()
        else:
            olympiad = db_get_olympiad(olympiad_id) if olympiad_id else None
        if not olympiad:
            return None
        grade = user_cycle_grade(user_id)
        if not grade:
            return None
        return {'slug': olympiad.slug, 'name': olympiad.name, 'grade': grade, 'plan_id': plan_id}
    except Exception:
        logger.exception('daily_olympiad.user_olympiad failed user=%s', user_id)
        return None


def db_get_olympiad(olympiad_id):
    from models import OlympiadPrep
    return OlympiadPrep.query.get(olympiad_id)


def user_cycle_grade(user_id: int) -> Optional[int]:
    """Единый effective_grade для профиля, банка и контекста.

    Приоритет (ревью 2026-10-28, раунд 4): явный класс подготовки
    PrepPlan.target_grade → класс куратора (CuratorState.grade) →
    анкета (intake/onboarding) → preferred_grade/class_level пользователя.
    """
    # 1. явный класс подготовки из активного плана
    try:
        plan = _active_plan(user_id)
        if plan is not None and getattr(plan, 'target_grade', None):
            return int(plan.target_grade)
    except Exception:
        pass
    # 2. класс куратора
    try:
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs is not None and getattr(cs, 'grade', None):
            return int(cs.grade)
    except Exception:
        logger.exception('daily_olympiad.user_cycle_grade failed user=%s', user_id)
    # 3. анкета
    try:
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs is not None and cs.prep_state:
            prep = cs.prep_state
            if isinstance(prep, str):
                import json as _json
                try:
                    prep = _json.loads(prep)
                except (ValueError, TypeError):
                    prep = {}
            if isinstance(prep, dict):
                for key in ('intake', 'onboarding'):
                    block = prep.get(key) or {}
                    if isinstance(block, dict) and (block.get('class_level') or block.get('grade')):
                        return int(block.get('class_level') or block['grade'])
    except Exception:
        pass
    # 4. пользователь
    try:
        from models import User
        u = User.query.get(user_id)
        if u is not None:
            g = getattr(u, 'preferred_grade', None) or getattr(u, 'class_level', None)
            if g:
                return int(g)
    except Exception:
        pass
    return None


def _current_cycle_marks(user_id: int) -> Dict:
    """Метк месячного цикла (olympiad_*) без изменения состояния."""
    try:
        from models_curator import CuratorState
        cs = CuratorState.query.filter_by(user_id=user_id).first()
        if cs is None or not cs.prep_state:
            return {}
        prep = cs.prep_state
        if isinstance(prep, str):
            import json as _json
            try:
                prep = _json.loads(prep)
            except (ValueError, TypeError):
                return {}
        mc = (prep or {}).get('monthly_cycle') or {}
        return mc if isinstance(mc, dict) else {}
    except Exception:
        return {}


def _today_set_context(user_id: int) -> Optional[Dict]:
    """Контекст сегодняшней выдачи задач дня (если есть).

    OLYMPIAD_DAILY_V1: DailyTaskSet.olympiad_context — основной источник;
    fallback — штамп в bank_issues (бан-поток маршрута не создаёт сет,
    задачи выдаются из daily_task_bank; штамп ставится в build_daily_set).
    """
    try:
        from daily_tasks.services import today_in_user_tz
        from daily_tasks.models import DailyTaskSet
        s = DailyTaskSet.query.filter_by(
            user_id=user_id, target_date=today_in_user_tz(),
        ).first()
        if s is not None and s.olympiad_context:
            import json as _json
            ctx = _json.loads(s.olympiad_context)
            if isinstance(ctx, dict):
                return ctx
        # бан-поток: сет не создаётся, смотрим штамп в bank_issues
        from models import BankIssue
        bi = (
            BankIssue.query
            .filter(
                BankIssue.user_id == user_id,
                BankIssue.issued_date == today_in_user_tz(),
                BankIssue.olympiad_context.isnot(None),
            )
            .first()
        )
        if bi is not None and bi.olympiad_context:
            import json as _json
            ctx = _json.loads(bi.olympiad_context)
            return ctx if isinstance(ctx, dict) else None
        return None
    except Exception:
        return None


def _today_set_exists(user_id: int) -> bool:
    """Есть ли вообще выдача задач на сегодня (сет или бан-выдача).

    Ревью раунда 5: выдача БЕЗ контекста олимпиады не считается
    автоматически совместимой с профилем — её тоже честно помечаем.
    """
    try:
        from daily_tasks.services import today_in_user_tz
        from daily_tasks.models import DailyTaskSet
        if DailyTaskSet.query.filter_by(
            user_id=user_id, target_date=today_in_user_tz(),
        ).first() is not None:
            return True
        from models import BankIssue, db as _db
        return _db.session.query(
            BankIssue.query.filter(
                BankIssue.user_id == user_id,
                BankIssue.issued_date == today_in_user_tz(),
            ).exists()
        ).scalar() or False
    except Exception:
        return False


def daily_context(user_id: int) -> Dict:
    """Фактический контекст олимпиады для страницы задач дня и API.

    Разделяем выбранный профиль и фактический контекст выдачи (ревью
    раунда 4): бейдж «подготовка к олимпиаде X» показывается только если
    цикл ДЕЙСТВИТЕЛЬНО построен из профиля, а показанный сет выдан под
    тот же контекст. Сет под прежнюю олимпиаду честно помечается как
    прежняя выдача (stale_set), а не подписывается новой.

    Ревью раунда 5: сравниваем ПОЛНЫЙ ключ контекста (слаг+класс+
    версия профиля), а не только слаг — смена класса (ВсОШ-9 →
    ВсОШ-11) тоже честно помечается. Выдача без контекста (до выбора
    олимпиады / до этого деплоя) не считается совместимой.

    status:
      * 'no_olympiad'  — олимпиада не выбрана: поведение без изменений;
      * 'no_profile'   — выбрана, но профиль для неё/класса не готов;
      * 'pending'      — профиль есть, но цикл ещё не применён;
      * 'stale_set'    — сегодняшний сет выдан под ПРЕЖНИЙ контекст
                         (или без контекста); новый профиль — со следующей
                         выдачи;
      * 'applied'      — цикл из профиля, сет совместим.
    """
    uo = user_olympiad(user_id)
    if not uo:
        return {'status': 'no_olympiad'}
    prof = profile_for(uo['slug'], uo['grade'], user_id=user_id)
    if not prof:
        return {
            'status': 'no_profile',
            'slug': uo['slug'],
            'name': uo['name'],
            'grade': uo['grade'],
        }
    base = {
        'slug': prof['slug'],
        'name': prof['name'],
        'grade': uo['grade'],
        'source': prof['source'],
        'profile_version': prof['version'],
    }
    # Ревью раунда 5: сравниваем ПОЛНЫЙ ключ контекста (слаг+класс+версия),
    # а не только слаг. Выдача без контекста — тоже несовместима.
    set_ctx = None
    if _today_set_exists(user_id):
        set_ctx = _today_set_context(user_id)
        cur_key = {'olympiad_slug': prof['slug'], 'grade': uo['grade'],
                   'profile_version': prof['version']}
        if not set_ctx:
            # выдан до выбора олимпиады / до этого деплоя — не подписываем
            # новой олимпиадой, новый профиль действует со следующей выдачи
            return {
                'status': 'stale_set',
                'slug': prof['slug'],
                'name': prof['name'],
                'grade': uo['grade'],
                'former_name': None,
                'profile_version': prof['version'],
            }
        if (
            set_ctx.get('olympiad_slug') != cur_key.get('olympiad_slug')
            or set_ctx.get('grade') != cur_key.get('grade')
            or set_ctx.get('profile_version') != cur_key.get('profile_version')
        ):
            former = OLYMPIAD_PROFILES.get(set_ctx.get('olympiad_slug') or '', {}) or {}
            return {
                'status': 'stale_set',
                'slug': prof['slug'],
                'name': prof['name'],
                'grade': uo['grade'],
                'former_slug': set_ctx.get('olympiad_slug'),
                'former_grade': set_ctx.get('grade'),
                'former_name': former.get('name') or _FREQ_NAMES.get(catalog_slug(set_ctx.get('olympiad_slug'))),
                'profile_version': prof['version'],
            }
    # цикл действительно построен из профиля?
    mc = _current_cycle_marks(user_id)
    marks_match = (
        mc.get('olympiad_slug') == prof['slug']
        and mc.get('olympiad_profile_version') == prof['version']
        and mc.get('olympiad_grade') == uo['grade']
        and bool(mc.get('themes'))
    )
    if not marks_match:
        return {'status': 'pending', **base}
    if set_ctx:
        # A change made after opening a practice only affects future sets.
        # Its archive, difficulty and reason remain tied to the original set.
        for field in ('preferred_round', 'strategy', 'theme_id', 'base_level'):
            if field in set_ctx:
                base[field] = set_ctx[field]
    if prof['source'] == 'catalog_frequency':
        stats = topic_stats(uo['slug'], uo['grade'])
        base['sample_size'] = stats['n_classified']
        base['reviewed_tasks'] = stats.get('n_reviewed', 0)
        base['catalog_total'] = stats.get('n_tasks', 0)
        base['top_themes'] = [t['title'] for t in stats['themes'][:2]]
    # Individual examples also apply to editorial plans. They don't imply
    # a manual review of the frequencies for an entire grade.
    examples = _extra_examples(catalog_slug(uo['slug']), uo['grade'])
    if examples:
        base['practice_examples'] = len(examples)
    return {'status': 'applied', **base}


def context_key(user_id: int) -> Optional[Dict]:
    """Ключ совместимости выданного сета: слаг + класс + версия профиля.

    Сравнивается с olympiad_context сета: несовпадение = сет выдан под
    другой контекст (смена олимпиады/класса/профиля).
    """
    try:
        uo = user_olympiad(user_id)
        if not uo:
            return None
        prof = profile_for(uo['slug'], uo['grade'], user_id=user_id)
        key = {
            'olympiad_slug': uo['slug'],
            'grade': uo['grade'],
            'profile_version': prof['version'] if prof else PROFILE_VERSION,
        }
        from services.practice_strategy import practice_strategy
        strategy = practice_strategy(user_id)
        if strategy['goal']:
            key['strategy'] = strategy
            if strategy['stage']:
                key['preferred_round'] = strategy['stage']
        return key
    except Exception:
        return None


@lru_cache(maxsize=1)
def _practice_data():
    from pathlib import Path
    data = {}
    for path in sorted(Path(_FREQ_PATH).parent.glob('practice_examples_*.json')):
        with path.open(encoding='utf-8') as stream:
            for key, grades in json.load(stream).items():
                for grade, cards in grades.items():
                    data.setdefault((key, int(grade)), {}).update(cards)
    return data


def _extra_examples(key, grade):
    return _practice_data().get((key, int(grade)), {}) if grade else {}


# In addition to the original Kurchatov and Rosatom selection. Review each
# paper separately: a valid source URL alone cannot catch a lost exponent.
_EXTRA_PAPERS = REVIEWED_CODES | frozenset({
    'real-kurchatov-2022-qual9x7hgf-g11', 'real-kurchatov-2025-qual9x7551-g10',
    'real-kurchatov-2025-qual9x7551-g11',
    'real-kurchatov-2022-qual9x7sep-g8', 'real-kurchatov-2024-qual9x7rwd-g8',
    'real-kurchatov-2025-qual9x7d3k-g8',
    'real-vysshaya-proba-2015-finalpg9wzo-g8', 'real-vysshaya-proba-2016-finalpg9y8n-g9',
    'real-phystech-2021-final14xibrlv-g9', 'real-phystech-2021-final15zjosyy-g9',
    'real-phystech-2021-final16gxxn05-g9', 'real-phystech-2016-finalpg9-v5-766cdd1d0c-g10',
    'real-phystech-2016-finalpg9-v6-676690dc83-g10', 'real-phystech-2020-final5v5bw9t-g11',
    'real-formula-unity-2024-qual9x7ayi-g7', 'real-formula-unity-2021-qual9x7hgn-g7',
    'real-formula-unity-2023-qual9x7zn0-g8', 'real-formula-unity-2021-qual9x751f-g8',
})


def _complete_practice_paper(tasks, grade):
    """New classes require a full paper with a source and legible solution for every task."""
    from services.daily_archive import _review, statement_diagram
    from services.real_probnik import statement_image_url
    from services.olymp_solution_origin import source_link

    if not tasks:
        return False
    for task in tasks:
        if (str(task.get('grade')) != str(grade) or not task.get('text')
                or not task.get('answer') or not task.get('solution')
                or not source_link(task) or not _review(task)):
            return False
        if task.get('fig_statement') and not (statement_image_url(task) or statement_diagram(task)):
            return False
    return True


def _matches_review(task, digest):
    import hashlib
    raw = json.dumps(task, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest() == digest


def _individual_examples(key, grade):
    """Отдельно проверенные задачи из неполных работ, только для самопроверки."""
    from collections import Counter
    from services.real_probnik import _load_catalog

    approved = {uid: row['archive_digest'] for uid, row in _extra_examples(key, grade).items()
                if row.get('archive_digest')}
    if not approved:
        return
    tasks = [t for t in _load_catalog(key) or [] if t.get('uid') in approved]
    counts = Counter(t['uid'] for t in tasks)
    for task in tasks:
        uid = task['uid']
        if counts[uid] != 1 or not task.get('archive_only'):
            continue
        if (not _matches_review(task, approved[uid])
                or not _complete_practice_paper([task], grade)):
            continue
        label = f"{task['year']} · {task['round']}"
        if task.get('variant'):
            label += f" · вариант {task['variant']}"
        yield dict(code='archive-' + uid, year=task['year'], label=label, images=0,
                   count=1, individual=True, variant=dict(year=task['year'], grade=grade,
                                                        round=task['round'], tasks=[task]))


def practice_variants(slug, grade, *, include_individual=False):
    """Самостоятельный пробник по выбранной цели, отдельно от занятия куратора.

    Полностью сверенные группы открываем и с текстовыми условиями.
    Для остальных сохраняем прежний отбор по изображениям и году.
    """
    from services.real_probnik import variant_codes, statement_image_url
    from services.olymp_solution_origin import solution_status
    key = catalog_slug(slug)
    if not grade or not key or not profile_for(slug, grade):
        return []
    choices = []
    for code, variant in variant_codes(key, grade):
        n = sum(bool(statement_image_url(t)) for t in variant['tasks'])
        audited = ((key, grade) in {("kurchatov", 9), ("kurchatov", 10),
                                     ("kurchatov", 11), ("rosatom", 10)}
                   and all(t.get("text") and t.get("answer") and t.get("solution")
                           and t.get("source") and solution_status(t) in {"official", "official_found", "editorial"}
                           and str(t.get("grade")) == str(grade) for t in variant["tasks"]))
        existing = code not in _EXTRA_PAPERS and key in ('kurchatov', 'rosatom') and (
            audited or n or (key == 'kurchatov' and variant['year'] == 2025))
        individual = not existing and not (
            code in _EXTRA_PAPERS and _complete_practice_paper(variant['tasks'], grade))
        if individual:
            if not include_individual:
                continue
            mapping = _extra_examples(key, grade)
            selected = []
            for task in variant['tasks']:
                entry = mapping.get(task.get('uid'))
                if entry and (not entry.get('review_digest')
                              or _matches_review(task, entry['review_digest'])):
                    selected.append(task)
            if not selected:
                continue
            variant = dict(variant, tasks=selected)
        label = f"{variant['year']} · {variant['round']}"
        if variant.get('label'):
            label += ' ' + variant['label']
        choices.append({'code': code, 'label': label, 'images': n, 'year': variant['year'],
                        'count': len(variant['tasks']), 'variant': variant})
        if individual:
            choices[-1]['individual'] = True
    if include_individual:
        choices.extend(_individual_examples(key, grade))
    return choices


@lru_cache(maxsize=32)
def practice_options(slug, grade):
    """Только подписи для формы. При POST состав снова проверяется по каталогу."""
    return tuple({k: v[k] for k in ('code', 'label', 'images', 'count', 'year')}
                 for v in practice_variants(slug, grade))


@lru_cache(maxsize=32)
def _reviewed_by_uid(slug, grade):
    """Only hand-selected UIDs, including standalone cards from partial papers."""
    from services.real_probnik import statement_image_url
    from services.daily_archive import _review, statement_diagram
    from services.theme_registry import theme_title

    key = catalog_slug(slug)
    path = os.path.join(os.path.dirname(_FREQ_PATH), 'olympiad_topic_overrides.json')
    with open(path, encoding='utf-8') as stream:
        mapping = json.load(stream).get(key, {}).get(str(grade), {})
    extra = _extra_examples(key, grade)
    mapping = {**extra, **mapping}
    if not mapping:
        return {}

    examples = {}
    for option in practice_variants(slug, grade, include_individual=True):
        for task in option['variant']['tasks']:
            reviewed = mapping.get(task.get('uid')) or {}
            theme = reviewed.get('theme_id')
            if not theme or str(task.get('grade')) != str(grade):
                continue
            if not (task.get('source') or task.get('source_url')) or not task.get('num'):
                continue
            image = statement_image_url(task)
            diagram = statement_diagram(task) if not image else None
            if task.get('fig_statement') and not (image or diagram):
                continue  # Never show a statement without its required diagram.
            review = _review(task)
            if not review or not review["source"]:
                continue
            example = dict(
                title=theme_title(theme), code=option['code'], label=option['label'],
                number=task['num'], text=task['text'], image=image,
            )
            if diagram:
                example["diagram"] = diagram
            if option.get('individual'):
                example["individual"] = True
                if task.get("source_sample"):
                    example["label"] += " · пример задания"
                if task.get("variant") and not task.get("archive_only") and not option['variant'].get('label'):
                    example["label"] += f" · вариант {task['variant']}"
                if task.get("source_note") and task.get("source_url", "").startswith("https://mathus.ru/"):
                    example["label"] += " · сборник MathUs"
            if task.get('adapted_statement'):
                example["adapted_statement"] = True
            if task["uid"] in extra:
                example["hint"] = extra[task["uid"]]["method"]
            examples[task["uid"]] = (theme, example)
    return examples


@lru_cache(maxsize=32)
def _examples_by_topic(slug, grade):
    groups = {}
    for theme, example in _reviewed_by_uid(slug, grade).values():
        groups.setdefault(theme, []).append(example)
    for choices in groups.values():
        choices.sort(key=lambda card: not card["image"])
    return groups


def _exercise_id(example):
    return example["code"], example["number"]


def _preferred_example(example, preferred_round):
    if preferred_round not in ("qualifying", "final"):
        return True
    from services.practice_strategy import stage_for
    return stage_for(example["label"]) == preferred_round


def _reviewed_examples(slug, grade, week=0, exclude=(), preferred_round=None):
    examples = {}
    for theme, choices in _examples_by_topic(slug, grade).items():
        # Rotate within the desired stage, then within the other papers. Never
        # mutate the cached lists or re-introduce a recently assigned exercise.
        preferred = [card for card in choices if _preferred_example(card, preferred_round)]
        for group in (preferred, choices):
            for offset in range(len(group)):
                card = group[(week + offset) % len(group)]
                if _exercise_id(card) not in exclude:
                    examples[theme] = card
                    break
            if theme in examples:
                break
    return examples


def _related_exercise(slug, grade, theme, text, exclude=(), preferred_round=None):
    import hashlib
    from services.daily_bank_keys import statement_key
    from services.daily_bank_skills import archive_method, method_links, qualifying_links

    key = hashlib.sha256(statement_key(text).encode()).hexdigest()
    if preferred_round == "qualifying":
        extra = qualifying_links().get(slug, {}).get(key)
        if extra and extra["theme_id"] == theme:
            pair = _reviewed_by_uid(slug, grade).get(extra["uid"])
            if pair and _preferred_example(pair[1], preferred_round) and _exercise_id(pair[1]) not in exclude:
                return dict(pair[1], skill=extra["skill"])
    rule = method_links().get(slug, {}).get(key)
    if rule and rule["theme_id"] == theme:
        options = rule["options"]
    else:
        note = archive_method(slug, grade, theme, text)
        if not note:
            return None
        options = [{"uid": ref["uid"], "skill": note["skill"]}
                   for ref in note["archive"] if ref["slug"] == slug]
    pool = _reviewed_by_uid(slug, grade)
    # A technique can connect different topics. Keep both the class and goal
    # fixed and accept only explicit, reviewed links to tasks in full papers.
    fallback = None
    for ref in options:
        if ref["uid"] in pool:
            _, exercise = pool[ref["uid"]]
            if _exercise_id(exercise) not in exclude:
                if _preferred_example(exercise, preferred_round):
                    return dict(exercise, skill=ref["skill"])
                if fallback is None:
                    fallback = dict(exercise, skill=ref["skill"])
    return fallback


def _recent_training(user_id, context, on_date):
    """Reconstruct possible recommendations from assignments, never from answers."""
    from datetime import timedelta
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import BankIssue, DailyTaskBank, db

    start = on_date - timedelta(days=7)
    sets = db.session.query(
        DailyTaskSet.target_date, DailyTaskSet.olympiad_context,
        DailyTaskItem.topic, DailyTaskItem.subtopic, DailyTaskItem.task_text,
    ).join(DailyTaskItem, DailyTaskItem.daily_set_id == DailyTaskSet.id).filter(
        DailyTaskSet.user_id == user_id, DailyTaskSet.target_date >= start,
        DailyTaskSet.target_date < on_date, DailyTaskSet.status.in_(("ready", "partial")),
    ).order_by(DailyTaskSet.target_date, DailyTaskItem.position)
    bank = db.session.query(
        BankIssue.issued_date, BankIssue.olympiad_context,
        DailyTaskBank.section, BankIssue.subtopic, DailyTaskBank.statement,
    ).join(DailyTaskBank, DailyTaskBank.id == BankIssue.task_id).filter(
        BankIssue.user_id == user_id, BankIssue.issued_date >= start, BankIssue.issued_date < on_date,
    ).order_by(BankIssue.issued_date, BankIssue.id)

    days = {}
    for rows in (sets, bank):
        occupied = set(days)  # A saved set takes priority over legacy bank rows.
        for day, stamp, topic, subtopic, text in rows:
            if day in occupied or not stamp:
                continue
            try:
                past = json.loads(stamp)
            except ValueError:
                continue
            if (isinstance(past, dict) and past.get("olympiad_slug") == context["slug"]
                    and past.get("grade") == context["grade"]
                    and past.get("profile_version") == context.get("profile_version")):
                # The goal may have changed since that assignment. Replaying all
                # previous days with today's stage would suppress the wrong tasks.
                _, items = days.setdefault(day, (past.get("preferred_round"), []))
                item = dict(topic=topic, subtopic=subtopic, text=text)
                if not items:
                    ref = past.get("archive_choice")
                    if (isinstance(ref, list) and len(ref) == 2 and isinstance(ref[0], str)
                            and ref[0] and isinstance(ref[1], (str, int))):
                        item["archive_choice"] = tuple(ref)
                items.append(item)
    return days


def archive_example(context, items, *, on_date=None, user_id=None, set_grade=None):
    """Choose one optional follow-up using the topic actually taught today."""
    if not context or context.get('status') != 'applied' or not (
            context.get('reviewed_tasks') or context.get('practice_examples')):
        return None
    if set_grade is not None and str(set_grade) != str(context.get("grade")):
        return None
    recent = recent_archive_ids(context, user_id, on_date)
    return _archive_for_day(context, items, user_id, on_date, recent)


def _archive_for_day(context, items, user_id, on_date, recent):
    """Without a target round, prefer a new example through two weekly cycles."""
    from datetime import timedelta

    choice = _pick_archive(context, items, on_date, recent)
    if not choice or user_id is None or not on_date or context.get("preferred_round"):
        return choice
    # One cross-topic example may fit both the first and the last day.
    # Days 8–14 are a soft preference, unlike the last seven days.
    earlier = recent_archive_ids(context, user_id, on_date - timedelta(days=7))
    if _exercise_id(choice) in earlier:
        return _pick_archive(context, items, on_date, recent | earlier) or choice
    return choice


def _current_archive_id(context, reference):
    """Keep the seven-day exclusion when a corrected paper changes code or numbering."""
    from services.real_probnik import _prior_variants

    code, number = reference
    prior = _prior_variants().get(code)
    # Отдельная карточка могла войти в проверенный полный вариант.
    standalone = isinstance(code, str) and code.startswith("archive-")
    if standalone or prior:
        uid = code.removeprefix("archive-") if standalone else prior["tasks"].get(str(number))
        if uid:
            pool = _reviewed_by_uid(catalog_slug(context["slug"]), context["grade"])
            match = pool.get(uid)
            if match:
                current = _exercise_id(match[1])
                if standalone and current[0] in REVIEWED_CODES and current[1] == str(number):
                    return current
                if prior and current[0] == prior["current"]:
                    return current
    return code, str(number)


def recent_archive_ids(context, user_id, on_date):
    """Prefer the issued choice. Only older sets need a best-effort replay."""
    recent = set()
    if user_id is not None and on_date:
        for day, (stage, past) in sorted(_recent_training(user_id, context, on_date).items()):
            if past and past[0].get("archive_choice"):
                recent.add(_current_archive_id(context, past[0]["archive_choice"]))
                continue
            example = _pick_archive(dict(context, preferred_round=stage), past, day, recent)
            if example:
                recent.add(_exercise_id(example))
    return recent


def practice_history(context, grade, user_id, on_date):
    """Return no history when this class has no reviewed archive cards."""
    slug = context.get("olympiad_slug")
    if not slug or context.get("grade") != grade:
        return None
    stats = topic_stats(slug, grade) or {}
    if not (stats.get("n_reviewed") or _extra_examples(catalog_slug(slug), grade)):
        return None
    return recent_archive_ids(dict(context, slug=slug), user_id, on_date)


def record_archive_choice(context, tasks, on_date, recent, *, user_id=None):
    """Save only the paper and number in the set's existing JSON context.

    Yesterday's choice can depend on a paper now outside the seven-day
    window. Recomputing it inside today's shorter window can allow repeats.
    """
    from services.daily_math_normalize import normalize_math_full

    if recent is None:
        return
    items = [dict(topic=t.get("topic"), grade=t.get("grade"),
                  text=normalize_math_full(t["task_text"])) for t in tasks]
    choice = _archive_for_day(dict(context, slug=context["olympiad_slug"]), items,
                              user_id, on_date, recent)
    if choice:
        context["archive_choice"] = list(_exercise_id(choice))


def _pick_archive(context, items, on_date, recent):
    from services.daily_bank_keys import grade_of_theme
    from services.daily_bank_source import theme_id_for

    grade = context['grade']
    slug = catalog_slug(context["slug"])
    # Rotate only the topic fallback, even when practice days are irregular.
    # An unused match to the technique taught today always takes priority.
    week = (on_date.toordinal() - 1) // 7 if on_date else 0
    preferred_round = context.get("preferred_round")
    method = None
    topics = {}
    for task in items:
        # A shared title must not override explicit grade information.
        grades = (task.get("grade"), task.get("class_level"),
                  grade_of_theme(task.get("subtopic")), grade_of_theme(task.get("topic")))
        if any(value is not None and str(value) != str(grade) for value in grades):
            continue
        theme = (theme_id_for(grade, task.get('subtopic'))
                 or theme_id_for(grade, task.get('topic')))
        if not theme:
            continue
        topics.setdefault(theme, task.get("id"))
        text = task.get("task_text") or task.get("text")
        if text:
            related = _related_exercise(slug, grade, theme, text, recent, preferred_round)
            if related:
                if _preferred_example(related, preferred_round):
                    return dict(related, practice_id=task.get("id"))
                if method is None:
                    method = dict(related, practice_id=task.get("id"))
    if method or not topics:
        return method

    examples = _reviewed_examples(slug, grade, week, recent, preferred_round)
    fallback = None
    for theme, task_id in topics.items():
        if theme not in examples:
            continue
        card = dict(examples[theme])
        if task_id:
            card["practice_id"] = task_id
        if _preferred_example(card, preferred_round):
            return card
        if fallback is None:
            fallback = card
    return fallback
