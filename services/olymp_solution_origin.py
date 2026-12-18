"""Происхождение решения отдельно от статуса исходной записи каталога."""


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
