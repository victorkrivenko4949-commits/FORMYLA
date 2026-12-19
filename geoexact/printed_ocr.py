"""Ограниченный по времени локальный резерв для печатных условий GeoExact."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys

_DATA = Path(__file__).resolve().parents[1] / "tessdata"


# «АВС» и «ABC» выглядят одинаково, но формализатор ищет латинские точки.
# Ограничиваем замену позициями с геометрическим смыслом. Русские предлоги
# «В», «С» и союзы в остальном тексте должны сохраниться.
_LATIN = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
_LABEL = r"[A-ZАВЕКМНОРСТХ]{1,4}"
_GEOMETRY_LABEL = re.compile(
    r"(?P<prefix>\b(?i:треугольник|четыр[её]хугольник|квадрат|ромб|трапеци|прямоугольник|"
    r"параллелограмм|сторон|отрез(?:ок|к)|высот|медиан|биссектрис|радиус|диаметр|хорд|"
    r"точк|вершин|угол|угл|основани|прям[аоу])[а-яёА-ЯЁ]*\s+|[∠△Δ=⊥∥]\s*)"
    rf"(?P<label>{_LABEL}\b(?:(?:,\s*|\s+и\s+)[A-ZАВЕКМНОРСТХ]{{2,4}}\b)*)"
)
_BEFORE_RELATION = re.compile(rf"\b{_LABEL}(?=\s*[=⊥∥])")


def _point_labels(text):
    text = _GEOMETRY_LABEL.sub(lambda m: m["prefix"] + m["label"].translate(_LATIN), text)
    text = _BEFORE_RELATION.sub(lambda m: m[0].translate(_LATIN), text)
    return re.sub(r"\b(Пусть|Точки) ([A-Z]) u ([A-Z])(?=\s+[—–-])", r"\1 \2 и \3", text)


def recognize(image: bytes, timeout: float):
    """Отдельный процесс ограничивает время OCR и изолирует нативный декодер."""
    if timeout <= 0:
        return None, "timeout"
    if importlib.util.find_spec("tesserocr") is not None:
        cmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve())]
    else:
        # Сохранить поддержку установок с системным Tesseract без Python-модуля.
        from services.tesseract_ocr import _find_tesseract
        binary = _find_tesseract()
        if not binary:
            return None, "unavailable"
        cmd = [binary, "stdin", "stdout", "-l", "eng+rus", "--tessdata-dir", str(_DATA)]
    try:
        process = subprocess.run(
            cmd, input=image, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout, env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "unavailable"
    if process.returncode:
        return None, "engine error"
    text = process.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if len(text) < 10:
        return None, "UNREADABLE"
    return _point_labels(text), None


# Для замены Z проверяем имя точки и форму символа. У печатного ∠
# есть нижняя черта и диагональ, но нет верхней черты буквы Z.
_ANGLE = re.compile(
    r"(?<!\S)Z(?:[A-ZАВЕКМНОРСТХ]{3}\b|[A-ZАВЕКМНОРСТХ](?=\s*=\s*\d+(?:[.,]\d+)?\s*°))"
)


def _angle_shape(image, box):
    if not box:
        return False
    x, y, right, bottom = box
    w, h = right - x, bottom - y
    if not (10 <= w <= 150 and 10 <= h <= 150 and 0 <= x < right <= image.width
            and 0 <= y < bottom <= image.height):
        return False
    pixels = image.load()
    # Проверяем форму лишь на контрастной тёмной печати на светлом фоне.

    def ink(row):
        return [col for col in range(w) if max(pixels[x + col, y + row]) < 160]

    top = [ink(row) for row in range(h // 4)]
    if not any(top) or any(len(cols) >= w / 3 or (cols and min(cols) < w / 2)
                           for cols in top):
        return False
    lower = ink(3 * h // 4)
    if not lower or max(lower) >= w / 2:
        return False
    return any(len(ink(row)) >= w * 0.7 for row in range(h - h // 5, h))


_MAYBE_INDEX = re.compile(r"(?<=[A-ZАВЕКМНОРСТХ])[1y,;)]")


def _index_one_shape(image, letter, box):
    if not letter or not box:
        return False
    x, y, right, bottom = box
    w, h = right - x, bottom - y
    _, top, end, baseline = letter
    height = baseline - top
    if not (5 <= w <= 80 and 10 <= h <= 120 and 0 <= x < right <= image.width
            and 0 <= y < bottom <= image.height and 0 <= x - end <= height / 3
            and 0.45 * height <= h <= 0.8 * height and y > top + height / 3
            and baseline < bottom < baseline + height / 2 and 0.3 <= w / h <= 0.7):
        return False
    # Узкая вертикальная ножка, короткий штрих влево и широкое основание.
    pixels = image.load()
    rows = [{col for col in range(w) if max(pixels[x + col, y + row]) < 160}
            for row in range(h)]
    middle = rows[h // 4:3 * h // 4]
    stem = set.intersection(*middle)
    return bool(stem and max(map(len, middle)) <= w / 2
                and any(row and min(row) < min(stem) - 1 for row in rows[:h // 4])
                and max(map(len, rows[-2:])) >= w * 0.7)


def _symbol_corrections(api, image, text):
    if image.width * image.height > 3_000_000:
        return {}
    angles = {m.start() for m in _ANGLE.finditer(text)}
    indices = set()
    if re.search(r"[A-ZАВЕКМНОРСТХ]1", text):
        indices = {m.start() for m in _MAYBE_INDEX.finditer(text)}
    if not angles and not indices:
        return {}
    from tesserocr import RIL

    corrections = {}
    ones = {}
    it = api.GetIterator()
    previous = None
    for pos, char in enumerate(text):
        if char.isspace():
            continue
        if not it or it.GetUTF8Text(RIL.SYMBOL) != char:
            return {}  # Не переносим исправления при расхождении позиций.
        if pos in angles and _angle_shape(image, it.BoundingBox(RIL.SYMBOL)):
            corrections[pos] = "∠"
        if pos in indices:
            box = it.BoundingBox(RIL.SYMBOL)
            if _index_one_shape(image, previous, box):
                ones[pos] = box[3] - box[1]
        previous = it.BoundingBox(RIL.SYMBOL) if pos + 1 in indices else None
        if not it.Next(RIL.SYMBOL):
            it = None
    if it is not None:
        return {}

    # Требуем образец, который сам OCR распознал как единицу в нижнем
    # индексе на этом же снимке. Слитые с пунктуацией рамки пропускаем.
    references = {height for pos, height in ones.items() if text[pos] == "1"}
    for pos, height in ones.items():
        if references.intersection((height - 1, height, height + 1)):
            corrections[pos - 1] = text[pos - 1].translate(_LATIN)
            corrections[pos] = "₁"
    return corrections


# В русской модели отдельные латинские Q, N и Z могут выглядеть как ©, № и 2.
# Исправляем только обозначения точек, подтверждённые в той же рамке на фото.
_SUSPECT_POINT = re.compile(
    r"(?:\b(?i:точк[ауеи]|вершин[ауые])\s+|\b[A-ZАВЕКМНОРСТХ]\s*(?:,|и|u)\s+)"
    r"(?P<mark>[©№2])(?=[,.;:!?)]?(?:\s|$))(?!\s*\d)"
)
_POINT_SYMBOLS = {"©": "Q", "№": "N", "2": "Z"}


def _word_boxes(api):
    from tesserocr import RIL

    it = api.GetIterator()
    while it:
        word = it.GetUTF8Text(RIL.WORD)
        if word:
            yield word, it.BoundingBox(RIL.WORD), it.Confidence(RIL.WORD)
        if not it.Next(RIL.WORD):
            break


def _confirmed_points(text, original, english):
    marks = {m.start("mark") for m in _SUSPECT_POINT.finditer(text)}
    if not marks:
        return text
    # Сопоставляем позиции только при точном соответствии строк и токенов.
    tokens = list(re.finditer(r"\S+", text))
    if len(tokens) != len(original) or any(t[0] != row[0] for t, row in zip(tokens, original)):
        return text
    proposals = {box: (word, conf) for word, box, conf in english if box}
    result = list(text)
    q_boxes = {}
    mentions_z = re.search(r"\b(?:[A-Y]Z|Z[A-Y])\b", text)
    for token, (word, box, _) in zip(tokens, original):
        if token.start() not in marks:
            continue
        # Номер точки не превращаем в Z без отрезка с Z в том же условии.
        if word[0] == "2" and not mentions_z:
            continue
        point = _POINT_SYMBOLS[word[0]]
        candidate, confidence = proposals.get(box, ("", 0))
        if candidate != point + word[1:]:
            continue
        if confidence >= 70:
            result[token.start()] = point
        if point == "Q" and confidence >= 55:
            q_boxes[box] = (token.start(), confidence)
    # Две независимые рамки в списках точек могут подтвердить Q даже
    # при более слабом чтении буквы рядом с запятой.
    if len(q_boxes) >= 2 and any(conf >= 65 for _, conf in q_boxes.values()):
        for offset, _ in q_boxes.values():
            result[offset] = "Q"
    return "".join(result)


def _check_points(api, image, text):
    if not _SUSPECT_POINT.search(text) or image.width * image.height > 3_000_000:
        return text
    from tesserocr import OEM, PSM, PyTessBaseAPI

    try:
        original = list(_word_boxes(api))
        with PyTessBaseAPI(path=str(_DATA), lang="eng", oem=OEM.LSTM_ONLY,
                           psm=PSM.AUTO) as english:
            english.SetImage(image)
            english.Recognize()
            return _confirmed_points(text, original, _word_boxes(english))
    except RuntimeError:
        # Сбой дополнительной сверки не отменяет основной результат.
        return text


def _read_stdin():
    import io

    from PIL import Image
    from tesserocr import OEM, PSM, PyTessBaseAPI

    with Image.open(io.BytesIO(sys.stdin.buffer.read()), formats=("JPEG", "PNG", "WEBP")) as image:
        # Браузер уменьшает фото до 1600 px. Не распаковывать огромные изображения.
        if image.width * image.height > 8_000_000:
            raise ValueError("Image too large")
        with PyTessBaseAPI(path=str(_DATA), lang="eng+rus", oem=OEM.LSTM_ONLY,
                           psm=PSM.AUTO) as api:
            rgb = image.convert("RGB")
            api.SetImage(rgb)
            text = api.GetUTF8Text()
            if api.MeanTextConf() >= 45:
                text = text or ""
                result = list(_check_points(api, rgb, text))
                try:
                    for offset, symbol in _symbol_corrections(api, rgb, text).items():
                        result[offset] = symbol
                except RuntimeError:
                    pass  # Даже при ошибке чтения рамок сохраняем текст.
                sys.stdout.write("".join(result))


if __name__ == "__main__":
    _read_stdin()
