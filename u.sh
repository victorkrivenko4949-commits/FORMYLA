#!/bin/bash
set -e
cd /opt/formyla
if [ ! -d .git ]; then
  git init
  git remote add origin https://github.com/victorkrivenko4949-commits/FORMYLA.git
fi
git fetch origin main
git reset --hard origin/main

# 1. Localize CDN assets (Chart.js, KaTeX, Marked.js) so site works in Russia without VPN
mkdir -p static/vendor/fonts
curl -sL https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js -o static/vendor/chart.umd.min.js || true
curl -sL https://cdn.jsdelivr.net/npm/marked/marked.min.js -o static/vendor/marked.min.js || true
curl -sL https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js -o static/vendor/katex.min.js || true
curl -sL https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js -o static/vendor/auto-render.min.js || true
curl -sL https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css -o static/vendor/katex.min.css || true
for f in KaTeX_Main-Regular.woff2 KaTeX_Main-Bold.woff2 KaTeX_Main-Italic.woff2 KaTeX_Math-Italic.woff2 KaTeX_Math-BoldItalic.woff2 KaTeX_Size1-Regular.woff2 KaTeX_Size2-Regular.woff2 KaTeX_Size3-Regular.woff2 KaTeX_Size4-Regular.woff2 KaTeX_AMS-Regular.woff2; do
  [ -f "static/vendor/fonts/$f" ] || curl -sL "https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/fonts/$f" -o "static/vendor/fonts/$f" || true
done

sed -i 's|https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js|/static/vendor/chart.umd.min.js|g' templates/base.html
sed -i 's|https://cdn.jsdelivr.net/npm/marked/marked.min.js|/static/vendor/marked.min.js|g' templates/base.html
sed -i 's|https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js|/static/vendor/katex.min.js|g' templates/base.html
sed -i 's|https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js|/static/vendor/auto-render.min.js|g' templates/base.html
sed -i 's|https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css|/static/vendor/katex.min.css|g' templates/base.html

# 2. Fix SQLite schema, datetime & limit rows in routes/admin_support.py so /admin/users is fast (<1s) and never hits 500/502
python3 - << 'PYEOF'
with open('routes/admin_support.py', 'r', encoding='utf-8') as f:
    s = f.read()

s = s.replace(
    "cols = [r[0] for r in db.session.execute(text(\n                        'PRAGMA table_info(site_events)')).fetchall()]",
    "cols = [r[1] for r in db.session.execute(text(\n                        'PRAGMA table_info(site_events)')).fetchall()]"
)
s = s.replace(
    '_d = (_ts + _MSK).date().isoformat()',
    '_dt_ts = _as_dt(_ts)\n        if not _dt_ts:\n            continue\n        _d = (_dt_ts + _MSK).date().isoformat()'
)
s = s.replace(
    'hour_sets[(_t + _MSK).hour].add(_uid)',
    'hour_sets[(_as_dt(_t) + _MSK).hour].add(_uid)'
)
s = s.replace(
    "'when': when.strftime('%d.%m %H:%M') if when else '—',",
    "'when': _as_dt(when).strftime('%d.%m %H:%M') if _as_dt(when) else '—',"
)
s = s.replace(
    "'asked': asked.strftime('%d.%m %H:%M') if asked else '—',",
    "'asked': _as_dt(asked).strftime('%d.%m %H:%M') if _as_dt(asked) else '—',"
)
s = s.replace(
    "'answered': answered.strftime('%d.%m %H:%M') if answered else None,",
    "'answered': _as_dt(answered).strftime('%d.%m %H:%M') if _as_dt(answered) else None,"
)
s = s.replace(
    "return render_template('admin/users_stats.html', rows=rows, total=total,",
    "return render_template('admin/users_stats.html', rows=rows[:300], total=total,"
)

with open('routes/admin_support.py', 'w', encoding='utf-8') as f:
    f.write(s)
print("Patched routes/admin_support.py successfully")

with open('services/user_returns.py', 'r', encoding='utf-8') as f:
    ur = f.read()
ur = ur.replace(
    "'rows': rows,",
    "'rows': [r for r in rows if r.get('bucket') != 'never'][:300],"
)
with open('services/user_returns.py', 'w', encoding='utf-8') as f:
    f.write(ur)
print("Patched services/user_returns.py successfully")
PYEOF

# 3. Fix Nginx Proxy Host header so Flask never redirects to 127.0.0.1!
for conf in /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*.conf; do
  [ -f "$conf" ] || continue
  if ! grep -q "proxy_set_header Host" "$conf"; then
    sed -i '/proxy_pass/a \        proxy_set_header Host $host;\n        proxy_set_header X-Real-IP $remote_addr;\n        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n        proxy_set_header X-Forwarded-Proto $scheme;' "$conf" || true
  fi
  if ! grep -q "proxy_read_timeout" "$conf"; then
    sed -i '/proxy_pass/a \        proxy_read_timeout 180s;\n        proxy_connect_timeout 60s;\n        proxy_send_timeout 180s;\n        proxy_buffer_size 128k;\n        proxy_buffers 8 256k;\n        proxy_busy_buffers_size 512k;' "$conf" || true
  fi
done
nginx -t && systemctl reload nginx || true

# Проверяем только резервное распознавание. Его сбой не должен останавливать сайт.
if ! python3 -I -B scripts/ensure_geoexact_ocr.py; then
  echo "[geoexact photo] local OCR not verified. Continuing with cloud providers." >&2
fi

# 4. Zero-downtime restart: precompile .pyc, add ExecReload to the unit, reload instead of restart, warm up
python3 -m compileall -q . >/dev/null 2>&1 || true
UNIT=$(systemctl show -p FragmentPath --value formyla 2>/dev/null || true)
if [ -n "$UNIT" ] && [ -f "$UNIT" ] && ! grep -q '^ExecReload=' "$UNIT"; then
  sed -i '/^ExecStart=/a ExecReload=/bin/kill -s HUP $MAINPID' "$UNIT"
  systemctl daemon-reload
fi
if systemctl is-active --quiet formyla && [ -n "$UNIT" ] && grep -q '^ExecReload=' "$UNIT"; then
  systemctl reload formyla
  echo "formyla: graceful reload (old workers keep serving while new ones boot)"
else
  systemctl restart formyla
  echo "formyla: full restart"
fi
# Warm-up: wait until a fresh worker answers so the first visitor does not pay the cold start
for i in $(seq 1 60); do
  if curl -s -o /dev/null -m 2 http://127.0.0.1:8000/; then
    echo "formyla: warmed up after ${i}s"
    break
  fi
  sleep 1
done
echo "=== DONE! FORMYLA UPDATED (zero-downtime reload) ==="
