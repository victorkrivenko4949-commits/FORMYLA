#!/usr/bin/env python3
"""Сверяет условия каталога олимпиад с источником через DeepSeek (модель с картинками).

    DEEPSEEK_API_KEY=... python scripts/verify_olymp_deepseek.py --limit 20     # проба
    DEEPSEEK_API_KEY=... python scripts/verify_olymp_deepseek.py                # весь каталог
    python scripts/verify_olymp_deepseek.py --dry-run --limit 20                # без запросов

Ничего в каталоге не меняет: пишет отчёт JSONL, расхождения проверяет человек.
Источник картинки: вырезка условия (statement_image), иначе страница PDF из source.
Повторный запуск пропускает уже проверенные задачи.
"""
import argparse
import base64
import io
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "olymp_catalog"
FIGURES = ROOT / "static" / "olymp_figures"
CACHE = ROOT / "instance" / "olymp_verify_pdf"

PROMPT = """На картинке — официальный источник олимпиадной задачи. Ниже — текст условия из нашей базы (формулы в LaTeX).
Найди на картинке эту задачу и сравни ТОЛЬКО математический смысл и полноту: числа, знаки, степени, индексы, дроби, корни, пропущенные или лишние фразы.
Оформление, переносы строк и «ё/е» не считаются расхождением. Ничего не исправляй и не решай.
Ответь JSON: {"found": true|false, "match": true|false, "diff": ["в базе ... — в источнике ..."]}

Задача № %s, класс %s. Условие из базы:
%s"""


def tasks():
    for item in json.loads((DATA / "_index.json").read_text(encoding="utf-8")):
        for row in json.loads((DATA / f"{item['slug']}.json").read_text(encoding="utf-8")):
            yield item["slug"], row


@lru_cache(maxsize=None)
def pdf_path(url):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / (re.sub(r"\W+", "_", url)[-150:] + ".pdf")
    if not path.exists():
        response = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        if not response.content.startswith(b"%PDF"):
            raise ValueError("по ссылке не PDF")
        path.write_bytes(response.content)
    return path


def words(text):
    return set(re.findall(r"[а-яё]{4,}", text.lower()))


def page_images(row):
    """Картинки (PNG) для сверки: вырезка условия или 1–2 страницы PDF."""
    crop = row.get("statement_image")
    if crop and (FIGURES / crop).is_file():
        return [(FIGURES / crop).read_bytes()]
    source = row.get("source") or ""
    url = source.split("#")[0]
    if ".pdf" not in url.lower():
        return []
    import pdfplumber
    import pypdfium2
    path = pdf_path(url)
    anchor = re.search(r"#(?:p|page=)(\d+)", source)
    document = pypdfium2.PdfDocument(path)
    if anchor:
        first = min(max(int(anchor[1]) - 1, 0), len(document) - 1)
    else:  # страницу ищем по совпадению русских слов
        wanted = words(row["text"])
        with pdfplumber.open(path) as pdf:
            score = [len(wanted & words(page.extract_text() or "")) for page in pdf.pages]
        if not score or max(score) < min(5, len(wanted)):
            return []
        first = score.index(max(score))
    result = []
    for number in range(first, min(first + 2, len(document))):
        buffer = io.BytesIO()
        document[number].render(scale=1.6).to_pil().save(buffer, "PNG")
        result.append(buffer.getvalue())
    return result


def check(job, dry_run):
    slug, row = job
    record = {"uid": row["uid"], "olymp": slug, "year": row.get("year"), "source": row.get("source")}
    try:
        images = page_images(row)
        if not images:
            return {**record, "status": "no_source_image"}
        if dry_run:
            return {**record, "status": "ready", "images": len(images)}
        content = [{"type": "text", "text": PROMPT % (row.get("num"), row.get("grade"), row["text"])}]
        content += [{"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(image).decode()}} for image in images]
        response = requests.post(
            "https://api.deepseek.com/chat/completions", timeout=180,
            headers={"Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"]},
            json={"model": "deepseek-flash", "response_format": {"type": "json_object"},
                  "messages": [{"role": "user", "content": content}]})
        response.raise_for_status()
        body = response.json()
        answer = json.loads(body["choices"][0]["message"]["content"])
        status = "not_found" if not answer.get("found") else "ok" if answer.get("match") else "diff"
        return {**record, "status": status, "diff": answer.get("diff"), "usage": body.get("usage")}
    except Exception as error:  # одна недоступная ссылка не должна останавливать прогон
        return {**record, "status": "error", "error": str(error)[:200]}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="сколько задач проверить за запуск")
    parser.add_argument("--olymp", help="только один раздел, например vsosh")
    parser.add_argument("--report", default=str(ROOT / "instance" / "olymp_verify.jsonl"))
    parser.add_argument("--dry-run", action="store_true", help="только проверить, есть ли картинки")
    args = parser.parse_args()
    if not args.dry_run and not os.environ.get("DEEPSEEK_API_KEY"):
        sys.exit("Нужна переменная окружения DEEPSEEK_API_KEY (или запустите с --dry-run).")
    report = Path(args.report + (".dry" if args.dry_run else ""))
    report.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if report.exists() and not args.dry_run:
        done = {r["uid"] for r in map(json.loads, report.read_text(encoding="utf-8").splitlines())
                if r["status"] != "error"}
    jobs = [(s, r) for s, r in tasks()
            if r["uid"] not in done and (not args.olymp or s == args.olymp)][:args.limit]
    totals = {}
    # pdfium не потокобезопасен, поэтому задачи идут по одной
    with report.open("w" if args.dry_run else "a", encoding="utf-8") as out:
        for result in (check(job, args.dry_run) for job in jobs):
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
            out.flush()
            totals[result["status"]] = totals.get(result["status"], 0) + 1
    print(totals, "->", report)


if __name__ == "__main__":
    main()
