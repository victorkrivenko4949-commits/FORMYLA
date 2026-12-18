"""Строго ограниченная сводка сбоев распознавания для администратора."""
from pathlib import Path
import re

_LOG = Path(__file__).resolve().parents[1] / "logs" / "app.log"
_TAIL_BYTES = 256 * 1024
_PREFIX = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[(?:WARNING|ERROR)\] \[geoexact photo\] "
)
_EVENT = re.compile(
    r"(?:id=[a-f0-9]{8} )?"
    r"(deepseek vision|deepseek_vision|openrouter_gemini|openrouter|odirouter|gemini_vision|tesseract)"
    r"(?: [^\s:]{1,160})?(?: failed)?:\s*(.*)"
)
_SERVICES = {
    "deepseek vision": "DeepSeek", "deepseek_vision": "DeepSeek",
    "openrouter": "Gemini (OpenRouter)", "openrouter_gemini": "Gemini (OpenRouter)",
    "odirouter": "Gemini (OdiRouter)", "gemini_vision": "Gemini (OdiRouter)",
    "tesseract": "Tesseract",
}
_REASONS = {
    "HTTP 400": "HTTP 400 · Сервис отклонил формат запроса",
    "HTTP 401": "HTTP 401 · Проверьте ключ сервиса",
    "HTTP 402": "HTTP 402 · Проверьте баланс сервиса",
    "HTTP 403": "HTTP 403 · Сервис запретил доступ",
    "HTTP 404": "HTTP 404 · Проверьте адрес и название модели",
    "HTTP 429": "HTTP 429 · Достигнут лимит запросов",
    "UNREADABLE": "Не удалось прочитать условие",
    "timeout": "Истекло время ожидания",
    "ReadTimeout": "Истекло время ожидания",
    "ConnectTimeout": "Истекло время ожидания подключения",
    "ConnectionError": "Ошибка подключения",
    "SSLError": "Ошибка защищённого соединения",
    "unavailable": "Движок недоступен",
    "Tesseract не установлен": "Движок не установлен",
    "engine error": "Ошибка локального распознавания",
    "empty content": "Пустой ответ",
    "empty choices": "Пустой ответ",
}


def _reason(raw):
    # В старых ответах после двоеточия мог быть текст запроса или часть ключа.
    code = raw.partition(":")[0].strip()
    if code not in _REASONS and re.fullmatch(r"HTTP [45][0-9]{2}", code):
        return code
    return _REASONS.get(code, "Другой сбой")


def recent_errors():
    """Последние отказы отдельных движков. Ни исходные строки, ни ID не возвращаются."""
    try:
        with _LOG.open("rb") as stream:
            offset = max(0, stream.seek(0, 2) - _TAIL_BYTES)
            stream.seek(offset)
            data = stream.read(_TAIL_BYTES)
    except OSError:
        return None
    if offset:
        data = data.partition(b"\n")[2]
    rows = []
    for line in reversed(data.decode("utf-8", errors="replace").splitlines()):
        prefix = _PREFIX.match(line)
        if not prefix:
            continue
        msg = line[prefix.end():]
        event = _EVENT.fullmatch(msg)
        if event:
            service, raw = event.groups()
            rows.append((prefix[1], _SERVICES[service], _reason(raw)))
        elif msg.startswith("all engines failed for user ") and "tesseract: " in msg:
            # До появления кода запроса Tesseract был только в общей строке.
            rows.append((prefix[1], "Tesseract", _reason(msg.rsplit("tesseract: ", 1)[1])))
        if len(rows) == 6:
            break
    return rows
