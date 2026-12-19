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
    r"параллелограмм|р[её]бер|сторон|отрез(?:ок|к)|высот|медиан|биссектрис|радиус|диаметр|хорд|"
    r"точк|вершин|угол|угл|основани|прям[аоу])[а-яёА-ЯЁ]*\s+|[∠△Δ=⊥∥]\s*)"
    rf"(?P<label>{_LABEL}\b(?:(?:,\s*|\s+и\s+)[A-ZАВЕКМНОРСТХ]{{2,4}}\b)*)"
)
_BEFORE_RELATION = re.compile(rf"\b{_LABEL}(?=\s*[=⊥∥])")


def _point_labels(text):
    text = _GEOMETRY_LABEL.sub(lambda m: m["prefix"] + m["label"].translate(_LATIN), text)
    text = _BEFORE_RELATION.sub(lambda m: m[0].translate(_LATIN), text)
    text = re.sub(r"(треугольника\s+)([A-Z]) ([A-Z]Y)\b", r"\1\2\3", text)
    text = re.sub(r"(?<=₁)[ОO](?=[A-Z]₁)", "O", text)
    text = re.sub(r"(\bотрезков\s+[A-Z]{2}) u (?=[A-Z]{2}\b)", r"\1 и ", text)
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


def _joined_index_box(image, letter, box):
    """A subscript touching a punctuation box may have two ink groups."""
    if not letter or not box or not (box[0] < letter[2] < box[2]):
        return None
    x, top, end, baseline = letter
    height = baseline - top
    if not 14 <= height <= 120:
        return None
    # Look only just after the baseline letter. Require blank columns on both sides.
    pixels = image.load()
    start = end
    stop = min(image.width, start + height)
    bottom = min(image.height, baseline + height // 2)
    if start < 0 or top < 0 or end <= x or bottom <= top:
        return None
    ink = []
    for col in range(start, stop):
        rows = [y for y in range(top, bottom) if max(pixels[col, y]) < 160]
        if rows:
            if col == start:
                return None
            ink.extend(rows)
            if len(ink) == len(rows):
                left = col
        elif ink:
            return left, min(ink), col, max(ink) + 1
    return None


def _same_printed_letter(image, box, reference):
    """Require a near-identical printed glyph in the very same scan."""
    from PIL import ImageChops
    if not box or not reference:
        return False
    w, h = box[2] - box[0], box[3] - box[1]
    if not (10 <= w <= 100 and 12 <= h <= 120):
        return False
    if reference[2] - reference[0] != w or reference[3] - reference[1] != h:
        return False
    diff = ImageChops.difference(image.crop(box), image.crop(reference)).convert('L')
    return sum(i * n for i, n in enumerate(diff.histogram())) <= 3 * w * h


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
    boxes = {}
    printed_d = []
    for pos, char in enumerate(text):
        if char.isspace():
            continue
        if not it or it.GetUTF8Text(RIL.SYMBOL) != char:
            return {}  # Не переносим исправления при расхождении позиций.
        if pos in angles and _angle_shape(image, it.BoundingBox(RIL.SYMBOL)):
            corrections[pos] = "∠"
        boxes[pos] = it.BoundingBox(RIL.SYMBOL)
        if char == "D" and it.Confidence(RIL.SYMBOL) >= 95 and len(printed_d) < 12:
            printed_d.append(boxes[pos])
        if pos in indices:
            box = boxes[pos]
            if char == "," and text[pos + 1:pos + 2] == ".":
                box = _joined_index_box(image, previous, box) or box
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
            if text[pos - 1] == "Р" and any(
                    _same_printed_letter(image, boxes[pos - 1], ref) for ref in printed_d):
                corrections[pos - 1] = "D"
    # A spurious apostrophe sometimes overlaps both adjacent letters.
    # Preserve genuine primes with ink of their own.
    for match in re.finditer(r"(?<=[A-Z])'(?=[A-Z])", text):
        pos = match.start()
        left, tick, right = (boxes.get(i) for i in (pos - 1, pos, pos + 1))
        if (left and tick and right and tick[0] < left[2] < right[0] < tick[2]
                and 0 < right[0] - left[2] <= 4 and tick[1] >= min(left[1], right[1])
                and min(image.crop((left[2], tick[1], right[0], tick[3])).convert("L").getdata()) > 185):
            corrections[pos] = ""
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


def _segment_corrections(text, tokens, original, proposals):
    """Only trust a second reading of the very same box with geometric context."""
    out = list(text)
    candidates = []
    for token, (word, box, _) in zip(tokens, original):
        other, confidence = proposals.get(box, ("", 0))
        if not box or confidence < 85 or len(other) != len(word):
            continue
        before = text[max(0, token.start() - 34):token.start()]
        if re.search(r"\|\|\s*$", before) and re.fullmatch(r"[A-ZАВЕКМНОРСТХ]М[.,;]?", word):
            if other == word[0].translate(_LATIN) + 'N' + word[2:]:
                candidates.append((token.start(), other[:2], box))
        if re.search(r"точки\s+[A-ZАВЕКМНОРСТХ]\s+и\s+$", before) and word == 'У' and other == 'Y':
            out[token.start()] = 'Y'
        if re.search(r"треугольника\s+[A-Z]\s+$", before) and word.endswith('У') and (
                len(word) == 2 and other == word[0].translate(_LATIN) + 'Y'):
            out[token.start():token.end()] = other
        if re.search(r"р[её]бер\s+[A-ZАВЕКМНОРСТХ]{2}\s+и\s+$", before) and (
                word.endswith(('Р.', 'Р')) and other == word.translate(_LATIN).replace('P', 'D')
                and len(re.findall(r"Z[A-Z]{0,2}D[A-Z]{0,2}\b", text)) >= 2
                and not re.search(r"\bZ[A-Z]{0,2}P[A-Z]{0,2}\b", text)):
            out[token.start():token.end()] = other
    # A lone AM can genuinely refer to M. Require an explicit point N and
    # two different parallel segments ending at N, without a named M.
    if (re.search(r"\bточк[аеу]\s+N\b", text) and not re.search(r"\b[MМ]\b", text)
            and len({c[1] for c in candidates}) >= 2 and len({c[2] for c in candidates}) >= 2):
        for pos, name, _ in candidates:
            out[pos:pos + 2] = name
    return "".join(out)


def _confirmed_points(text, original, english):
    marks = {m.start("mark") for m in _SUSPECT_POINT.finditer(text)}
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
    return _segment_corrections("".join(result), tokens, original, proposals)


def _tetrahedron_label(text, original, english, image):
    """Recover a merged pair of letters only with four ink groups and matching angles."""
    match = re.search(r"\bтетраэдр[аеу]?\s+([A-ZАВЕКМНОРСТХ]{3})\b", text, re.I)
    if not match:
        return None
    pos = match.start(1)
    token_index = len(text[:pos].split())
    if token_index >= len(original):
        return None
    word, box, _ = original[token_index]
    if not box or word != match[1]:
        return None
    name = word.translate(_LATIN)
    proposal = next((w for w, rect, conf in english if rect == box and conf >= 60), "")
    proposal = re.sub(r"(?<=[A-Z])'(?=[A-Z])", "", proposal)
    if not (re.fullmatch("[A-Z]{4}", proposal) and proposal.startswith(name) and len(set(proposal)) == 4):
        return None
    angles = re.findall(r"(?<!\S)Z([A-Z]{3})\b", text)
    if (set("".join(angles)) != set(proposal)
            or sum(proposal[-1] in angle for angle in set(angles)) < 2):
        return None
    x, y, right, bottom = box
    if not (0 <= x < right <= image.width and 0 <= y < bottom <= image.height
            and 12 <= bottom-y <= 120 and right-x < 640):
        return None
    from itertools import groupby
    pix = image.load()
    widths = [sum(1 for _ in cols) for dark, cols in groupby(
        range(x, right), key=lambda col: any(max(pix[col, row]) < 160 for row in range(y, bottom))
    ) if dark]
    if len(widths) == 4 and min(widths) >= max(widths) * 0.6:
        return pos, proposal
    return None


def _check_points(api, image, text, replacements=None):
    if image.width * image.height > 3_000_000 or not (
            _SUSPECT_POINT.search(text) or re.search(r"тетраэдр|р[её]бер\s+|\|\|\s*[A-ZАВЕКМНОРСТХ]М\b", text)):
        return text
    from tesserocr import OEM, PSM, PyTessBaseAPI

    try:
        original = list(_word_boxes(api))
        with PyTessBaseAPI(path=str(_DATA), lang="eng", oem=OEM.LSTM_ONLY,
                           psm=PSM.AUTO) as english:
            english.SetImage(image)
            english.Recognize()
            proposals = list(_word_boxes(english))
            if replacements is not None:
                extra = _tetrahedron_label(text, original, proposals, image)
                if extra:
                    replacements.append(extra)
            return _confirmed_points(text, original, proposals)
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
            from PIL import ImageOps
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            api.SetImage(rgb)
            text = api.GetUTF8Text()
            if api.MeanTextConf() >= 45:
                text = text or ""
                replacements = []
                result = list(_check_points(api, rgb, text, replacements))
                try:
                    for offset, symbol in _symbol_corrections(api, rgb, text).items():
                        result[offset] = symbol
                except RuntimeError:
                    pass  # Даже при ошибке чтения рамок сохраняем текст.
                for pos, label in replacements:
                    result[pos:pos + 3] = label
                sys.stdout.write("".join(result))


if __name__ == "__main__":
    _read_stdin()
