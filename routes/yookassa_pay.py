# -*- coding: utf-8 -*-
"""
routes/yookassa_pay.py — YOOKASSA_DIAMOND_V1 (22.10.2026).

Интеграция ЮKassa для покупки значка алмаза (💎) после ника за 10 ₽.
Доступна ТОЛЬКО для администраторов: victor и lavrik.
Для всех остальных пользователей сайт остаётся полностью бесплатным без кнопок оплаты.

Возможности:
  * POST /payments/yookassa/buy-diamond   — создание платежа 10.00 ₽ в ЮKassa (redirect)
  * GET  /payments/yookassa/return        — возврат после оплаты, проверка статуса в API ЮKassa и выдача 💎
  * POST /api/payments/yookassa/webhook   — приём HTTP-уведомлений payment.succeeded от ЮKassa
  * POST /webhooks/yookassa               — алиас вебхука
  * POST /payments/yookassa/save-config   — сохранение Shop ID и Секретного ключа из профиля админа
  * POST /payments/yookassa/toggle-diamond — ручное переключение/сброс 💎 для повторных тестов
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime

import requests
from flask import Blueprint, abort, flash, jsonify, redirect, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import text

logger = logging.getLogger(__name__)

yookassa_pay_bp = Blueprint("yookassa_pay", __name__)

DIAMOND_PRICE_RUB = "10.00"
YOOKASSA_API_BASE = "https://api.yookassa.ru/v3"

_TABLES_ENSURED = False


def is_diamond_admin(user) -> bool:
    """Настройка ключей ЮKassa доступна ТОЛЬКО админам victor и lavrik."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_guest", False):
        return False
    if getattr(user, "id", None) == 1:
        return True
    email = (getattr(user, "email", None) or "").strip().lower()
    if email in ("kr1venkovictor@yandex.ru", "victor.krivenko.4949@gmail.com"):
        return True
    nick = (getattr(user, "nickname", None) or "").strip().lower()
    if nick in ("victor", "victorkrivenko", "lavrik", "damian.pakhonin.13"):
        return True
    return False


def is_diamond_buyer(user) -> bool:
    """Покупка 💎 видна админам (victor, lavrik) и тестовому аккаунту проверки ЮKassa (yookassa@formyla.net)."""
    if is_diamond_admin(user):
        return True
    if not user or not getattr(user, "is_authenticated", False):
        return False
    email = (getattr(user, "email", None) or "").strip().lower()
    return email == "yookassa@formyla.net"


def _ensure_tables() -> None:
    """Создаёт таблицы yookassa_config и yookassa_payments (идемпотентно).

    FIX 01.11.2026 (ошибка с прода «Не удалось сохранить заказ»): в
    PostgreSQL ошибка любой команды абортирует ВСЮ транзакцию — команды
    после сбоя (и сам COMMIT) падают с InFailedSqlTransaction, а CREATE
    TABLE из неё откатываются. Прежняя версия держала CREATE TABLE и оба
    ALTER в ОДНОМ engine.begin(): если users.has_diamond уже существовала
    (её создаёт auto_migrate из модели), первый ALTER абортировал
    транзакцию, таблицы платежей не создавались либо оставались без
    beneficiary_user_id — и INSERT заказа в create_payment падал с 500
    «Не удалось сохранить заказ» у каждого покупателя.

    Теперь каждая команда DDL идёт в СВОЕЙ транзакции: сбой любой из них
    (например, «объект уже существует») не влияет на остальные. Работает
    одинаково на SQLite и PostgreSQL.

    Без engine.begin() — SQLAlchemy raw SQL в PG неявно стартует
    транзакцию в уже открытой сессии и rollback дергает всю сессию, а не
    конкретную команду.
    """
    global _TABLES_ENSURED
    if _TABLES_ENSURED:
        return
    try:
        from models import db

        engine_name = db.engine.dialect.name
        is_pg = engine_name == "postgresql"

        def _ddl(stmt: str, desc: str) -> None:
            """Одна DDL-команда в своей транзакции: ошибка любой из них
            (например, «объект уже существует») не абортирует остальные."""
            try:
                with db.engine.begin() as conn:
                    conn.execute(text(stmt))
            except Exception as e:  # noqa: BLE001
                # Самая частая причина — объект уже существует: штатно.
                logger.debug("[yookassa_pay] _ensure_tables skip (%s): %r",
                             desc, e)

        # 1. Таблица настроек ЮKassa
        _ddl(
            """
            CREATE TABLE IF NOT EXISTS yookassa_config (
                config_key VARCHAR(64) PRIMARY KEY,
                config_value TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            'yookassa_config')

        # 2. Таблица платежей ЮKassa
        id_col = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
        _ddl(
            f"""
            CREATE TABLE IF NOT EXISTS yookassa_payments (
                id {id_col},
                order_id VARCHAR(64) UNIQUE NOT NULL,
                payment_id VARCHAR(128),
                user_id INTEGER NOT NULL,
                item_code VARCHAR(64) NOT NULL DEFAULT 'diamond_badge',
                amount_rub NUMERIC(10, 2) NOT NULL DEFAULT 10.00,
                status VARCHAR(32) NOT NULL DEFAULT 'pending',
                confirmation_url TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                paid_at TIMESTAMP
            )
            """,
            'yookassa_payments')

        # 3. Колонка has_diamond в users (если колонки ещё нет)
        bool_default = "BOOLEAN NOT NULL DEFAULT FALSE" if is_pg else "BOOLEAN NOT NULL DEFAULT 0"
        _ddl(f"ALTER TABLE users ADD COLUMN has_diamond {bool_default}",
             'users.has_diamond')

        # 4. PREMIUM_GIFT_V1: получатель Premium в подарочных заказах
        # (родитель/учитель платит — Premium получает ребёнок).
        _ddl("ALTER TABLE yookassa_payments ADD COLUMN beneficiary_user_id "
             "INTEGER", 'yookassa_payments.beneficiary_user_id')

        _TABLES_ENSURED = True
    except Exception as e:
        logger.warning("[yookassa_pay] _ensure_tables warning: %r", e)


def get_yookassa_config() -> dict:
    """Возвращает {'shop_id': str, 'secret_key': str, 'send_receipt': bool, 'source': str}."""
    _ensure_tables()
    db_vals = {}
    try:
        from models import db

        rows = db.session.execute(text("SELECT config_key, config_value FROM yookassa_config")).fetchall()
        for k, v in rows:
            if v is not None and str(v).strip():
                db_vals[str(k)] = str(v).strip()
    except Exception:
        try:
            from models import db

            db.session.rollback()
        except Exception:
            pass

    shop_id = db_vals.get("shop_id") or (os.environ.get("YOOKASSA_SHOP_ID") or "").strip()
    secret_key = db_vals.get("secret_key") or (os.environ.get("YOOKASSA_SECRET_KEY") or "").strip()
    send_receipt_raw = db_vals.get("send_receipt") or (os.environ.get("YOOKASSA_SEND_RECEIPT") or "0").strip()
    send_receipt = send_receipt_raw in ("1", "true", "True", "yes")

    source = "db" if ("shop_id" in db_vals and "secret_key" in db_vals) else ("env" if (shop_id and secret_key) else "none")
    is_test = secret_key.startswith("test_") if secret_key else False
    return {
        "shop_id": shop_id,
        "secret_key": secret_key,
        "send_receipt": send_receipt,
        "configured": bool(shop_id and secret_key),
        "is_test": is_test,
        "source": source,
    }


def get_recent_payments(user_id: int, limit: int = 5) -> list[dict]:
    _ensure_tables()
    try:
        from models import db

        rows = db.session.execute(
            text(
                """
                SELECT order_id, payment_id, amount_rub, status, created_at, paid_at
                FROM yookassa_payments
                WHERE user_id = :uid
                ORDER BY id DESC
                LIMIT :lim
                """
            ),
            {"uid": int(user_id), "lim": int(limit)},
        ).fetchall()
        result = []
        for r in rows:
            result.append(
                {
                    "order_id": r[0],
                    "payment_id": r[1] or "—",
                    "amount_rub": float(r[2] or 10.0),
                    "status": r[3] or "pending",
                    "created_at": str(r[4])[:16] if r[4] else "",
                    "paid_at": str(r[5])[:16] if r[5] else "",
                }
            )
        return result
    except Exception:
        try:
            from models import db

            db.session.rollback()
        except Exception:
            pass
        return []


def _activate_diamond_for_user(user_id: int, payment_id: str | None = None, order_id: str | None = None) -> bool:
    """Выдаёт значок 💎 пользователю и логирует событие payment_success (идемпотентно)."""
    _ensure_tables()
    try:
        from models import User, db

        user = User.query.get(int(user_id))
        if not user:
            return False
        user.has_diamond = True
        now = datetime.utcnow()
        if order_id:
            db.session.execute(
                text(
                    """
                    UPDATE yookassa_payments
                    SET status = 'succeeded', paid_at = COALESCE(paid_at, :now),
                        payment_id = COALESCE(:pid, payment_id)
                    WHERE order_id = :oid
                    """
                ),
                {"now": now, "pid": payment_id, "oid": order_id},
            )
        elif payment_id:
            db.session.execute(
                text(
                    """
                    UPDATE yookassa_payments
                    SET status = 'succeeded', paid_at = COALESCE(paid_at, :now)
                    WHERE payment_id = :pid
                    """
                ),
                {"now": now, "pid": payment_id},
            )
        db.session.commit()

        # Логируем в аналитику воронки (отображается в /admin/stats -> Платежи)
        try:
            from services.funnel import payment_success

            payment_success(
                user_id=int(user_id),
                plan_code="diamond_badge",
                amount=10.0,
                payment_id=payment_id or order_id,
                props={"item": "diamond_badge", "nickname": user.nickname},
            )
        except Exception as fe:
            logger.warning("[yookassa_pay] funnel.payment_success warning: %r", fe)

        return True
    except Exception as e:
        try:
            from models import db

            db.session.rollback()
        except Exception:
            pass
        logger.exception("[yookassa_pay] _activate_diamond_for_user failed: %r", e)
        return False


@yookassa_pay_bp.route("/payments/yookassa/save-config", methods=["POST"])
@login_required
def save_config():
    """Сохранение Shop ID и Секретного ключа ЮKassa (только для админов)."""
    try:
        if not is_diamond_admin(current_user):
            return jsonify({"ok": False, "error": "forbidden"}), 403
    except Exception as ae:
        logger.exception("[yookassa_pay] is_diamond_admin failed: %r", ae)
        return jsonify({"ok": False, "error": "forbidden"}), 403

    from models import db

    shop_id = (request.form.get("shop_id") or "").strip()
    secret_key = (request.form.get("secret_key") or "").strip()
    send_receipt = "1" if request.form.get("send_receipt") in ("1", "on", "true") else "0"

    if not shop_id or not secret_key:
        return jsonify({"ok": False, "error": "missing_shop_id_or_secret"}), 400

    # ORM: используем db.engine напрямую (autocommit для DDL и DML)
    try:
        with db.engine.begin() as conn:
            # Убедимся, что таблица существует
            conn.execute(text(
                "CREATE TABLE IF NOT EXISTS yookassa_config ("
                "config_key VARCHAR(64) PRIMARY KEY, "
                "config_value TEXT, "
                "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
            ))
            # Upsert через INSERT ... ON CONFLICT (PostgreSQL)
            try:
                conn.execute(text(
                    "INSERT INTO yookassa_config (config_key, config_value, updated_at) "
                    "VALUES (:k, :v, NOW()) "
                    "ON CONFLICT (config_key) DO UPDATE SET config_value = :v, updated_at = NOW()"
                ), {"k": "shop_id", "v": shop_id})
                conn.execute(text(
                    "INSERT INTO yookassa_config (config_key, config_value, updated_at) "
                    "VALUES (:k, :v, NOW()) "
                    "ON CONFLICT (config_key) DO UPDATE SET config_value = :v, updated_at = NOW()"
                ), {"k": "secret_key", "v": secret_key})
                conn.execute(text(
                    "INSERT INTO yookassa_config (config_key, config_value, updated_at) "
                    "VALUES (:k, :v, NOW()) "
                    "ON CONFLICT (config_key) DO UPDATE SET config_value = :v, updated_at = NOW()"
                ), {"k": "send_receipt", "v": send_receipt})
            except Exception:
                # Fallback для SQLite (без ON CONFLICT)
                for k, v in (("shop_id", shop_id), ("secret_key", secret_key), ("send_receipt", send_receipt)):
                    existing = conn.execute(
                        text("SELECT config_key FROM yookassa_config WHERE config_key = :k"),
                        {"k": k}
                    ).fetchone()
                    if existing:
                        conn.execute(
                            text("UPDATE yookassa_config SET config_value = :v WHERE config_key = :k"),
                            {"v": v, "k": k}
                        )
                    else:
                        conn.execute(
                            text("INSERT INTO yookassa_config (config_key, config_value) VALUES (:k, :v)"),
                            {"k": k, "v": v}
                        )
    except Exception as de:
        logger.exception("[yookassa_pay] DB write failed: %r", de)
        return jsonify({"ok": False, "error": str(de)}), 500

    # Проверим ключи через GET /v3/me
    verify_status = "not_checked"
    try:
        resp = requests.get(
            f"{YOOKASSA_API_BASE}/me",
            auth=(shop_id, secret_key),
            timeout=10,
        )
        if resp.status_code == 200:
            me_data = resp.json() or {}
            verify_status = "test_shop" if me_data.get("test") else "live_shop"
        else:
            verify_status = f"http_{resp.status_code}"
    except Exception as e:
        verify_status = f"error: {e}"

    return jsonify({"ok": True, "status": verify_status, "shop_id": shop_id}), 200


@yookassa_pay_bp.route("/payments/yookassa/buy-diamond", methods=["POST"])
@login_required
def buy_diamond():
    if not is_diamond_buyer(current_user):
        abort(403)
    from services.free_access import FREE_NOTICE, free_access_enabled
    if free_access_enabled():
        return jsonify(ok=False, code='free_access', error=FREE_NOTICE), 403
    _ensure_tables()
    cfg = get_yookassa_config()
    if not cfg["configured"]:
        flash("Сначала укажите Shop ID и Секретный ключ ЮKassa в блоке настройки ниже.", "warning")
        return redirect(url_for("profile"))

    order_id = uuid.uuid4().hex
    return_url = url_for("yookassa_pay.payment_return", order_id=order_id, _external=True)
    nick_label = current_user.nickname or current_user.display_name or f"id={current_user.id}"

    payload = {
        "amount": {
            "value": DIAMOND_PRICE_RUB,
            "currency": "RUB",
        },
        "capture": True,
        "confirmation": {
            "type": "redirect",
            "return_url": return_url,
        },
        "description": f"Значок алмаза 💎 после ника (@{nick_label}) на FORMYLA",
        "metadata": {
            "order_id": order_id,
            "user_id": str(current_user.id),
            "item": "diamond_badge",
        },
    }

    if cfg.get("send_receipt"):
        customer_email = current_user.email if (current_user.email and "@" in current_user.email) else "kr1venkovictor@yandex.ru"
        payload["receipt"] = {
            "customer": {"email": customer_email},
            "items": [
                {
                    "description": "Значок алмаза после ника на FORMYLA",
                    "quantity": "1.00",
                    "amount": {"value": DIAMOND_PRICE_RUB, "currency": "RUB"},
                    "vat_code": 1,
                    "payment_mode": "full_payment",
                    "payment_subject": "service",
                }
            ],
        }

    try:
        resp = requests.post(
            f"{YOOKASSA_API_BASE}/payments",
            auth=(cfg["shop_id"], cfg["secret_key"]),
            headers={
                "Idempotence-Key": order_id,
                "Content-Type": "application/json",
            },
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=15,
        )
        data = resp.json() if resp.content else {}
    except Exception as e:
        logger.exception("[yookassa_pay] request to YooKassa failed: %r", e)
        flash(f"Ошибка соединения с ЮKassa: {e}", "error")
        return redirect(url_for("profile"))

    if resp.status_code not in (200, 201):
        err_desc = data.get("description") or data.get("code") or resp.text[:200]
        flash(f"ЮKassa отклонила создание платежа ({resp.status_code}): {err_desc}", "error")
        return redirect(url_for("profile"))

    payment_id = data.get("id")
    status = data.get("status", "pending")
    confirmation_url = (data.get("confirmation") or {}).get("confirmation_url")

    try:
        from models import db

        db.session.execute(
            text(
                """
                INSERT INTO yookassa_payments (order_id, payment_id, user_id, item_code, amount_rub, status, confirmation_url, created_at)
                VALUES (:oid, :pid, :uid, 'diamond_badge', 10.00, :st, :curl, :now)
                """
            ),
            {
                "oid": order_id,
                "pid": payment_id,
                "uid": current_user.id,
                "st": status,
                "curl": confirmation_url,
                "now": datetime.utcnow(),
            },
        )
        db.session.commit()
    except Exception as e:
        logger.warning("[yookassa_pay] failed to insert payment row: %r", e)
        try:
            from models import db

            db.session.rollback()
        except Exception:
            pass

    if not confirmation_url:
        flash("ЮKassa не вернула ссылку на оплату.", "error")
        return redirect(url_for("profile"))

    return redirect(confirmation_url, code=302)


@yookassa_pay_bp.route("/payments/yookassa/return", methods=["GET"])
@login_required
def payment_return():
    import traceback
    from werkzeug.exceptions import HTTPException
    try:
        return _payment_return_inner()
    except HTTPException:
        # abort(403) и подобные — пробрасываем как есть, не превращаем в redirect
        raise
    except Exception as e:
        # Фиксируем ошибку в Render Logs (stdout) и отвечаем мягко, чтобы юзер не видел 500
        tb = traceback.format_exc()
        print(f"\n{'='*70}\n[yookassa_pay.payment_return] EXCEPTION\n{tb}\n{'='*70}\n", flush=True)
        logger.exception("[yookassa_pay.payment_return] failed: %r", e)
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        flash(f"⚠️ Техническая ошибка при проверке оплаты: {type(e).__name__}. Мы уже работаем над исправлением — обновите страницу через 10 секунд.", "error")
        return redirect(url_for("profile"))


def _payment_return_inner():
    if not is_diamond_buyer(current_user):
        abort(403)
    _ensure_tables()
    order_id = (request.args.get("order_id") or "").strip()

    from models import db

    row = None
    if order_id:
        row = db.session.execute(
            text("SELECT order_id, payment_id, user_id, status FROM yookassa_payments WHERE order_id = :oid"),
            {"oid": order_id},
        ).fetchone()
    if not row:
        row = db.session.execute(
            text(
                "SELECT order_id, payment_id, user_id, status FROM yookassa_payments WHERE user_id = :uid ORDER BY id DESC LIMIT 1"
            ),
            {"uid": current_user.id},
        ).fetchone()

    if not row:
        flash("Платёж не найден.", "warning")
        return redirect(url_for("profile"))

    ord_id, payment_id, user_id, local_status = row[0], row[1], row[2], row[3]
    if local_status == "succeeded":
        _activate_diamond_for_user(user_id=user_id, payment_id=payment_id, order_id=ord_id)
        flash("💎 Оплата 10 ₽ прошла успешно! Значок алмаза после вашего ника активирован.", "success")
        return redirect(url_for("profile"))

    cfg = get_yookassa_config()
    if cfg["configured"] and payment_id:
        try:
            resp = requests.get(
                f"{YOOKASSA_API_BASE}/payments/{payment_id}",
                auth=(cfg["shop_id"], cfg["secret_key"]),
                timeout=12,
            )
            if resp.status_code == 200:
                pdata = resp.json() or {}
                remote_status = pdata.get("status")
                if remote_status == "succeeded" or pdata.get("paid") is True:
                    _activate_diamond_for_user(user_id=user_id, payment_id=payment_id, order_id=ord_id)
                    flash("💎 Оплата 10 ₽ прошла успешно! Значок алмаза после вашего ника активирован.", "success")
                    return redirect(url_for("profile"))
                elif remote_status == "canceled":
                    db.session.execute(
                        text("UPDATE yookassa_payments SET status = 'canceled' WHERE order_id = :oid"),
                        {"oid": ord_id},
                    )
                    db.session.commit()
                    flash("Платёж был отменён.", "warning")
                    return redirect(url_for("profile"))
        except Exception as e:
            logger.warning("[yookassa_pay] return check failed: %r", e)

    flash("⏳ Платёж проверяется ЮKassa. Если вы уже оплатили, обновите страницу через несколько секунд.", "info")
    return redirect(url_for("profile"))


@yookassa_pay_bp.route("/api/payments/yookassa/webhook", methods=["POST"])
@yookassa_pay_bp.route("/webhooks/yookassa", methods=["POST"])
def yookassa_webhook():
    """HTTP-уведомление от ЮKassa (payment.succeeded / payment.canceled)."""
    import traceback
    try:
        return _yookassa_webhook_inner()
    except Exception as e:
        tb = traceback.format_exc()
        print(f"\n{'='*70}\n[yookassa_pay.yookassa_webhook] EXCEPTION\n{tb}\n{'='*70}\n", flush=True)
        logger.exception("[yookassa_pay.yookassa_webhook] failed: %r", e)
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        return jsonify({"ok": True, "status": "error_internal", "error": type(e).__name__}), 200


def _yookassa_webhook_inner():
    _ensure_tables()
    payload = request.get_json(silent=True) or {}
    event = payload.get("event") or ""
    obj = payload.get("object") or {}
    payment_id = obj.get("id")
    metadata = obj.get("metadata") or {}
    order_id = metadata.get("order_id")
    user_id_raw = metadata.get("user_id")

    if not payment_id:
        return jsonify({"ok": False, "error": "missing payment_id"}), 400

    # Обязательно перепроверяем статус платежа напрямую в API ЮKassa (защита от подделки вебхука)
    cfg = get_yookassa_config()
    verified_status = obj.get("status")
    verified_paid = bool(obj.get("paid"))
    verified_by_api = False
    if cfg["configured"]:
        try:
            resp = requests.get(
                f"{YOOKASSA_API_BASE}/payments/{payment_id}",
                auth=(cfg["shop_id"], cfg["secret_key"]),
                timeout=10,
            )
            if resp.status_code == 200:
                remote = resp.json() or {}
                verified_status = remote.get("status")
                verified_paid = bool(remote.get("paid"))
                remote_meta = remote.get("metadata") or {}
                # авторитетные данные ЗАМЕНЯЮТ, а не дополняют входящие
                if remote_meta.get("order_id"):
                    order_id = remote_meta.get("order_id")
                if remote_meta.get("user_id"):
                    user_id_raw = remote_meta.get("user_id")
                verified_by_api = True
        except Exception as e:
            logger.warning("[yookassa_pay] webhook verification warning: %r", e)

    from models import db

    if not user_id_raw and (order_id or payment_id):
        try:
            with db.engine.begin() as conn:
                row = conn.execute(
                    text(
                        "SELECT user_id, order_id FROM yookassa_payments WHERE order_id = :oid OR payment_id = :pid LIMIT 1"
                    ),
                    {"oid": order_id or "", "pid": payment_id},
                ).fetchone()
            if row:
                user_id_raw = row[0]
                order_id = order_id or row[1]
        except Exception as e:
            logger.warning("[yookassa_pay] webhook user lookup warning: %r", e)

    if (event == "payment.succeeded" or verified_status == "succeeded") and verified_paid and user_id_raw:
        # PREMIUM_PAY_V1: по item_code решаем, что активировать —
        # premium_intense/premium_calm (30 дней Premium) или значок-алмаз.
        item_code = "diamond_badge"
        item_code_row_found = False
        try:
            _row = db.session.execute(
                text("SELECT item_code FROM yookassa_payments WHERE payment_id = :pid OR order_id = :oid LIMIT 1"),
                {"pid": payment_id, "oid": order_id or ""},
            ).fetchone()
            if _row and _row[0]:
                item_code = str(_row[0])
                item_code_row_found = True
        except Exception:
            pass
        # FUNNEL_PAY_V1: подписки premium_ и seat_ тоже пишут payment_success
        # в funnel_events (раньше писал только значок 💎), чтобы сводка,
        # воронка и когорты в /admin/stats считали реальные оплаты.
        # Идемпотентно по payment_id, сбой логирования не влияет на выдачу доступа.
        if item_code.startswith("premium_") or item_code.startswith("seat_"):
            try:
                from services.funnel import payment_success as _fe_payment_success
                _amount = 0.0
                try:
                    _amount = float(((obj.get("amount") or {}).get("value")) or 0)
                except Exception:  # noqa: BLE001
                    pass
                _fe_payment_success(
                    user_id=int(user_id_raw), plan_code=item_code,
                    amount=_amount, payment_id=payment_id)
            except Exception as fe:  # noqa: BLE001
                logger.warning("[yookassa_pay] funnel.payment_success warning: %r", fe)
        if item_code.startswith("premium_"):
            # FAIL-CLOSED: выдача Premium и сохранение способа оплаты — только
            # по платежу, подтверждённому прямым запросом в API ЮKassa,
            # в статусе succeeded/paid, и по ЛОКАЛЬНОМУ заказу с тем же
            # item_code (подделанное уведомление или чужой платёж доступ
            # не выдаёт). Активацию подтвердит страница возврата пользователя.
            if not verified_by_api or verified_status != "succeeded" or not verified_paid:
                logger.warning(
                    "[yookassa_pay] premium payment %s NOT verified via API — activation skipped",
                    payment_id)
                return jsonify({"ok": True, "status": "unverified"}), 200
            if not item_code_row_found:
                logger.warning(
                    "[yookassa_pay] premium payment %s has no local order — activation skipped",
                    payment_id)
                return jsonify({"ok": True, "status": "unknown_order"}), 200
            from services.auto_renew import handle_succeeded_payment, upsert_from_payment
            # Автосписание продлевает подписку через свой контур (идемпотентно:
            # одна попытка на период). Первый платёж — обычная активация +
            # сохранение способа оплаты для автопродления.
            handled = False
            try:
                handled = handle_succeeded_payment(
                    order_id=order_id, payment_id=payment_id,
                    user_id=int(user_id_raw), plan=item_code)
            except Exception as e:  # noqa: BLE001
                logger.warning("[yookassa_pay] auto_renew handle failed: %r", e)
            if not handled:
                from routes.premium_pay import activate_premium_for_payment
                act_res = activate_premium_for_payment(
                    user_id=int(user_id_raw), plan=item_code,
                    payment_id=payment_id, order_id=order_id)
                if (isinstance(act_res, dict)
                        and not act_res.get("ok")
                        and act_res.get("error") not in ("unknown plan", "partial_amount_mismatch")):
                    return jsonify({"ok": False, "error": "activation_retry"}), 500
            # PREMIUM_GIFT_V1 + PLAN_SWITCH_V1 (H6): для подарочных заказов
            # (beneficiary_user_id) и разовых доплат апгрейда (premium_upgrade_orders)
            # автопродление не подключаем — чтобы не создавать нежданное автосписание.
            try:
                from routes.premium_pay import _beneficiary_of_order
                gift_beneficiary = _beneficiary_of_order(order_id, payment_id)
            except Exception:  # noqa: BLE001
                gift_beneficiary = None
            try:
                from services.plan_switch import get_upgrade_order
                is_upgrade_order = bool(get_upgrade_order(order_id=order_id, payment_id=payment_id))
            except Exception:  # noqa: BLE001
                is_upgrade_order = False
            if not gift_beneficiary and not is_upgrade_order:
                try:
                    upsert_from_payment(int(user_id_raw), payment_id, item_code)
                except Exception as e:  # noqa: BLE001
                    logger.warning("[yookassa_pay] save payment method failed: %r", e)
        elif item_code.startswith("seat_"):
            # SEAT_SUBSCRIPTION_V1: подписка на места (учитель/родитель).
            # FAIL-CLOSED: активация только по платежу, подтверждённому
            # прямым запросом в API ЮKassa, и по ЛОКАЛЬНОМУ заказу.
            if not verified_by_api or verified_status != "succeeded" or not verified_paid:
                logger.warning(
                    "[yookassa_pay] seat payment %s NOT verified via API — activation skipped",
                    payment_id)
                return jsonify({"ok": True, "status": "unverified"}), 200
            if not item_code_row_found:
                logger.warning(
                    "[yookassa_pay] seat payment %s has no local order — activation skipped",
                    payment_id)
                return jsonify({"ok": True, "status": "unknown_order"}), 200
            from routes.seat_pay import activate_seats_for_payment
            activate_seats_for_payment(
                user_id=int(user_id_raw), plan=item_code,
                payment_id=payment_id, order_id=order_id)
        else:
            _activate_diamond_for_user(user_id=int(user_id_raw), payment_id=payment_id, order_id=order_id)
        return jsonify({"ok": True, "status": "succeeded"}), 200

    if event == "payment.canceled" or verified_status == "canceled":
        try:
            db.session.execute(
                text("UPDATE yookassa_payments SET status = 'canceled' WHERE payment_id = :pid OR order_id = :oid"),
                {"pid": payment_id, "oid": order_id or ""},
            )
            db.session.commit()
        except Exception:
            db.session.rollback()
        return jsonify({"ok": True, "status": "canceled"}), 200

    return jsonify({"ok": True, "status": verified_status or "ignored"}), 200


@yookassa_pay_bp.route("/payments/yookassa/toggle-diamond", methods=["POST"])
@login_required
def toggle_diamond():
    """Позволяет админу (victor / lavrik) сбросить или включить значок 💎 вручную для повторного теста."""
    if not is_diamond_admin(current_user):
        abort(403)
    _ensure_tables()
    from models import db

    action = (request.form.get("action") or "toggle").strip()
    if action == "off":
        current_user.has_diamond = False
        flash("Значок 💎 снят — можно снова протестировать покупку с нуля.", "info")
    elif action == "on":
        current_user.has_diamond = True
        flash("💎 Значок алмаза включён!", "success")
    else:
        current_user.has_diamond = not bool(getattr(current_user, "has_diamond", False))
        if current_user.has_diamond:
            flash("💎 Значок алмаза включён!", "success")
        else:
            flash("Значок 💎 снят.", "info")
    db.session.commit()
    return redirect(url_for("profile"))


@yookassa_pay_bp.route("/payments/yookassa/diamond-self", methods=["GET"])
@login_required
def diamond_self():
    """FIX: юзер купил 💎 (10 ₽), но вебхук от ЮKassa не дошёл до исправления 500.
    Этот роут проверяет наличие записи в yookassa_payments и активирует 💎 для
    текущего юзера. Безопасно: если платежа нет — ничего не активирует.
    """
    if not is_diamond_admin(current_user):
        abort(403)
    _ensure_tables()
    from models import db

    uid = int(current_user.id)
    try:
        row = db.session.execute(
            text(
                "SELECT order_id, payment_id, status FROM yookassa_payments WHERE user_id = :uid ORDER BY id DESC LIMIT 1"
            ),
            {"uid": uid},
        ).fetchone()
    except Exception as e:
        logger.warning("[yookassa_pay] diamond_self lookup warning: %r", e)
        row = None

    if not row:
        flash("Платёж не найден — напишите в поддержку, мы активируем 💎 вручную.", "warning")
        return redirect(url_for("profile"))

    ord_id, payment_id, status = row[0], row[1], row[2]
    if status == "canceled":
        flash("Этот платёж был отменён — 💎 активировать нельзя.", "warning")
        return redirect(url_for("profile"))

    ok = _activate_diamond_for_user(user_id=uid, payment_id=payment_id, order_id=ord_id)
    if ok:
        flash("💎 Значок алмаза активирован! (ожидающий вебхук заменён ручной активацией)", "success")
    else:
        flash("⚠️ Не удалось активировать 💎 — напишите в поддержку.", "error")
    return redirect(url_for("profile"))


def install_yookassa_pay(app, register=None) -> None:
    if app.extensions.get("yookassa_pay_installed"):
        return
    app.extensions["yookassa_pay_installed"] = True

    if "yookassa_pay" not in app.blueprints:
        if register is None:
            app.register_blueprint(yookassa_pay_bp)
        else:
            register(app, yookassa_pay_bp)

    @app.context_processor
    def _inject_yookassa_helpers():
        try:
            is_adm = is_diamond_admin(current_user)
            if not is_adm:
                return {"is_diamond_admin": False, "is_diamond_buyer": False}
            return {
                "is_diamond_admin": True,
                "is_diamond_buyer": True,
                "yookassa_cfg": get_yookassa_config(),
                "yookassa_recent_payments": get_recent_payments(current_user.id, limit=5),
            }
        except Exception:
            return {"is_diamond_admin": False, "is_diamond_buyer": False}
