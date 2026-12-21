"""Происхождение решения отдельно от статуса исходной записи каталога."""
from urllib.parse import urlsplit


# Адреса организаторов и издателей, используемые в пилоте.
_PUBLISHERS = {
    "olimpiadakurchatov.ru", "old.olimpiadakurchatov.ru",
    "tasks.olimpiada.ru", "rsr-olymp.ru", "olymp.mephi.ru", "mephi.ru", "olymp.hse.ru",
    "olympiada.ru", "mos.olimpiada.ru", "mmo.mccme.ru", "old.mccme.ru",
    "olympiads.mccme.ru", "www.euler.ru", "www.matol.ru", "www.formulo.org",
    "olymp.mipt.ru", "problems.ru", "www.problems.ru",
    "vos.olimpiada.ru", "olymp.msu.ru", "pvg.mk.ru",
}

# Сверенные страницы отдельных документов, без доверия ко всему домену.
_HSE_FINAL_2014 = (
    "https://www.hse.ru/data/2014/03/11/1333272368/"
    "%D1%80%D0%B5%D1%88%D0%B5%D0%BD%D0%B8%D1%8F%20%D0%B8%20"
    "%D0%BA%D1%80%D0%B8%D1%82%D0%B5%D1%80%D0%B8%D0%B8%20final%2011.pdf"
)
_REPRINTS = {
    *(f"{_HSE_FINAL_2014}#page={page}" for page in (1, 2, 3, 4, 5, 7)),
    "https://mathus.ru/olymp/pvg7-9m2012.pdf#page=1",
    "https://mathus.ru/olymp/pvg7-9m2012.pdf#page=2",
    "https://mathus.ru/olymp/PVG2023Math9.pdf#page=1",
    "https://mathus.ru/olymp/PVG2022Math78.pdf#page=1",
    "https://mathus.ru/olymp/PVG2019Math56v1a.pdf#page=1",
    *("https://olympiads.msu.ru/uploads/lom15-16/assignments/"
      "%D0%9B%D0%BE%D0%BC%D0%BE%D0%BD%D0%BE%D1%81%D0%BE%D0%B2-2015-2016-"
      f"%D0%9C%D0%B0%D1%82%D0%B5%D0%BC%D0%B0%D1%82%D0%B8%D0%BA%D0%B0.pdf#page={page}"
      for page in (46, 47)),
    "https://mathus.ru/olymp/fizteh2015m10v1.pdf#page=1",
    "https://mathus.ru/olymp/fizteh-online2016m11.pdf#page=1",
    "https://postypashki.ru/wp-content/uploads/2018/09/Lomonosov_1112-1.pdf#page=1",
}


def source_link(task: dict):
    """Точная ссылка на страницу имеет приоритет над исходной ссылкой из PDF."""
    # Ссылка на листок с условиями подходит для каталога и пробника.
    # В daily_archive._review источник решения проверяется отдельно.
    for field in ("source_url", "source", "statement_source_url"):
        value = task.get(field)
        if not isinstance(value, str) or not value.startswith("https://"):
            continue
        if "\\" in value or any(c.isspace() or ord(c) < 32 for c in value):
            continue
        try:
            if value in _REPRINTS or urlsplit(value).netloc.lower() in _PUBLISHERS:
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
