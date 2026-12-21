"""Ограничения для новых назначений. Справочный календарь хранится отдельно."""
import re


# Метки старого каталога, слаги планов и названия из сохранённых пробников.
_RETIRED = {
    "turgor": "turgor",
    "turnir-gorodov": "turgor",
    "tournament-of-towns": "turgor",
    "тургор": "turgor",
    "турнир-городов": "turgor",
    "математический-турнир-городов": "turgor",
    "международный-математический-турнир-городов": "turgor",
    "пвг": "pvg",
    "pvg": "pvg",
    "pokori-vorobievy-gory": "pvg",
    "pokori-vorobyovy-gory": "pvg",
    "покори-воробьевы-горы": "pvg",
    "олимпиада-покори-воробьевы-горы": "pvg",
}


def retired_key(value):
    """Точное совпадение после нормализации, без поиска подстрок в произвольном тексте."""
    if not isinstance(value, str):
        return None
    key = re.sub(r"[^a-zа-я0-9]+", "-", value.casefold().replace("ё", "е")).strip("-")
    return _RETIRED.get(key)


def is_retired_olympiad(value):
    return retired_key(value) is not None
