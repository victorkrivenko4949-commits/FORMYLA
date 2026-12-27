"""Personalize an existing warm-up from a student's own recent outcomes.

No learner IDs, timers, raw answers or self-reported interests are needed here.
The caller retains the eligibility checks, grading rules, quota and level plan.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from services.logic_bank import Puzzle

WINDOW = timedelta(days=28)

# Reserve these for a later lesson. Extending the general pool would silently
# change the first day's seeded choice and the optional bonus exercises.
FOLLOWUPS = {
    "race": Puzzle("place", 1, 5,
        "Ты стоишь в очереди сразу за четвёртым человеком. Вы поменялись местами. Какое место ты теперь занимаешь?",
        4, "Чьё место освободилось для тебя?",
        "Перед четвёртым человеком стояли трое. Теперь они стоят перед тобой. Ты на четвёртом месте."),
    "boxes": Puzzle("tree", 1, 5,
        "У дерева одна толстая ветка. От неё отходят 4 средние ветки, а от каждой средней ещё 3 тонкие. Сколько всего веток?",
        17, "Посчитай отдельно толстые, средние и тонкие ветки.",
        "Тонких веток 4 × 3 = 12. Вместе со средними и толстой получается 12 + 4 + 1 = 17."),
    "twins": Puzzle("friends", 1, 5,
        "Троим школьникам вместе 30 лет. Сколько лет им было вместе ровно два года назад?",
        24, "На сколько лет моложе был каждый из троих?",
        "Каждый был на два года моложе. Из суммы нужно вычесть 3 × 2 = 6. Получится 30 − 6 = 24."),
    "lights": Puzzle("flag", 1, 5,
        "У карточки одна сторона синяя, другая красная. Сначала сверху синяя. Карточку перевернули 10 раз. Сколько раз после переворота сверху была красная сторона?",
        5, "Какой цвет сверху после первого переворота? А после второго?",
        "Красная сторона сверху после переворотов 1, 3, 5, 7 и 9. Всего пять раз."),
}

# Broad areas are used for variety only. They are not skill assessments.
_AREAS = {
    "algebra": "cake birds pages twins lever cats pie water pen speed cookie coins sweets market age sum wheel weigh train2",
    "geometry": "corners match domino marks square skate row paint fence path ribbon rope blocks grid tri diagonal",
    "number_theory": "snow flower stone lights beads date digits month flips mirror ticket lamp paint2 bus2 ink",
    "combinatorics": "socks boxes hands books lock mugs pair frog walk marble chess tower post net coinrow switch cards climb label round king",
    "logic": "race cuts stairs clock brothers queue bike lantern train bridge photo dice elevator gloves bus shelf swap team apple key chocolate bench robot snail cups paper garden balls river",
}
AREA = {key: area for area, keys in _AREAS.items() for key in keys.split()}
AREA.update({task.key: AREA[key] for key, task in FOLLOWUPS.items()})

# Only reviewed links can justify a comparison. Related settings alone are
# insufficient. The first available peer at the requested level is preferred.
METHODS = {
    "Счёт промежутков": {"stairs": "ступеньки", "lantern": "фонари", "clock": "часы",
                         "shelf": "книги", "path": "почтальона", "ribbon": "стыки лент"},
    "Разбиение на части": {"cuts": "ленту", "chocolate": "шоколадку"},
    "Счёт с двух концов": {"queue": "очередь", "train": "вагоны"},
    "Подсчёт пар": {"hands": "рукопожатия", "net": "обмен контактами",
                    "round": "круглый стол", "diagonal": "диагонали"},
    "Худший случай": {"socks": "носки", "pair": "фишки", "marble": "шары",
                      "switch": "карандаши", "cards": "карточки с числами"},
    "Удвоение": {"paper": "лист бумаги", "garden": "кувшинки"},
    "Обратный ход": {"birds": "птиц", "elevator": "лифт"},
    "Повторяющиеся группы": {"flower": "ромашку", "beads": "бусины"},
    "Изменение за один шаг": {"bus": "автобус", "robot": "робота"},
    "Повторный подсчёт": {"fence": "столбы", "mugs": "шахматы и шашки"},
    "Выбор места для одного шага": {"frog": "лягушку", "walk": "маршруты робота"},
    "Подсчёт цифр по разрядам": {"digits": "номера домов", "paint2": "нули"},
    "Квадраты разных размеров": {"square": "плитки", "grid": "сетку"},
    "Окрашенные грани куба": {"paint": "8 кубиков", "blocks": "27 кубиков"},
    "Замена одного предмета": {"coins": "монеты", "wheel": "велосипеды и самокаты"},
    "Перестановки без совпадений": {"post": "конверты", "label": "мячи в коробках"},
    "Чередование": {"lights": "лампу", "flag": "двухцветную карточку", "tower": "башню"},
    "Календарные циклы": {"date": "понедельники", "month": "выходные"},
    "Смена места": {"race": "обгон", "place": "смену мест в очереди"},
    "Подсчёт по уровням": {"boxes": "коробки", "tree": "ветки"},
    "Сумма возрастов": {"twins": "близнецов", "friends": "троих школьников"},
}
METHOD = {key: title for title, group in METHODS.items() for key in group}


@dataclass(frozen=True)
class Outcome:
    day: date
    position: int
    key: str
    level: int
    correct: bool
    retried: bool
    bonus: bool = False

    @property
    def first_try(self):
        return self.correct and not self.retried


def _previous(results, today):
    # Input is chronological by lesson and answer time. A more recent success,
    # including in a bonus, supersedes an older miss on that technique.
    latest = {}
    for r in results:
        if today - WINDOW <= r.day < today and r.key in METHOD:
            latest[METHOD[r.key]] = r
    return latest


def _review(latest, today, available, plan):
    """At most one planned return. Never lower a slot to produce a success."""
    options = []
    for title, past in latest.items():
        age = (today - past.day).days
        if past.first_try and age < 7:
            continue
        for order, key in enumerate(METHODS[title]):
            task = available.get(key)
            if not task or task.key == past.key:
                continue
            # A solved problem can lead to a harder variant only if that
            # difficulty is already in the plan. Never force a harder retry.
            step = task.level - past.level
            if step != 0 and not (past.correct and step == 1):
                continue
            for i, slot in enumerate(plan):
                if slot.level == task.level:
                    # Prefer the second slot, keeping an approachable opener.
                    rank = (past.first_try, past.correct, step, age, i == 0, abs(i - 1), order, i, key)
                    options.append((rank, i, task))
    if options:
        _, index, task = min(options, key=lambda x: x[0])
        return index, task
    return None, None


def recommend(plan, bank, seen, grade, results, today, weak_sections=()):
    """Use the existing seeded order to settle ties between eligible puzzles."""
    past = [r for r in results if today - WINDOW <= r.day < today]
    core = [r for r in past if not r.bonus]
    if not plan or not core:
        return plan
    stock = {p.key: p for p in bank if p.grade <= max(grade, 5)}
    available = {k: p for k, p in stock.items() if k not in seen}
    previous = _previous(past, today)
    reserved = {p.key: p for key, p in FOLLOWUPS.items()
                if key in stock and key in seen and p.key not in seen and p.grade <= max(grade, 5)}
    index, review = _review(previous, today, {**available, **reserved}, plan)
    recent = core[-10:]
    frequency = Counter(AREA.get(r.key) for r in recent)
    familiar = {AREA.get(r.key) for r in recent if r.first_try}
    last = [r for r in recent if r.day == recent[-1].day]
    gentle_start = sum(r.first_try for r in last) * 2 < len(last)
    focus = set(weak_sections)
    chosen = list(plan)
    selected_areas, selected_methods = set(), set()

    def take(i, p):
        chosen[i] = p
        available.pop(p.key, None)
        selected_areas.add(AREA.get(p.key))
        if p.key in METHOD:
            selected_methods.add(METHOD[p.key])

    if review:
        take(index, review)
    for i, slot in enumerate(plan):
        if i == index:
            continue
        pool = [p for p in available.values() if p.level == slot.level]
        if not pool:
            return plan
        opener = i == 0

        def rank(p):
            area, method = AREA.get(p.key), METHOD.get(p.key)
            return (
                method in selected_methods,              # avoid twins in one lesson
                method in previous,                      # keep other returns in reserve
                area in selected_areas,
                opener and gentle_start and len(p.text) > 110,
                opener and area not in familiar,
                not opener and bool(focus) and area not in focus,
                frequency[area],
                p.key != slot.key,
            )

        task = min(pool, key=rank)
        take(i, task)
        if not opener and AREA.get(task.key) in focus:
            focus.clear()
    return chosen


def recap(results, today):
    """One verifiable observation about the core. Do not infer hint use."""
    prior = _previous(results, today)
    current = [r for r in results if r.day == today and not r.bonus]
    for r in current:
        title = METHOD.get(r.key)
        old = prior.get(title)
        if (not r.first_try or not old or old.key == r.key or old.level > r.level
                or any(other is not r and METHOD.get(other.key) == title for other in current)):
            continue
        labels = METHODS[title]
        before, now = labels[old.key], labels[r.key]
        if r.level > old.level:
            if old.correct and r.level == old.level + 1:
                return (title, f'Сегодня задача про {now} на уровень сложнее, чем задача про {before} '
                               f'{old.day:%d.%m}. Получилось с первой попытки.')
            continue
        if not old.first_try:
            result = 'получилась со второй попытки' if old.correct else 'не получилась'
            return (title, f'{old.day:%d.%m} задача про {before} {result}. Сегодня про {now} — с первой попытки.')
        if (today - old.day).days >= 7:
            return (title, f'{old.day:%d.%m} задача про {before}, сегодня — про {now}. Оба раза с первой попытки.')
    for r in current:
        if r.correct and r.retried:
            return ('Получилось со второй попытки', f'В задаче №{r.position} удалось исправить ошибку.')
    return None
