# -*- coding: utf-8 -*-
"""Куда вернуть человека после входа.

Адрес приходит на GET /login?next=..., а вход завершается в другом запросе
(код из письма, Яндекс ID, Telegram), поэтому он хранится в сессии.
Допустимы только пути внутри сайта — защита от open redirect.
"""
from flask import request, session

_KEY = 'login_next'


def safe_path(value):
    """Вернуть value, если это путь внутри сайта, иначе None."""
    value = value or ''
    if not value.startswith('/') or value.startswith('//') or len(value) > 500:
        return None
    # Браузеры читают «\» как «/», а управляющие символы выбрасывают.
    if '\\' in value or any(ord(ch) < 32 for ch in value):
        return None
    return value


def remember():
    """Новый GET начинает вход, POST формы без next сохраняет выбранный путь."""
    path = safe_path(request.args.get('next'))
    if path:
        session[_KEY] = path
    elif request.method == 'GET' or 'next' in request.args:
        session.pop(_KEY, None)
    return session.get(_KEY)


def take():
    """Забрать сохранённый адрес (один раз) или None."""
    saved = session.pop(_KEY, None)
    return safe_path(request.args.get('next')) or safe_path(saved)
