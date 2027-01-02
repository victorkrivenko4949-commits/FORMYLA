"""Self-check of the one archive exercise offered after today's training."""
from hashlib import sha256
from pathlib import Path
import re

from flask import current_app
from itsdangerous import BadData, URLSafeSerializer

from services.daily_olympiad import _current_archive_id, daily_context, practice_variants
from services.olympiad_history import issued_card
from services.olympiad_scope import is_retired_olympiad
from services.olymp_solution_origin import solution_status


_FIGURES = Path(__file__).resolve().parents[1] / "static" / "olymp_figures"


def _figure_url(file):
    if not isinstance(file, str) or not re.fullmatch(
        r"(?:FINAL_FIGURES|figures_all)/[A-Za-z0-9_-]+\.(?:png|svg)|restored/[A-Za-z0-9_-]+\.png", file
    ):
        return None
    if (_FIGURES / file).is_file():
        return "/static/olymp_figures/" + file
    return None


def statement_diagram(task):
    """Only show a separate diagram explicitly attached to this statement."""
    uid = task.get("uid")
    if not isinstance(uid, str) or not re.fullmatch(r"[a-f0-9]{64}", uid):
        return None
    file = f"FINAL_FIGURES/{uid}_statement.png"
    if task.get("fig_statement") == [file]:
        return _figure_url(file)
    return None


def _signer():
    return URLSafeSerializer(current_app.secret_key, salt="daily-archive-v1")


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _context_key(context):
    return [context.get(k) for k in ("slug", "grade", "profile_version")]


def _eligible(context):
    return context.get("status") == "applied" and (
        context.get("reviewed_tasks") or context.get("practice_examples"))


def sign_exercise(user_id, dashboard, example):
    """Sign the rendered training list. There is no solution or student text here."""
    context = dashboard["daily_context"]
    if not example or not _eligible(context):
        return None
    return _sign_for_context(user_id, dashboard, example, context)


def _sign_for_context(user_id, dashboard, example, context):
    from daily_tasks.services import today_in_user_tz

    ids = [int(item["id"]) for item in dashboard["items"]]
    if not ids or len(ids) != len(set(ids)) or any(i < 1 for i in ids):
        return None
    return _signer().dumps({
        "user": user_id, "day": today_in_user_tz().isoformat(),
        "focus": _context_key(context), "set": dashboard.get("daily_set_id"),
        "items": ids, "code": example["code"], "number": example["number"],
        "statement": _digest(example["text"]),
    })


def _answered(user_id, today, ticket):
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import BankIssue

    ids = ticket["items"]
    if ticket["set"] is not None:
        found = DailyTaskItem.query.join(
            DailyTaskSet, DailyTaskSet.id == DailyTaskItem.daily_set_id
        ).filter(
            DailyTaskSet.id == ticket["set"], DailyTaskSet.user_id == user_id,
            DailyTaskSet.target_date == today, DailyTaskItem.id.in_(ids),
            DailyTaskItem.answered_at.isnot(None), DailyTaskItem.user_answer.isnot(None),
        ).with_entities(DailyTaskItem.id)
    else:
        found = BankIssue.query.filter(
            BankIssue.user_id == user_id, BankIssue.issued_date == today,
            BankIssue.task_id.in_(ids), BankIssue.answered_at.isnot(None),
            BankIssue.user_answer.isnot(None),
        ).with_entities(BankIssue.task_id)
    return {i for i, in found} == set(ids)


def _source(value):
    from services.olymp_solution_origin import source_link
    return source_link({'source': value})


def _review(task):
    from utils.math_text_fixer import wrap_bare_math

    status = solution_status(task)
    if status not in {"official", "official_found", "editorial"}:
        return None
    solution = (task.get("solution") or "").strip()
    answer = (task.get("answer") or "").strip()
    if solution.startswith("Ответ:"):
        body = solution.removeprefix("Ответ:").lstrip()
        prefix = answer.rstrip(".")
        if not prefix or not body.startswith(prefix + "."):
            return None
        solution = body[len(prefix) + 1:].strip()
    if not solution or solution.startswith("Решение в источнике") or solution.rstrip(".") == answer.rstrip("."):
        return None
    figures = []
    for file in task.get("fig_solution") or ():
        url = _figure_url(file)
        if not url:
            return None  # The proof may depend on every diagram.
        figures.append(url)
    return {
        "origin": "Редакционный разбор" if status == "editorial" else "Разбор из каталога",
        "source": _source(task.get("source_url") or task.get("source") or ""),
        "solution": wrap_bare_math(solution),
        "answer": wrap_bare_math(answer),
        "figures": figures,
    }


def _saved_card(user_id):
    """Only reconstruct a retired exercise already recorded for this student today."""
    from services.daily_olympiad import _today_set_context

    stamp = _today_set_context(user_id)
    match = issued_card(stamp)
    if not match:
        return None
    task, meta = match
    focus = dict(slug=stamp["olympiad_slug"], grade=stamp["grade"],
                 profile_version=stamp.get("profile_version"))
    return focus, task, meta


def saved_exercise(user_id, dashboard):
    """Render a saved choice without offering this goal for a new assignment."""
    from services.theme_registry import theme_title

    saved = _saved_card(user_id)
    if not saved:
        return None
    context, task, meta = saved
    if dashboard.get("class_level") is not None and str(dashboard["class_level"]) != task["grade"]:
        return None
    example = dict(
        title=theme_title(meta["theme_id"]), hint=meta["method"],
        text=task["text"], image=None, code="archive-" + task["uid"], number=task["num"],
        label=f'{task["year"]} · {task["round"]}', individual=True,
        saved_name=task["olymp"], saved_grade=task["grade"],
        adapted_statement=task.get("adapted_statement", False),
    )
    if task.get("variant"):
        example["label"] += f' · вариант {task["variant"]}'
    if task.get("source_sample"):
        example["label"] += " · пример задания"
    if task.get("source_note") and task.get("source_url", "").startswith("https://mathus.ru/"):
        example["label"] += " · сборник MathUs"
    return example, _sign_for_context(user_id, dashboard, example, context)


def _completed_exercise(user_id, token):
    """Resolve the same exercise for this user, date and goal. Read-only."""
    from daily_tasks.services import today_in_user_tz

    if not token or len(token) > 4096:
        return None
    try:
        ticket = _signer().loads(token)
    except BadData:
        return None
    today = today_in_user_tz()
    if ticket["user"] != user_id or ticket["day"] != today.isoformat():
        return None
    if is_retired_olympiad(ticket["focus"][0]):
        saved = _saved_card(user_id)
        if not saved:
            return None
        focus, task, _ = saved
        if (ticket["focus"] != _context_key(focus)
                or ticket["code"] != "archive-" + task["uid"]
                or ticket["number"] != task["num"]
                or ticket["statement"] != _digest(task["text"])
                or not _answered(user_id, today, ticket)):
            return None
        return ticket, task
    context = daily_context(user_id)
    if not _eligible(context) or ticket["focus"] != _context_key(context):
        return None
    if not _answered(user_id, today, ticket):
        return None
    code, number = _current_archive_id(context, (ticket["code"], ticket["number"]))
    for option in practice_variants(context["slug"], context["grade"], include_individual=True):
        if option["code"] == code:
            for task in option["variant"]["tasks"]:
                if (task["num"] == number
                        and str(task["grade"]) == str(context["grade"])
                        and _digest(task["text"]) == ticket["statement"]):
                    return ticket, task
    return None


def exercise_review(user_id, token):
    completed = _completed_exercise(user_id, token)
    return _review(completed[1]) if completed else None


def exercise_props(user_id, token):
    """Only verified metadata. Do not retain ticket, statement or student work."""
    completed = _completed_exercise(user_id, token)
    if not completed:
        return None
    ticket, _ = completed
    return {
        "source": "set" if ticket["set"] is not None else "bank",
        "task_ids": ticket["items"], "issued_date": ticket["day"],
        "slug": ticket["focus"][0], "grade": ticket["focus"][1],
        "code": ticket["code"], "number": ticket["number"],
    }
