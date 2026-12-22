"""Preparation pages for the eleven supported math competitions."""

from services.daily_olympiad import profile_for


LANDING_FOCUS_SESSION_KEY = 'landing_olympiad_focus'
_NAMES = {
    'euler': 'имени Эйлера',
    'formula-unity': '«Формула Единства»',
    'kurchatov': '«Курчатов»',
    'lomonosov': '«Ломоносов»',
    'matprazdnik': '«Математический праздник»',
    'mmo': 'ММО',
    'phystech': '«Физтех»',
    'spbgu': 'школьников СПбГУ',
    'vsosh': 'ВсОШ по математике',
    'vysshaya-proba': '«Высшая проба»',
    'rosatom': '«Росатом»',
}


def olympiad_landing(slug):
    name = _NAMES.get(slug)
    if not name:
        return None
    grades = [grade for grade in range(5, 12) if profile_for(slug, grade)]
    if not grades:
        return None
    if len(grades) == 1:
        classes = f'{grades[0]} класс'
    elif grades == list(range(grades[0], grades[-1] + 1)):
        classes = f'{grades[0]}–{grades[-1]} классы'
    else:
        classes = ', '.join(map(str, grades)) + ' классы'
    title = f'Подготовка к олимпиаде {name}'
    if slug == 'vsosh':
        title = f'Подготовка к {name}'
    elif slug == 'mmo':
        title = 'Подготовка к Московской математической олимпиаде'
    return {'title': title, 'grades': classes}
