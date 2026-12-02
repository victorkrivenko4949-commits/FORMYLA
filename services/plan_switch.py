# -*- coding: utf-8 -*-
"""services/plan_switch.py — Переход между тарифами Premium с пересчётом оставшихся дней.

Позволяет ученику (или родителю/учителю для привязанного ученика) сменить
активный оплаченный тариф на другой, сохраняя дату окончания текущей подписки:

  * Повышение тарифа (upgrade):
      «Лёгкий» (250 ₽) → «Спокойный» (500 ₽) или «Работяга» (800 ₽)
      «Спокойный» (500 ₽) → «Работяга» (800 ₽)
    Доплата = ROUND_HALF_UP((цена_нового - цена_текущего) * оставшиеся_дни / 30),
    минимум 1 ₽. Пример: 9 дней на «Лёгком», осталось 21 день → переход на
    «Спокойный» стоит (500 − 250) × 21 / 30 = 175 ₽, срок действия не меняется.

  * Понижение тарифа (downgrade):
      «Работяга» → «Спокойный» / «Лёгкий», «Спокойный» → «Лёгкий»
    Переход бесплатный (0 ₽), дата окончания подписки сохраняется,
    разница за текущий период не возвращается.

Ограничения безопасности:
  * Пробные (is_trial), бесплатные бета/гранты (is_beta_access), подписки
    от родителя/учителя по местам (payment_id LIKE 'seat:%') и легаси-тарифы
    (premium_monthly / premium_yearly) НЕ участвуют в переходе с пересчётом.
  * Скидка 30% за опрос (wish_survey) НЕ применяется к доплате и не сгорает.
  * Автопродление (premium_auto_renewals) при смене тарифа обновляется на
    НОВЫЙ тариф и его полную прайсовую цену (а не сумму доплаты).
  * Будущие строки подписок (started_at > now, например подарочная неделя
    или год Основателя) при смене тарифа НЕ затрагиваются.
"""
from __future__ import annotations

import logging
import math
import weakref
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import text

from models import db
from services.subscription import PLAN_LIMITS

logger = logging.getLogger(__name__)

SWITCHABLE_PLANS = ('premium_light', 'premium_calm', 'premium_intense')
BILLING_PERIOD_DAYS = 30
MIN_SWITCH_REMAINING_SECONDS = 3600  # минимум 1 час до конца текущей подписки

# По engine-экземпляру: в тестах с разными БД таблица создаётся в каждой.
_ENSURED_ENGINES: 'weakref.WeakSet' = weakref.WeakSet()


def plural_days(n: int) -> str:
    """Склонение слова «день» по-русски: 1 день, 2 дня, 5 дней, 21 день."""
    n = abs(int(n))
    mod100 = n % 100
    mod10 = n % 10
    if 11 <= mod100 <= 14:
        return 'дней'
    if mod10 == 1:
        return 'день'
    if 2 <= mod10 <= 4:
        return 'дня'
    return 'дней'


def _as_dt(val) -> Optional[datetime]:
    """Приводит datetime или ISO-строку (SQLite/PG) к naive UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is not None:
            return val.astimezone(timezone.utc).replace(tzinfo=None)
        return val
    s = str(val).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        try:
            return datetime.fromisoformat(s.replace(' ', 'T')[:19])
        except ValueError:
            return None


def ensure_tables() -> None:
    """Идемпотентно создаёт таблицу premium_upgrade_orders (SQLite + PostgreSQL).

    Каждая DDL-команда выполняется в собственной транзакции engine.begin(),
    чтобы ошибка одной команды никогда не абортировала общую сессию в PG.
    """
    try:
        engine = db.engine
    except Exception:  # noqa: BLE001
        return
    if engine in _ENSURED_ENGINES:
        return

    def _ddl(stmt: str, desc: str) -> bool:
        try:
            with engine.begin() as conn:
                conn.execute(text(stmt))
            return True
        except Exception as e:  # noqa: BLE001
            logger.debug('[plan_switch] ddl skip (%s): %r', desc, e)
            return False

    ok1 = _ddl(
        """
        CREATE TABLE IF NOT EXISTS premium_upgrade_orders (
            order_id VARCHAR(64) PRIMARY KEY,
            payment_id VARCHAR(128),
            user_id INTEGER NOT NULL,
            payer_user_id INTEGER NOT NULL,
            from_plan VARCHAR(64) NOT NULL,
            to_plan VARCHAR(64) NOT NULL,
            source_subscription_id INTEGER,
            target_expires_at TIMESTAMP NOT NULL,
            remaining_days INTEGER NOT NULL,
            surcharge_rub INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """,
        'premium_upgrade_orders',
    )
    ok2 = _ddl(
        """
        CREATE INDEX IF NOT EXISTS ix_premium_upgrade_orders_pid
        ON premium_upgrade_orders (payment_id)
        """,
        'ix_premium_upgrade_orders_pid',
    )
    if ok1 and ok2:
        try:
            _ENSURED_ENGINES.add(engine)
        except TypeError:
            pass


def _lock_user_row_pg(user_id: int) -> None:
    """Блокирует строку пользователя на PostgreSQL (SELECT ... FOR UPDATE)
    внутри открытой транзакции для сериализации параллельных смен тарифа.
    На SQLite запись и так сериализуется движком.
    """
    try:
        if db.engine.dialect.name != 'postgresql':
            return
        with db.session.begin_nested():
            db.session.execute(
                text("SELECT id FROM users WHERE id = :u FOR UPDATE"),
                {'u': int(user_id)},
            ).fetchone()
    except Exception as e:  # noqa: BLE001
        logger.debug('[plan_switch] user row lock skipped user=%s: %r', user_id, e)


def _has_inflight_renewal_attempt(user_id: int) -> bool:
    """Есть ли у пользователя незавершённая попытка автосписания
    (pending/applying/unknown). Пока идёт списание, менять тариф нельзя (B1/H1).
    """
    try:
        with db.session.begin_nested():
            row = db.session.execute(text(
                "SELECT a.id FROM premium_renewal_attempts a"
                " JOIN premium_auto_renewals r ON r.id = a.renewal_id"
                " WHERE r.user_id = :uid"
                "   AND a.status IN ('pending', 'applying', 'unknown')"
                " LIMIT 1"
            ), {'uid': int(user_id)}).fetchone()
        return row is not None
    except Exception:  # noqa: BLE001
        # Таблицы автопродления может не быть в минимальной тестовой БД
        return False


def get_active_switchable_subscription(
    user_id: int,
    now: Optional[datetime] = None,
    *,
    allow_if_inflight_or_future: bool = False,
) -> Optional[dict]:
    """Текущая активная ОПЛАЧЕННАЯ подписка из SWITCHABLE_PLANS или None.

    Возвращает None, если у пользователя нет активного Premium, либо его
    активная подписка — пробная (is_trial), бесплатная бета (is_beta_access),
    выдана по местам родителя/учителя (payment_id='seat:...'), либо легаси-тариф.
    Также блокирует смену (если не allow_if_inflight_or_future), пока есть
    незавершённое автосписание или уже оплаченный будущий период (B1/H1).
    """
    now = now or datetime.utcnow()
    try:
        with db.session.begin_nested():
            rows = db.session.execute(text(
                "SELECT id, plan, started_at, expires_at, payment_id,"
                "       amount_rub, is_beta_access, is_trial"
                " FROM subscriptions"
                " WHERE user_id = :u AND status = 'active'"
                " ORDER BY id DESC"
            ), {'u': int(user_id)}).fetchall()
    except Exception as e:  # noqa: BLE001
        logger.warning('[plan_switch] lookup failed user=%s: %r', user_id, e)
        return None

    # Проверяем, есть ли уже оплаченный будущий период (например, раннее
    # автопродление в окне E-2ч..E) — пока он есть, смена тарифа отключена (H1).
    active_row = None
    has_future_paid = False
    for r in rows:
        plan = str(r[1] or '')
        if not plan.startswith('premium'):
            continue
        started = _as_dt(r[2])
        expires = _as_dt(r[3])
        if expires is None or expires <= now:
            continue
        if started is not None and started > now:
            if not bool(r[6]) and not bool(r[7]):  # не бета и не триал
                has_future_paid = True
            continue
        if active_row is None:
            active_row = (r, started, expires)

    if active_row is None:
        return None
    if not allow_if_inflight_or_future:
        if has_future_paid or _has_inflight_renewal_attempt(user_id):
            return None

    r, started, expires = active_row
    sub_id, plan, _, _, payment_id, amount_rub, is_beta, is_trial = r

    if plan not in SWITCHABLE_PLANS:
        return None
    if bool(is_trial) or bool(is_beta):
        return None
    if str(payment_id or '').startswith('seat:'):
        return None

    remaining_seconds = (expires - now).total_seconds()
    if remaining_seconds <= 0:
        return None

    remaining_days = max(1, math.ceil(remaining_seconds / 86400.0))
    return {
        'id': int(sub_id),
        'plan': plan,
        'started_at': started,
        'expires_at': expires,
        'payment_id': payment_id,
        'amount_rub': int(amount_rub) if amount_rub is not None else PLAN_LIMITS[plan]['price_rub'],
        'price_rub': int(PLAN_LIMITS[plan]['price_rub']),
        'remaining_seconds': remaining_seconds,
        'remaining_days': remaining_days,
    }


def calc_upgrade_surcharge(from_plan: str, to_plan: str, remaining_days: int) -> int:
    """Точный расчёт доплаты в рублях за оставшиеся дни (ROUND_HALF_UP, >= 1 ₽)."""
    if from_plan not in SWITCHABLE_PLANS or to_plan not in SWITCHABLE_PLANS:
        raise ValueError(f'Unsupported plans: {from_plan} -> {to_plan}')
    from_price = int(PLAN_LIMITS[from_plan]['price_rub'])
    to_price = int(PLAN_LIMITS[to_plan]['price_rub'])
    diff = to_price - from_price
    if diff <= 0:
        raise ValueError(f'Not an upgrade: {from_plan} ({from_price}) -> {to_plan} ({to_price})')
    days = int(remaining_days)
    if days < 1:
        raise ValueError(f'remaining_days must be >= 1, got {days}')

    raw = (Decimal(diff) * Decimal(days)) / Decimal(BILLING_PERIOD_DAYS)
    rounded = int(raw.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    return max(1, rounded)


def _build_quote(sub: dict, target_plan: str) -> dict:
    from_plan = sub['plan']
    from_price = sub['price_rub']
    to_price = int(PLAN_LIMITS[target_plan]['price_rub'])
    expires_at = sub['expires_at']
    remaining_days = sub['remaining_days']
    base = {
        'from_plan': from_plan,
        'to_plan': target_plan,
        'from_price': from_price,
        'to_price': to_price,
        'price_diff': to_price - from_price,
        'remaining_days': remaining_days,
        'remaining_days_word': plural_days(remaining_days),
        'expires_at': expires_at,
        'expires_iso': expires_at.isoformat(),
        'expires_human': expires_at.strftime('%d.%m.%Y'),
        'source_subscription_id': sub['id'],
    }
    if from_plan == target_plan:
        return {**base, 'mode': 'same', 'amount_rub': 0}

    if sub['remaining_seconds'] < MIN_SWITCH_REMAINING_SECONDS:
        return {**base, 'mode': 'expiring_soon', 'amount_rub': 0}

    if to_price > from_price:
        surcharge = calc_upgrade_surcharge(from_plan, target_plan, remaining_days)
        return {**base, 'mode': 'upgrade', 'amount_rub': surcharge}

    return {**base, 'mode': 'downgrade', 'amount_rub': 0}


def quote_plan_switch(
    user_id: int, target_plan: str, now: Optional[datetime] = None
) -> Optional[dict]:
    """Рассчитать условия перехода user_id на target_plan.

    Возвращает dict с mode in ('upgrade', 'downgrade', 'same', 'expiring_soon')
    или None, если переход неприменим (нет оплаченной switchable-подписки).
    """
    if target_plan not in SWITCHABLE_PLANS:
        return None
    sub = get_active_switchable_subscription(user_id, now=now)
    if sub is None:
        return None
    return _build_quote(sub, target_plan)


def quotes_for_user(user_id: int, now: Optional[datetime] = None) -> dict:
    """Словарь {plan_code: quote} для всех SWITCHABLE_PLANS за один запрос в БД.

    Если у пользователя нет активной switchable-подписки — пустой dict {}.
    """
    sub = get_active_switchable_subscription(user_id, now=now)
    if sub is None:
        return {}
    return {code: _build_quote(sub, code) for code in SWITCHABLE_PLANS}


def record_upgrade_order(
    order_id: str,
    user_id: int,
    payer_user_id: int,
    quote: dict,
    payment_id: Optional[str] = None,
) -> None:
    """Сохраняет параметры заказа апгрейда (в текущей транзакции вызывающего)."""
    ensure_tables()
    db.session.execute(text(
        "INSERT INTO premium_upgrade_orders"
        " (order_id, payment_id, user_id, payer_user_id, from_plan, to_plan,"
        "  source_subscription_id, target_expires_at, remaining_days, surcharge_rub, created_at)"
        " VALUES (:oid, :pid, :uid, :payer, :fp, :tp, :sid, :exp, :days, :amt, :now)"
    ), {
        'oid': order_id,
        'pid': payment_id,
        'uid': int(user_id),
        'payer': int(payer_user_id),
        'fp': quote['from_plan'],
        'tp': quote['to_plan'],
        'sid': quote.get('source_subscription_id'),
        'exp': quote['expires_at'],
        'days': int(quote['remaining_days']),
        'amt': int(quote['amount_rub']),
        'now': datetime.utcnow(),
    })


def attach_payment_id(order_id: str, payment_id: Optional[str]) -> None:
    """Привязывает payment_id ЮKassa к заказу апгрейда."""
    if not order_id or not payment_id:
        return
    ensure_tables()
    try:
        db.session.execute(text(
            "UPDATE premium_upgrade_orders SET payment_id = :pid WHERE order_id = :oid"
        ), {'pid': payment_id, 'oid': order_id})
    except Exception as e:  # noqa: BLE001
        logger.warning('[plan_switch] attach_payment_id failed order=%s: %r', order_id, e)


def get_upgrade_order(
    order_id: Optional[str] = None,
    payment_id: Optional[str] = None,
    *,
    raise_on_error: bool = False,
) -> Optional[dict]:
    """Находит метаданные заказа апгрейда по order_id или payment_id.

    При raise_on_error=True пробрасывает ошибки БД (fail-closed для активации, H2).
    В обычном режиме использует SAVEPOINT, чтобы не сбрасывать внешнюю транзакцию (M1).
    """
    if not order_id and not payment_id:
        return None
    ensure_tables()
    try:
        with db.session.begin_nested():
            resolved_oid = order_id
            if not resolved_oid and payment_id:
                r_ord = db.session.execute(text(
                    "SELECT order_id FROM yookassa_payments WHERE payment_id = :pid LIMIT 1"
                ), {'pid': payment_id}).fetchone()
                if r_ord and r_ord[0]:
                    resolved_oid = str(r_ord[0])

            row = db.session.execute(text(
                "SELECT order_id, payment_id, user_id, payer_user_id, from_plan, to_plan,"
                "       source_subscription_id, target_expires_at, remaining_days, surcharge_rub"
                " FROM premium_upgrade_orders"
                " WHERE (:oid != '' AND order_id = :oid)"
                "    OR (:pid != '' AND payment_id = :pid)"
                " LIMIT 1"
            ), {'oid': resolved_oid or '', 'pid': payment_id or ''}).fetchone()
        if not row:
            return None
        target_exp = _as_dt(row[7])
        if target_exp is None:
            if raise_on_error:
                raise ValueError(f'Corrupt target_expires_at for upgrade order {row[0]}')
            return None
        return {
            'order_id': row[0],
            'payment_id': row[1],
            'user_id': int(row[2]),
            'payer_user_id': int(row[3]),
            'from_plan': row[4],
            'to_plan': row[5],
            'source_subscription_id': int(row[6]) if row[6] is not None else None,
            'target_expires_at': target_exp,
            'remaining_days': int(row[8]),
            'surcharge_rub': int(row[9]),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning('[plan_switch] get_upgrade_order failed: %r', e)
        if raise_on_error:
            raise
        return None


def _sync_auto_renew_plan(
    user_id: int, new_plan: str, expires_at: datetime, now: datetime
) -> None:
    """Обновляет тариф и ПОЛНУЮ прайсовую цену автопродления (если оно есть).

    H1: next_charge_at НИКОГДА не сдвигается назад — берётся максимум из
    текущего next_charge_at, всех активных подписок пользователя и нового expires_at.
    Оборачиваем в SAVEPOINT (begin_nested), чтобы отсутствие таблицы
    premium_auto_renewals в минимальной тестовой БД не абортировало внешнюю
    транзакцию PostgreSQL.
    """
    full_price = float(PLAN_LIMITS[new_plan]['price_rub'])
    try:
        with db.session.begin_nested():
            ar_row = db.session.execute(text(
                "SELECT next_charge_at FROM premium_auto_renewals"
                " WHERE user_id = :uid LIMIT 1"
            ), {'uid': int(user_id)}).fetchone()
            if not ar_row:
                return
            candidates = [expires_at]
            cur_nxt = _as_dt(ar_row[0])
            if cur_nxt is not None:
                candidates.append(cur_nxt)
            sub_rows = db.session.execute(text(
                "SELECT expires_at FROM subscriptions"
                " WHERE user_id = :uid AND status = 'active'"
            ), {'uid': int(user_id)}).fetchall()
            for sr in sub_rows:
                sdt = _as_dt(sr[0])
                if sdt is not None:
                    candidates.append(sdt)
            safe_next = max(candidates)
            db.session.execute(text(
                "UPDATE premium_auto_renewals"
                " SET plan = :plan, price_rub = :price, next_charge_at = :exp,"
                "     updated_at = :now"
                " WHERE user_id = :uid"
            ), {
                'plan': new_plan,
                'price': full_price,
                'exp': safe_next,
                'now': now,
                'uid': int(user_id),
            })
    except Exception as e:  # noqa: BLE001
        logger.debug('[plan_switch] auto_renew sync skipped user=%s: %r', user_id, e)


def apply_plan_switch_in_tx(
    user_id: int,
    new_plan: str,
    target_expires_at: datetime,
    payment_id: str,
    amount_rub: int,
    now: Optional[datetime] = None,
    *,
    sync_auto_renew: bool = True,
    min_days_if_late: int = 1,
) -> dict:
    """Переключает тариф внутри уже открытой транзакции (НЕ коммитит сам).

    * Блокирует строку пользователя на PG (FOR UPDATE) против гонок (M2).
    * Помечает 'superseded' только действующие прямо сейчас строки
      (started_at IS NULL OR started_at <= now), не трогая будущие периоды.
    * Сохраняет точную дату окончания target_expires_at (при опоздавшем
      вебхуке после истечения начисляет оплаченные min_days_if_late дней, M5).
    * Обновляет users.current_plan / plan_expires_at и (если sync_auto_renew=True,
      т.е. не подарочная покупка, H5) premium_auto_renewals без сдвига даты назад.
    """
    if new_plan not in SWITCHABLE_PLANS:
        raise ValueError(f'Unsupported switch plan: {new_plan}')

    now = now or datetime.utcnow()
    target_exp = _as_dt(target_expires_at)
    if target_exp is None:
        raise ValueError('target_expires_at is required')

    _lock_user_row_pg(user_id)

    # Защита от опоздавшей оплаты (M5): если платёж дошёл чуть позже исходного
    # expires_at, пользователь получает оплаченные remaining_days (от 1 до 30).
    late_floor_days = max(1, min(int(min_days_if_late or 1), BILLING_PERIOD_DAYS))
    if target_exp <= now:
        effective_expires = now + timedelta(days=late_floor_days)
    else:
        effective_expires = max(target_exp, now + timedelta(days=1))

    # Находим текущие (не будущие) активные строки подписки
    rows = db.session.execute(text(
        "SELECT id, started_at FROM subscriptions"
        " WHERE user_id = :u AND status = 'active'"
    ), {'u': int(user_id)}).fetchall()

    ids_to_supersede = []
    for r in rows:
        st = _as_dt(r[1])
        if st is None or st <= now:
            ids_to_supersede.append(int(r[0]))

    for sid in ids_to_supersede:
        db.session.execute(text(
            "UPDATE subscriptions SET status = 'superseded' WHERE id = :id"
        ), {'id': sid})

    db.session.execute(text(
        "INSERT INTO subscriptions"
        " (user_id, plan, status, started_at, expires_at,"
        "  payment_id, amount_rub, is_beta_access, is_trial, created_at)"
        " VALUES (:u, :plan, 'active', :start, :exp, :pid, :amt, :beta, :trial, :now)"
    ), {
        'u': int(user_id),
        'plan': new_plan,
        'start': now.isoformat(),
        'exp': effective_expires.isoformat(),
        'pid': payment_id,
        'amt': int(amount_rub),
        'beta': False,
        'trial': False,
        'now': now.isoformat(),
    })

    try:
        with db.session.begin_nested():
            db.session.execute(text(
                "UPDATE users SET current_plan = 'premium', plan_expires_at = :exp"
                " WHERE id = :u"
            ), {'exp': effective_expires.isoformat(), 'u': int(user_id)})
    except Exception:  # noqa: BLE001
        pass

    if sync_auto_renew:
        _sync_auto_renew_plan(user_id, new_plan, effective_expires, now)

    limits = PLAN_LIMITS[new_plan]
    return {
        'plan': new_plan,
        'display_name': limits['display_name'],
        'expires_at': effective_expires.isoformat(),
        'is_beta': False,
        'switched': True,
    }


def execute_free_downgrade(
    user_id: int, target_plan: str, now: Optional[datetime] = None
) -> dict:
    """Атомарно выполняет бесплатный переход на более лёгкий тариф.

    Возвращает {'ok': True, ...} либо {'ok': False, 'error': ..., 'status': int}.
    """
    if target_plan not in SWITCHABLE_PLANS:
        return {'ok': False, 'error': 'Неизвестный тариф', 'status': 400}

    now = now or datetime.utcnow()
    try:
        _lock_user_row_pg(user_id)
        quote = quote_plan_switch(user_id, target_plan, now=now)
        if quote is None:
            db.session.rollback()
            return {
                'ok': False,
                'error': 'Нет активной оплаченной подписки для смены тарифа.',
                'status': 409,
            }
        if quote['mode'] == 'same':
            db.session.rollback()
            return {
                'ok': False,
                'error': 'Этот тариф уже подключён.',
                'status': 409,
            }
        if quote['mode'] == 'expiring_soon':
            db.session.rollback()
            return {
                'ok': False,
                'error': 'Подписка истекает менее чем через час — скоро можно оформить новый тариф.',
                'status': 409,
            }
        if quote['mode'] != 'downgrade':
            db.session.rollback()
            return {
                'ok': False,
                'error': 'Для перехода на более интенсивный тариф нужна доплата на странице оплаты.',
                'status': 400,
            }

        pid = f"switch:{quote['source_subscription_id']}:{quote['from_plan']}->{target_plan}"
        res = apply_plan_switch_in_tx(
            user_id=user_id,
            new_plan=target_plan,
            target_expires_at=quote['expires_at'],
            payment_id=pid,
            amount_rub=0,
            now=now,
            sync_auto_renew=True,
        )
        db.session.commit()
        logger.info(
            '[plan_switch] free downgrade user=%s %s -> %s until %s',
            user_id, quote['from_plan'], target_plan, res['expires_at'],
        )
        return {
            'ok': True,
            'plan': target_plan,
            'from_plan': quote['from_plan'],
            'display_name': res['display_name'],
            'expires_at': res['expires_at'],
            'expires_human': quote['expires_human'],
            'remaining_days': quote['remaining_days'],
        }
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.error('[plan_switch] downgrade failed user=%s: %r', user_id, e)
        return {'ok': False, 'error': 'Не удалось сменить тариф, попробуйте позже.', 'status': 500}
