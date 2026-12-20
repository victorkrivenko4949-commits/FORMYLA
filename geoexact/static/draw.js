(() => {
  "use strict";
  const root = document.getElementById("geoexact");
  if (!root) return;
  const el = id => document.getElementById("gx-" + id);
  const api = root.dataset.api;
  const recognizeApi = root.dataset.recognize;
  const solutionApi = root.dataset.solution;
  let activeJob = null, result = null, polling = false, urls = [];
  // Задание «полное решение»: тот же диалог с Луной продолжается просьбой
  // решить задачу, DeepSeek оформляет ответ в LaTeX, KaTeX рисует формулы.
  let solutionJob = null;
  // Честный возраст задания: считается от серверного created (age_sec в
  // /active и /jobs/<id>), а не от момента загрузки страницы. Возврат в
  // раздел после смены другого показывает «уже строится 0:47», а не «часы
  // с нуля» — раньше это выглядело как перезапуск генерации, хотя задание
  // продолжало выполняться на сервере в фоне.
  let jobAge = null, jobAgeAt = 0;
  const setJobAge = sec => {
    if (typeof sec === "number" && isFinite(sec) && sec >= 0) {
      jobAge = sec; jobAgeAt = Date.now();
    }
  };
  const jobElapsed = () => jobAge == null ? 0 :
    Math.max(0, Math.round(jobAge + (Date.now() - jobAgeAt) / 1000));
  const jobClock = () => {
    const s = jobElapsed();
    return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  };
  // Распознанное фото: {plain, raw}. Если пользователь не редактировал текст,
  // в конвейер уходит исходное условие. После правок используем содержимое
  // поля, поэтому оно должно сохранять группировку и все операции.
  let recognized = null;
  const status = text => { el("status").textContent = text; };
  // Обновление страницы не должно терять условие, режим и готовый чертёж: текст и
  // номер последнего готового задания хранятся в браузере, сам результат — на сервере.
  const storeKey = "gx-state:" + (root.dataset.user || "");
  const loadState = () => {
    try { return JSON.parse(localStorage.getItem(storeKey)) || {}; } catch (e) { return {}; }
  };
  const saveState = patch => {
    try { localStorage.setItem(storeKey, JSON.stringify(Object.assign(loadState(), patch))); } catch (e) { /* private mode */ }
  };
  const currentMode = () => root.querySelector('input[name="gx-mode"]:checked')?.value || "base";
  const persistForm = () => saveState({problem: el("problem").value, recognized, mode: currentMode()});
  function clearUrls() { urls.forEach(URL.revokeObjectURL); urls = []; }
  function imageURL(svg) {
    const url = URL.createObjectURL(new Blob([svg], {type: "image/svg+xml"}));
    urls.push(url); return url;
  }
  // Черточки равных отрезков можно скрыть: равенство остаётся видимым
  // по цвету (цвета групп зашиты в сам SVG серверным рендером).
  // Правило дописывается в <style> картинки — она остаётся обычным <img>.
  function withTicks(svg, show) {
    if (show || !svg || svg.indexOf("</style>") < 0) return svg;
    return svg.replace("</style>", "\n    .tick { display: none; }\n  </style>");
  }
  // Окружности можно убрать с чертежа кнопками «Убрать окружность N».
  // Каждой фигурной окружности (классы circ/aux-circ — точки-маркеры .pt
  // и дуги-пути не трогаем) присваивается номер по порядку в SVG.
  // Вместе с окружностью скрывается её центр: точка и подпись —
  // «подписывать окружность» на чертеже не нужно.
  let circHidden = new Set();
  function annotateCircles(svg) {
    if (!svg || svg.indexOf("data-circ=") >= 0) return svg;   // уже размечен
    const dotRe = /<circle class="pt" data-point="([^"]+)"[^>]*?cx="([^"]+)" cy="([^"]+)"/g;
    const byPos = new Map();
    let m;
    while ((m = dotRe.exec(svg))) byPos.set(m[2] + "|" + m[3], m[1]);
    // центр каждой окружности — по совпадению координат с точкой-маркером
    const centers = new Map();                       // имя точки -> номер окружности
    let i = 0;
    svg = svg.replace(/<circle class="(circ|aux-circ)"([^>]*)>/g, (all, cls, attrs) => {
      i++;
      const cx = (/cx="([^"]+)"/.exec(attrs) || [])[1];
      const cy = (/cy="([^"]+)"/.exec(attrs) || [])[1];
      const name = byPos.get(cx + "|" + cy);
      if (name && !centers.has(name)) centers.set(name, i);
      return `<circle class="${cls}" data-circ="${i}"${attrs}>`;
    });
    if (centers.size)
      svg = svg.replace(/<(circle class="pt"|text class="lab") data-point="([^"]+)"([^>]*)>/g,
        (all, tag, name, rest) => centers.has(name)
          ? `<${tag} data-point="${name}" data-circ="${centers.get(name)}"${rest}>` : all);
    return svg;
  }
  function withCircles(svg) {
    svg = annotateCircles(svg);
    if (!svg || !circHidden.size || svg.indexOf("</style>") < 0) return svg;
    const rules = [...circHidden].map(i => `[data-circ="${i}"] { display: none; }`)
      .join("\n    ");
    return svg.replace("</style>", `\n    ${rules}\n  </style>`);
  }
  function circCount(svg) {
    return !svg ? 0 : (svg.match(/<circle class="(?:circ|aux-circ)"/g) || []).length;
  }
  function syncCircButtons(count) {
    const wrap = el("circ-wrap");
    if (!count) { wrap.hidden = true; wrap.replaceChildren(); circHidden.clear(); return; }
    wrap.hidden = false;
    if (wrap.childElementCount !== count) {
      wrap.replaceChildren();
      for (let i = 1; i <= count; i++) {
        const b = document.createElement("button");
        b.type = "button"; b.dataset.circ = i;
        b.addEventListener("click", () => {
          circHidden.has(i) ? circHidden.delete(i) : circHidden.add(i);
          render();
        });
        wrap.appendChild(b);
      }
    }
    [...wrap.children].forEach(b => {
      const i = +b.dataset.circ;
      b.textContent = circHidden.has(i) ? `Показать окружность ${i}` : `Убрать окружность ${i}`;
    });
  }
  function render() {
    clearUrls();
    const full = !result.svg_base || el("toggle").checked;
    const raw = full ? result.svg : result.svg_base;
    const url = imageURL(withCircles(withTicks(raw, el("ticks").checked)));
    el("image").src = url; el("download").href = url;
    // Кнопки окружностей — по чертежу, который сейчас показан
    syncCircButtons(circCount(annotateCircles(raw)));
    // Переключатель виден всегда, пока есть чертёж; без черточек он неактивен.
    const hasTicks = !!raw && raw.indexOf('<path class="tick') >= 0;
    el("ticks-wrap").hidden = false;
    el("ticks").disabled = !hasTicks;
    el("ticks-wrap").title = hasTicks ? "" : "В этом чертеже нет черточек равенства";
    el("ticks-wrap").style.opacity = hasTicks ? "" : "0.5";
    el("detail").hidden = !full || !result.svg_detail;
    if (full && result.svg_detail)
      el("detail-image").src = imageURL(withCircles(withTicks(result.svg_detail, el("ticks").checked)));
    else el("detail-image").removeAttribute("src");
  }
  function show(data) {
    result = data;
    circHidden = new Set();   // новый чертёж — окружности снова видимы
    el("toggle").checked = true;
    el("toggle-wrap").hidden = !data.with_aux || !data.svg_base;
    el("another").hidden = !(data.with_aux && lastJob);
    // Полное решение доступно для любого готового чертежа: сервер продолжит
    // диалог с ИИ-тьютором, если он был, или начнёт новый по этому условию.
    el("solution").hidden = !lastJob;
    el("another").textContent = Array.isArray(data.expert_history) && data.expert_history.length
      ? "Использовать другое доп. построение" : "ИИ-тьютор не ответил: повторить запрос";
    const fail = data.with_aux && data.expert_status && data.expert_status !== "OK";
    el("expert-note").hidden = !fail;
    const rejected = fail && String(data.expert_status).startsWith("REJECTED:");
    el("expert-note").textContent = !fail ? "" : rejected
      ? "ИИ-тьютор предложил построение, но нарисовать его не удалось. Кнопка ниже попросит другое."
      : "ИИ-тьютор не успел предложить доп. построение. Кнопка ниже отправит запрос заново.";
    el("result").hidden = false;
    const value = data.measured;
    el("measured").textContent = value == null ? "" :
      "Измерено на чертеже: " + Number(value).toLocaleString("ru-RU", {maximumSignificantDigits: 8}) +
      ". Это не доказанный ответ.";
    el("warnings").replaceChildren();
    // Предупреждения приходят с сервера уже пользовательским языком (без
    // внутренних кодов). Подстраховка на случай старого кэша: технический
    // код в начале строки отрезаем, текст — показываем как есть.
    const warnings = (data.warnings || []).map(w => {
      const m = String(w).match(/^([A-Z_]+):\s*([\s\S]*)$/);
      return m ? m[2] : String(w);
    });
    const notice = {
      approximate: "Чертёж построен, но автоматическая проверка подтвердила не всё условие. Сверьте его с текстом задачи.",
      simplified: "Чертёж построен по упрощённой схеме: часть условий могла быть не учтена.",
      sketch: "Показан схематичный чертёж по ключевым словам условия; пропорции условные."
    }[data.verification];
    if (notice) warnings.unshift(notice);
    if (data.space === "space") warnings.push("Размеры и углы вычислены в 3D. Плоская проекция может выглядеть иначе.");
    warnings.forEach(text => {
      const li = document.createElement("li"); li.textContent = text;
      el("warnings").appendChild(li);
    });
    render();
  }
  async function jsonResponse(response) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const code = response.status;
      const msg = data.error || (code === 401 ? "Войдите в аккаунт и обновите страницу."
        : code === 502 || code === 503 || code === 504
          ? "Сервер не ответил вовремя (код " + code + "). Попробуйте ещё раз через минуту."
          : "Ошибка сервера (код " + code + "). Попробуйте позже.");
      const error = new Error(data.error_id ? msg + " Код ошибки: " + data.error_id : msg);
      // 5xx при опросе готовности — обычно перезапуск сервера: опрос повторит.
      error.transient = code >= 500;
      throw error;
    }
    return data;
  }
  let lastJob = null;
  // Markdown решения от DeepSeek -> безопасный HTML (формулы $...$ остаются
  // для KaTeX). Экранирование сначала, теги внутри — только наши.
  function solutionHTML(markdown) {
    const esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const lines = esc(String(markdown || "")).split(/\r?\n/);
    const out = [];
    let list = null, para = [];
    const flushPara = () => {
      if (para.length) {
        const joined = para.join("<br>");
        // Абзац финального ответа — с метки «Ответ:» — подсвечиваем рамкой
        const cls = /^<strong>Ответ/.test(joined) ? " class=\"gx-answer\"" : "";
        out.push("<p" + cls + ">" + joined + "</p>"); para = [];
      } };
    const flushList = () => { if (list) { out.push("</" + list + ">"); list = null; } };
    for (const line of lines) {
      const t = line.trim();
      if (!t) { flushPara(); flushList(); continue; }
      const bold = s => s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      const h = t.match(/^#{1,4}\s+(.*)$/);
      if (h) { flushPara(); flushList(); out.push("<h3>" + bold(h[1]) + "</h3>"); continue; }
      const ul = t.match(/^[-*]\s+(.*)$/);
      if (ul) { flushPara(); if (list !== "ul") { flushList(); out.push("<ul>"); list = "ul"; } out.push("<li>" + bold(ul[1]) + "</li>"); continue; }
      const ol = t.match(/^\d+[.)]\s+(.*)$/);
      if (ol) { flushPara(); if (list !== "ol") { flushList(); out.push("<ol>"); list = "ol"; } out.push("<li>" + bold(ol[1]) + "</li>"); continue; }
      para.push(bold(t));
    }
    flushPara(); flushList();
    return out.join("\n");
  }
  function renderSolution(res) {
    const box = el("solution-box"), text = el("solution-text");
    text.innerHTML = solutionHTML(res.markdown);
    box.hidden = false;
    try { if (typeof reRenderMath === "function") reRenderMath(text); } catch (e) { /* KaTeX не загрузился — формулы останутся текстом */ }
    // Абзацы «Ответ: …» подсвечиваем и после KaTeX (рендер меняет текстовые
    // узлы, но не классы абзацев).
    text.querySelectorAll("p").forEach(p => {
      if (/^\s*Ответ\s*:/i.test(p.textContent)) p.classList.add("gx-answer");
    });
    box.scrollIntoView({behavior: "smooth", block: "nearest"});
  }
  async function poll() {
    if (polling || !activeJob) return;
    polling = true; el("resume").hidden = true;
    const isSolution = activeJob === solutionJob;
    try {
      let misses = 0;
      for (let i = 0; i < 620; i++) {
        let data;
        try {
          data = await jsonResponse(await fetch(api + "/" + activeJob,
            {credentials: "same-origin", cache: "no-store"}));
          misses = 0;
        } catch (error) {
          // Задание живёт в БД сервера: короткий сбой связи или перезапуск
          // сервера (502/504, обрыв сети) не должен обрывать ожидание чертежа.
          const transient = error.transient || error instanceof TypeError;
          if (!transient || ++misses > 10) throw error;
          status("Связь с сервером прервалась, ждём ответа… " + jobClock());
          await new Promise(resolve => setTimeout(resolve, 3000));
          continue;
        }
        if (data.age_sec != null) setJobAge(data.age_sec);
        if (data.status === "done" || data.status === "failed") {
          if (data.result?.kind === "solution") {
            // Решение (успешное или нет) не становится «последним чертежом»:
            // кнопки «другое построение» и «полное решение» продолжают
            // ссылаться на исходный чертёж.
            activeJob = null;
            el("submit").disabled = false;
            if (data.result.ok) {
              renderSolution(data.result);
              status("Полное решение готово.");
            }
            else status(data.result.detail || "Не удалось получить полное решение. Попробуйте ещё раз.");
            return;
          }
          lastJob = activeJob;
          saveState({job: data.result?.ok ? lastJob : null});
          activeJob = null;
          el("submit").disabled = false;
          if (data.result?.ok) {
            show(data.result);
            status(["approximate", "simplified", "sketch"].includes(data.result.verification)
              ? "Чертёж готов (приближённый)." : "Чертёж готов.");
          }
          else status((data.result?.detail || "Не удалось построить чертёж.") +
            (data.result?.reason ? " Код: " + data.result.reason : ""));
          return;
        }
        const sec = jobElapsed();
        const auxMode = root.querySelector('input[name="gx-mode"]:checked')?.value === "aux";
        status(data.status === "running"
          ? (isSolution ? "Тьютор решает задачу… " + jobClock()
              : "Чертёж строится в фоне — уже " + jobClock() + (!auxMode ? "" : (sec > 60
              ? " (сложная задача, около 100 секунд, не дольше 3 минут)"
              : " (с доп. построением обычно около 50 секунд, сложные около 100)"))
              + ". Раздел можно менять — построение не прервётся")
          : "Запрос в очереди… " + jobClock() + " (очередь живёт на сервере, раздел менять можно)");
        await new Promise(resolve => setTimeout(resolve, 3000));
      }
      throw new Error("Ожидание затянулось. Можно проверить готовность без нового платного запроса.");
    } catch (error) {
      status(error.message); el("resume").hidden = false;
    } finally { polling = false; }
  }
  el("another").addEventListener("click", () => {
    if (activeJob || !lastJob) return;
    submitJob(lastJob);
  });
  el("solution").addEventListener("click", async () => {
    // «Запросить полное решение»: тот же диалог с Луной продолжается
    // просьбой решить задачу; кнопка не делает нового чертежа.
    if (activeJob || !lastJob) return;
    el("solution").disabled = true;
    el("solution-box").hidden = true;
    status("Запрашиваем полное решение…");
    try {
      const data = await jsonResponse(await fetch(solutionApi, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": root.dataset.csrf},
        body: JSON.stringify({job_id: lastJob})
      }));
      solutionJob = data.job_id;
      activeJob = data.job_id;
      await poll();
    } catch (error) { status(error.message); }
    finally { el("solution").disabled = false; }
  });
  el("form").addEventListener("submit", event => {
    event.preventDefault();
    submitJob(null);
  });
  async function submitJob(retryOf) {
    if (activeJob || recognizing) return;
    if (proposal) {
      el("compare-hint").focus();
      return;
    }
    el("submit").disabled = true; el("another").disabled = true;
    persistForm(); saveState({job: null});
    el("result").hidden = true; clearUrls(); status("Отправляем запрос…");
    try {
      const userText = el("problem").value;
      // Отправляем правки дословно. Нетронутую запись сохраняем в исходном виде.
      const problem = recognized && userText === recognized.plain ? recognized.raw : userText;
      const data = await jsonResponse(await fetch(api, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": root.dataset.csrf},
        body: JSON.stringify(Object.assign({
          problem,
          with_aux: retryOf ? true : root.querySelector('input[name="gx-mode"]:checked').value === "aux"
        }, retryOf ? {retry_of: retryOf} : {}))
      }));
      activeJob = data.job_id; setJobAge(0); await poll();
    } catch (error) { status(error.message); el("submit").disabled = false; }
    finally { el("another").disabled = false; }
  }
  el("resume").addEventListener("click", poll);
  el("toggle").addEventListener("change", () => { saveState({full: el("toggle").checked}); render(); });
  el("ticks").addEventListener("change", () => { saveState({ticks: el("ticks").checked}); render(); });
  el("problem").addEventListener("input", persistForm);
  root.querySelectorAll('input[name="gx-mode"]').forEach(r => r.addEventListener("change", persistForm));
  window.addEventListener("pagehide", clearUrls);

  // ── Распознавание фото (кнопка «Распознать по фото» + Ctrl+V) ────────
  function latexToPlain(src) {
    if (!src) return "";
    let t = String(src);
    // Math-разделители $...$ / $$...$$ / \(...\) / \[...\]
    t = t.replace(/\$\$([\s\S]*?)\$\$/g, "$1").replace(/\$([^$\n]*)\$/g, "$1");
    t = t.replace(/\\\[([\s\S]*?)\\\]/g, "$1").replace(/\\\((.*?)\\\)/g, "$1");
    t = t.replace(/\\%/g, "%");
    // Keep an isolated numeric fraction readable, but don't flatten a
    // compound denominator, a product or a power into ambiguous plain text.
    t = t.replace(/(^|[=(+\-−≤≥<>≈])([ \t]*)\\frac\s*\{\s*(\d+)\s*\}\s*\{\s*(\d+)\s*\}(?=[ \t]*(?:$|[=),;+\-−≤≥<>≈]|[.!?](?:\s|$)))/g,
                  "$1$2$3/$4");
    t = t.replace(/\\(?:operatorname|mathrm)\s*\{\s*(cos|sin|tan|cot|arccos|arcsin|arctan|ln|log)\s*\}/gi, "$1");
    t = t.replace(/\^(?:\{\\circ\}|\\circ(?![a-zA-Z]))/g, "°");
    // Editing any word sends this entire field. Keep the original LaTeX
    // whenever conversion would discard grouping, a vector/bar or an index.
    if (/[{}]/.test(t)) return String(src);
    // Частые команды -> символы
    const map = {
      "\\angle": "∠", "\\triangle": "△", "\\degree": "°",
      "\\cdot": "·", "\\times": "×", "\\div": ":", "\\perp": "⊥",
      "\\parallel": "∥", "\\cong": "≅", "\\sim": "∼", "\\approx": "≈",
      "\\arccos": "arccos", "\\arcsin": "arcsin", "\\arctan": "arctan",
      "\\cos": "cos", "\\sin": "sin", "\\tan": "tan", "\\cot": "cot",
      "\\ln": "ln", "\\log": "log",
      "\\alpha": "α", "\\beta": "β", "\\gamma": "γ", "\\delta": "δ",
      "\\varepsilon": "ε", "\\epsilon": "ε", "\\theta": "θ", "\\varphi": "φ",
      "\\phi": "φ", "\\omega": "ω", "\\lambda": "λ", "\\mu": "μ", "\\pi": "π",
      "\\Rightarrow": "⇒", "\\rightarrow": "→",
      "\\quad": " ", "\\qquad": " ", "\\;": " ", "\\,": " ", "\\ ": " "
    };
    // Match a whole command. Partial matches such as \sin inside \sinh
    // or \angle inside \measuredangle must never drop the leading slash.
    t = t.replace(/\\(?:[a-zA-Z]+|[^\n])/g, cmd => map[cmd] ?? cmd);
    if (t.includes("\\")) return String(src);
    t = t.replace(/[ \t]{2,}/g, " ");
    return t.trim();
  }

  // Сжатие/конвертация фото (HEIC с iPhone и тяжёлые JPEG -> JPEG ≤1600px),
  // компактные изображения сохраняем без дополнительных потерь JPEG.
  function compressPhoto(file) {
    // Некоторые мобильные браузеры не умеют createImageBitmap или не
    // декодируют им HEIC/нестандартные файлы с камеры. Резерв — обычный
    // <img> через object URL: он декодирует всё, что показывает браузер,
    // а canvas учитывает EXIF-поворот и удаляет метаданные.
    const loadViaImg = () => new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        URL.revokeObjectURL(url);
        resolve({width: img.naturalWidth, height: img.naturalHeight,
          draw: (cv, w, h) => cv.getContext("2d").drawImage(img, 0, 0, w, h)});
      };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error(
        "Браузер не смог открыть фото. Сохраните его как JPEG/PNG и попробуйте снова.")); };
      img.src = url;
    });
    const loadBitmap = typeof createImageBitmap === "function"
      ? () => createImageBitmap(file, {imageOrientation: "from-image"})
          .then(bitmap => ({width: bitmap.width, height: bitmap.height,
            draw: (cv, w, h) => cv.getContext("2d").drawImage(bitmap, 0, 0, w, h),
            close: () => bitmap.close && bitmap.close()}))
          .catch(loadViaImg)
      : loadViaImg;
    return loadBitmap().then(bitmap => {
      const maxDim = 1600, quality = 0.92;
      let w = bitmap.width, h = bitmap.height;
      if (Math.max(w, h) > maxDim) {
        const k = maxDim / Math.max(w, h);
        w = Math.round(w * k); h = Math.round(h * k);
      }
      const cv = document.createElement("canvas");
      cv.width = w; cv.height = h;
      // При сохранении в JPEG прозрачный фон PNG иначе становится чёрным.
      const ctx = cv.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, w, h);
      bitmap.draw(cv, w, h);
      if (bitmap.close) bitmap.close();
      return new Promise((resolve, reject) => {
        // Исходный файл не отправляем. Canvas учитывает поворот, убирает
        // метаданные и подставляет белый фон под прозрачные пиксели.
        const fail = () => reject(new Error("Не удалось подготовить фото. Попробуйте снимок меньшего размера."));
        const jpeg = () => cv.toBlob(blob => {
          if (blob && blob.size) resolve(blob);
          else fail();
        }, "image/jpeg", quality);
        // A second JPEG pass blurs small indices. Keep the decoded pixels
        // lossless when the cleaned canvas fits the same 1 MiB budget.
        cv.toBlob(blob => {
          if (blob && blob.size && blob.size <= 1024 * 1024) resolve(blob);
          else jpeg();
        }, "image/png");
      });
    });
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result || "").split(",")[1] || "");
      fr.onerror = () => reject(new Error("Не удалось прочитать файл."));
      fr.readAsDataURL(file);
    });
  }

  // Снимок существует только в текущем документе. Сохраняем в черновике
  // только текст из поля условия. Фотографию и её временный адрес не сохраняем.
  let recognizing = false, proposal = null, previewUrl = null;
  const compareHint = "Сверьте буквы точек, числа и формулы с фото. Текст ниже можно исправить.";
  function reviewSpans(text) {
    // Keep source offsets for selecting the original characters, without
    // substituting a point, angle or subscript based on a guess.
    const spans = [];
    const hasAngles = text.includes("∠");
    const words = [...text.matchAll(/\S+/g)];
    for (let i = 0; i < words.length && spans.length < 5; i++) {
      const match = words[i], token = match[0], prev = words[i - 1]?.[0] || "";
      if (token.length > 14) continue;
      let start = match.index, part = token;
      const splitName = /треугольник[аеуы]?$/i.test(words[i - 2]?.[0] || "") &&
        /^[A-ZА-Я]$/.test(prev) && /^[A-ZА-Я]{2}[.,;:]?$/.test(token);
      if (splitName) {
        start = words[i - 1].index;
        part = text.slice(start, match.index + token.length);
      } else if (!(
        /[©№]|[A-ZА-Я],[,.]|^Z[A-ZА-Я]{3}(?![A-ZА-Я])/.test(token) ||
        /[A-ZА-Я](?:['’][A-ZА-Яи]|\\(?=[,.;:]|$))/.test(token) ||
        (/^(?:точки|отрезков)$/i.test(prev) && /^[A-ZА-Я]{1,2}и$/.test(token) &&
          /^[A-ZА-Я]{1,2}[.,;:]?$/.test(words[i + 1]?.[0] || "")) ||
        (["||", "∥", "⊥"].includes(prev) && /^[A-ZА-Я][А-Я][.,;:]?$/.test(token)) ||
        (/тетраэдр[аеу]?$/i.test(prev) && /^[A-ZА-Я]{3}[.,;:]?$/.test(token)) ||
        (/[+=]$/.test(prev) && /^[A-ZА-Я]{4}$/.test(token) && hasAngles)
      )) continue;
      if (!/,[,.]$/.test(part)) part = part.replace(/[.,;:]$/, "");
      if (part && part.length <= 16) spans.push({start, part});
    }
    return spans;
  }
  function updatePhotoHint() {
    if (proposal || el("compare").hidden || !recognized) return;
    const hint = el("compare-hint"), field = el("problem");
    if (recognized.engine !== "tesseract") {
      hint.textContent = recognized.plain === recognized.raw && /[{}\\]/.test(recognized.raw)
        ? "Формулы оставлены в записи LaTeX. Сверьте с фото числа, скобки и обозначения."
        : compareHint;
      return;
    }
    const spans = reviewSpans(field.value);
    hint.textContent = spans.length
      ? "Нажмите на обозначение и сверьте его с фото. Проверьте буквы, индексы и углы."
      : "Сверьте с фото буквы точек, индексы, углы и числа. Текст ниже можно исправить.";
    if (!spans.length) return;
    const actions = document.createElement("span");
    actions.className = "gx-compare-actions";
    for (const {start, part} of spans) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = part;
      button.setAttribute("aria-label", "Выделить в условии " + part);
      button.addEventListener("click", () => {
        if (field.value.slice(start, start + part.length) !== part) return updatePhotoHint();
        field.focus();
        field.setSelectionRange(start, start + part.length);
      });
      actions.append(button);
    }
    hint.append(actions);
  }
  el("problem").addEventListener("input", updatePhotoHint);
  function zoomScan(zoomed) {
    el("scan").classList.toggle("gx-zoomed", zoomed);
    el("zoom").setAttribute("aria-pressed", String(zoomed));
    el("zoom").textContent = zoomed ? "Уменьшить" : "Увеличить";
  }
  function clearComparison() {
    proposal = null;
    el("compare-hint").replaceChildren();
    el("proposal").hidden = el("compare").hidden = true;
    el("proposal-text").textContent = "";
    el("preview").removeAttribute("src");
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    zoomScan(false);
  }
  function usePhoto(value) {
    recognized = value;
    el("problem").value = value.plain;
    proposal = null;
    el("proposal").hidden = true;
    el("proposal-text").textContent = "";
    el("dismiss").textContent = "Убрать фото";
    updatePhotoHint();
    persistForm();
    status("Проверьте условие и нажмите «Построить чертёж».");
  }
  el("use-photo").addEventListener("click", () => {
    if (proposal) usePhoto(proposal);
    el("problem").focus();
  });
  el("dismiss").addEventListener("click", () => {
    clearComparison();
    if (!activeJob) status("");
    el("problem").focus();
  });
  el("zoom").addEventListener("click", () => zoomScan(!el("scan").classList.contains("gx-zoomed")));
  window.addEventListener("pagehide", event => { if (!event.persisted) clearComparison(); });
  async function recognizePhoto(file) {
    // На части мобильных браузеров file.type пуст даже для корректного JPEG
    // с камеры — нельзя молча выходить: фото обязано попасть в конвейер.
    if (!file) return;
    const looksImage = !file.type || file.type.startsWith("image/") ||
      /\.(jpe?g|png|webp|heic|heif|bmp|gif)$/i.test(file.name || "");
    if (!looksImage) return;
    if (recognizing || activeJob) return;
    clearComparison();
    recognizing = true; el("submit").disabled = true;
    status("Распознаём фото…");
    try {
      const compressed = await compressPhoto(file);
      const b64 = await fileToBase64(compressed);
      const r = await fetch(recognizeApi, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": root.dataset.csrf},
        body: JSON.stringify({image: b64, mime: compressed.type || "image/jpeg"})
      });
      const d = await jsonResponse(r);
      const raw = String(d.text || "").trim();
      if (raw.length < 10) throw new Error("На фото не найден текст условия.");
      // Tesseract returns literal text. Its stray backslashes next to
      // indices and punctuation must stay visible for comparison.
      const plain = d.engine === "tesseract" ? raw : latexToPlain(raw);
      const value = {plain, raw, engine: d.engine};
      previewUrl = URL.createObjectURL(compressed);
      el("preview").src = previewUrl;
      el("compare").hidden = false;
      // Проверяем текущее содержимое, включая правки за время запроса.
      if (el("problem").value.trim() && el("problem").value !== value.plain) {
        proposal = value;
        el("proposal-text").textContent = value.plain;
        el("proposal").hidden = false;
        el("dismiss").textContent = "Оставить мой текст";
        const message = "В поле уже есть условие. Выберите, какой текст использовать.";
        el("compare-hint").textContent = message;
        status(message);
      } else {
        usePhoto(value);
      }
      el("compare-hint").focus();
    } catch (error) {
      status(error.message);
    } finally {
      recognizing = false; el("submit").disabled = Boolean(activeJob);
    }
  }

  const photoInput = el("photo-input");
  if (photoInput) photoInput.addEventListener("change", () => {
    if (photoInput.files && photoInput.files[0]) recognizePhoto(photoInput.files[0]);
    photoInput.value = "";
  });

  // Ctrl+V: вставка фото прямо в поле условия (или в любую точку блока)
  root.addEventListener("paste", event => {
    const items = event.clipboardData && event.clipboardData.items;
    if (!items) return;
    for (const item of items) {
      if (item.type && item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) { event.preventDefault(); recognizePhoto(file); }
        return;
      }
    }
  });

  // Refreshing the page must not force another paid generation.
  const saved = loadState();
  if (typeof saved.problem === "string" && !el("problem").value) {
    el("problem").value = saved.problem;
    const old = saved.recognized;
    if (old && typeof old.plain === "string" && typeof old.raw === "string" && old.raw) {
      // Refresh an untouched draft produced by the old lossy formatter.
      // Never replace a draft that the student has edited.
      const plain = old.engine === "tesseract" ? old.raw : latexToPlain(old.raw);
      recognized = {...old, plain};
      if (saved.problem === old.plain) el("problem").value = plain;
    }
    const radio = root.querySelector('input[name="gx-mode"][value="' + saved.mode + '"]');
    if (radio) radio.checked = true;
    if (typeof saved.ticks === "boolean") el("ticks").checked = saved.ticks;
  }
  async function restoreResult(job) {
    // Готовый чертёж берётся с сервера повторно, без нового платного запроса.
    try {
      const data = await jsonResponse(await fetch(api + "/" + job,
        {credentials: "same-origin", cache: "no-store"}));
      if (data.status === "done" && data.result?.ok
          && data.result.kind !== "solution") {
        lastJob = job;
        if (!el("problem").value && data.result.problem_text) el("problem").value = data.result.problem_text;
        const radio = root.querySelector('input[name="gx-mode"][value="' + (data.result.with_aux ? "aux" : "base") + '"]');
        if (radio && !saved.problem) radio.checked = true;
        show(data.result);
        if (saved.full === false && !el("toggle-wrap").hidden) { el("toggle").checked = false; render(); }
        status("Чертёж восстановлен после обновления страницы.");
        return;
      }
    } catch (e) { /* задание удалено или недоступно */ }
    saveState({job: null});
  }
  el("submit").disabled = true;
  fetch(root.dataset.active, {credentials: "same-origin", cache: "no-store"})
    .then(jsonResponse).then(async data => {
      if (data.job_id) {
        // Возобновление после смены раздела: задание продолжало выполняться
        // на сервере в фоне — подхватываем его таймер и тип (решение/чертёж).
        activeJob = data.job_id;
        if (data.with_aux === 2) solutionJob = data.job_id;
        setJobAge(data.age_sec || 0);
        return poll();
      }
      // Последний готовый чертёж хранится на сервере: обновление страницы (и другое
      // устройство) не теряет его, даже если браузер не сохранил своё состояние.
      let job = saved.job;
      if (!job) {
        try { job = (await jsonResponse(await fetch(root.dataset.last,
          {credentials: "same-origin", cache: "no-store"}))).job_id; } catch (e) { job = null; }
      }
      if (job) await restoreResult(job);
      el("submit").disabled = recognizing;
    }).catch(error => { status(error.message); el("submit").disabled = recognizing; });
})();
