"""Происхождение решения отдельно от статуса исходной записи каталога."""
from urllib.parse import urlsplit


# Адреса организаторов и издателей, используемые в пилоте.
_PUBLISHERS = {
    "olimpiadakurchatov.ru", "old.olimpiadakurchatov.ru",
    "tasks.olimpiada.ru", "rsr-olymp.ru", "olymp.mephi.ru", "mephi.ru", "olymp.hse.ru",
    "olympiada.ru", "mos.olimpiada.ru", "mmo.mccme.ru", "old.mccme.ru",
    "olympiads.mccme.ru", "www.euler.ru", "www.matol.ru", "www.formulo.org",
    "olymp.mipt.ru", "problems.ru", "www.problems.ru",
    "vos.olimpiada.ru", "olymp.msu.ru",
}


def source_link(task: dict):
    """Точная ссылка на страницу имеет приоритет над исходной ссылкой из PDF."""
    for field in ("source_url", "source"):
        value = task.get(field)
        if not isinstance(value, str) or not value.startswith("https://"):
            continue
        if "\\" in value or any(c.isspace() or ord(c) < 32 for c in value):
            continue
        try:
            if urlsplit(value).netloc.lower() in _PUBLISHERS:
                return value
        except ValueError:
            continue
    return None


def solution_status(task: dict) -> str:
    """Учитываем явные пометки о решении. Правка условия или ответа их не заменяет."""
    status = task.get("status") or ""
    if status not in {"official", "official_found", "official_variant", "AI_verified", "gemini_solved"}:
        return status
    note = str(task.get("check_note") or "").strip()
    solution = str(task.get("solution") or "").lstrip()
    if (solution.startswith("Редакционное решение.")
            or note.startswith("Редакционное решение.")
            or "В каталоге приведено редакционное решение." in note):
        return "editorial"
    return status
