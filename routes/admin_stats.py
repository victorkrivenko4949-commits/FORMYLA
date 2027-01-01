# -*- coding: utf-8 -*-
"""ADMIN_STATS_V1 (18.10.2026) — единая панель статистики /admin/stats с левым меню.

Реестр SECTIONS описывает все разделы. kind:
  view  — строится здесь (overview/funnel/sources/env_flags) или в
          routes/admin_stats_sections.py (блоки: карточки/таблицы/заметки);
  embed — существующая страница встраивается как есть (iframe);
  stub  — заглушка (на случай, если раздел временно отключён).
Данные — funnel_events (services/funnel.py), site_time_sections (services/site_stats.py),
users, subscriptions, usage_daily, streak_records, geo_drawing_history.

Откат: ADMIN_STATS_ENABLED=0. Доступ — User.can_support_stats
(админ или сотрудник поддержки); FULL_ADMIN_ONLY — только User.is_admin.
Не правит app.py: подключается через routes/__init__.py.
"""
from __future__ import annotations

import csv
import io
import logging
import os
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, redirect, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import text

logger = logging.getLogger(__name__)

admin_stats_bp = Blueprint('admin_stats', __name__, url_prefix='/admin/stats')

ENABLED = os.environ.get('ADMIN_STATS_ENABLED', '1') != '0'

FUNNEL_STEPS = (
    ('visit', 'Посетители'),
    ('signup', 'Регистрации'),
    ('intake_done', 'Прошли анкету'),
    ('first_task_solved', 'Решили первую задачу'),
    ('payment_success', 'Оплатили'),
)

SOURCE_TITLES = {
    'tg': 'Telegram', 'teacher': 'Ссылки учителей', 'parent': 'Ссылки родителей', 'referral': 'Приглашения по ссылке',
    'organic': 'Поиск (Яндекс, Google)', 'social': 'Соцсети', 'direct_visit': 'Сами набрали адрес / закладка',
    'yandex_direct': 'Яндекс Директ',
    'internal': 'Внутренние переходы', None: 'Неизвестно', '': 'Неизвестно',
}

ENV_FLAGS = ('PAYWALL_ENABLED', 'PAYWALL_START_DATE', 'PAYWALL_PREFIXES', 'PAYWALL_AB',
             'METHOD_WEEK_ALLOWED_USERS', 'FREE_TASKS_PER_DAY', 'FREE_AI_PER_DAY', 'TRIAL_DAYS',
             'FUNNEL_ENABLED', 'ADMIN_STATS_ENABLED', 'ADMIN_STATS_REDIRECTS', 'YANDEX_METRIKA_ID',
             'PLAUSIBLE_DOMAIN', 'ADMIN_BASE_AUTOREG', 'PWA_AUTOREG', 'PWA_ALLOWED_USERS', 'PWA_PLATFORMS',
             'PWA_STATS_EXCLUDE_USERS', 'SURVEYS_AUTOREG')

# slug, title, group, kind (view|embed|stub), target (url для embed), ready, since, note
SECTIONS = [
    # Главное
    dict(slug='overview', title='Сводка', group='Главное', kind='view', ready=True),
    dict(slug='first_lesson', title='Первое занятие', group='Главное', kind='view', ready=True),
    dict(slug='users', title='Пользователи', group='Главное', kind='view', ready=True,
         note='Онлайн, активность, все люди, учёба, отзывы — по вкладкам.'),
    dict(slug='subscriptions', title='Подписки', group='Главное', kind='view', ready=True,
         note='У кого какая подписка, до какого числа и сколько заплатил.'),
    dict(slug='pwa', title='Приложение', group='Главное', kind='view', ready=True,
         note='Сколько людей поставили сайт как приложение и на каких устройствах. Основная платформа — Android.'),
    dict(slug='person', title='Путь человека', group='Главное', kind='view', ready=True,
         note='Всё об одном человеке: откуда пришёл, как входит, что делал и почему, скорее всего, ушёл.'),
    # Где теряем людей
    dict(slug='intake', title='Анкета по вопросам', group='Где теряем людей', kind='view', ready=True),
    dict(slug='journey', title='Путь после регистрации', group='Где теряем людей', kind='view', ready=True,
         note='Сколько новых людей дошли до анкеты, первой задачи, возврата и оплаты — и кто где остановился.'),
    dict(slug='lost_users', title='Ушли и не вернулись', group='Где теряем людей', kind='view', ready=True,
         note='Кого нет 3, 7 или 14 дней, где их видели последний раз и почему, скорее всего, ушли.'),
    dict(slug='exit_pages', title='На каких страницах уходят', group='Где теряем людей', kind='view', ready=True,
         note='После каких страниц люди закрывают сайт и на каком вопросе бросают анкету.'),
    dict(slug='paywall', title='Путь к оплате', group='Где теряем людей', kind='view', ready=True,
         note='Лимит → тарифы → оформление → оплата: сколько людей на каждом шаге и кто бросил оплату.'),
    dict(slug='returns', title='Возвращаются ли', group='Где теряем людей', kind='view', ready=True),
    # Люди и опросы
    dict(slug='surveys', title='Опросы и оценки', group='Люди и опросы', kind='view', ready=True),
    dict(slug='survey_behavior', title='Опросы и поведение', group='Люди и опросы', kind='view', ready=True,
         note='Что делали люди после ответа в опросе: вернулись, решали задачи, оплатили.'),
    dict(slug='support', title='Поддержка', group='Люди и опросы', kind='embed', target='/admin/support', ready=True),
    dict(slug='teachers_parents', title='Учителя и родители', group='Люди и опросы', kind='view', ready=True,
         note='Сколько учителей и родителей и сколько людей пришло по их ссылкам.'),
    dict(slug='referrals', title='Приглашения друзей', group='Люди и опросы', kind='view', ready=True,
         note='Кто кого привёл по своей ссылке и оплатили ли приглашённые.'),
    # Откуда приходят
    dict(slug='sources', title='Откуда приходят', group='Откуда приходят', kind='view', ready=True),
    dict(slug='users_period', title='Новые и активные за период', group='Откуда приходят', kind='view', ready=True),
    dict(slug='cohorts', title='По неделям регистрации', group='Откуда приходят', kind='view', ready=True,
         note='Люди, зарегистрированные в одну неделю: сколько прошли анкету, решили задачу и оплатили.'),
    dict(slug='funnel', title='События по дням', group='Откуда приходят', kind='view', ready=True),
    # Деньги
    dict(slug='payments', title='Платежи', group='Деньги', kind='view', ready=True,
         note='Все оплаты: суммы по тарифам и последние платежи.'),
    dict(slug='limits', title='Лимиты бесплатной версии', group='Деньги', kind='view', ready=True,
         note='Сколько людей упираются в лимит бесплатной версии.'),
    dict(slug='trial', title='Пробный период', group='Деньги', kind='view', ready=True,
         note='Сколько пробных периодов выдано, сколько скоро закончится и сколько людей потом оплатили.'),
    dict(slug='founders', title='Основатели', group='Деньги', kind='view', ready=True,
         note='Предложение для основателей: клики, годовые оплаты, дни до конца акции.'),
    # Продукт
    dict(slug='daily_tasks', title='Задачи дня', group='Продукт', kind='view', ready=True),
    dict(slug='daily_generation', title='Генерация задач дня', group='Продукт', kind='embed', target='/admin/daily_tasks/dashboard', ready=True),
    dict(slug='daily_pool', title='Запас задач дня', group='Продукт', kind='embed', target='/admin/daily_pool', ready=True),
    dict(slug='sections', title='Время по разделам сайта', group='Продукт', kind='embed', target='/admin/users/sections', ready=True),
    dict(slug='streaks', title='Серии дней подряд', group='Продукт', kind='view', ready=True,
         note='Сколько дней подряд люди занимаются.'),
    dict(slug='ai_usage', title='ИИ-разборы и расходы', group='Продукт', kind='view', ready=True,
         note='Сколько разборов делает ИИ, сколько это стоит и кто пользуется больше всех.'),
    dict(slug='curator', title='Куратор и план', group='Продукт', kind='view', ready=True),
    dict(slug='drawings_method_week', title='Чертежи и метод недели', group='Продукт', kind='view', ready=True,
         note='Сколько чертежей строят по дням и где людям показывалась оплата.'),
    # Система
    dict(slug='env_flags', title='Настройки сервера', group='Система', kind='view', ready=True),
]
GROUP_ORDER = ('Главное', 'Где теряем людей', 'Люди и опросы', 'Откуда приходят', 'Деньги', 'Продукт', 'Система')
_BY_SLUG = {s['slug']: s for s in SECTIONS}
# Управление и настройки сервера — только полному админу, не сотруднику поддержки.
FULL_ADMIN_ONLY = frozenset({'daily_tasks', 'daily_generation', 'daily_pool', 'env_flags'})

# старые адреса → новые разделы. Включено по умолчанию (05.11.2026); старая страница — по ?embed=1.
# Выключить: ADMIN_STATS_REDIRECTS=0.
LEGACY_REDIRECTS = {
    '/admin/users': 'users',
    '/admin/users/last_seen': 'users',
    '/admin/users/sections': 'sections',
    '/admin/users/returns': 'returns',
    '/admin/users/surveys': 'surveys',
}


# ──────────────────────────── helpers ────────────────────────────
def _db():
    from models import db
    return db


def _is_admin() -> bool:
    """Панель статистики: админ или сотрудник поддержки."""
    try:
        return (getattr(current_user, 'is_admin', False) is True
                or getattr(current_user, 'can_support_stats', False) is True)
    except Exception:
        return False


def _guard():
    if not current_user.is_authenticated or not _is_admin():
        abort(403)


def msk_today() -> date:
    return (datetime.utcnow() + timedelta(hours=3)).date()


def period_from_request():
    """(date_from, date_to, label) в МСК. ?p=today|7|30|custom&from=&to=."""
    p = (request.args.get('p') or '7').strip()
    today = msk_today()
    if (request.view_args or {}).get('slug') == 'intake':
        monday = today - timedelta(days=today.weekday())
        if 'p' not in request.args or p == 'week':
            return monday, today, 'week'
        if p == 'last_week':
            return monday - timedelta(days=7), monday - timedelta(days=1), 'last_week'
    if p == 'today':
        return today, today, 'today'
    if p == '30':
        return today - timedelta(days=29), today, '30'
    if p == 'custom':
        try:
            d_from = date.fromisoformat(request.args.get('from') or '')
            d_to = date.fromisoformat(request.args.get('to') or '')
            if d_from <= d_to and (d_to - d_from).days <= 400:
                return d_from, d_to, 'custom'
        except Exception:
            pass
    return today - timedelta(days=6), today, '7'


def _utc_bounds(d_from: date, d_to: date):
    """funnel_events.created_at хранится в UTC → границы периода МСК сдвигаем на -3 ч."""
    start = datetime.combine(d_from, datetime.min.time()) - timedelta(hours=3)
    end = datetime.combine(d_to + timedelta(days=1), datetime.min.time()) - timedelta(hours=3)
    return start, end


def _day_expr(column='created_at') -> str:
    # SQL timestamps are naive UTC. Avoid SQLite rounding xx:59:59.999999
    # to the next day. Callers use only fixed column names.
    if _db().engine.dialect.name == 'postgresql':
        return f"DATE({column} + INTERVAL '3 hours')"
    return f"DATE(substr({column}, 1, 19), '+3 hours')"


def _q(sql: str, **params):
    try:
        return _db().session.execute(text(sql), params).fetchall()
    except Exception as e:
        _db().session.rollback()
        logger.warning('admin_stats query failed: %r', e)
        return []


def csv_response(rows, header, filename: str) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=';')
    w.writerow(header)
    for r in rows:
        w.writerow(list(r))
    data = '\ufeff' + buf.getvalue()
    return Response(data, mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'})


def _visible_sections():
    if getattr(current_user, 'is_admin', False) is True:
        return SECTIONS
    return [s for s in SECTIONS if s['slug'] not in FULL_ADMIN_ONLY]


def _nav():
    groups = []
    visible = _visible_sections()
    for g in GROUP_ORDER:
        items = [s for s in visible if s['group'] == g]
        if items:
            groups.append((g, items))
    return groups


def _render(section, template, **ctx):
    d_from, d_to, label = period_from_request()
    return render_template(template, nav=_nav(), section=section, sections=_visible_sections(),
                           d_from=d_from, d_to=d_to, period=label, **ctx)


# ──────────────────────────── data ────────────────────────────
def premium_users() -> dict:
    """Люди с Premium-доступом прямо сейчас (как services.pilot.has_premium_access):
    пилотные аккаунты + активные подписки на тарифы «Работяга»/«Спокойный».
    Fail-open: нет таблиц/колонок → нули.
    """
    from services import pilot as pilot_cfg
    now_iso = datetime.utcnow().isoformat()
    enabled = bool(getattr(pilot_cfg, 'PILOT_ENABLED', False))
    pilot_ids = [int(i) for i in getattr(pilot_cfg, 'PILOT_USER_IDS', ())] if enabled else []
    pilot_emails = [str(e).strip().lower() for e in getattr(pilot_cfg, 'PILOT_EMAILS', ())
                   if str(e).strip()] if enabled else []
    ids_in = ','.join(str(i) for i in pilot_ids) or '-1'
    emails_in = ','.join("'%s'" % e.replace("'", "''") for e in pilot_emails) or "''"

    def _rows(with_email: bool):
        email_cond = f" OR lower(COALESCE(email, '')) IN ({emails_in})" if with_email else ''
        return _q(f"""
            SELECT
              (SELECT COUNT(*) FROM users WHERE id IN ({ids_in}){email_cond}) AS pilots,
              (SELECT COUNT(DISTINCT user_id) FROM subscriptions
                 WHERE status = 'active' AND (expires_at IS NULL OR expires_at > :now)
                   AND plan IN ('premium_intense', 'premium_calm', 'premium_light')) AS subscribed,
              (SELECT COUNT(*) FROM (
                 SELECT id AS uid FROM users WHERE id IN ({ids_in}){email_cond}
                 UNION
                 SELECT user_id FROM subscriptions
                  WHERE status = 'active' AND (expires_at IS NULL OR expires_at > :now)
                    AND plan IN ('premium_intense', 'premium_calm', 'premium_light'))) AS total
        """, now=now_iso)

    rows = _rows(True) or _rows(False)   # нет колонки email → считаем только по id
    try:
        pilots, subscribed, total = (int(v or 0) for v in rows[0])
    except Exception:
        pilots = subscribed = total = 0
    return {'total': total, 'pilots': pilots, 'subscribed': subscribed}


def app_users() -> int | None:
    """Сколько людей когда-либо ставили приложение (PWA), без тестовых. None — таблицы ещё нет."""
    from routes.admin_stats_sections import _has_table
    if not _has_table('pwa_installs'):
        return None
    rows = _q("SELECT COUNT(DISTINCT user_id) FROM pwa_installs WHERE is_test = :f AND user_id IS NOT NULL", f=False)
    return int(rows[0][0] or 0) if rows else None


# Идентификаторы аккаунтов и браузеров могут совпадать по значению.
# Для анонимного визита и показа лимита считаем браузер. Переходы только по user_id.
_AUDIENCE = """COUNT(DISTINCT CASE
    WHEN user_id IS NOT NULL THEN 'u:' || CAST(user_id AS TEXT)
    WHEN event IN ('visit', 'limit_hit', 'limit_shown') THEN 'a:' || NULLIF(anon_id, '')
    END)"""
_PAYERS = """COUNT(DISTINCT COALESCE('u:' || CAST(user_id AS TEXT),
                                      'p:' || NULLIF(payment_id, '')))"""


def funnel_counts(d_from: date, d_to: date) -> dict:
    """Отдельный охват каждого действия за весь период."""
    start, end = _utc_bounds(d_from, d_to)
    rows = _q(f"""
        SELECT CASE WHEN event = 'limit_shown' THEN 'limit_hit' ELSE event END AS ev,
               {_AUDIENCE} AS n
        FROM funnel_events WHERE created_at >= :s AND created_at < :e
        GROUP BY 1
    """, s=start, e=end)
    counts = {str(r[0]): int(r[1] or 0) for r in rows}
    from services.payment_stats import payment_query
    counts['payment_success'] = int(payment_query(
        _PAYERS, 'paid_at >= :s AND paid_at < :e', s=start, e=end)[0][0])
    return counts


def funnel_by_day(d_from: date, d_to: date):
    """Тот же охват в границах каждого московского дня."""
    start, end = _utc_bounds(d_from, d_to)
    rows = _q(f"""
        SELECT {_day_expr()} AS day,
               CASE WHEN event = 'limit_shown' THEN 'limit_hit' ELSE event END AS ev,
               {_AUDIENCE} AS n
        FROM funnel_events WHERE created_at >= :s AND created_at < :e
          AND event <> 'payment_success'
        GROUP BY 1, 2
    """, s=start, e=end)
    out = {}
    for day, ev, n in rows:
        out.setdefault(str(day), {})[str(ev)] = int(n or 0)
    from services.payment_stats import payment_query
    for day, n in payment_query(f"{_day_expr('paid_at')}, {_PAYERS}",
                               'paid_at >= :s AND paid_at < :e',
                               'GROUP BY 1', s=start, e=end):
        out.setdefault(str(day), {})['payment_success'] = int(n)
    return dict(sorted(out.items(), reverse=True))


def _funnel_time(column):
    # В SQLite один момент может храниться как hh:mm:ss и hh:mm:ss.000000.
    if _db().engine.dialect.name == 'sqlite':
        return f"substr({column}, 1, 19) || '.' || substr(substr({column}, 21) || '000000', 1, 6)"
    return column


def funnel_transitions(d_from: date, d_to: date):
    """Один и тот же аккаунт проходит все предыдущие этапы по порядку."""
    from services.payment_stats import ledger_sql
    start, end = _utc_bounds(d_from, d_to)
    # При равном времени событий используем порядок записи. У платежа
    # свой источник без общего id, поэтому нужен строго более поздний момент.
    rows = _q(f"""
        WITH steps AS (
            SELECT id, user_id, event, {_funnel_time('created_at')} AS ts
            FROM funnel_events WHERE user_id IS NOT NULL
              AND event IN ('signup', 'intake_done', 'first_task_solved')
              AND created_at >= :s AND created_at < :e
        ), payers AS (
            SELECT user_id, MAX({_funnel_time('paid_at')}) AS last_paid
            FROM ({ledger_sql()}) AS ledger
            WHERE user_id IS NOT NULL AND paid_at >= :s AND paid_at < :e
            GROUP BY user_id
        )
        SELECT COUNT(DISTINCT r.user_id), COUNT(DISTINCT i.user_id),
               COUNT(DISTINCT t.user_id), COUNT(DISTINCT p.user_id)
        FROM steps r
        LEFT JOIN steps i ON i.user_id = r.user_id AND i.event = 'intake_done'
          AND (i.ts > r.ts OR (i.ts = r.ts AND i.id > r.id))
        LEFT JOIN steps t ON t.user_id = i.user_id AND t.event = 'first_task_solved'
          AND (t.ts > i.ts OR (t.ts = i.ts AND t.id > i.id))
        LEFT JOIN payers p ON p.user_id = t.user_id AND p.last_paid > t.ts
        WHERE r.event = 'signup'
    """, s=start, e=end)
    if not rows:
        return None
    path = []
    previous = None
    for (event, title), reached in zip(FUNNEL_STEPS[1:], rows[0]):
        path.append(dict(event=event, title=title, reached=reached,
                         eligible=previous, pct=_pct(reached, previous)))
        previous = reached
    return path


def revenue(d_from: date, d_to: date) -> float:
    start, end = _utc_bounds(d_from, d_to)
    from services.payment_stats import payment_query
    return float(payment_query('COALESCE(SUM(amount_rub), 0)',
                               'paid_at >= :s AND paid_at < :e', s=start, e=end)[0][0])


def dau(d: date) -> int:
    from routes.admin_stats_sections import _has_table
    if not _has_table('pwa_installs'):
        return None
    rows = _q("SELECT COUNT(DISTINCT user_id) FROM site_time_sections WHERE section = 'general' AND day = :d", d=d)
    try:
        return int(rows[0][0] or 0) if rows else 0
    except Exception:
        return 0


def sources_table(d_from: date, d_to: date):
    """По источнику первого визита: визиты, регистрации, анкеты, первые задачи, оплаты."""
    start, end = _utc_bounds(d_from, d_to)
    visits = {str(r[0] or ''): int(r[1] or 0) for r in _q("""
        SELECT COALESCE(source, ''), COUNT(DISTINCT COALESCE(anon_id, CAST(id AS TEXT)))
        FROM funnel_events WHERE event = 'visit' AND created_at >= :s AND created_at < :e GROUP BY 1
    """, s=start, e=end)}
    by_user = _q("""
        SELECT COALESCE(u.acq_source, fe.source, ''), fe.event, COUNT(DISTINCT fe.user_id)
        FROM funnel_events fe LEFT JOIN users u ON u.id = fe.user_id
        WHERE fe.user_id IS NOT NULL AND fe.event IN ('signup','intake_done','first_task_solved','payment_success')
          AND fe.created_at >= :s AND fe.created_at < :e
        GROUP BY 1, 2
    """, s=start, e=end)
    from services.payment_stats import payment_query
    from routes.admin_stats_sections import _has_column
    source_expr = ("(SELECT u.acq_source FROM users u WHERE u.id = payments.user_id)"
                   if _has_column('users', 'acq_source') else 'NULL')
    paid = {str(src or ''): int(n) for src, n in payment_query(
        f"COALESCE({source_expr}, ''), COUNT(DISTINCT user_id)",
        'paid_at >= :s AND paid_at < :e', 'GROUP BY 1', s=start, e=end)}
    table = {}
    for src in set(list(visits.keys()) + [str(r[0] or '') for r in by_user] + list(paid)):
        table[src] = {'visit': visits.get(src, 0), 'signup': 0, 'intake_done': 0,
                      'first_task_solved': 0, 'payment_success': 0}
    for src, ev, n in by_user:
        table[str(src or '')][str(ev)] = int(n or 0)
    for src, values in table.items():
        values['payment_success'] = paid.get(src, 0)
    rows = []
    for src, d in table.items():
        rows.append({'source': src, 'title': SOURCE_TITLES.get(src, src or 'Не определён'), **d,
                     'cr_signup': _pct(d['signup'], d['visit']),
                     'cr_pay': _pct(d['payment_success'], d['signup'])})
    rows.sort(key=lambda r: (r['payment_success'], r['signup'], r['visit']), reverse=True)
    return rows


def _pct(a, b):
    return round(100.0 * a / b, 1) if b else None


# ──────────────────────────── routes ────────────────────────────
@admin_stats_bp.route('/')
@login_required
def index():
    _guard()
    return redirect('/admin/stats/overview')


@admin_stats_bp.route('/<slug>')
@login_required
def section(slug):
    _guard()
    s = _BY_SLUG.get(slug)
    if not s:
        abort(404)
    if slug in FULL_ADMIN_ONLY and getattr(current_user, 'is_admin', False) is not True:
        abort(403)
    if s['kind'] == 'embed':
        return _render(s, 'admin/stats_embed.html', target=s['target'])
    if s['kind'] == 'stub' or not s.get('ready'):
        return _render(s, 'admin/stats_stub.html')
    fn = globals().get(f'view_{slug}')
    if fn is not None:
        return fn(s)
    # блочные разделы из routes/admin_stats_sections.py
    try:
        from routes import admin_stats_sections as sec
        from routes import admin_stats_journey as jr
        from routes import admin_stats_native as nat
        from routes import admin_stats_person as per
        from routes import admin_stats_users as usr
        from routes import admin_stats_app as app_sec
        builder = (usr.VIEWS.get(slug) or sec.VIEWS.get(slug) or jr.VIEWS.get(slug) or nat.VIEWS.get(slug)
                   or per.VIEWS.get(slug) or app_sec.VIEWS.get(slug))
    except Exception as e:  # noqa: BLE001
        logger.warning('admin_stats_sections import failed: %r', e)
        builder = None
    if builder is None:
        return _render(s, 'admin/stats_stub.html')
    d_from, d_to, _ = period_from_request()
    try:
        blocks = builder(d_from, d_to)
    except Exception as e:  # noqa: BLE001
        logger.exception('admin_stats section %s failed', slug)
        blocks = [{'type': 'note', 'text': f'Раздел временно недоступен: {e!r}'}]
    if isinstance(blocks, Response):   # builder отдал CSV
        return blocks
    return _render(s, 'admin/stats_blocks.html', blocks=blocks)


def _spark(values, w=100, h=26):
    """Точки SVG-polyline для мини-графика; None, если рисовать нечего."""
    if len(values) < 2 or not any(values):
        return None
    top = max(values)
    step = w / (len(values) - 1)
    return ' '.join(f'{i * step:.1f},{h - 2 - (v / top) * (h - 4):.1f}' for i, v in enumerate(values))


def _series(days_map, d_from, d_to, event):
    out, d = [], d_from
    while d <= d_to:
        out.append(int((days_map.get(str(d)) or {}).get(event, 0)))
        d += timedelta(days=1)
    return out


def _delta(cur, prev):
    """Изменение к прошлому периоду: (текст, класс) или None, если сравнивать не с чем."""
    if not prev:
        return None
    pct = round(100.0 * (cur - prev) / prev)
    return (f'{pct:+d}%', 'up' if pct > 0 else ('down' if pct < 0 else 'flat'))


def _daily_answer_week(day):
    """Count people who tried, people with final answers and people who solved.

    A first miss in the intro has its own timestamp and no final grade.
    """
    from sqlalchemy import inspect
    from services.probnik_daily import PROBNIK_BANK_PREFIX

    days = [day - timedelta(days=i) for i in range(7)]
    start, end = _utc_bounds(days[-1], day)
    stamp = _day_expr('answered_at')
    retries = """
            UNION ALL
            SELECT s.user_id, r.attempted_at, NULL
              FROM logic_retries r JOIN daily_task_items i ON i.id = r.item_id
              JOIN daily_task_sets s ON s.id = i.daily_set_id
             WHERE r.attempted_at >= :start AND r.attempted_at < :end
    """ if inspect(_db().session.connection()).has_table('logic_retries') else ''
    result = _db().session.execute(text(f"""
        SELECT {stamp} AS answer_day, COUNT(DISTINCT user_id),
               COUNT(DISTINCT CASE WHEN is_correct IS NOT NULL THEN user_id END),
               COUNT(DISTINCT CASE WHEN is_correct THEN user_id END),
               COUNT(is_correct),
               SUM(CASE WHEN is_correct THEN 1 ELSE 0 END)
        FROM (
            SELECT s.user_id, i.answered_at, i.is_correct
              FROM daily_task_items i JOIN daily_task_sets s ON s.id = i.daily_set_id
             WHERE i.answered_at >= :start AND i.answered_at < :end
               AND i.is_correct IS NOT NULL
            UNION ALL
            SELECT user_id, answered_at, is_correct FROM bank_issues
             WHERE answered_at >= :start AND answered_at < :end
               AND is_correct IS NOT NULL AND COALESCE(subtopic,'') NOT LIKE :paper
            {retries}
        ) AS answers GROUP BY 1
    """), dict(start=start, end=end, paper=PROBNIK_BANK_PREFIX + '%'))
    counts = {str(d): values for d, *values in result}
    rows = []
    for d in days:
        tried, people, solved, total, correct = counts.get(d.isoformat(), (0, 0, 0, 0, 0))
        rows.append(dict(day=d, tried=tried, people=people, solved=solved,
                         total=total, correct=correct,
                         wrong=total - correct,
                         percent=round(100 * correct / total, 1) if total else None))
    return rows


def view_daily_tasks(s):
    today = msk_today()
    try:
        day = date.fromisoformat(request.args.get('day', ''))
        if not date(2000, 1, 1) <= day <= today:
            day = today
    except ValueError:
        day = today
    try:
        rows = _daily_answer_week(day)
    except Exception as exc:
        _db().session.rollback()
        logger.warning('Daily answers unavailable (%s)', type(exc).__name__)
        rows = None
    response = Response(_render(
        s, 'admin/stats_daily_answers.html', rows=rows, day=day, today=today,
        previous=day - timedelta(days=1), following=day + timedelta(days=1),
    ))
    response.cache_control.no_store = True
    response.cache_control.private = True
    return response


def view_overview(s):
    d_from, d_to, _ = period_from_request()
    today = msk_today()
    yesterday = today - timedelta(days=1)
    y_counts = funnel_counts(yesterday, yesterday)
    p_counts = funnel_counts(d_from, d_to)
    span = (d_to - d_from).days + 1
    prev_to = d_from - timedelta(days=1)
    prev_from = prev_to - timedelta(days=span - 1)
    prev_counts = funnel_counts(prev_from, prev_to)
    by_day = funnel_by_day(d_from, d_to)
    cards = []
    for ev, title in FUNNEL_STEPS:
        cards.append({'key': ev, 'title': title, 'yesterday': y_counts.get(ev, 0), 'period': p_counts.get(ev, 0),
                      'prev': prev_counts.get(ev, 0), 'delta': _delta(p_counts.get(ev, 0), prev_counts.get(ev, 0)),
                      'spark': _spark(_series(by_day, d_from, d_to, ev)), 'link': '/admin/stats/funnel'})
    cards.insert(0, {'key': 'dau', 'title': 'Активные вчера', 'yesterday': dau(yesterday),
                     'period': None, 'link': '/admin/stats/users'})
    cards.append({'key': 'limit_hit', 'title': 'Упёрлись в лимит', 'yesterday': y_counts.get('limit_hit', 0),
                  'period': p_counts.get('limit_hit', 0), 'prev': prev_counts.get('limit_hit', 0),
                  'delta': _delta(p_counts.get('limit_hit', 0), prev_counts.get('limit_hit', 0)),
                  'spark': _spark(_series(by_day, d_from, d_to, 'limit_hit')), 'link': '/admin/stats/limits'})
    rev_y = revenue(yesterday, yesterday)
    rev_p = revenue(d_from, d_to)
    rev_prev = revenue(prev_from, prev_to)
    try:
        from services.admin_solved_today import solved_today
        solves = solved_today(*_utc_bounds(today, today), page=request.args.get('solvers', 1, type=int))
    except Exception as exc:
        _db().session.rollback()
        logger.warning('Today solve report unavailable (%s)', type(exc).__name__)
        solves = None
    response = Response(_render(
        s, 'admin/stats_overview.html', cards=cards, rev_y=rev_y, rev_p=rev_p, rev_prev=rev_prev,
        rev_delta=_delta(rev_p, rev_prev), prev_from=prev_from, prev_to=prev_to,
        yesterday=yesterday, today=today, premium=premium_users(), app_users=app_users(), solves=solves,
    ))
    response.cache_control.no_store = True
    response.cache_control.private = True
    return response


def view_intake(s):
    from services.admin_intake import intake_report

    failed = False
    report = None
    try:
        start, end, _ = period_from_request()
        lo, hi = _utc_bounds(start, end)
        report = intake_report(_db().engine, lo, hi, datetime.utcnow())
    except Exception as exc:
        logger.warning('Intake report unavailable (%s)', type(exc).__name__)
        failed = True
    response = Response(_render(s, 'admin/stats_intake.html', report=report, failed=failed),
                        status=503 if failed else 200)
    response.cache_control.no_store = True
    response.cache_control.private = True
    return response


def view_first_lesson(s):
    from services.admin_first_lesson import first_lesson

    try:
        snapshot = first_lesson(_db().engine)
        status = 200
    except Exception as exc:
        # A driver error may contain a DSN, query parameters or a student record.
        logger.warning('First lesson report unavailable (%s)', type(exc).__name__)
        snapshot = None
        status = 503
    response = Response(_render(s, 'admin/stats_first_lesson.html',
                                snapshot=snapshot, failed=status == 503), status=status)
    response.cache_control.no_store = True
    response.cache_control.private = True
    return response


def view_funnel(s):
    d_from, d_to, _ = period_from_request()
    counts = funnel_counts(d_from, d_to)
    days = funnel_by_day(d_from, d_to)
    path = funnel_transitions(d_from, d_to)
    audience = FUNNEL_STEPS + (('limit_hit', 'Столкнулись с лимитом'),)
    keys = tuple(ev for ev, _ in audience)
    if request.args.get('csv') == '1':
        if request.args.get('summary') != '1':
            # Keep the existing daily-only CSV contract and date order.
            columns = tuple(ev for ev, _ in FUNNEL_STEPS)
            daily = [(day,) + tuple(data.get(k, 0) for k in columns)
                     for day, data in sorted(days.items())]
            return csv_response(daily, ('day',) + columns, 'funnel.csv')
        # Первые колонки сохраняют прежний порядок. Переходы могут занимать
        # несколько дней, для них заполняем только итоговую строку.
        header = ('day', *keys, 'scope', 'from_msk', 'to_msk', 'signup_reached')
        for event, _ in FUNNEL_STEPS[2:]:
            header += (event + '_reached', event + '_eligible', event + '_pct')
        rows = []
        for day, data in days.items():
            row = (day, *(data.get(k, 0) for k in keys), 'day', day, day)
            rows.append(row + ('',) * (len(header) - len(row)))
        summary = ('', *(counts.get(k, 0) for k in keys), 'period', d_from, d_to)
        if path:
            summary += (path[0]['reached'],)
            for step in path[1:]:
                summary += (step['reached'], step['eligible'], step['pct'])
        rows.append(summary + ('',) * (len(header) - len(summary)))
        return csv_response(rows, header, 'funnel.csv')
    return _render(s, 'admin/stats_funnel.html', audience=audience, counts=counts,
                   days=days, path=path, report_start=d_from, report_end=d_to)


def view_sources(s):
    d_from, d_to, _ = period_from_request()
    rows = sources_table(d_from, d_to)
    if request.args.get('csv') == '1':
        return csv_response(
            [(r['source'], r['visit'], r['signup'], r['intake_done'], r['first_task_solved'], r['payment_success']) for r in rows],
            ('source', 'visit', 'signup', 'intake_done', 'first_task_solved', 'payment_success'), 'sources.csv')
    refs = _q("""
        SELECT COALESCE(ref, ''), COUNT(*) FROM funnel_events
        WHERE event = 'visit' AND ref IS NOT NULL AND created_at >= :s AND created_at < :e
        GROUP BY 1 ORDER BY 2 DESC LIMIT 30
    """, s=_utc_bounds(d_from, d_to)[0], e=_utc_bounds(d_from, d_to)[1])
    return _render(s, 'admin/stats_sources.html', rows=rows, refs=refs)


SUB_FILTERS = (
    ('active', 'Активные'), ('expiring', 'Истекают за 7 дней'), ('expired', 'Истекли'),
    ('cancelled', 'Отменены'), ('all', 'Все'),
)
SUB_KINDS = {'paid': 'Платная', 'trial': 'Триал', 'beta': 'Бета'}
SUB_STATES = {'active': 'Активна', 'expiring': 'Истекает', 'expired': 'Истекла', 'cancelled': 'Отменена'}


def _dt(v):
    if isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v).replace('T', ' ')[:26]) if v else None
    except Exception:
        return None


def subscription_rows(now: datetime | None = None):
    """По одной строке на пользователя: текущая подписка + суммы оплат."""
    from routes.admin_stats_sections import PLAN_PRICES, PLAN_TITLES
    now = now or datetime.utcnow()
    from routes.admin_stats_sections import _has_column, _has_table
    nick_expr = 'u.nickname' if _has_column('users', 'nickname') else "''"
    beta = 's.is_beta_access' if _has_column('subscriptions', 'is_beta_access') else '0'
    col = lambda c: f's.{c}' if _has_column('subscriptions', c) else 'NULL'
    subs = _q(f"""SELECT s.id, s.user_id, {nick_expr}, s.plan, s.status, {col('started_at')}, {col('expires_at')},
                         {col('payment_id')}, {col('amount_rub')}, {beta}, {col('created_at')}
                  FROM subscriptions s LEFT JOIN users u ON u.id = s.user_id
                  ORDER BY s.id""") or []
    trials = {}
    if _has_column('subscriptions', 'is_trial'):
        trials = {int(r[0]): bool(r[1]) for r in (_q("SELECT id, is_trial FROM subscriptions") or [])}
    by_user = {}
    for sid, uid, nick, plan, status, started, expires, pay_id, amount, beta, created in subs:
        if uid is None:
            continue
        d = by_user.setdefault(int(uid), {'nick': nick, 'subs': []})
        d['subs'].append(dict(id=int(sid), plan=str(plan), status=str(status), started=_dt(started or created),
                              expires=_dt(expires), pay_id=pay_id, amount=int(amount or 0),
                              beta=bool(beta), trial=trials.get(int(sid), False)))
    # Seat subscriptions belong to the paying parent/teacher. Keep them beside
    # Premium, including when the same person also has a personal subscription.
    if _has_table('seat_subscriptions'):
        seat_subs = _q(f"""SELECT s.id, s.user_id, {nick_expr}, s.plan, s.activated_at,
                                 s.expires_at, s.payment_id
                          FROM seat_subscriptions s LEFT JOIN users u ON u.id = s.user_id
                          ORDER BY s.id""")
        for sid, uid, nickname, plan, started, expires, pay_id in seat_subs:
            d = by_user.setdefault((int(uid), 'seats'), {'nick': nickname, 'subs': []})
            d['subs'].append(dict(id=int(sid), plan=str(plan), status='active',
                                 started=_dt(started), expires=_dt(expires), pay_id=pay_id,
                                 amount=0, beta=False, trial=False))
    from services.payment_stats import payment_query
    paid_by_user = {}
    for uid, plan, amount, count in payment_query(
            'user_id, plan, SUM(amount_rub), COUNT(*)', suffix='GROUP BY user_id, plan'):
        key = (int(uid), str(plan).startswith('seat_')) if uid is not None else None
        total, n = paid_by_user.get(key, (0, 0))
        paid_by_user[key] = (total + float(amount or 0), n + int(count))
    rows = []
    for user_key, d in by_user.items():
        uid = user_key[0] if isinstance(user_key, tuple) else user_key
        is_seat = isinstance(user_key, tuple)
        lst = d['subs']
        live = [x for x in lst if x['status'] == 'active' and (x['expires'] is None or x['expires'] > now)]
        cur = max(live, key=lambda x: x['id']) if live else max(lst, key=lambda x: x['id'])
        paid_total, paid_count = paid_by_user.get((uid, is_seat), (0, 0))
        if live:
            left = (cur['expires'] - now).days if cur['expires'] else None
            state = 'expiring' if (cur['expires'] and cur['expires'] <= now + timedelta(days=7)) else 'active'
        else:
            left = None
            state = 'cancelled' if cur['status'] == 'cancelled' else 'expired'
        kind = 'trial' if cur['trial'] else ('beta' if cur['beta'] else 'paid')
        price = PLAN_PRICES.get(cur['plan'], 0)
        rows.append(dict(user_id=uid, nick=d['nick'] or '', plan=cur['plan'], plan_title=PLAN_TITLES.get(cur['plan'], cur['plan']),
                         kind=kind, kind_title=SUB_KINDS[kind], state=state, state_title=SUB_STATES[state],
                         started=cur['started'], expires=cur['expires'], days_left=left,
                         paid_total=paid_total, paid_count=paid_count,
                         mrr=price if (kind == 'paid' and state in ('active', 'expiring')) else 0))
    # триал, выданный через users.trial_until без строки в subscriptions
    trial_sql = ("SELECT id, nickname, trial_until FROM users WHERE trial_until IS NOT NULL"
                 if _has_column('users', 'nickname') and _has_column('users', 'trial_until') else None)
    for uid, nick, tu in (_q(trial_sql) or [] if trial_sql else []):
        uid, tu = int(uid), _dt(tu)
        if uid in by_user or tu is None:
            continue
        active = tu > now
        rows.append(dict(user_id=uid, nick=nick or '', plan='trial', plan_title='Триал', kind='trial', kind_title='Триал',
                         state='expiring' if active and tu <= now + timedelta(days=7) else ('active' if active else 'expired'),
                         state_title='', started=None, expires=tu, days_left=(tu - now).days if active else None,
                         paid_total=0, paid_count=0, mrr=0))
        rows[-1]['state_title'] = SUB_STATES[rows[-1]['state']]
    return rows


def view_subscriptions(s):
    from services.payment_stats import payment_query
    d_from, d_to, _ = period_from_request()
    now = datetime.utcnow()
    rows = subscription_rows(now)
    flt = request.args.get('f', 'active')
    if flt not in dict(SUB_FILTERS):
        flt = 'active'
    q = (request.args.get('q') or '').strip().lower()
    start, end = _utc_bounds(d_from, d_to)

    def live(r):
        return r['state'] in ('active', 'expiring')

    counts = {'active': sum(1 for r in rows if live(r)), 'expiring': sum(1 for r in rows if r['state'] == 'expiring'),
              'expired': sum(1 for r in rows if r['state'] == 'expired'),
              'cancelled': sum(1 for r in rows if r['state'] == 'cancelled'), 'all': len(rows)}
    cards = dict(
        paid=sum(1 for r in rows if live(r) and r['kind'] == 'paid'),
        trial=sum(1 for r in rows if live(r) and r['kind'] == 'trial'),
        beta=sum(1 for r in rows if live(r) and r['kind'] == 'beta'),
        mrr=sum(r['mrr'] for r in rows),
        new=sum(1 for r in rows if r['started'] and start <= r['started'] < end),
        churn=sum(1 for r in rows if r['state'] in ('expired', 'cancelled') and r['expires'] and start <= r['expires'] < end),
        revenue=payment_query('COALESCE(SUM(amount_rub), 0)')[0][0],
    )
    shown = [r for r in rows if (live(r) if flt == 'active' else (r['state'] == flt if flt != 'all' else True))]
    if q:
        shown = [r for r in shown if q in r['nick'].lower() or q == str(r['user_id'])]
    shown.sort(key=lambda r: (r['days_left'] is None, r['days_left'] if r['days_left'] is not None else 0, -r['user_id']))
    if request.args.get('csv') == '1':
        return csv_response(
            [(r['user_id'], r['nick'], r['plan_title'], r['kind_title'], r['state_title'],
              r['started'].strftime('%Y-%m-%d') if r['started'] else '',
              r['expires'].strftime('%Y-%m-%d') if r['expires'] else '',
              r['days_left'] if r['days_left'] is not None else '', r['paid_total'], r['paid_count']) for r in shown],
            ('user_id', 'nickname', 'plan', 'type', 'status', 'started', 'expires', 'days_left', 'paid_rub', 'payments'),
            'subscriptions.csv')
    return _render(s, 'admin/stats_subscriptions.html', rows=shown[:500], total_shown=len(shown), cards=cards,
                   premium=premium_users(),
                   counts=counts, flt=flt, filters=SUB_FILTERS, q=q)


def view_env_flags(s):
    flags = []
    for k in ENV_FLAGS:
        v = os.environ.get(k)
        flags.append({'key': k, 'value': v if v is not None else '— (не задано)', 'set': v is not None})
    return _render(s, 'admin/stats_env.html', flags=flags)


# ──────────────────────────── install ────────────────────────────
def install(app) -> None:
    if not ENABLED or app.extensions.get('admin_stats_installed'):
        return
    app.extensions['admin_stats_installed'] = True
    if 'admin_stats' not in app.blueprints:
        app.register_blueprint(admin_stats_bp)

    if os.environ.get('ADMIN_STATS_REDIRECTS', '1') == '1':
        @app.before_request
        def _legacy_redirect():
            slug = LEGACY_REDIRECTS.get(request.path.rstrip('/'))
            if slug and request.args.get('embed') != '1' and _is_admin():
                return redirect(f'/admin/stats/{slug}')
    logger.info('ADMIN_STATS_V1 registered (/admin/stats)')
