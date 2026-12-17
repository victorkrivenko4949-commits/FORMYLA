# -*- coding: utf-8 -*-
"""
Blueprint: Подготовка к олимпиадам (olympiad_prep)

Endpoints:
  GET /olympiad-prep              — редирект на календарь (каталог упразднён)
  GET /olympiad-prep/calendar     — календарь олимпиад (точные даты, регистрация, инструкции)
  GET /olympiad-prep/<slug>       — страница конкретной олимпиады
"""

from datetime import date

from flask import Blueprint, render_template, abort, redirect, url_for
from flask_login import current_user

from models import OlympiadPrep
from services.security import get_csrf_token
from olympiad_calendar_data import build_calendar, SEASON

olympiad_prep_bp = Blueprint(
    'olympiad_prep',
    __name__,
    template_folder='../templates',
)


@olympiad_prep_bp.route('/olympiad-prep')
def index():
    """Страница-каталог упразднена: отправляем в календарь олимпиад."""
    return redirect(url_for('olympiad_prep.calendar'), code=302)


@olympiad_prep_bp.route('/olympiad-prep/calendar')
def calendar():
    """Календарь олимпиад России — точные даты, статус регистрации, инструкции.

    Статические данные сезона (olympiad_calendar_data.OLYMPIADS) объединяются
    с записями OlympiadPrep из БД (цвет, slug, ссылка на страницу олимпиады).
    Если БД недоступна, календарь всё равно рендерится из статических данных.
    """
    try:
        olympiads = (
            OlympiadPrep.query
            .filter_by(is_active=True)
            .order_by(OlympiadPrep.sort_order)
            .all()
        )
    except Exception:
        olympiads = []

    cards, summary, today = build_calendar(olympiads, date.today())
    return render_template(
        'olympiad_prep/calendar.html',
        cards=cards,
        summary=summary,
        today=today,
        season=SEASON,
        olympiads=olympiads,
    )


@olympiad_prep_bp.route('/olympiad-prep/<slug>')
def detail(slug):
    """Страница олимпиады и выбор цели для ежедневных тренировок."""
    olympiad = OlympiadPrep.query.filter_by(slug=slug, is_active=True).first()
    if not olympiad:
        abort(404)

    focus_grade = None
    if current_user.is_authenticated and current_user.role == 'student':
        from services.daily_olympiad import focus_choices, user_cycle_grade
        grade = user_cycle_grade(current_user.id)
        if any(o['slug'] == slug for o in focus_choices(grade, current_user.id)):
            focus_grade = grade
    return render_template(
        'olympiad_prep/detail.html',
        olympiad=olympiad,
        user_plan=None, focus_grade=focus_grade,
        focus_csrf=get_csrf_token() if focus_grade else None,
    )
