# -*- coding: utf-8 -*-
"""scripts/gen_theme_compat.py — генератор светлых переопределений CSS.

Зачем: исторически все страницы FORMYLA свёрстаны под тёмный фон, и во многих
файлах static/css цвета заданы литералами (#0f172a, rgba(30,41,59,.6), #e2e8f0).
Переписывать 11 тысяч строк CSS на токены — большой и рискованный рефакторинг.

Вместо этого скрипт читает эти файлы и собирает static/css/theme-compat.css:
те же селекторы, но под html[data-theme="light"] и с цветами, пересчитанными
под светлый фон:

  • тёмные фоны  → белые/светло-серые панели;
  • светло-серый текст → обычный тёмный текст;
  • светлые рамки → светло-серые рамки;
  • цветные (брендовые) фоны не трогаем — на них остаётся белый текст.

Файл theme-compat.css — сгенерированный, руками его не правим. Точечные
исключения и красивые детали лежат в static/css/theme.css (он подключается
последним и перекрывает совместимость).

Запуск:  python scripts/gen_theme_compat.py
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS_DIR = os.path.join(ROOT, 'static', 'css')
OUT = os.path.join(CSS_DIR, 'theme-compat.css')

# Файлы, которые остаются тёмными по замыслу (видеозвонки, доска, печать).
SKIP = {
    'theme.css',
    'theme-compat.css',
    'olympiad_print.css',
    'wb_call.css',
    'wb_conference.css',
    'wb_meet.css',
    'board.css',
}

# Брендовые градиенты/заливки: текст на них остаётся светлым.
BRAND_COLORS = (
    '#38ef7d', '#11998e', '#38bdf8', '#8b5cf6', '#a78bfa', '#3b82f6',
    '#f97316', '#fb923c', '#ef4444', '#f4b942', '#e09a1f', '#10b981',
    '#22c55e', '#14b8a6', '#fbbf24', '#eab308', '#ec4899', '#6366f1',
    '#4c7dff', '#2563eb', '#1d4ed8',
)
BRAND_TOKENS = ('var(--accent', 'var(--theme-accent')

HEX_RE = re.compile(r'#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b')
RGB_RE = re.compile(r'rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*([0-9.]+)\s*)?\)')


def _hex_to_rgb(h):
    h = h.lstrip('#')
    if len(h) == 3:
        h = ''.join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _brightness(rgb):
    r, g, b = rgb
    return 0.299 * r + 0.587 * g + 0.114 * b


def _saturation(rgb):
    r, g, b = rgb
    mx, mn = max(rgb), min(rgb)
    return 0 if mx == 0 else (mx - mn) / mx


def bg_from_rgb(rgb, alpha=None):
    """Тёмный фон → светлая панель того же «оттенка прозрачности»."""
    bright = _brightness(rgb)
    sat = _saturation(rgb)
    if sat > 0.5 and 45 < bright < 110:
        return None  # насыщенная тёмная плашка (тёмно-зелёная и т.п.) — не трогаем
    if bright >= 110:
        return None
    nr, ng, nb = (255, 255, 255) if bright < 45 else (246, 249, 254)
    if alpha is None:
        return '#%02x%02x%02x' % (nr, ng, nb)
    return 'rgba(%d, %d, %d, %s)' % (nr, ng, nb, alpha)


def text_from_rgb(rgb):
    """Светлый текст → тёмный; яркие акценты немного приглушаем для контраста."""
    bright = _brightness(rgb)
    sat = _saturation(rgb)
    if sat > 0.32 and bright > 90:
        # цветной акцент: на белом он должен быть темнее
        if bright > 170:
            r, g, b = rgb
            return '#%02x%02x%02x' % (int(r * 0.68), int(g * 0.68), int(b * 0.68))
        return None
    if bright >= 225:
        return 'var(--text-main)'
    if bright >= 195:
        return 'var(--text-soft)'
    if bright >= 120:
        return 'var(--text-muted)'
    return None


def border_from_rgb(rgb):
    bright = _brightness(rgb)
    sat = _saturation(rgb)
    if sat > 0.5:
        return None
    if bright >= 120:
        return '#e4eaf4'
    return '#d7e0ee'


def color_alpha(value):
    m = RGB_RE.search(value)
    if not m:
        return 1.0
    return float(m.group(4)) if m.group(4) is not None else 1.0


def map_background(value):
    """Тёмные фоны → светлые. Брендовые градиенты оставляем как есть."""
    lowered = value.lower()
    if any(b in lowered for b in BRAND_COLORS) or any(b in lowered for b in BRAND_TOKENS):
        return value

    def repl_hex(m):
        out = bg_from_rgb(_hex_to_rgb(m.group(0)))
        return out or m.group(0)

    value = HEX_RE.sub(repl_hex, value)

    def repl_rgb(m):
        rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        alpha = m.group(4)
        if rgb == (255, 255, 255) and alpha is not None and float(alpha) <= 0.14:
            # еле заметная белая подложка на тёмном → еле заметная серая на светлом
            return 'rgba(15, 23, 42, %.2f)' % min(0.10, max(0.04, float(alpha) * 0.9))
        out = bg_from_rgb(rgb, alpha)
        return out or m.group(0)

    return RGB_RE.sub(repl_rgb, value)


def map_text(value, bg_value):
    """Светлый текст → тёмный, если фон не брендовый."""
    if bg_value:
        lowered_bg = bg_value.lower()
        if any(b in lowered_bg for b in BRAND_COLORS) or any(b in lowered_bg for b in BRAND_TOKENS):
            return value

    lowered = value.lower().strip()
    if lowered in ('white', '#fff', '#ffffff'):
        return 'var(--text-main)'

    def repl_hex(m):
        out = text_from_rgb(_hex_to_rgb(m.group(0)))
        return out or m.group(0)

    out = HEX_RE.sub(repl_hex, value)

    def repl_rgb(m):
        rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if rgb != (255, 255, 255):
            return m.group(0)
        alpha = color_alpha(m.group(0))
        # .2 → .55, .6 → .78, 1.0 → .92
        new_alpha = min(0.92, 0.45 + alpha * 0.45)
        return 'rgba(15, 23, 42, %.2f)' % new_alpha

    return RGB_RE.sub(repl_rgb, out)


def map_border(value):
    lowered = value.lower()
    if any(b in lowered for b in BRAND_COLORS):
        return value

    def repl_hex(m):
        out = border_from_rgb(_hex_to_rgb(m.group(0)))
        return out or m.group(0)

    out = HEX_RE.sub(repl_hex, value)

    def repl_rgb(m):
        rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if rgb != (255, 255, 255):
            return m.group(0)
        alpha = color_alpha(m.group(0))
        new_alpha = min(0.28, max(0.06, alpha * 2))
        return 'rgba(15, 23, 42, %.2f)' % new_alpha

    return RGB_RE.sub(repl_rgb, out)


DECL_RE = re.compile(r'([-a-zA-Z][-a-zA-Z0-9]*)\s*:\s*([^;{}]+)')

# Переносим только цветовые свойства: вёрстку (display, размеры, отступы)
# трогать нельзя, иначе правило страницы ломает раскладку при светлой теме.
COLOR_PROPS = {
    'background', 'background-color', 'background-image',
    'color', 'caret-color', 'fill', 'stroke',
    'box-shadow', 'text-shadow',
    'border', 'border-color', 'border-top', 'border-bottom', 'border-left',
    'border-right', 'border-top-color', 'border-bottom-color',
    'border-left-color', 'border-right-color',
    'outline', 'outline-color',
}
SELECTOR_SPLIT = re.compile(r'\s*,\s*')


def map_custom_prop(value):
    """Цветовая CSS-переменная страницы: тёмная → светлая поверхность, светлая → тёмный текст."""
    v = value.strip()
    m = RGB_RE.search(v)
    if m:
        rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        alpha = float(m.group(4)) if m.group(4) else 1.0
        prefix, suffix = v[:m.start()], v[m.end():]
        if prefix or suffix:
            return value  # сложная конструкция (градиент и т.п.) — не трогаем
    else:
        m = HEX_RE.search(v)
        if not m:
            return value
        if v[m.start():].strip() != m.group(0):
            return value
        rgb = _hex_to_rgb(m.group(0))
        alpha = 1.0
    bright = _brightness(rgb)
    sat = _saturation(rgb)
    if bright <= 60:
        # тёмная поверхность (в т.ч. тёмно-синяя) → светлая
        if alpha < 1:
            return 'rgba(255, 255, 255, %.2f)' % alpha
        return '#ffffff'
    if sat > 0.62:
        return value
    if bright >= 170:
        if sat > 0.28 and alpha == 1:
            r, g, b = rgb
            return '#%02x%02x%02x' % (int(r * .58), int(g * .58), int(b * .58))
        if alpha < 0.4:
            return 'rgba(15, 23, 42, %.2f)' % min(0.4, max(0.16, alpha * 2.4))
        if alpha < 1:
            return 'rgba(15, 23, 42, %.2f)' % max(0.72, min(0.9, alpha))
        return '#0f172a'
    if bright <= 90:
        if alpha < 1:
            return 'rgba(255, 255, 255, %.2f)' % alpha
        return '#ffffff'
    if 90 < bright < 170 and sat < 0.35:
        return '#64748b'  # приглушённый серый текст на белом
    return value


def transform_block(body):
    """Возвращает новое тело правила или None, если менять нечего."""
    declarations = DECL_RE.findall(body)
    if not declarations:
        return None

    bg_value = ''
    for prop, val in declarations:
        if prop in ('background', 'background-color', 'background-image'):
            bg_value = val.strip()

    changed = False
    parts = []
    for chunk in body.split(';'):
        if not chunk.strip():
            continue
        m = re.match(r'\s*([-a-zA-Z][-a-zA-Z0-9]*)\s*:\s*(.+)\s*$', chunk, re.S)
        if not m:
            parts.append(chunk.strip())
            continue
        prop, val = m.group(1), m.group(2).strip()
        if prop.startswith('--'):
            new_val = map_custom_prop(val)
            if new_val != val:
                changed = True
                parts.append('%s: %s' % (prop, new_val))
            continue
        if prop not in COLOR_PROPS:
            continue
        new_val = val
        if prop in ('background', 'background-color', 'background-image'):
            new_val = map_background(val)
        elif prop in ('color', 'caret-color'):
            if prop == 'color':
                new_val = map_text(val, bg_value)
        elif prop in ('border', 'border-color', 'border-top', 'border-bottom',
                      'border-left', 'border-right', 'border-top-color',
                      'border-bottom-color', 'border-left-color', 'border-right-color',
                      'outline', 'outline-color'):
            new_val = map_border(val)
        if new_val != val:
            changed = True
        parts.append('%s: %s' % (prop, new_val))

    if not changed:
        return None
    return '; '.join(parts)


IMPORT_RE = re.compile(r'@import\s+(?:url\([^)]*\)|["\'][^"\']*["\'])\s*[^;]*;', re.I)


def _strip_nested(body):
    """Убирает вложенные блоки, оставляя только плоские объявления."""
    while True:
        stripped = re.sub(r'\{[^{}]*\}', '', body)
        if stripped == body:
            return body
        body = stripped


def _combine(parent_sels, sel):
    """Склеивает родительский селектор с дочерним (в т.ч. через &)."""
    out = []
    children = SELECTOR_SPLIT.split(sel)
    if not parent_sels:
        return [c.strip() for c in children if c.strip()]
    for parent in parent_sels:
        for child in children:
            child = child.strip()
            if not child:
                continue
            if '&' in child:
                out.append(child.replace('&', parent))
            else:
                out.append(parent + ' ' + child)
    return out


def _collect(css, parent_sels, conditions, out):
    """Рекурсивно разбирает CSS, разворачивая вложенные правила и @media."""
    i, n = 0, len(css)
    while i < n:
        if css.startswith('/*', i):
            end = css.find('*/', i + 2)
            i = n if end == -1 else end + 2
            continue
        if css[i].isspace():
            i += 1
            continue
        if css[i] == '@':
            brace = css.find('{', i)
            semi = css.find(';', i)
            if brace == -1:
                break
            if semi != -1 and semi < brace:
                i = semi + 1
                continue
            header = css[i:brace].strip()
            end = find_matching(css, brace)
            if header.lower().startswith('@media'):
                _collect(css[brace + 1:end], parent_sels, conditions + [header], out)
            i = end + 1
            continue

        brace = css.find('{', i)
        if brace == -1:
            break
        selector = css[i:brace].strip()
        end = find_matching(css, brace)
        body = css[brace + 1:end]
        i = end + 1
        if not selector:
            continue
        sels = _combine(parent_sels, selector)
        out.append((sels, body, list(conditions)))
        _collect(body, sels, conditions, out)


def process_css(css):
    """Плоский список светлых переопределений для одного CSS-файла."""
    css = IMPORT_RE.sub('', css)
    raw = []
    _collect(css, [], [], raw)

    rules = []
    for sels, body, conditions in raw:
        flat = _strip_nested(body)
        new_body = transform_block(flat)
        if not new_body:
            continue
        prefixed = []
        for sel in sels:
            sel = sel.strip()
            if not sel or sel.startswith('@'):
                continue
            if sel in (':root', 'html', 'body'):
                prefixed.append('html[data-theme="light"]')
            else:
                prefixed.append('html[data-theme="light"] ' + sel)
        if not prefixed:
            continue
        rule = '%s { %s }' % (', '.join(prefixed), new_body)
        for cond in reversed(conditions):
            rule = '%s {\n  %s\n}' % (cond, rule)
        rules.append(rule)
    return rules


def find_matching(css, open_pos):
    depth = 0
    i = open_pos
    n = len(css)
    while i < n:
        ch = css[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


STYLE_BLOCK_RE = re.compile(r'<style[^>]*>(.*?)</style>', re.S | re.I)
TEMPLATES_DIR = os.path.join(ROOT, 'templates')


def iter_template_styles():
    for dirpath, _dirnames, filenames in os.walk(TEMPLATES_DIR):
        for name in sorted(filenames):
            if not name.endswith('.html'):
                continue
            path = os.path.join(dirpath, name)
            with open(path, encoding='utf-8', errors='replace') as fh:
                html = fh.read()
            blocks = STYLE_BLOCK_RE.findall(html)
            if not blocks:
                continue
            rel = os.path.relpath(path, ROOT)
            yield rel, '\n'.join(blocks)


EXTRA_CSS = (
    os.path.join('static', 'style.css'),
    os.path.join('static', 'meet', 'meet.css'),
)


def main():
    files = sorted(f for f in os.listdir(CSS_DIR)
                   if f.endswith('.css') and f not in SKIP)
    chunks = ['/* СГЕНЕРИРОВАНО scripts/gen_theme_compat.py — не править руками.\n'
              '   Светлые переопределения цветов из CSS страниц.\n'
              '   Точечные правки — в static/css/theme.css. */\n']
    total = 0
    for name in files:
        path = os.path.join(CSS_DIR, name)
        with open(path, encoding='utf-8', errors='replace') as fh:
            css = fh.read()
        rules = process_css(css)
        if not rules:
            continue
        chunks.append('\n/* ── %s ─────────────────────────────────── */\n' % name)
        chunks.append('\n'.join(rules))
        total += len(rules)
        print(f'{name}: {len(rules)} правил')
    for rel in EXTRA_CSS:
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8', errors='replace') as fh:
            css = fh.read()
        rules = process_css(css)
        if not rules:
            continue
        chunks.append('\n/* ── %s ─────────────────────────────────── */\n' % rel)
        chunks.append('\n'.join(rules))
        total += len(rules)
        print(f'{rel}: {len(rules)} правил')
    tpl_total = 0
    for rel, css in iter_template_styles():
        rules = process_css(css)
        if not rules:
            continue
        chunks.append('\n/* ── %s (inline <style>) ─────────────── */\n' % rel)
        chunks.append('\n'.join(rules))
        tpl_total += len(rules)
        print(f'{rel}: {len(rules)} правил')

    with open(OUT, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(chunks) + '\n')
    print(f'Итого {total + tpl_total} правил → {OUT}')


if __name__ == '__main__':
    main()
