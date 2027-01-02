#!/usr/bin/env python3
"""Переносит сверенные правки олимпиад из fixes-файлов в data/olymp_catalog.

    python scripts/apply_olymp_fixes.py --base ../FORMYLA-base --fixes ../fixes --report report.json

Исходные данные каждый раз читаются из чистой копии main (--base), поэтому
повторный запуск даёт тот же результат. Правка применяется, только если есть
ссылка на источник и поле сейчас равно before. Иначе она попадает в отчёт.
После правок обновляются коды пробников, история вариантов и контрольные суммы.
"""
from __future__ import annotations

import argparse
import collections
import csv
import difflib
import hashlib
import importlib.util
import io
import json
import re
import shutil
import sys
import unicodedata
import urllib.request
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_olymp_formulas import RAW, outside_math  # noqa: E402
from services import real_probnik as rp  # noqa: E402
from services.olymp_solution_origin import source_link  # noqa: E402
from services.olympiad_scope import is_retired_olympiad  # noqa: E402

EDITABLE = {"year", "round", "day", "grade", "num", "variant", "answer", "source", "source_url",
            "text", "solution", "fig_statement", "fig_solution", "status", "check_note"}
CONTENT = {"num", "answer", "text", "solution", "fig_statement", "fig_solution"}
STATUSES = {"official", "official_found", "editorial", "needs_review"}
FIG_NAME = re.compile(r"restored/[A-Za-z0-9_-]+\.png")
HASHED = ("text", "solution", "answer")


def sha(value):
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def canon(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data, indent, tail=""):
    Path(path).write_bytes((json.dumps(data, ensure_ascii=False, indent=indent) + tail).encode("utf-8"))


def squash(value):
    """Сравнение без учёта переводов строк и вида пробелов."""
    if isinstance(value, str):
        return re.sub(r"\s+", " ", unicodedata.normalize("NFC", value)).strip()
    return value


def tidy(value):
    """Отступ после переноса строки (\\\\[2mm]) читается как начало новой формулы."""
    return re.sub(r"(\\\\)\[-?[\d.]+\s*(?:mm|cm|pt|ex|em)\]", r"\1", value)


def words(value):
    return re.sub(r"[\W_]+", "", (value or "").lower())


def label(task):
    """Вариант: у Росатома он записан внутри номера, у Физтеха в отдельном поле."""
    return str(task.get("variant") or ""), str(task["num"]).partition(" ")[2]


def similar(a, b):
    a, b = words(a), words(b)
    if not a or not b:
        return 0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def check_text(field, value):
    """Причина отказа или None."""
    if field in ("text", "solution") and not value.strip():
        return "пустое поле"
    if rp.DAMAGED_GLYPH.search(value):
        return "нечитаемые знаки"
    if RAW.search(outside_math(value)):
        return "LaTeX вне формулы"
    if value.count("\\(") != value.count("\\)") or value.count("\\[") != value.count("\\]"):
        return "не закрыта формула"
    for body in re.findall(r"\\\((.*?)\\\)|\\\[(.*?)\\\]", value, re.S):
        body = re.sub(r"\\[{}]", "", "".join(body))
        if body.count("{") != body.count("}"):
            return "не закрыта скобка в формуле"
    if field == "text" and rp.ANSWER_IN_STATEMENT.search(value):
        return "в условии видно решение или ответ"
    return None


class Apply:
    def __init__(self, base, fixes):
        self.base, self.fixes = Path(base), Path(fixes)
        self.index = read(self.base / "data/olymp_catalog/_index.json")
        self.rows = {m["slug"]: read(self.base / f"data/olymp_catalog/{m['slug']}.json") for m in self.index}
        self.old = {t["uid"]: deepcopy(t) for rows in self.rows.values() for t in rows}
        self.where = {t["uid"]: slug for slug, rows in self.rows.items() for t in rows}
        self.log = collections.defaultdict(list)
        self.moved = {}
        self.figures = []

    def note(self, name, kind, item, why="", **extra):
        row = {"uid": item.get("uid"), "field": item.get("field"), "dataset": item.get("dataset"),
               "where": " ".join(str(item.get(k)) for k in ("slug", "year", "round", "grade", "num") if item.get(k)),
               "why": why, **extra}
        self.log[name].append({"kind": kind, **{k: v for k, v in row.items() if v not in (None, "")}})

    # --- правки -----------------------------------------------------------
    def find(self, uid):
        found = [t for slug, rows in self.rows.items() for t in rows
                 if t["uid"] == uid or (len(uid) >= 10 and t["uid"].startswith(uid))]
        return found[0] if len(found) == 1 else None

    def correct(self, name, item):
        uid, field = str(item.get("uid") or ""), item.get("field")
        if item.get("dataset") == "v6" or re.fullmatch(r"[0-9a-f]{24}", uid):
            return self.note(name, "v6", item, "записи v6 на сайте нет")
        if not str(item.get("evidence_url") or "").startswith("https://") and \
                not str(item.get("evidence_url") or "").startswith("http://"):
            return self.note(name, "rejected", item, "нет evidence_url")
        task = self.find(uid) if uid else None
        if task is None:
            return self.note(name, "conflict", item, "uid не найден на сайте")
        slug = self.where[task["uid"]]
        if field == "_delete":
            return self.delete(name, item, slug, task)
        if field not in EDITABLE:
            return self.note(name, "rejected", item, f"поле {field} не правится")
        now, before, after = task.get(field), item.get("before"), item.get("after")
        if field == "year" or (field == "day" and after is not None):
            try:
                after = int(after)
                before = int(before) if before is not None else None
            except (TypeError, ValueError):
                return self.note(name, "rejected", item, "год или день не число")
        elif field in ("grade", "num", "variant"):
            after = str(after if after is not None else "").strip()
            before = None if before is None else str(before)
        if item.get("mode") == "replace":
            if not isinstance(now, str) or not before or now.count(before) != 1:
                if isinstance(now, str) and after and before not in now and now.count(after) == 1:
                    return self.note(name, "already", item, "уже исправлено")
                return self.note(name, "conflict", item, "фрагмент before не найден ровно один раз", now=str(now)[:300])
            after = now.replace(before, after)
        elif now == after:
            return self.note(name, "already", item, "уже исправлено")
        elif squash(now if now is not None else "") != squash(before if before is not None else ""):
            return self.note(name, "conflict", item, "before не совпадает с сайтом", now=str(now)[:300])
        if field == "answer" and words(str(after)) == "чтд" and words(now) and \
                not re.search(r"доказан|доказат|см\. решение", now.lower()):
            return self.note(name, "kept", item, "содержательный ответ не заменяется на «ч.т.д.»")
        if field == "status" and now == "needs_review" and \
                "решения владельца" in json.dumps(task.get("qa"), ensure_ascii=False):
            return self.note(name, "kept", item, "запись ждёт решения владельца каталога")
        if field in HASHED:
            if not isinstance(after, str):
                return self.note(name, "rejected", item, "after не строка")
            after = tidy(after)
            why = check_text(field, after)
            if why:
                return self.note(name, "rejected", item, why)
        if field in ("num", "round", "grade") and not after:
            return self.note(name, "rejected", item, "пустое значение")
        if field == "status" and after not in STATUSES:
            return self.note(name, "rejected", item, f"статус {after} не поддерживается")
        if field in ("fig_statement", "fig_solution"):
            if item.get("figure_crop"):
                stem = re.sub(r"[^A-Za-z0-9_-]+", "-", f"{slug}-{task['year']}-{task['uid'][:12]}")
                try:
                    after = self.crop(slug, item, stem if field == "fig_statement" else stem + "-sol")
                except Exception as error:  # noqa: BLE001
                    return self.note(name, "rejected", item, f"рисунок не вырезан: {error!r}")
            else:
                after = self.take_figures(name, item, slug, after)
            if after is None:
                return None
        if field == "variant" and not after:
            task.pop("variant", None)
        else:
            task[field] = after
        if field == "source" and task.get("source_url") and source_link({"source": after}):
            task["source_url"] = after
        self.note(name, "applied", item, slug=slug, before=str(now)[:160], after=str(after)[:160])

    def delete(self, name, item, slug, task):
        twins = sorted(((similar(task["text"], t["text"]), t["uid"]) for t in self.rows[slug] if t is not task),
                       reverse=True)
        target = item.get("twin_uid") or next(iter(re.findall(r"\b[0-9a-f]{10,64}(?![0-9a-f])", item.get("reason") or "")), None)
        twin = self.find(target) if target else None
        if twin is task:
            twin = None
        if twin is None and twins and twins[0][0] >= 0.9:
            twin = self.find(twins[0][1])
        if twin is None:
            return self.note(name, "conflict", item, "удаление без найденного дубля")
        self.rows[slug].remove(task)
        twin["previous_uids"] = [*twin.get("previous_uids", []), task["uid"], *task.get("previous_uids", [])]
        self.moved[task["uid"]] = twin["uid"]
        self.note(name, "applied", item, "дубль удалён, старая ссылка ведёт на " + twin["uid"][:12], slug=slug)

    # --- рисунки ----------------------------------------------------------
    def take_figures(self, name, item, slug, values):
        result = []
        for value in values or []:
            if (ROOT / "static/olymp_figures" / str(value)).is_file():
                result.append(value)
                continue
            source = next((p for p in (Path(str(value)), self.fixes / str(value),
                                       self.fixes / "figures" / name / str(value),
                                       self.fixes / "figures" / slug / str(value),
                                       self.fixes / "figures" / name / Path(str(value)).name) if p.is_file()), None)
            if source is None or source.read_bytes()[:4] != b"\x89PNG":
                self.note(name, "rejected", item, f"нет PNG-рисунка {value}")
                return None
            stem = re.sub(r"[^A-Za-z0-9_-]+", "-", source.stem)
            path = f"restored/{stem if stem.startswith(slug) else slug + '-' + stem}.png"
            self.figures.append((source, path))
            result.append(path)
        return result

    def crop(self, slug, item, stem):
        ready = next((p for p in (self.fixes / "figures").glob(f"*/{stem}.png") if p.parent.name != "_crop"), None)
        if ready:  # вырезка, поправленная вручную
            self.figures.append((ready, f"restored/{stem}.png"))
            return [f"restored/{stem}.png"]
        import fitz
        spec = item["figure_crop"]
        cache = self.fixes / "figures" / "_pdf"
        cache.mkdir(parents=True, exist_ok=True)
        pdf = cache / (hashlib.sha1(spec["pdf"].encode()).hexdigest()[:16] + ".pdf")
        if not pdf.exists():
            request = urllib.request.Request(spec["pdf"], headers={"User-Agent": "Mozilla/5.0"})
            pdf.write_bytes(urllib.request.urlopen(request, timeout=90).read())
        out = self.fixes / "figures" / "_crop"
        out.mkdir(parents=True, exist_ok=True)
        with fitz.open(pdf) as document:
            page = document[int(spec["page"]) - 1]
            x0, y0, x1, y1 = spec["bbox"]
            if spec.get("origin") == "bottom-left":
                y0, y1 = page.rect.height - y1, page.rect.height - y0
            image = page.get_pixmap(dpi=220, clip=fitz.Rect(x0, y0, x1, y1), alpha=False)
            image.save(out / f"{stem}.png")
        path = f"restored/{stem}.png"
        self.figures.append((out / f"{stem}.png", path))
        return [path]

    # --- новые задачи -----------------------------------------------------
    def add(self, name, item):
        """Работа для пары классов, как и в прежнем каталоге, видна каждому классу пары."""
        pair = re.fullmatch(r"(\d+)\s*[–-]\s*(\d+)", str(item.get("grades") or ""))
        main = str(item.get("grade"))
        self.add_one(name, item)
        for grade in range(int(pair[1]), int(pair[2]) + 1) if pair else ():
            if str(grade) != main:
                self.add_one(name, {**item, "grade": str(grade)}, "pair_")

    def add_one(self, name, item, prefix=""):
        slug = item.get("slug") or {"formula_unity": "formula-unity"}.get(name, name)
        if is_retired_olympiad(slug):
            return self.note(name, "retired", item, "олимпиада снята с сайта")
        if slug not in self.rows:
            return self.note(name, "rejected", item, f"нет раздела {slug}")
        evidence = str(item.get("evidence_url") or item.get("source") or "")
        if not evidence.startswith(("https://", "http://")):
            return self.note(name, "rejected", item, "нет evidence_url")
        missing = [k for k in ("year", "round", "grade", "num", "text", "solution", "answer", "source")
                   if not str(item.get(k) or "").strip()]
        if missing:
            return self.note(name, "rejected", item, "нет полей: " + ", ".join(missing))
        item = {**item, **{field: tidy(str(item[field])) for field in HASHED}}
        for field in HASHED:
            why = check_text(field, item[field])
            if why:
                return self.note(name, "rejected", item, f"{field}: {why}")
        named = re.fullmatch(r"(\d+) \((СтатГрад)\)", str(item["num"]))
        if named:  # название площадки относится к варианту, номер остаётся числом
            item = {**item, "num": named[1], "variant": named[2]}
        rows = self.rows[slug]
        task = {"olymp": rows[0]["olymp"], "year": int(item["year"]), "round": str(item["round"]).strip(),
                "day": int(item.get("day") or 0), "grade": str(item["grade"]), "num": str(item["num"]),
                "status": item.get("status") or "official_found", "answer": item["answer"],
                "source": item["source"], "text": item["text"], "solution": item["solution"],
                "geo": bool(item.get("geo")), "fig_statement": [], "fig_solution": []}
        days = {t.get("day") or 0 for t in rows
                if (t["year"], t["round"], str(t["grade"])) == (task["year"], task["round"], task["grade"])}
        if not task["day"] and len(days) == 1:  # продолжение той же работы
            task["day"] = days.pop()
        if task["status"] not in STATUSES:
            return self.note(name, "rejected", item, f"статус {task['status']} не поддерживается")
        if task["round"] not in {t["round"] for t in rows}:
            return self.note(name, "rejected", item, f"неизвестный этап «{task['round']}»")
        variant = str(item.get("variant") or "").strip()
        if variant:
            task["variant"] = variant
        if item.get("check_note"):
            task["check_note"] = item["check_note"]
        place = lambda t: (t["year"], t["round"], str(t["grade"]), str(t["num"]), str(t.get("variant") or ""),
                           t.get("day") or 0)
        mine = set(re.findall(r"\w+", task["text"].lower()))
        for other in rows:
            if place(other) == place(task):
                return self.note(name, prefix + "conflict", item, "такой номер уже есть: " + other["uid"][:12])
            # Один тур может давать ту же задачу другому классу или параллельному варианту.
            # Варианты с другими числами повтором тоже не считаются.
            if (other["year"], other["round"]) == (task["year"], task["round"]) and (
                    str(other["grade"]) != task["grade"] or label(other) != label(task)):
                continue
            if item.get("duplicate_ok") or re.findall(r"\d+", other["text"]) != re.findall(r"\d+", task["text"]):
                continue
            words_ = set(re.findall(r"\w+", other["text"].lower()))
            if len(mine & words_) >= 0.7 * len(mine | words_) and similar(other["text"], task["text"]) >= 0.9:
                return self.note(name, prefix + "conflict", item, "задача уже есть: {} ({} {} {} кл. № {})".format(
                    other["uid"][:12], other["year"], other["round"], other["grade"], other["num"]))
        task["uid"] = hashlib.sha256(canon([slug, *map(str, place(task)), squash(task["text"])]).encode()).hexdigest()
        for field in ("fig_statement", "fig_solution"):
            figures = self.take_figures(name, item, slug, item.get(field))
            if figures is None:
                return None
            task[field] = figures
        if item.get("figure_crop") and not task["fig_statement"]:
            stem = re.sub(r"[^A-Za-z0-9_-]+", "-", f"{slug}-{task['year']}-{task['uid'][:12]}")
            try:
                task["fig_statement"] = self.crop(slug, item, stem)
            except Exception as error:  # noqa: BLE001
                return self.note(name, "rejected", item, f"рисунок не вырезан: {error!r}")
        task = {"uid": task.pop("uid"), **task}
        same = [i for i, t in enumerate(rows) if (t["year"], t["round"]) == (task["year"], task["round"])]
        older = [i for i, t in enumerate(rows) if t["year"] < task["year"]]
        rows.insert(same[-1] + 1 if same else older[0] if older else len(rows), task)
        self.where[task["uid"]] = slug
        self.note(name, prefix + "added", dict(item, uid=task["uid"], slug=slug), slug=slug,
                  link=bool(source_link(task)), figures=len(task["fig_statement"]))

    def arrange(self):
        """В турах с новыми задачами порядок: класс, день, вариант, номер."""
        for rows in self.rows.values():
            works = collections.defaultdict(list)
            for task in rows:
                works[task["year"], task["round"], str(task["grade"])].append(task)
            for work in works.values():  # «день 1» у части задач однодневной работы
                if {t.get("day") or 0 for t in work} == {0, 1} and len({str(t["num"]) for t in work}) == len(work):
                    for task in work:
                        task["day"] = 0
            new = {(t["year"], t["round"]) for t in rows if t["uid"] not in self.old}
            natural = lambda v: [(int(x), "") if x.isdigit() else (0, x) for x in re.findall(r"\d+|\D+", str(v or ""))]
            for key in new:
                slots = [i for i, t in enumerate(rows) if (t["year"], t["round"]) == key]
                block = sorted((rows[i] for i in slots), key=lambda t: (
                    natural(t["grade"]), t.get("day") or 0, natural(t.get("variant") or label(t)[1]),
                    natural(t["num"])))
                for i, task in zip(slots, block):
                    rows[i] = task

    def run(self, only):
        for path in sorted(self.fixes.glob("*.json")):
            if path.name.startswith("_") or (only and path.stem not in only):
                continue
            data = read(path)
            name = path.stem
            for item in data.get("corrections") or []:
                self.correct(name, item)
            for item in data.get("additions") or []:
                self.add(name, item)
            self.log[name].extend({"kind": "disputed"} for _ in data.get("disputed") or [])


# --- пробники, история и контрольные суммы --------------------------------
def base_service(base):
    """Коды, которые уже выданы ученикам, считает прежняя версия сервиса."""
    spec = importlib.util.spec_from_file_location("base_real_probnik", base / "services/real_probnik.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def papers(folder, reviewed, rp=rp):
    rp._DATA_DIR = str(folder)
    rp.REVIEWED_PAPERS.clear()
    rp.REVIEWED_PAPERS.update({(r["slug"], r["year"], r["round"], r["grade"]): r for r in reviewed})
    found = {}
    for meta in read(Path(folder) / "_index.json"):
        for grade in range(4, 12):
            for code, variant in rp.variant_codes(meta["slug"], grade):
                found[code] = (meta["slug"], variant)
    return found


def follow_docs(job, new, changed, renamed):
    """Опись сверенных задач в docs повторяет источник, год и номер карточки."""
    fields = ("year", "round", "grade", "num", "day", "source")
    touched = []

    def walk(node):
        if isinstance(node, dict):
            uid = node.get("uid")
            if uid in changed:
                for field in fields:
                    if field in node and node[field] == job.old[uid].get(field):
                        node[field] = new[uid].get(field)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for path in sorted(ROOT.glob("docs/*.json")):
        origin = job.base / path.relative_to(ROOT)
        source = path if path.name.startswith("CATALOG_") else origin
        raw = source.read_bytes().decode("utf-8")
        data = json.loads(raw)
        walk(data)
        if data == json.loads(raw):
            continue
        tail = "\n" if raw.endswith("\n") else ""
        space = len(re.search(r"\n( +)", raw)[1])
        text = json.dumps(data, ensure_ascii=False, indent=space) + tail
        path.write_bytes((text.replace("\n", "\r\n") if "\r\n" in raw else text).encode("utf-8"))
        touched.append(str(path.relative_to(ROOT)))

    path = ROOT / "docs/ROSATOM_GRADE10_EVIDENCE.tsv"
    raw = (job.base / path.relative_to(ROOT)).read_bytes().decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(raw, newline=""), delimiter="\t"))
    for row in rows:
        if row["uid"] in changed:
            task, old = new[row["uid"]], job.old[row["uid"]]
            row.update({k: str(task[k]) for k in ("year", "round", "num", "status", "source")})
            row.update({k + "_sha256": sha(task.get(k)) for k in HASHED})
            for k in ("fig_statement", "fig_solution"):
                if task.get(k) != old.get(k):
                    row[k] = "; ".join(task.get(k) or [])
            if task["text"] != old["text"]:
                row["excerpt"] = " ".join(task["text"].split())[:len(row["excerpt"])].strip()
        row["variant"] = renamed.get(row["variant"], row["variant"])
    out = io.StringIO(newline="")
    table = csv.DictWriter(out, rows[0], delimiter="\t", lineterminator="\r\n")
    table.writeheader()
    table.writerows(rows)
    path.write_bytes(out.getvalue().encode("utf-8"))
    return touched + [str(path.relative_to(ROOT))]


def finish(job, report):
    base, catalog = job.base, ROOT / "data/olymp_catalog"
    for name in ("olymp_catalog/_index.json", "olympiad_reviewed_papers.json", "olympiad_variant_history.json"):
        shutil.copyfile(base / "data" / name, ROOT / "data" / name)
    reviewed = read(base / "data/olympiad_reviewed_papers.json")
    before = papers(base / "data/olymp_catalog", deepcopy(reviewed), base_service(base))
    served = {t["uid"] for _, v in before.values() for t in v["tasks"]}
    new = {t["uid"]: t for rows in job.rows.values() for t in rows}
    changed = {u for u in new.keys() & job.old.keys() if new[u] != job.old[u]}
    for uid in changed & served:
        task = new[uid]
        # Прежний пробник хранит старый текст в базе. Новая редакция получает свой код.
        if any(task.get(k) != job.old[uid].get(k) for k in CONTENT) and not (
                job.where[uid] == "phystech" and task.get("variant")):
            task["paper_revision"] = "content"

    for meta in job.index:
        rows = job.rows[meta["slug"]]
        meta["count"] = len(rows)
        meta["with_figs"] = sum(bool(t.get("fig_statement") or t.get("fig_solution")) for t in rows)
        meta["years"] = [min(t["year"] for t in rows), max(t["year"] for t in rows)]
        if rows != read(base / f"data/olymp_catalog/{meta['slug']}.json"):
            write(catalog / f"{meta['slug']}.json", rows, 1, "\n" if meta["slug"] == "other" else "")
        else:
            shutil.copyfile(base / f"data/olymp_catalog/{meta['slug']}.json", catalog / f"{meta['slug']}.json")
    if job.index != read(base / "data/olymp_catalog/_index.json"):
        write(catalog / "_index.json", job.index, 1)
    for source, path in job.figures:
        assert FIG_NAME.fullmatch(path), path
        target = ROOT / "static/olymp_figures" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    # Сверенные комплекты. Меняются только те, где применена правка.
    rp._DATA_DIR = str(catalog)
    lost = []
    for entry in reviewed:
        old = before.get(entry["code"])
        if not old:
            continue
        tasks = [new.get(job.moved.get(t["uid"], t["uid"])) for t in old[1]["tasks"]]
        if not any(t["uid"] in changed for t in tasks if t) and None not in tasks:
            group = rp._grouped_variants(job.rows[entry["slug"]], entry["slug"])
            if any(len(g.get(entry["grade"], [])) == entry["size"] for k, g in group.items()
                   if k[:2] == (entry["year"], entry["round"])):
                continue
        places = collections.Counter((t["year"], t["round"], int(t["grade"])) for t in tasks if t)
        year, stage, grade = places.most_common(1)[0][0]
        groups = rp._grouped_variants(job.rows[entry["slug"]], entry["slug"])
        uids = {t["uid"] for t in tasks if t}
        pool = [(len(uids & {t["uid"] for t in g[grade]}), k[2], g[grade]) for k, g in groups.items()
                if k[:2] == (year, stage) and grade in g]
        best = max(pool, key=lambda p: p[0], default=(0, "", []))
        ordered = sorted(best[2], key=lambda t: rp._num_sort_key(str(t["num"])))
        # Комплект мог вырасти: агент нашёл пропущенные последние номера тура.
        entry["size"] = max(entry["size"], len(ordered)) if ordered else entry["size"]
        if {str(t["num"]) for t in ordered} != {str(i) for i in range(1, entry["size"] + 1)}:
            lost.append(f"{entry['code']}: состав больше не 1–{entry['size']}")
            continue
        entry.update(year=year, round=stage, grade=grade, digest=sha(canon(ordered)))
        if entry.get("document") and best[1]:
            entry["document"] = best[1]
        entry["code"] = rp._variant_code(entry["slug"], dict(year=year, round=stage, grade=grade, tasks=ordered))
    after = papers(catalog, reviewed)

    history = read(base / "data/olympiad_variant_history.json")
    renamed = {}
    for code, (slug, variant) in before.items():
        if code in after:
            continue
        numbers = {n: job.moved.get(t["uid"], t["uid"]) for n, t in rp._variant_task_numbers(variant["tasks"])}
        uids = set(numbers.values())
        ranked = sorted(((len(uids & {t["uid"] for t in v["tasks"]}), v["grade"] == variant["grade"], c)
                         for c, (s, v) in after.items() if s == slug), reverse=True)
        if not ranked or not ranked[0][0]:
            lost.append(f"{code}: нет нового комплекта")
            continue
        renamed[code] = ranked[0][2]
        history[code] = {"current": ranked[0][2], "tasks": numbers}
    for entry in history.values():
        entry["current"] = renamed.get(entry["current"], entry["current"])
        entry["tasks"] = {n: job.moved.get(u, u) for n, u in entry["tasks"].items()}
    if renamed or job.moved:
        write(ROOT / "data/olympiad_variant_history.json", history, 2, "\n")
    if changed or renamed:
        write(ROOT / "data/olympiad_reviewed_papers.json", reviewed, 2, "\n")

    # Контрольные суммы сверенных записей и коды в служебных файлах.
    swap, stable = {}, {sha(t.get(f)) for u, t in job.old.items() if u not in changed for f in HASHED}
    for uid in changed:
        pairs = [(sha(job.old[uid].get(f)), sha(new[uid].get(f))) for f in HASHED]
        pairs.append((sha(canon(job.old[uid])), sha(canon(new[uid]))))
        for a, b in pairs:
            if a != b and a not in stable:
                swap[a] = b
    swap.update(renamed)
    touched = []
    files = [*ROOT.glob("data/practice_examples_*.json"), *ROOT.glob("docs/CATALOG_*.json"),
             ROOT / "data/G10_T07_FIRST.json",
             ROOT / "services/daily_olympiad.py"]
    keys = re.compile(r"\b[0-9a-f]{64}\b|real-[a-z0-9-]+-g\d+")
    for path in files:
        raw = (base / path.relative_to(ROOT)).read_bytes().decode("utf-8")
        fixed = keys.sub(lambda m: swap.get(m[0], m[0]), raw)
        path.write_bytes(fixed.encode("utf-8"))
        if fixed != raw:
            touched.append(str(path.relative_to(ROOT)))
    touched += follow_docs(job, new, changed, renamed)
    report["papers"] = {"before": len(before), "after": len(after), "renamed": renamed,
                        "new": sorted(set(after) - set(before) - set(renamed.values())), "lost": lost}
    report["touched"] = touched
    report["changed_tasks"] = len(changed)

    def places(rows):
        found = collections.defaultdict(list)
        for t in rows:
            found[(t["year"], t["round"], str(t["grade"]), str(t["num"]), str(t.get("variant") or ""),
                   t.get("day") or 0)].append(t["uid"][:12])
        return {k: v for k, v in found.items() if len(v) > 1}
    report["same_place"] = []
    for slug, rows in job.rows.items():
        known = places(read(base / f"data/olymp_catalog/{slug}.json"))
        report["same_place"] += [[slug, *k, v] for k, v in places(rows).items() if len(v) > len(known.get(k, []))]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--fixes", required=True)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    job = Apply(args.base, args.fixes)
    job.run(args.only)
    job.arrange()
    report = {"counts": {n: dict(collections.Counter(r["kind"] for r in rows)) for n, rows in job.log.items()},
              "fields": {n: dict(collections.Counter(r["field"] for r in rows if r["kind"] == "applied"))
                         for n, rows in job.log.items()}}
    finish(job, report)
    report["items"] = {n: [r for r in rows if r["kind"] != "disputed"] for n, rows in job.log.items()}
    write(args.report, report, 1)
    short = {k: report[k] for k in ("counts", "fields", "changed_tasks", "same_place", "touched")}
    short["papers"] = {k: v if isinstance(v, int) else len(v) for k, v in report["papers"].items()}
    short["lost"] = report["papers"]["lost"]
    print(json.dumps(short, ensure_ascii=False))


if __name__ == "__main__":
    main()
