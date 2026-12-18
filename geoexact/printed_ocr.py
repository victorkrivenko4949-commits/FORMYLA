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
    rf"(?P<label>{_LABEL})\b"
)
_BEFORE_RELATION = re.compile(rf"\b{_LABEL}(?=\s*[=⊥∥])")


def _point_labels(text):
    text = _GEOMETRY_LABEL.sub(lambda m: m["prefix"] + m["label"].translate(_LATIN), text)
    return _BEFORE_RELATION.sub(lambda m: m[0].translate(_LATIN), text)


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
            api.SetImage(image.convert("RGB"))
            text = api.GetUTF8Text()
            if api.MeanTextConf() >= 45:
                sys.stdout.write(text or "")


if __name__ == "__main__":
    _read_stdin()
