#!/usr/bin/env python3
"""Ищет поломки формул в data/olymp_catalog.

    python scripts/check_olymp_formulas.py            # сводка
    python scripts/check_olymp_formulas.py --list     # ещё и список задач

«Ошибки» (код возврата 1): LaTeX вне разделителей и незакрытые разделители.
«Подозрения»: текст, извлечённый из PDF без разметки; проверять по источнику.
"""
import collections
import json
import re
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "olymp_catalog"
FIELDS = ("text", "answer", "solution", "adapted_statement")
DELIMS = (("$$", "$$"), ("\\(", "\\)"), ("\\[", "\\]"), ("$", "$"))
RAW = re.compile(r"\\[a-zA-Z]+|[_^]\{|\^\d|\\\\|\$")
SUSPECT = {
    "степень без ^": re.compile(r"(?<![\w\\])(?:[xyz][2-9]|[abn][2-4])(?![\w}\\'₀-₉])"),
    "корень без аргумента": re.compile(r"√(?![({\d\wα-ω])|√ "),
    "дробь в строку": re.compile(r"(?<![\w\\])\d+ [a-zk] ?, ?\d+ [a-z] ?[-−+] ?\d"),
    "мусор из PDF": re.compile("[\ufffd\uffff\ue000-\uf8ff]"),
}


def outside_math(value):
    """Возвращает текст вне формул; ищет конец формулы с учётом скобок {}."""
    plain, pos, start = [], 0, 0
    while pos < len(value):
        pair = next((p for p in DELIMS if value.startswith(p[0], pos)), None)
        if pair is None:
            pos += 2 if value[pos] == "\\" else 1
            continue
        end, depth = pos + len(pair[0]), 0
        while end < len(value):
            if depth <= 0 and value.startswith(pair[1], end):
                break
            if value[end] == "\\":
                end += 1
            elif value[end] in "{}":
                depth += 1 if value[end] == "{" else -1
            end += 1
        if end >= len(value):
            pos += len(pair[0])
            continue
        plain.append(value[start:pos])
        pos = start = end + len(pair[1])
    plain.append(value[start:])
    return " ◼ ".join(plain)


def scan():
    errors, suspects = [], []
    # только разделы из _index.json: quarantine.json и логи сайт не показывает
    index = json.loads((DATA / "_index.json").read_text(encoding="utf-8"))
    for path in [DATA / f"{item['slug']}.json" for item in index]:
        for row in json.loads(path.read_text(encoding="utf-8")):
            for field in FIELDS:
                value = row.get(field)
                if not isinstance(value, str) or not value:
                    continue
                plain = outside_math(value)
                key = (path.stem, row["uid"][:12], row.get("year"), row.get("grade"),
                       row.get("num"), field)
                if RAW.search(plain):
                    errors.append(key + ("LaTeX вне формулы",))
                suspects += [key + (name,) for name, rx in SUSPECT.items() if rx.search(plain)]
    return errors, suspects


if __name__ == "__main__":
    found = scan()
    for title, items in zip(("Ошибки", "Подозрения"), found):
        print(f"{title}: {len(items)} полей, {len({i[1] for i in items})} задач")
        for name, count in collections.Counter((i[5], i[6]) for i in items).most_common():
            print("  ", *name, count)
        if "--list" in sys.argv:
            for item in items:
                print("   ", *item, sep=" | ")
    sys.exit(1 if found[0] else 0)
