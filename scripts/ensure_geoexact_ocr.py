"""Check the optional photo reader at deploy time. Never install into system Python."""
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LANGS = ROOT / "tessdata"
CHECK = """\
import sys
from PIL import Image
from tesserocr import OEM, PyTessBaseAPI
with PyTessBaseAPI(path=sys.argv[1], lang="eng+rus", oem=OEM.LSTM_ONLY) as api:
    if not {"eng", "rus"}.issubset(api.GetLoadedLanguages()):
        sys.exit(1)
"""


def _run(*args, timeout=10):
    # ExecStart can contain sensitive arguments. Never echo commands or raw output.
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, errors="replace", timeout=timeout, check=False)


def _service_python():
    command = _run("systemctl", "show", "formyla.service", "-p", "ExecStart", "--value")
    if command.returncode:
        return None
    # Match the executable, never a path mentioned in the arguments.
    match = re.search(r"\{\s*path=([^;\s]+)/bin/(?:gunicorn|python(?:3(?:\.\d+)?)?)\s*;",
                      command.stdout)
    if not match:
        return None
    env = Path(match[1])
    if not env.is_absolute() or env.resolve().parent != ROOT or not (env / "pyvenv.cfg").is_file():
        return None
    python = env / "bin" / "python"
    return python if python.is_file() else None


def _check(python):
    return _run(str(python), "-I", "-B", "-c", CHECK, str(LANGS)).returncode == 0


def ensure():
    if not all((LANGS / f"{lang}.traineddata").is_file() for lang in ("eng", "rus")):
        return "missing language data"
    executable = shutil.which("tesseract")
    if executable:
        langs = _run(executable, "--list-langs", "--tessdata-dir", str(LANGS))
        if not langs.returncode and {"eng", "rus"}.issubset(langs.stdout.splitlines()):
            return "ready"
    python = _service_python()
    if not python:
        return "no verified project virtualenv for formyla.service"
    if _check(python):
        return "ready"
    requirements = (ROOT / "requirements-geoexact.txt").read_text(encoding="utf-8")
    pinned = re.findall(r"^tesserocr==\d+\.\d+\.\d+$", requirements, re.MULTILINE)
    if len(pinned) != 1:
        return "missing tesserocr version pin"
    result = _run(str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                  "--require-virtualenv", "--no-input", "--retries", "1", "--timeout", "8",
                  "install", "--no-deps", "--only-binary=:all:", pinned[0], timeout=35)
    if result.returncode:
        return "wheel installation failed"
    return "ready" if _check(python) else "language check failed"


if __name__ == "__main__":
    try:
        status = ensure()
    except (OSError, subprocess.SubprocessError) as error:
        status = type(error).__name__
    print(f"[geoexact photo] local OCR: {status}")
    sys.exit(0 if status == "ready" else 1)
