# -*- coding: utf-8 -*-
"""
routes/premium_pay.py — PREMIUM_PAY_V1 (24.10.2026): оплата тарифов Premium.

Полный цикл покупки:
  * GET  /payments/premium/checkout?plan=premium_intense|premium_calm
         — страница оформления: что входит, цена, кнопка «Оплатить»
  * POST /payments/premium/create
         — создание платежа ЮKassa (item_code = тариф) и редирект на оплату
  * GET  /payments/premium/return?order_id=...
         — возврат с оплаты: проверка статуса + активация Premium

PREMIUM_GIFT_V1 (01.11.2026): покупка Premium РОДИТЕЛЕМ или УЧИТЕЛЕМ
для ребёнка. Параметр for_user=<id ребёнка>:
  * checkout/create — проверяем подтверждённую связь (родитель:
    ParentChildLink accepted; учитель: accepted-участник его группы);
  * в заказе хранится beneficiary_user_id — кто получает Premium;
  * после оплаты Premium активируется ИМЕННО ребёнку, а не платящему.
Автопродление для подарочных платежей не подключается.

Вебхук — общий с значком (routes/yookassa_pay.py): по item_code
активирует premium_intense/premium_calm (30 дней полного доступа).

Подключение реальной оплаты (один раз, без правок кода):
  указать Shop ID и Секретный ключ ЮKassa в профиле (карточка ЮKassa)
  или в переменных окружения YOOKASSA_SHOP_ID / YOOKASSA_SECRET_KEY.
  До этого работает демо-режим: «Оплатить» проводит платёж без списания
  (для теста полного цикла).

Доступен только пилотным аккаунтам (до запуска 3 ноября).
Отключить: PREMIUM_PAY_AUTOREG=0.
"""
import json
import logging
import os
from services.free_access import FREE_NOTICE, free_access_enabled
import uuid
from datetime import datetime

import requests
from flask import (Blueprint, abort, current_app, jsonify, redirect,
                    render_template, request, url_for)
from flask_login import current_user, login_required
from sqlalchemy import text

from models import db

logger = logging.getLogger(__name__)

premium_pay_bp = Blueprint('premium_pay', __name__)

YOOKASSA_API_BASE = "https://api.yookassa.ru/v3"

PLAN_INFO = {
    'premium_intense': {
        'icon': '⚡',
        'short': 'Работяга',
        'title': 'Premium «Работяга»',
        'price_rub': 800,
        'tagline': 'Для готовых пахать',
        'features': [
            '6 занятий в неделю',
            '1 пробник в неделю — реальный вариант прошлых лет',
            '1 метод в неделю — 70% разбор + 3 задачи',
            '4 занятия — задачи дня',
            'ИИ-тьютор, куратор и генератор чертежей',
        ],
    },
    'premium_calm': {
        'icon': '🌿',
        'short': 'Спокойный',
        'title': 'Premium «Спокойный»',
        'price_rub': 500,
        'tagline': 'Без спешки',
        'features': [
            '3 занятия в неделю по 1.5 часа',
            '1 пробник в 2 недели',
            '1 метод в 2 недели',
            'Задачи дня и тесты — как у всех',
            'ИИ-тьютор, куратор и генератор чертежей',
        ],
    },
    'premium_light': {
        'icon': '🌱',
        'short': 'Лёгкий',
        'title': 'Premium «Лёгкий»',
        'price_rub': 250,
        'tagline': 'Раз в неделю · в своём темпе',
        'features': [
            '1 занятие в неделю — без перегруза',
            'Программа растянута в 3 раза мягче «Спокойного» и в 6 раз — «Работяги»',
            '1 метод раз в 6 недель',
            'Задачи дня, тесты и олимпиадный каталог — без ограничений',
            'ИИ-тьютор, куратор и генератор чертежей',
        ],
    },
}


def plan_price(plan: str, user_id=None, gift: bool = False) -> dict:
    """WISH_SURVEY_V1: итоговая цена тарифа для пользователя (целые рубли).

    Единственный источник цены и для страницы оплаты, и для платежа ЮKassa.
    Скидка 30% за ответ в опросе — только на собственную покупку (не подарок).
    """
    base = int(PLAN_INFO[plan]['price_rub'])
    if gift or not user_id:
        return {'base': base, 'amount': base, 'discount_pct': 0}
    from routes.wish_survey import price_for_plan
    return price_for_plan(base, user_id)


def _pilot_or_404():
    """Оплата Premium: после открытия продажи 03.11.2026 — всем входящим;
    до старта (PILOT_OPEN_SALES=False) — только пилотным аккаунтам."""
    from services.pilot import is_pilot_user, PILOT_OPEN_SALES
    if not (getattr(current_user, 'is_authenticated', False)
            and (PILOT_OPEN_SALES or is_pilot_user(current_user.id))):
        abort(404)


def _is_parent_or_teacher() -> bool:
    """Роль из первого вопроса анкеты — родитель или учитель.

    TARIFFS_SECTIONS_V1 (07.11.2026, владелец): родитель и учитель имеют
    СВОИ разделы тарифов (/tariffs/parent, /tariffs/teacher) и покупают
    Premium подарочно для своего ученика (for_user, PREMIUM_GIFT_V1).
    Для СЕБЯ они по-прежнему не покупают — ни Premium, ни пробный день:
    это делается в аккаунте ученика.
    """
    return (getattr(current_user, 'role', 'student') or 'student') in ('parent', 'teacher')


PARENT_TEACHER_BUY_MESSAGE = (
    'Premium оформляется для ученика: на странице «Тарифы» выберите '
    'ученика и нажмите «Купить подписку». Покупка для себя недоступна '
    'в аккаунте родителя или учителя.'
)


# ── PREMIUM_GIFT_V1: покупка Premium для ребёнка ──────────────────────────

def _gift_child(for_user_raw):
    """Ребёнок (User), для которого текущий пользователь может купить Premium.

    Разрешено только по ПОДТВЕРЖДЁННОЙ связи:
      * родитель — ParentChildLink(status='accepted');
      * учитель — ученик состоит в его группе (T10GroupMember accepted).
    Никнейм/progress не важны: платит взрослый, Premium получает ребёнок.
    Возвращает User или None.
    """
    if not getattr(current_user, 'is_authenticated', False):
        return None
    try:
        child_id = int(for_user_raw)
    except (TypeError, ValueError):
        return None
    if not child_id or child_id == current_user.id:
        return None

    from models import ParentChildLink, T10Group, T10GroupMember, User
    child = User.query.get(child_id)
    if child is None:
        return None
    child_role = getattr(child, 'role', 'student') or 'student'
    if child_role in ('teacher', 'parent'):
        return None

    # Родитель: подтверждённая связь с ребёнком
    link = ParentChildLink.query.filter_by(
        parent_id=current_user.id, child_id=child.id, status='accepted',
    ).first()
    if link is not None:
        return child

    # Учитель: ученик — accepted-участник одной из его групп
    member = T10GroupMember.query.join(T10Group).filter(
        T10GroupMember.user_id == child.id,
        T10Group.teacher_id == current_user.id,
        T10GroupMember.status == 'accepted',
    ).first()
    if member is not None:
        return child

    return None


def _pilot_or_gift_or_404(for_user_raw=None):
    """Доступ к оплате: после открытия продажи — всем входящим;
    до старта — пилотный аккаунт ИЛИ покупка для своего ребёнка.

    Возвращает ребёнка (User) для подарочной покупки или None для обычной.
    """
    from services.pilot import is_pilot_user, PILOT_OPEN_SALES
    if getattr(current_user, 'is_authenticated', False) and (
            PILOT_OPEN_SALES or is_pilot_user(current_user.id)):
        return _gift_child(for_user_raw) if for_user_raw else None
    child = _gift_child(for_user_raw)
    if child is None:
        abort(404)
    return child


def _beneficiary_of_order(order_id=None, payment_id=None) -> int | None:
    """Кому выдать Premium по этому заказу (beneficiary_user_id или None)."""
    try:
        row = db.session.execute(text(
            "SELECT beneficiary_user_id FROM yookassa_payments "
            "WHERE (order_id = :oid OR payment_id = :pid) LIMIT 1"
        ), {'oid': order_id or '', 'pid': payment_id or ''}).fetchone()
        return int(row[0]) if row and row[0] else None
    except Exception:  # noqa: BLE001
        try:
            db.session.rollback()
        except Exception:
            pass
        return None


def _user_display_by_id(uid: int) -> str | None:
    """Отображаемое имя пользователя по id (для страниц оплаты)."""
    try:
        from models import User
        u = User.query.get(int(uid))
        if u is None:
            return None
        try:
            return u.display_name
        except Exception:
            from services.user_helpers import display_name_from_email
            return display_name_from_email(u.email)
    except Exception:  # noqa: BLE001
        return None


def _active_premium(user_id=None):
    """Активная premium-подписка пользователя (или None).

    Если Premium уже оплачен и не истёк — оплату повторно не предлагаем.
    Для подарочной покупки проверяем подписку РЕБЁНКА (for_user).
    FAIL-CLOSED: если проверку не удалось выполнить, оплата запрещена —
    лучше не дать купить лишний раз, чем списать деньги повторно.
    """
    try:
        from services.subscription import get_subscription_service
        plan = get_subscription_service().get_user_plan(user_id or current_user.id)
        if plan.get('is_premium'):
            return plan
        return None
    except Exception as e:  # noqa: BLE001
        logger.warning('[premium_pay] plan lookup failed (payment blocked): %r', e)
        return {'is_premium': True, 'error': 'plan_lookup_failed'}


def _yk_config() -> dict:
    """Конфиг ЮKassa (общий с значком-алмазом)."""
    try:
        from routes.yookassa_pay import get_yookassa_config
        return get_yookassa_config()
    except Exception as e:  # noqa: BLE001
        logger.warning('[premium_pay] yookassa config failed: %r', e)
        return {'configured': False, 'shop_id': '', 'secret_key': '',
                'send_receipt': False, 'is_test': False}


def _recurring_enabled() -> bool:
    """Опция «Подписки (автоплатежи)» у магазина в ЮKassa.

    Пока менеджер ЮKassa не включил её магазину, ЛЮБОЙ платёж с
    save_payment_method=true отклоняется ошибкой
    'This store can't make recurring payments' — у каждого покупателя
    падала бы оплата. Поэтому по умолчанию платим разово (без
    save_payment_method), автопродление не подключается.

    Когда менеджер ЮKassa включит рекуррентные платежи магазину —
    поставить YOOKASSA_RECURRING_PAYMENTS=1 в .env и перезапустить
    сервис: вернётся save_payment_method, автопродление и копирайт
    «списания каждые 30 дней» на странице оплаты.
    """
    return os.environ.get('YOOKASSA_RECURRING_PAYMENTS', '0').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def activate_premium_for_payment(user_id: int, plan: str,
                                 payment_id=None, order_id=None) -> dict:
    """Активировать Premium после оплаты (30 дней, настоящий платный статус).

    Идемпотентно НА УРОВНЕ ПЛАТЕЖА: атомарный захват по paid_at в
    yookassa_payments — повторный вебхук или повторное открытие старой
    ссылки возврата НЕ активирует и НЕ переписывает оплаченный срок
    более новой подписки. Возвращает {'ok': True, 'already_applied': True},
    если платёж уже был применён.
    """
    if plan not in PLAN_INFO:
        return {'ok': False, 'error': 'unknown plan'}
    price = PLAN_INFO[plan]['price_rub']
    # WISH_SURVEY_V1: в подписку пишем фактически оплаченную сумму заказа
    # (со скидкой, если она была), а не прайсовую.
    try:
        _amt = db.session.execute(text(
            "SELECT amount_rub FROM yookassa_payments"
            " WHERE (order_id = :oid OR payment_id = :pid) LIMIT 1"
        ), {'oid': order_id or '', 'pid': payment_id or ''}).fetchone()
        if _amt and _amt[0] is not None:
            price = int(round(float(_amt[0])))
    except Exception:  # noqa: BLE001
        db.session.rollback()

    # PREMIUM_GIFT_V1: подарочный заказ — Premium получает РЕБЁНОК,
    # а не платящий родитель/учитель (beneficiary_user_id в заказе).
    beneficiary_id = _beneficiary_of_order(order_id, payment_id)
    target_id = beneficiary_id or user_id

    # ОДНА транзакция: захват платежа → активация → единый commit.
    # Падение активации (в т.ч. ошибка чтения premium_upgrade_orders, H2)
    # откатывает и захват (paid_at), не оставляя «деньги получены, доступа нет» —
    # повторный вебхук/возврат успешно докатит активацию.
    try:
        from datetime import timedelta
        from services.plan_switch import (
            _as_dt,
            _lock_user_row_pg,
            apply_plan_switch_in_tx,
            get_active_switchable_subscription,
            get_upgrade_order,
        )
        # H2: fail-closed чтение метаданных апгрейда внутри транзакции.
        upgrade_order = get_upgrade_order(
            order_id=order_id, payment_id=payment_id, raise_on_error=True
        )

        res = db.session.execute(text(
            "UPDATE yookassa_payments SET paid_at = :now"
            " WHERE (order_id = :oid OR payment_id = :pid) AND paid_at IS NULL"
        ), {'now': datetime.utcnow(),
            'oid': order_id or '', 'pid': payment_id or ''})
        if (res.rowcount or 0) == 0:
            # Строка есть, но paid_at уже стоит — платёж применён ранее.
            row = db.session.execute(text(
                "SELECT id FROM yookassa_payments WHERE order_id = :oid OR payment_id = :pid LIMIT 1"
            ), {'oid': order_id or '', 'pid': payment_id or ''}).fetchone()
            if row:
                db.session.commit()
                logger.info('[premium_pay] payment already applied, skip (user=%s)', user_id)
                return {'ok': True, 'already_applied': True}
            # Строки нет (легаси-платёж до фикса) — активируем без маркера.

        pay_ref = f"yookassa:{payment_id}" if payment_id else f"order:{order_id}"
        if (upgrade_order
                and upgrade_order['to_plan'] == plan
                and upgrade_order['user_id'] == target_id):
            _lock_user_row_pg(target_id)
            now_dt = datetime.utcnow()
            target_exp = upgrade_order['target_expires_at']

            # H3: проверяем, нет ли более новой/долгой активной подписки
            # (например, за время оплаты сработало автопродление или купили новый месяц).
            # Никогда не укорачиваем уже оплаченный срок!
            active_rows = db.session.execute(text(
                "SELECT id, plan, expires_at, is_beta_access, is_trial"
                " FROM subscriptions"
                " WHERE user_id = :u AND status = 'active'"
                " ORDER BY id DESC"
            ), {'u': int(target_id)}).fetchall()
            longer_sub = None
            for ar in active_rows:
                ar_plan = str(ar[1] or '')
                ar_exp = _as_dt(ar[2])
                if not ar_plan.startswith('premium') or ar_exp is None or ar_exp <= now_dt:
                    continue
                if bool(ar[3]) or bool(ar[4]):  # бета/триал не блокируют
                    continue
                if ar_exp > target_exp + timedelta(minutes=5):
                    if longer_sub is None or ar_exp > longer_sub['expires_at']:
                        longer_sub = {'id': int(ar[0]), 'plan': ar_plan, 'expires_at': ar_exp}

            if longer_sub is not None:
                db.session.commit()
                logger.error(
                    '[premium_pay] REFUND_NEEDED stale upgrade user=%s order=%s'
                    ' target_exp=%s existing_plan=%s existing_exp=%s',
                    target_id, order_id, target_exp.isoformat(),
                    longer_sub['plan'], longer_sub['expires_at'].isoformat(),
                )
                return {
                    'ok': True,
                    'result': {
                        'plan': longer_sub['plan'],
                        'expires_at': longer_sub['expires_at'].isoformat(),
                        'kept_higher_plan': True,
                        'refund_needed': True,
                    },
                    'target_user_id': target_id,
                    'upgraded': False,
                    'refund_needed': True,
                }

            # H7: защита от гонки двух вкладок / дублирующей оплаты того же или
            # более низкого тарифа (>= вместо >): не перезаписываем и помечаем refund_needed.
            cur_sub = get_active_switchable_subscription(
                target_id, now=now_dt, allow_if_inflight_or_future=True
            )
            if (cur_sub
                    and PLAN_INFO[cur_sub['plan']]['price_rub'] >= PLAN_INFO[plan]['price_rub']
                    and cur_sub['expires_at'] >= target_exp - timedelta(minutes=1)):
                db.session.commit()
                logger.error(
                    '[premium_pay] REFUND_NEEDED duplicate/lower upgrade user=%s'
                    ' cur=%s order_plan=%s order=%s',
                    target_id, cur_sub['plan'], plan, order_id,
                )
                return {
                    'ok': True,
                    'result': {
                        'plan': cur_sub['plan'],
                        'expires_at': cur_sub['expires_at'].isoformat(),
                        'kept_higher_plan': True,
                        'refund_needed': True,
                    },
                    'target_user_id': target_id,
                    'upgraded': False,
                    'refund_needed': True,
                }

            # H5: подарочный апгрейд (payer != target) НЕ трогает автопродление ученика.
            # M5: при опоздавшей оплате начисляем оплаченные remaining_days.
            result = apply_plan_switch_in_tx(
                user_id=target_id,
                new_plan=plan,
                target_expires_at=target_exp,
                payment_id=pay_ref,
                amount_rub=price,
                now=now_dt,
                sync_auto_renew=(upgrade_order['payer_user_id'] == target_id),
                min_days_if_late=upgrade_order['remaining_days'],
            )
            db.session.commit()
            logger.info(
                '[premium_pay] upgraded user=%s %s -> %s until %s (payer=%s, payment=%s)',
                target_id, upgrade_order['from_plan'], plan,
                result['expires_at'], user_id, payment_id,
            )
            return {'ok': True, 'result': result, 'target_user_id': target_id, 'upgraded': True}

        # H2: дополнительная защита — частичная сумма без записи в
        # premium_upgrade_orders и без подтверждённой скидки wish_discount_orders
        # НЕ должна молча выдавать полный месяц (30 дней).
        full_price = int(PLAN_INFO[plan]['price_rub'])
        if price < full_price:
            resolved_oid = order_id
            if not resolved_oid and payment_id:
                with db.session.begin_nested():
                    r_oid = db.session.execute(text(
                        "SELECT order_id FROM yookassa_payments WHERE payment_id = :pid LIMIT 1"
                    ), {'pid': payment_id}).fetchone()
                if r_oid and r_oid[0]:
                    resolved_oid = str(r_oid[0])
            discount_ok = False
            if resolved_oid:
                try:
                    with db.session.begin_nested():
                        w_row = db.session.execute(text(
                            "SELECT amount_rub FROM wish_discount_orders"
                            " WHERE order_id = :oid LIMIT 1"
                        ), {'oid': resolved_oid}).fetchone()
                    if w_row and int(round(float(w_row[0]))) == price:
                        discount_ok = True
                except Exception:  # noqa: BLE001
                    pass
            if not discount_ok:
                db.session.rollback()
                logger.error(
                    '[premium_pay] FAIL-CLOSED partial amount=%s < full=%s'
                    ' without upgrade/discount order user=%s plan=%s order=%s',
                    price, full_price, target_id, plan, resolved_oid,
                )
                return {'ok': False, 'error': 'partial_amount_mismatch'}

        from services.subscription import get_subscription_service
        svc = get_subscription_service()
        result = svc.activate_premium(
            user_id=target_id,
            plan=plan,
            payment_id=pay_ref,
            is_beta=False,
            amount_rub=price,
        )
        # Единый commit: и захват paid_at, и подписка — атомарно
        db.session.commit()
        logger.info('[premium_pay] activated %s for user=%s (payer=%s, payment=%s)',
                    plan, target_id, user_id, payment_id)
        return {'ok': True, 'result': result, 'target_user_id': target_id}
    except Exception as e:  # noqa: BLE001
        # Откат ВСЕЙ транзакции, включая захват paid_at.
        db.session.rollback()
        logger.error('[premium_pay] activation failed user=%s: %r (rolled back, will retry)', target_id, e)
        return {'ok': False, 'error': str(e)}


# ── Страница оформления ────────────────────────────────────────────────────

@premium_pay_bp.route('/payments/premium/checkout', methods=['GET'])
@login_required
def checkout():
    if free_access_enabled():
        return redirect('/about#pricing')
    # TARIFFS_SECTIONS_V1 (07.11.2026): родитель и учитель покупают Premium
    # только подарочно для ученика (for_user). Без for_user — редирект на
    # их собственный раздел тарифов.
    if _is_parent_or_teacher():
        child = _gift_child(request.args.get('for_user'))
        if child is None:
            role = getattr(current_user, 'role', 'student')
            return redirect('/tariffs/teacher' if role == 'teacher'
                            else '/tariffs/parent')
    else:
        # PREMIUM_GIFT_V1: ученик тоже может оформить Premium для другого
        # (например, для себя) по общим правилам доступа.
        child = _pilot_or_gift_or_404(request.args.get('for_user'))
    plan = request.args.get('plan', 'premium_intense')
    if plan not in PLAN_INFO:
        plan = 'premium_intense'
    info = PLAN_INFO[plan]
    cfg = _yk_config()

    beneficiary = None
    beneficiary_id = None
    if child is not None:
        beneficiary_id = child.id
        try:
            beneficiary = child.display_name
        except Exception:
            from services.user_helpers import display_name_from_email
            beneficiary = display_name_from_email(child.email)

    # Premium уже активен — проверяем возможность перехода на другой тариф
    # с сохранением даты окончания текущей подписки (PLAN_SWITCH_V1).
    # Для подарка проверяем подписку РЕБЁНКА, а не платящего; при этом
    # родитель/учитель может только ПОВЫСИТЬ тариф ребёнка с доплатой (H4),
    # но не понижать чужой тариф бесплатно.
    target_id = beneficiary_id or current_user.id
    active = _active_premium(beneficiary_id)
    from services.plan_switch import quote_plan_switch, quotes_for_user
    switch_quote = quote_plan_switch(target_id, plan) if active else None
    if beneficiary_id and switch_quote and switch_quote.get('mode') == 'downgrade':
        switch_quote = None
    allowed_switch_modes = ('upgrade',) if beneficiary_id else ('upgrade', 'downgrade')
    raw_quotes = quotes_for_user(target_id) if active else {}
    switch_options = [
        {'plan': code, 'info': PLAN_INFO[code], 'quote': q}
        for code in ('premium_light', 'premium_calm', 'premium_intense')
        if (q := raw_quotes.get(code)) and q.get('mode') in allowed_switch_modes
        and code in PLAN_INFO
    ]

    from services.pilot import (
        subscription_purchases_disabled,
        SUBSCRIPTION_PURCHASES_DISABLED_TITLE,
        SUBSCRIPTION_PURCHASES_DISABLED_NOTICE,
    )
    purchases_disabled = subscription_purchases_disabled()
    common_notice = dict(
        purchases_disabled=purchases_disabled,
        subscription_purchases_disabled=purchases_disabled,
        free_transition_title=SUBSCRIPTION_PURCHASES_DISABLED_TITLE,
        free_transition_notice=SUBSCRIPTION_PURCHASES_DISABLED_NOTICE,
    )

    if active:
        from services.auto_renew import get_auto_renewal
        auto_renew = get_auto_renewal(target_id)
        if switch_quote and switch_quote['mode'] in ('upgrade', 'downgrade'):
            switch_price = {
                'base': switch_quote['amount_rub'],
                'amount': switch_quote['amount_rub'],
                'discount_pct': 0,
            }
            return render_template(
                'payments/premium_checkout.html',
                plan=plan, info=info, cfg=cfg,
                price=switch_price,
                already_premium=False,
                switch_quote=switch_quote,
                switch_options=switch_options,
                from_info=PLAN_INFO.get(switch_quote['from_plan']),
                all_plans=PLAN_INFO,
                auto_renew=auto_renew if not beneficiary_id else None,
                recurring_enabled=_recurring_enabled(),
                for_user=beneficiary_id,
                beneficiary=beneficiary,
                **common_notice,
            )

        active_plan_key = active.get('plan')
        active_info = PLAN_INFO.get(active_plan_key)
        expires = active.get('expires_at')
        return render_template('payments/premium_checkout.html',
                               plan=plan, info=info, cfg=cfg,
                               price=plan_price(plan, current_user.id, gift=bool(beneficiary_id)),
                               already_premium=True,
                               switch_quote=switch_quote,
                               switch_options=switch_options,
                               all_plans=PLAN_INFO,
                               premium_until=str(expires)[:16] if expires else None,
                               active_title=active_info['title'] if active_info else 'Premium',
                               active_icon=active_info['icon'] if active_info else '⭐',
                               auto_renew=auto_renew if not beneficiary_id else None,
                               recurring_enabled=_recurring_enabled(),
                               for_user=beneficiary_id,
                               beneficiary=beneficiary,
                               **common_notice)

    from services.auto_renew import get_auto_renewal as _gar
    price = plan_price(plan, current_user.id, gift=bool(beneficiary_id))
    return render_template('payments/premium_checkout.html',
                           plan=plan, info=info, cfg=cfg, price=price,
                           switch_quote=None,
                           switch_options={},
                           all_plans=PLAN_INFO,
                           auto_renew=_gar(current_user.id) if not beneficiary_id else None,
                           recurring_enabled=_recurring_enabled(),
                           for_user=beneficiary_id,
                           beneficiary=beneficiary,
                           **common_notice)


# ── Создание платежа ───────────────────────────────────────────────────────

@premium_pay_bp.route('/payments/premium/create', methods=['POST'])
@login_required
def create_payment():
    from services.pilot import (
        subscription_purchases_disabled,
        purchase_notice,
    )
    if subscription_purchases_disabled():
        return jsonify({
            'ok': False,
            'code': 'purchases_disabled',
            'error': purchase_notice(),
        }), 403

    data = request.get_json(silent=True) or {}
    plan = data.get('plan') or request.form.get('plan') or 'premium_intense'
    if plan not in PLAN_INFO:
        return jsonify({'error': 'Неизвестный тариф'}), 400

    # PREMIUM_GIFT_V1: for_user — ребёнок, для которого покупают Premium.
    for_user = data.get('for_user') or request.form.get('for_user')

    # PARENT_PAYLINK_V1: ученик создаёт платёж ЮKassa на свой аккаунт и
    # отправляет родителю САМУ ссылку на оплату (страница ЮKassa), а не
    # ссылку на сайт. Родителю не нужен аккаунт и вход.
    link_mode = (data.get('mode') or request.form.get('mode')) == 'parent_link'
    if link_mode and (for_user or _is_parent_or_teacher()):
        return jsonify({'error': 'Ссылку на оплату для родителя создаёт ученик в своём аккаунте.'}), 400

    # TARIFFS_SECTIONS_V1 (07.11.2026): родитель и учитель покупают только
    # подарочно — для подтверждённого ученика (for_user). Для себя — 403.
    if _is_parent_or_teacher():
        child = _gift_child(for_user)
        if child is None:
            return jsonify({'error': PARENT_TEACHER_BUY_MESSAGE}), 403
    else:
        child = _pilot_or_gift_or_404(for_user)
    beneficiary_id = child.id if child is not None else None

    info = PLAN_INFO[plan]
    cfg = _yk_config()

    # Premium уже активен — разрешаем только оплату ПОВЫШЕНИЯ тарифа с доплатой
    # за оставшиеся дни (PLAN_SWITCH_V1). В остальных случаях оплата закрыта.
    target_id = beneficiary_id or current_user.id
    switch_quote = None
    if _active_premium(beneficiary_id):
        from services.plan_switch import quote_plan_switch
        q = quote_plan_switch(target_id, plan)
        if q and q['mode'] == 'upgrade':
            switch_quote = q
        elif q and q['mode'] == 'downgrade':
            return jsonify({
                'error': 'Переход на более спокойный тариф бесплатный — оплата не требуется.',
                'use_free_switch': True,
            }), 400
        elif q and q['mode'] == 'expiring_soon':
            return jsonify({
                'error': 'Подписка истекает менее чем через час — скоро можно оформить новый тариф на полный месяц.',
                'already_premium': True,
            }), 409
        else:
            already_msg = ('У ученика уже активен Premium — повторная оплата не требуется.'
                           if beneficiary_id else
                           'У вас уже активен Premium — повторная оплата не требуется.')
            return jsonify({'error': already_msg, 'already_premium': True}), 409

    # WISH_SURVEY_V1 / PLAN_SWITCH_V1: цену считает только сервер.
    # Для апгрейда берём расчётную доплату за оставшиеся дни (скидка 30% за
    # опрос не применяется к доплате и сохраняется для полной покупки).
    if switch_quote:
        price = {'base': switch_quote['amount_rub'], 'amount': switch_quote['amount_rub'], 'discount_pct': 0}
    else:
        price = plan_price(plan, current_user.id, gift=bool(beneficiary_id))
    amount = int(price['amount'])
    expected = data.get('expected_amount')
    if expected is not None:
        try:
            expected_ok = int(expected) == amount
        except (TypeError, ValueError):
            expected_ok = False
        if not expected_ok:
            return jsonify({'error': f'Цена обновилась: к оплате {amount} ₽. Обновите страницу и проверьте сумму.',
                            'price_changed': True, 'amount': amount}), 409
    amount_str = f"{amount}.00"

    # PARENT_PAYLINK_V1: повторное нажатие не плодит заказы — отдаём уже
    # созданную недавно ссылку на тот же тариф и ту же сумму (H7+L3: полные
    # заказы и заказы апгрейда разделены по premium_upgrade_orders).
    if link_mode and cfg.get('configured'):
        reuse = _recent_paylink(current_user.id, plan, amount, switch_quote=switch_quote)
        if reuse:
            return jsonify({'ok': True, 'pay_url': reuse, 'redirect': reuse,
                            'amount': amount, 'title': info['title'],
                            'upgrade': bool(switch_quote), 'reused': True})
    discount_note = f" (скидка {price['discount_pct']}%)" if price['discount_pct'] else ''

    order_id = uuid.uuid4().hex
    nick_label = current_user.nickname or f"id={current_user.id}"
    gift_label = None
    if beneficiary_id:
        from models import User as _U
        _child = child or _U.query.get(beneficiary_id)
        if _child is not None:
            gift_label = getattr(_child, 'nickname', None) or f"id={beneficiary_id}"

    # FAIL-CLOSED FIX: сначала сохраняем заказ в БД, потом создаём платёж
    # в ЮKassa. Раньше строка писалась ПОСЛЕ создания платежа, и если INSERT
    # падал, пользователю всё равно показывали ссылку на оплату: он платил,
    # а после возврата сайт не находил заказ («Платёж не найден») и доступ
    # не выдавался. Теперь без записи в БД платёж вообще не создаётся.
    # FIX 01.11.2026 (прод-бага «Не удалось сохранить заказ»): таблицы
    # yookassa_payments создаёт routes/yookassa_pay._ensure_tables; на
    # PostgreSQL он ломался на ALTER users.has_diamond (колонка уже есть
    # от auto_migrate) — транзакция абортировалась, таблицы не создавались
    # либо оставались без beneficiary_user_id, и INSERT падал с 500 у
    # каждого покупателя. _ensure_tables переписан (каждая DDL в своей
    # транзакции), здесь дублируем вызов явно перед вставкой.
    from routes.yookassa_pay import _ensure_tables
    _ensure_tables()
    if switch_quote:
        from services.plan_switch import ensure_tables as _ensure_switch_tables, record_upgrade_order
        _ensure_switch_tables()
    try:
        db.session.execute(text(
            "INSERT INTO yookassa_payments "
            "(order_id, payment_id, user_id, item_code, amount_rub, status, confirmation_url, created_at, beneficiary_user_id) "  # noqa: E501
            "VALUES (:oid, NULL, :uid, :item, :amount, 'pending', NULL, :now, :ben)"
        ), {
            'oid': order_id, 'uid': current_user.id, 'item': plan,
            'amount': float(amount),
            'now': datetime.utcnow(),
            'ben': beneficiary_id,
        })
        if switch_quote:
            record_upgrade_order(order_id, target_id, current_user.id, switch_quote)
        elif price['discount_pct']:
            from routes.wish_survey import record_discount_order
            record_discount_order(order_id, current_user.id, plan, price['base'], amount)
        db.session.commit()
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.exception('[premium_pay] order insert failed (payment NOT created): %r', e)
        return jsonify({'error': 'Не удалось сохранить заказ. Платёж не создавался — деньги не списаны. Попробуйте ещё раз.'}), 500

    # ── Демо-режим (ЮKassa не настроена): платёж без списания ──────────
    if not cfg.get('configured'):
        demo_pid = f"demo_{order_id[:12]}"
        try:
            db.session.execute(text(
                "UPDATE yookassa_payments SET payment_id = :pid, status = 'succeeded' "
                "WHERE order_id = :oid"
            ), {'pid': demo_pid, 'oid': order_id})
            if switch_quote:
                from services.plan_switch import attach_payment_id
                attach_payment_id(order_id, demo_pid)
            db.session.commit()
        except Exception as e:  # noqa: BLE001
            db.session.rollback()
            logger.warning('[premium_pay] demo update failed: %r', e)
        if link_mode:
            demo_url = url_for('premium_pay.paylink_done', order_id=order_id,
                               demo=1, _external=True)
            return jsonify({'ok': True, 'demo': True, 'order_id': order_id,
                            'pay_url': demo_url, 'redirect': demo_url,
                            'amount': amount, 'title': info['title'],
                            'upgrade': bool(switch_quote)})
        return jsonify({'ok': True, 'demo': True, 'order_id': order_id,
                        'upgrade': bool(switch_quote),
                        'redirect': f"/payments/premium/return?order_id={order_id}&demo=1"})

    # ── Реальный платёж ЮKassa ──────────────────────────────────────────
    return_url = url_for('premium_pay.payment_return', order_id=order_id, _external=True)
    if switch_quote:
        from_short = PLAN_INFO[switch_quote['from_plan']]['short']
        item_desc = (
            f"Переход на {info['title']} с «{from_short}» "
            f"({switch_quote['remaining_days']} {switch_quote['remaining_days_word']})"
        )
        upgrade_meta = {
            "upgrade_from": switch_quote['from_plan'],
            "remaining_days": str(switch_quote['remaining_days']),
        }
    else:
        item_desc = f"{info['title']} (30 дней){discount_note}"
        upgrade_meta = {}

    if link_mode:
        # Платит родитель по ссылке, Premium получает ученик (владелец заказа).
        # Возврат — на публичную страницу «Оплата прошла» (родитель не входит
        # в аккаунт). Способ оплаты родителя НЕ сохраняем — без автосписаний.
        payload = {
            "amount": {"value": amount_str, "currency": "RUB"},
            "capture": True,
            "confirmation": {"type": "redirect",
                             "return_url": url_for('premium_pay.paylink_done',
                                                   order_id=order_id, _external=True)},
            "description": f"{item_desc} на FORMYLA для ученика @{nick_label}",
            "metadata": {
                "order_id": order_id,
                "user_id": str(current_user.id),
                "item": plan,
                "via": "parent_link",
                **upgrade_meta,
            },
        }
    elif beneficiary_id:
        # Подарочная покупка: платит взрослый, Premium получает ребёнок.
        # save_payment_method НЕ включаем — автопродление для подарков
        # не подключается (взрослый платит разово, без подписки).
        payload = {
            "amount": {"value": amount_str, "currency": "RUB"},
            "capture": True,
            "confirmation": {"type": "redirect", "return_url": return_url},
            "description": (
                f"{item_desc} на FORMYLA для ученика @{gift_label} — "
                f"оплачивает @{nick_label}"
            ),
            "metadata": {
                "order_id": order_id,
                "user_id": str(current_user.id),
                "item": plan,
                "for_user": str(beneficiary_id),
                **upgrade_meta,
            },
        }
    else:
        payload = {
            "amount": {"value": amount_str, "currency": "RUB"},
            "capture": True,
            "confirmation": {"type": "redirect", "return_url": return_url},
            # save_payment_method=True отклоняется ЮKassa с ошибкой
            # 'This store can't make recurring payments', пока у магазина
            # не включена опция рекуррентных платежей (см. _recurring_enabled).
            # H6: для разовой доплаты апгрейда НЕ подключаем автопродление.
            "save_payment_method": False if switch_quote else _recurring_enabled(),  # автопродление: ЮKassa сохранит способ оплаты
            "description": f"{item_desc} на FORMYLA — @{nick_label}",
            "metadata": {
                "order_id": order_id,
                "user_id": str(current_user.id),
                "item": plan,
                **upgrade_meta,
            },
        }
    if cfg.get('send_receipt'):
        customer_email = current_user.email if (current_user.email and '@' in current_user.email) else ''
        if customer_email:
            payload["receipt"] = {
                "customer": {"email": customer_email},
                "items": [{
                    "description": item_desc,
                    "quantity": "1.00",
                    "amount": {"value": amount_str, "currency": "RUB"},
                    "vat_code": 1,
                    "payment_mode": "full_payment",
                    "payment_subject": "service",
                }],
            }

    try:
        resp = requests.post(
            f"{YOOKASSA_API_BASE}/payments",
            auth=(cfg['shop_id'], cfg['secret_key']),
            headers={"Idempotence-Key": order_id, "Content-Type": "application/json"},
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            timeout=15,
        )
        yk = resp.json() if resp.content else {}
    except Exception as e:  # noqa: BLE001
        logger.exception('[premium_pay] yookassa request failed: %r', e)
        return jsonify({'error': 'Ошибка соединения с ЮKassa'}), 502

    if resp.status_code not in (200, 201):
        err = yk.get('description') or yk.get('code') or f'HTTP {resp.status_code}'
        logger.error('[premium_pay] yookassa rejected: %s', err)
        return jsonify({'error': f'ЮKassa отклонила платёж: {err}'}), 502

    confirmation_url = (yk.get('confirmation') or {}).get('confirmation_url')
    payment_id = yk.get('id')
    status = yk.get('status', 'pending')

    # Обновляем сохранённый заказ данными платежа (payment_id может прийти
    # и позже — вебхук допишет). Ошибка обновления не блокирует оплату.
    try:
        db.session.execute(text(
            "UPDATE yookassa_payments SET payment_id = COALESCE(:pid, payment_id), "
            "status = :st, confirmation_url = :curl WHERE order_id = :oid"
        ), {'pid': payment_id, 'st': status, 'curl': confirmation_url, 'oid': order_id})
        if switch_quote and payment_id:
            from services.plan_switch import attach_payment_id
            attach_payment_id(order_id, payment_id)
        db.session.commit()
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.warning('[premium_pay] payment row update failed order=%s: %r', order_id, e)

    if not confirmation_url:
        return jsonify({'error': 'ЮKassa не вернула ссылку на оплату'}), 502
    if link_mode:
        return jsonify({'ok': True, 'pay_url': confirmation_url, 'redirect': confirmation_url,
                        'amount': amount, 'title': info['title'], 'upgrade': bool(switch_quote)})
    return jsonify({'ok': True, 'redirect': confirmation_url, 'upgrade': bool(switch_quote)})


# ── PLAN_SWITCH_V1: бесплатный переход на более спокойный тариф ───────────

def _switch_csrf_ok() -> bool:
    from services.security import validate_csrf
    token = (request.headers.get('X-CSRF-Token')
             or request.headers.get('X-CSRFToken')
             or request.form.get('csrf_token'))
    if not token and request.is_json:
        token = (request.get_json(silent=True) or {}).get('csrf_token')
    return validate_csrf(token or '')


@premium_pay_bp.route('/payments/premium/switch', methods=['POST'])
@login_required
def switch_plan():
    """Бесплатный переход на более лёгкий тариф с сохранением даты окончания.

    M3: защищено CSRF-токеном.
    H4: доступно только самому владельцу подписки (нельзя понизить чужой тариф).
    """
    if free_access_enabled():
        return jsonify(ok=False, code='free_access', error=FREE_NOTICE), 403
    if not _switch_csrf_ok():
        return jsonify({'ok': False, 'error': 'Обновите страницу и попробуйте ещё раз.'}), 403

    data = request.get_json(silent=True) or {}
    plan = data.get('plan') or request.form.get('plan')
    if plan not in PLAN_INFO:
        return jsonify({'ok': False, 'error': 'Неизвестный тариф'}), 400

    for_user = data.get('for_user') or request.form.get('for_user')
    if _is_parent_or_teacher() or (for_user and str(for_user) != str(current_user.id)):
        return jsonify({
            'ok': False,
            'error': 'Перейти на более лёгкий тариф может только сам ученик в своём аккаунте.',
        }), 403

    _pilot_or_404()

    from services.plan_switch import execute_free_downgrade
    res = execute_free_downgrade(current_user.id, plan)
    if not res.get('ok'):
        return jsonify({'ok': False, 'error': res.get('error', 'Не удалось сменить тариф')}), res.get('status', 400)

    return jsonify({**res, 'redirect': '/schedule'})


# ── PARENT_PAYLINK_V1: ссылка на оплату для родителя ──────────────────────

PAYLINK_REUSE_MINUTES = 30


def _recent_paylink(user_id: int, plan: str, amount: int, switch_quote=None):
    """Недавняя неоплаченная ссылка ЮKassa того же ученика/тарифа/суммы.

    H7+L3: полные покупки никогда не переиспользуют апгрейд-ссылки, а повторное
    создание ссылки на апгрейд переиспользует незавершённую ссылку того же
    (source_subscription_id, to_plan, surcharge_rub) — без дублей заказов.
    """
    try:
        from datetime import timedelta
        since = datetime.utcnow() - timedelta(minutes=PAYLINK_REUSE_MINUTES)
        if switch_quote:
            with db.session.begin_nested():
                row = db.session.execute(text(
                    "SELECT p.confirmation_url FROM yookassa_payments p"
                    " JOIN premium_upgrade_orders u ON u.order_id = p.order_id"
                    " WHERE p.user_id = :uid AND p.item_code = :item AND p.amount_rub = :amt"
                    "   AND p.status = 'pending' AND p.paid_at IS NULL AND p.beneficiary_user_id IS NULL"
                    "   AND p.confirmation_url IS NOT NULL AND p.created_at >= :since"
                    "   AND p.confirmation_url NOT LIKE '%/payments/premium/return%'"
                    "   AND u.source_subscription_id = :sid AND u.to_plan = :item"
                    "   AND u.surcharge_rub = :surcharge"
                    " ORDER BY p.created_at DESC LIMIT 1"
                ), {
                    'uid': user_id,
                    'item': plan,
                    'amt': float(amount),
                    'since': since,
                    'sid': int(switch_quote['source_subscription_id']),
                    'surcharge': int(switch_quote['amount_rub']),
                }).fetchone()
            return row[0] if row and row[0] else None

        # Обычная (не апгрейд) ссылка: исключаем любые заказы из premium_upgrade_orders
        try:
            with db.session.begin_nested():
                row = db.session.execute(text(
                    "SELECT p.confirmation_url FROM yookassa_payments p"
                    " WHERE p.user_id = :uid AND p.item_code = :item AND p.amount_rub = :amt"
                    "   AND p.status = 'pending' AND p.paid_at IS NULL AND p.beneficiary_user_id IS NULL"
                    "   AND p.confirmation_url IS NOT NULL AND p.created_at >= :since"
                    "   AND p.confirmation_url NOT LIKE '%/payments/premium/return%'"
                    "   AND NOT EXISTS ("
                    "       SELECT 1 FROM premium_upgrade_orders u WHERE u.order_id = p.order_id"
                    "   )"
                    " ORDER BY p.created_at DESC LIMIT 1"
                ), {'uid': user_id, 'item': plan, 'amt': float(amount), 'since': since}).fetchone()
            return row[0] if row and row[0] else None
        except Exception:  # noqa: BLE001
            # Если таблицы premium_upgrade_orders ещё нет — fallback на исходный запрос
            with db.session.begin_nested():
                row = db.session.execute(text(
                    "SELECT confirmation_url FROM yookassa_payments"
                    " WHERE user_id = :uid AND item_code = :item AND amount_rub = :amt"
                    " AND status = 'pending' AND paid_at IS NULL AND beneficiary_user_id IS NULL"
                    " AND confirmation_url IS NOT NULL AND created_at >= :since"
                    " AND confirmation_url NOT LIKE '%/payments/premium/return%'"
                    " ORDER BY created_at DESC LIMIT 1"
                ), {'uid': user_id, 'item': plan, 'amt': float(amount), 'since': since}).fetchone()
            return row[0] if row and row[0] else None
    except Exception:  # noqa: BLE001
        return None


@premium_pay_bp.route('/pay/premium/done', methods=['GET'])
def paylink_done():
    """Публичная страница после оплаты по ссылке (родитель без входа).

    Статус берём только из API ЮKassa; активация — та же идемпотентная
    activate_premium_for_payment (захват paid_at), что и у вебхука.
    Показываем лишь имя ученика, тариф и срок — без других данных аккаунта.
    """
    order_id = (request.args.get('order_id') or '').strip()
    if not order_id or len(order_id) > 64:
        abort(404)
    row = None
    try:
        row = db.session.execute(text(
            "SELECT user_id, item_code, status, payment_id, amount_rub, beneficiary_user_id"
            " FROM yookassa_payments WHERE order_id = :oid LIMIT 1"
        ), {'oid': order_id}).fetchone()
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.warning('[premium_paylink] lookup failed: %r', e)
    if not row or row[1] not in PLAN_INFO or row[5]:
        return render_template('payments/premium_paylink.html', status='not_found',
                               info=None, student=None), 404

    student_id, plan, p_status, payment_id = int(row[0]), row[1], row[2], row[3]
    info = PLAN_INFO[plan]
    try:
        amount = int(round(float(row[4]))) if row[4] is not None else info['price_rub']
    except (TypeError, ValueError):
        amount = info['price_rub']
    student = _user_display_by_id(student_id) or 'ученик'
    cfg = _yk_config()

    is_demo = str(payment_id or '').startswith('demo_')
    if is_demo:
        ok = (not cfg.get('configured')) and request.args.get('demo') == '1' \
            and p_status == 'succeeded'
        p_status = 'succeeded' if ok else 'pending'
    elif cfg.get('configured') and payment_id:
        try:
            resp = requests.get(f"{YOOKASSA_API_BASE}/payments/{payment_id}",
                                auth=(cfg['shop_id'], cfg['secret_key']), timeout=10)
            if resp.status_code == 200:
                remote = resp.json() or {}
                p_status = remote.get('status') or p_status
                if p_status == 'succeeded' and not remote.get('paid'):
                    p_status = 'pending'
        except Exception as e:  # noqa: BLE001
            logger.warning('[premium_paylink] verify failed: %r', e)
            p_status = 'pending'
    else:
        p_status = 'pending'

    expires = None
    if p_status == 'succeeded':
        activate_premium_for_payment(student_id, plan, payment_id, order_id)
        expires = _top_premium_expires(student_id)
    from services.plan_switch import get_upgrade_order
    upgrade_order = get_upgrade_order(order_id=order_id, payment_id=payment_id)
    from_info = PLAN_INFO.get(upgrade_order['from_plan']) if upgrade_order else None
    return render_template('payments/premium_paylink.html', status=p_status,
                           info=info, student=student, amount=amount,
                           upgrade_order=upgrade_order, from_info=from_info,
                           expires=str(expires)[:10] if expires else None)


def _top_premium_expires(user_id):
    """Дата окончания самой поздней активной premium-подписки (для страницы)."""
    try:
        from services.subscription import get_subscription_service
        plan = get_subscription_service().get_user_plan(user_id)
        return plan.get('expires_at') if plan.get('is_premium') else None
    except Exception:  # noqa: BLE001
        return None


# ── Автопродление: вкл/выкл ────────────────────────────────────────────────

@premium_pay_bp.route('/payments/premium/auto-renew', methods=['POST'])
@login_required
def toggle_auto_renew():
    """Включить/выключить автопродление Premium.

    Идемпотентно: тело запроса {'enabled': true|false} задаёт желаемое
    состояние — повтор того же запроса не «переключает» обратно.
    Без тела — переключение текущего состояния.
    Выключение не трогает оплаченный период — доступ сохраняется до конца.
    Включение возможно только при сохранённом способе оплаты (после первой
    оплаты тарифа).
    """
    _pilot_or_404()
    from services.auto_renew import get_auto_renewal, set_enabled
    ar = get_auto_renewal(current_user.id)
    if not ar:
        return jsonify({'error': 'Автопродление недоступно: способ оплаты ещё не сохранён (он сохранится при первой оплате тарифа).'}), 400

    data = request.get_json(silent=True) or {}
    if isinstance(data.get('enabled'), bool):
        new_state = data['enabled']
    else:
        new_state = not bool(ar.get('enabled'))
    if new_state:
        from services.pilot import (
            subscription_purchases_disabled,
            purchase_notice,
        )
        if subscription_purchases_disabled():
            return jsonify({
                'ok': False,
                'code': 'purchases_disabled',
                'error': purchase_notice(),
            }), 403
    if new_state and not ar.get('payment_method_id'):
        return jsonify({'error': 'Некуда списывать: сохраните способ оплаты при оплате тарифа.'}), 400
    if set_enabled(current_user.id, new_state):
        return jsonify({'ok': True, 'enabled': new_state,
                        'message': 'Автопродление включено — Premium будет продлеваться сам каждые 30 дней.' if new_state
                                   else 'Автопродление отключено — доступ сохранится до конца оплаченного периода.'})
    return jsonify({'error': 'Не удалось изменить настройку, попробуйте ещё раз'}), 500


# ── Возврат с оплаты ────────────────────────────────────────────────────────

@premium_pay_bp.route('/payments/premium/return', methods=['GET'])
@login_required
def payment_return():
    order_id = request.args.get('order_id') or ''
    demo = request.args.get('demo') == '1'
    if not order_id:
        return redirect('/subscribe')

    # Платёж в базе
    row = None
    try:
        row = db.session.execute(text(
            "SELECT user_id, item_code, status, payment_id, beneficiary_user_id, amount_rub"
            " FROM yookassa_payments WHERE order_id = :oid LIMIT 1"
        ), {'oid': order_id}).fetchone()
    except Exception as e:  # noqa: BLE001
        logger.warning('[premium_pay] return lookup failed: %r', e)

    if not row:
        return render_template('payments/premium_result.html',
                               status='not_found', info=None, plan=None), 404

    p_user_id, item_code, p_status, payment_id = row[0], row[1], row[2], row[3]
    p_beneficiary = row[4] if len(row) > 4 else None
    # WISH_SURVEY_V1: на странице результата — фактическая сумма заказа (со скидкой).
    try:
        paid_amount = int(round(float(row[5]))) if len(row) > 5 and row[5] is not None else None
    except (TypeError, ValueError):
        paid_amount = None
    if p_user_id != current_user.id:
        abort(403)

    # Доступ: после открытия продажи — всем (пилот ИЛИ подарочный заказ
    # Premium — ребёнку — как раньше).
    from services.pilot import is_pilot_user, PILOT_OPEN_SALES
    if not (PILOT_OPEN_SALES or is_pilot_user(current_user.id) or p_beneficiary):
        abort(404)

    # PREMIUM_GIFT_V1: кому выдать Premium и как его показать на странице.
    beneficiary_id = int(p_beneficiary) if p_beneficiary else None
    target_id = beneficiary_id or current_user.id
    beneficiary_name = _user_display_by_id(beneficiary_id) if beneficiary_id else None

    plan = item_code if item_code in PLAN_INFO else None
    info = PLAN_INFO.get(plan) if plan else None

    from services.plan_switch import get_upgrade_order
    upgrade_order = get_upgrade_order(order_id=order_id, payment_id=payment_id)
    from_info = PLAN_INFO.get(upgrade_order['from_plan']) if upgrade_order else None

    # Демо-режим: активируем сразу
    if demo and p_status == 'succeeded':
        from services.auto_renew import get_auto_renewal, upsert_from_payment, handle_succeeded_payment
        # Единый финализатор: заказ автосписания продлевается контуром
        # продления (идемпотентно), первый платёж — обычной активацией
        # (activate_premium_for_payment тоже идемпотентен: атомарный захват
        # по paid_at не даст повторному вебхуку/возврату переписать срок).
        if plan and handle_succeeded_payment(order_id, payment_id, current_user.id, plan):
            result = {'ok': True}
        else:
            result = activate_premium_for_payment(current_user.id, plan, payment_id, order_id)
        expires = _top_premium_expires(target_id) or \
            ((result.get('result') or {}).get('expires_at') if result.get('ok') else None)
        if plan and not beneficiary_id and not upgrade_order:
            # Автопродление подключаем только для обычной (не подарочной и не
            # апгрейдной, H6) покупки — подарки и доплата не создают автосписание.
            upsert_from_payment(current_user.id, payment_id, plan)
        refund_needed = bool(
            (result.get('result') or {}).get('refund_needed') or result.get('refund_needed')
        )
        return render_template('payments/premium_result.html',
                               status='succeeded', info=info, plan=plan, paid_amount=paid_amount, demo=True,
                               expires=str(expires)[:16] if expires else None,
                               upgrade_order=upgrade_order, upgrade_from_info=from_info, from_info=from_info,
                               refund_needed=refund_needed,
                               auto_renew=get_auto_renewal(current_user.id) if not beneficiary_id else None,
                               recurring_enabled=_recurring_enabled(),
                               beneficiary=beneficiary_name)

    # Реальный платёж: перепроверяем статус в API ЮKassa
    cfg = _yk_config()
    if cfg.get('configured') and payment_id and not str(payment_id).startswith('demo_'):
        try:
            resp = requests.get(
                f"{YOOKASSA_API_BASE}/payments/{payment_id}",
                auth=(cfg['shop_id'], cfg['secret_key']),
                timeout=10,
            )
            if resp.status_code == 200:
                remote = resp.json() or {}
                p_status = remote.get('status') or p_status
        except Exception as e:  # noqa: BLE001
            logger.warning('[premium_pay] return verify failed: %r', e)

    if p_status == 'succeeded':
        # Единый финализатор (идемпотентность): заказ автосписания уже
        # продлевался контуром продления — не активируем повторно.
        # Первый платёж активируется с атомарным захватом по paid_at —
        # повторное открытие старой ссылки не перепишет оплаченный срок.
        from services.auto_renew import get_auto_renewal, upsert_from_payment, handle_succeeded_payment
        result = {}
        if plan and handle_succeeded_payment(order_id, payment_id, current_user.id, plan):
            expires = _top_premium_expires(target_id)
        else:
            result = activate_premium_for_payment(current_user.id, plan, payment_id, order_id)
            expires = _top_premium_expires(target_id) or \
                ((result.get('result') or {}).get('expires_at') if result.get('ok') else None)
        if plan and not beneficiary_id and not upgrade_order:
            # Автопродление подключаем только для обычной (не подарочной и не
            # апгрейдной, H6) покупки — подарки и доплата не создают автосписание.
            upsert_from_payment(current_user.id, payment_id, plan)
        refund_needed = bool(
            (result.get('result') or {}).get('refund_needed') or result.get('refund_needed')
        )
        return render_template('payments/premium_result.html',
                               status='succeeded', info=info, plan=plan, paid_amount=paid_amount,
                               expires=str(expires)[:16] if expires else None,
                               upgrade_order=upgrade_order, upgrade_from_info=from_info, from_info=from_info,
                               refund_needed=refund_needed,
                               auto_renew=get_auto_renewal(current_user.id) if not beneficiary_id else None,
                               recurring_enabled=_recurring_enabled(),
                               beneficiary=beneficiary_name)

    if p_status == 'canceled':
        return render_template('payments/premium_result.html',
                               status='canceled', info=info, plan=plan, paid_amount=paid_amount)

    return render_template('payments/premium_result.html',
                           status='pending', info=info, plan=plan, paid_amount=paid_amount)


def install_premium_pay(app, register=None) -> None:
    """Регистрация blueprint'а (вызывается из routes/__init__.py)."""
    if app.extensions.get('premium_pay_installed'):
        return
    app.extensions['premium_pay_installed'] = True
    if register is None:
        app.register_blueprint(premium_pay_bp)
    else:
        register(app, premium_pay_bp)
