"""Task-level help observations. No text from the browser is stored."""
from datetime import datetime
import hashlib
import json
import logging

from sqlalchemy import inspect, text

from services.daily_bank_keys import reviewed_pilot_skills, statement_key


TASK_EVENTS = ("daily_hint_open_v1", "daily_solution_open_v1")
ARCHIVE_EVENTS = ("daily_example_shown_v1", "daily_example_open_v1", "daily_example_review_v1")

# First steps, never answers. Match only a reviewed statement, never a keyword.
_FIRST_STEP = {
    "digit_factor_budget": "Разложи произведение цифр на простые множители. Как меняется их число при добавлении цифры?",
    "divisibility_chains": "Раздели каждое число на двойку столько раз, сколько возможно. Сравни числа с одинаковой нечётной частью.",
    "fixed_product_min_sum": "Сравни среднее арифметическое положительных чисел с их средним геометрическим.",
    "fixed_sum_max_product": "Какие две величины дают постоянную сумму? Запиши квадрат их разности.",
    "fixed_sum_min_squares": "Попробуй сложить квадрат суммы и квадрат разности двух величин.",
    "fixed_sum_triple_product": "Какая связь между средним арифметическим трёх положительных чисел и их произведением?",
    "inscribed_triangle_area": "Выбери сторону за основание. От чего зависит самая большая высота к ней?",
    "integer_partition_product": "Попробуй заменить одно большое слагаемое двумя меньшими. Сравни произведения до и после замены.",
    "integer_rectangle_pairs": "Запиши площадь и периметр через длины сторон. Как ограничивает выбор то, что длины целые?",
    "integer_triangle_bound": "Запиши неравенство треугольника для наибольшей стороны. Какие целые длины возможны?",
    "linear_constraint_min_norm": "Попробуй применить неравенство Коши к паре переменных и паре их коэффициентов.",
    "minimum_distinct_sum": "С какой наименьшей суммы можно собрать нужное число разных натуральных слагаемых?",
    "minimum_largest_factor": "Обозначь наибольший множитель буквой. Как оценить через него всё произведение?",
    "pair_distance_coefficients": "Упорядочь числа. Сколько раз каждое из них входит в сумму с плюсом и с минусом?",
    "paired_ratios": "Собери парами дроби, которые взаимно обратны.",
    "pigeonhole_pairs": "Разбей числа на пары соседних. Какой общий делитель возможен у соседей?",
    "push_to_boundary": "Перенеси часть меньшего числа к большему. Как изменится сумма их квадратов?",
    "quadratic_root_boundary": "Запиши дискриминант как выражение от параметра. Какого знака он может быть?",
    "quadratic_sign_intervals": "Отметь корни квадратного трёхчлена на прямой и определи знак между ними.",
    "quadratic_vertex": "Попробуй выделить полный квадрат. Проверь ограничения на переменную.",
    "rational_sign_intervals": "Отметь нули числителя и знаменателя на прямой. Какие точки надо исключить?",
    "reciprocal_pair": "Какие два положительных слагаемых дают постоянное произведение?",
    "reflected_path": "Отрази одну из точек относительно прямой. Как изменится длина пути?",
    "right_triangle_area": "Выдели прямоугольный треугольник и примени теорему Пифагора. Что при этом остаётся постоянным?",
    "root_sum_bound": "Введи отдельные переменные для корней. Что известно о сумме квадратов новых переменных?",
    "sum_budget": "Найди общую сумму по среднему. Что останется на последнее число после выбора остальных?",
    "sum_square_product": "Выдели две величины и раскрой квадрат их разности. Как он связан с их произведением?",
    "triple_sums": "Разбей последовательность на непересекающиеся тройки. Что известно о среднем их сумм?",
    "weighted_reciprocals": "Представь коэффициенты при обратных величинах в виде квадратов. Как теперь применить неравенство Коши?",
}


def practice_hint(statement, hints=None):
    if isinstance(hints, str):
        try:
            hints = json.loads(hints)
        except ValueError:
            hints = []
    if isinstance(hints, list) and hints and isinstance(hints[0], str) and hints[0].strip():
        return hints[0].strip()
    key = hashlib.sha256(statement_key(statement).encode()).hexdigest()
    info = reviewed_pilot_skills().get(key, {})
    return _FIRST_STEP.get(info.get("family"))


def task_props(user_id, event, source, task_id):
    """Resolve the same two independent ID spaces as the daily dashboard."""
    from daily_tasks.models import DailyTaskItem, DailyTaskSet
    from models import BankIssue, DailyTaskBank
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    if event not in TASK_EVENTS or type(task_id) is not int or not 1 <= task_id <= 2147483647:
        return None
    if source == "set":
        row = (DailyTaskItem.query.join(DailyTaskSet, DailyTaskItem.daily_set_id == DailyTaskSet.id)
               .filter(DailyTaskSet.user_id == user_id, DailyTaskItem.id == task_id)
               .with_entities(DailyTaskItem, DailyTaskSet.target_date).first())
        if row is None:
            return None
        answer, issued = row
        statement, hints = answer.task_text, answer.hints
    elif source == "bank":
        row = (BankIssue.query.join(DailyTaskBank, BankIssue.task_id == DailyTaskBank.id)
               .filter(BankIssue.user_id == user_id, BankIssue.task_id == task_id)
               .with_entities(BankIssue, DailyTaskBank).first())
        if row is None:
            return None
        answer, bank = row
        if any((v or "").startswith(PROBNIK_BANK_PREFIX) for v in (answer.subtopic, bank.subtopic)):
            return None
        issued, statement, hints = answer.issued_date, bank.statement, None
    else:
        return None
    if event == "daily_hint_open_v1":
        if answer.answered_at is not None or not practice_hint(statement, hints):
            return None
    elif answer.answered_at is None or answer.user_answer is None:
        return None
    return {"source": source, "task_id": task_id, "issued_date": issued.isoformat()}


def help_history(user_id, start, end):
    """Earliest observed opening per task in [start, end), naive UTC.

    Missing events do not prove that the learner worked without assistance.
    Bank IDs are DailyTaskBank.id, unique per user in bank_issues.
    """
    from models import db
    from services.funnel import ENABLED

    if not ENABLED:
        return None
    try:
        if not inspect(db.session.connection()).has_table("funnel_events"):
            return None
        rows = db.session.execute(text(
            "SELECT props, created_at FROM funnel_events "
            "WHERE user_id=:uid AND event IN (:hint,:review) "
            "AND created_at >= :start AND created_at < :end ORDER BY created_at"
        ), dict(uid=user_id, hint=TASK_EVENTS[0], review=TASK_EVENTS[1], start=start, end=end))
        earliest = {}
        for props, stamp in rows:
            try:
                if isinstance(props, str):
                    props = json.loads(props)
                source, task_id = props["source"], props["task_id"]
                if source in ("set", "bank") and type(task_id) is int and task_id > 0:
                    at = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(stamp)
                    earliest.setdefault((source, task_id), at)
            except (TypeError, KeyError, ValueError):
                continue
        return earliest
    except Exception:
        logging.getLogger(__name__).exception("Could not read daily help events")
        return None
