/**
 * 메뉴판 번역·재료 분석기 프런트엔드 (Vercel 배포용 Pure Vanilla JS, 100% 상대 경로)
 * - OCR 모델 선택 지원:
 *     1) Tesseract OCR (기존 내장 ./tools/ocr/)
 *     2) ONNX OCR (PaddleOCR + onnxruntime-web ./tools/onnx/)
 */
const IS_HTTP = /^https?:$/.test(location.protocol);
const relUrl = (relPath) => new URL(relPath, document.baseURI).href;
const TRANSLATE_TIMEOUT_MS = 20000;
const LOW_CONF_THRESHOLD = 60;
const MAX_IMAGE_SIDE = 1400;
const UI_LANGS = ["ko", "en", "ja", "zh"];
const OCR_ENGINES = ["tesseract", "onnx"];

const STORAGE_KEYS = {
  PREF: "menu_translator_pref_v3",
  FAV: "menu_translator_fav_v3",
  HISTORY: "menu_translator_history_v3",
};

const state = {
  serverOnline: false,
  ocrEngine: "tesseract", // "tesseract" | "onnx"
  ocrReady: IS_HTTP,
  ocrMissing: [],
  onnxReady: null, // null=확인중, true=준비됨, false=파일미배치
  onnxMissing: [],
  health: undefined,
  lang: "ko",
  dietType: "none",
  allergens: [],
  hideConflict: false,
  currentItems: [],
  baseCanvas: null,
  origBaseCanvas: null,
  rotationDeg: 0,
  enhancedMode: false,
  cropMode: false,
  corners: null,
  dragIdx: -1,
  ocrWorkerPromise: null,
  ocrLogger: null,
  ocrLines: [],
  ocrBusy: false,
};

const perf = (window.__perf = {
  t_select: null, preprocess_ms: null, warp_ms: null, ocr_init_ms: null,
  ocr_ms: null, translate_api_ms: null, server_elapsed_ms: null, render_ms: null, total_ms: null, ocr_runs: [],
});

const T = (key, vars) => window.I18N.t(key, state.lang, vars);
const $ = (id) => document.getElementById(id);
const r1 = (n) => Math.round(n * 10) / 10;

function escapeHtml(str) {
  return String(str === null || str === undefined ? "" : str)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function applyI18n() {
  const ko = window.I18N.t("disclaimerKo", "ko");
  const msg = T("disclaimer");
  document.querySelectorAll("[data-disclaimer]").forEach((el) => {
    el.innerHTML = `<strong>${escapeHtml(ko)}.</strong> ${escapeHtml(msg)}`;
    el.setAttribute("lang", state.lang);
  });
  $("hideConflictText").textContent = T("hideConflict");
  $("lowConfTitle").textContent = T("lowConfTitle");
  $("lowConfHint").textContent = T("lowConfHint");
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = T(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-aria]").forEach((el) => el.setAttribute("aria-label", T(el.dataset.i18nAria)));
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => el.setAttribute("placeholder", T(el.dataset.i18nPlaceholder)));
  document.documentElement.setAttribute("lang", state.lang);
  document.title = `${T("appTitle")} (MenuLens)`;
  renderLangButtons();
  renderOcrModelUi();
  updateEnhanceBtn();
  renderServerStatusBar();
}

function allergenName(code) {
  const list = (window.MENU_SEED_DATA && window.MENU_SEED_DATA.allergens) || [];
  const al = list.find((a) => a.code === code);
  if (!al) return code;
  return al[`name_${state.lang}`] || al.name_ko || al.name_en || code;
}

function renderLangButtons() {
  document.querySelectorAll("#langButtons .lang-btn").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.lang === state.lang));
  });
}

function setLang(lang) {
  if (!UI_LANGS.includes(lang) || lang === state.lang) return;
  state.lang = lang;
  applyI18n();
  renderAllergenGrid();
  renderHistoryAndFavorites();
  if (state.currentItems.length > 0) {
    renderMenuCards();
    translateMenu({ silentHistory: true });
  }
}

// -------------------- OCR 모델 선택 (Tesseract OCR / ONNX OCR) --------------------
function activeEngineLabel() {
  return state.ocrEngine === "onnx" ? T("modelOnnxName") : T("modelTesseractName");
}

function renderOcrModelUi() {
  document.querySelectorAll("#ocrModelButtons .model-btn").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.ocrEngine === state.ocrEngine));
  });
  const badge = $("ocrModelBadge");
  if (badge) {
    badge.textContent = activeEngineLabel();
    badge.className = state.ocrEngine === "onnx" ? "badge badge-ai" : "badge badge-info";
  }
  const st = $("ocrModelStatus");
  if (!st) return;
  st.className = "hint-text";
  if (state.ocrEngine === "tesseract") {
    st.textContent = T("modelStatusTesseract");
  } else if (state.onnxReady === null) {
    st.textContent = T("modelStatusOnnxChecking");
  } else if (state.onnxReady) {
    st.className = "hint-text hint-ok";
    st.textContent = T("modelStatusOnnxReady");
  } else {
    st.className = "hint-text hint-warn";
    st.textContent = T("modelStatusOnnxMissing", { files: state.onnxMissing.join(", ") });
  }
}

function setOcrEngine(engine) {
  if (!OCR_ENGINES.includes(engine)) return;
  state.ocrEngine = engine;
  savePreferences();
  renderOcrModelUi();
  if (engine === "onnx" && IS_HTTP) {
    checkOnnxAvailability().then(() => {
      if (state.onnxReady && state.baseCanvas && window.ONNX_OCR) window.ONNX_OCR.preload();
    });
  } else if (engine === "tesseract" && state.baseCanvas) {
    preloadOcrWorker();
  }
}

async function checkOnnxAvailability() {
  if (!IS_HTTP || !window.ONNX_OCR) {
    state.onnxReady = false;
    state.onnxMissing = ["tools/onnx/ort.min.js", "tools/onnx/det.onnx", "tools/onnx/rec.onnx", "tools/onnx/korean_dict.txt"];
    renderOcrModelUi();
    return false;
  }
  const res = await window.ONNX_OCR.checkFiles();
  state.onnxReady = Boolean(res.ready);
  state.onnxMissing = res.missing || [];
  renderOcrModelUi();
  return state.onnxReady;
}

// -------------------- 로컬 저장소 --------------------
function loadPreferences() {
  state.lang = "ko";
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEYS.PREF) || "{}");
    if (saved.dietType) state.dietType = saved.dietType;
    if (Array.isArray(saved.allergens)) state.allergens = saved.allergens;
    if (OCR_ENGINES.includes(saved.ocrEngine)) state.ocrEngine = saved.ocrEngine;
  } catch (_) {}
  renderLangButtons();
  renderOcrModelUi();
  const radio = document.querySelector(`input[name="dietType"][value="${CSS.escape(state.dietType)}"]`);
  if (radio) radio.checked = true;
}

function savePreferences() {
  localStorage.setItem(
    STORAGE_KEYS.PREF,
    JSON.stringify({ dietType: state.dietType, allergens: state.allergens, ocrEngine: state.ocrEngine })
  );
}
function getFavorites() { try { return JSON.parse(localStorage.getItem(STORAGE_KEYS.FAV) || "[]"); } catch (_) { return []; } }
function saveFavorites(list) { localStorage.setItem(STORAGE_KEYS.FAV, JSON.stringify(list)); }
function getHistory() { try { return JSON.parse(localStorage.getItem(STORAGE_KEYS.HISTORY) || "[]"); } catch (_) { return []; } }
function saveHistory(list) { localStorage.setItem(STORAGE_KEYS.HISTORY, JSON.stringify(list.slice(0, 15))); }

function renderServerStatusBar() {
  const bar = $("serverStatus");
  const h = state.health;
  if (h === undefined) return;
  if (h === null) {
    bar.className = "status-bar status-standalone";
    bar.textContent = T("statusStandalone");
    return;
  }
  const ocrTag = h.ocrReady ? T("statusOcrReady") : T("statusOcrFiles", { a: h.ocrPresent, b: h.ocrTotal });
  bar.className = "status-bar status-online";
  bar.textContent = T("statusOnline", { db: h.dbCnt, ocr: ocrTag, ai: h.ai ? T("statusAiOn") : T("statusAiOff") });
}

async function checkServerHealth() {
  if (!IS_HTTP) {
    state.serverOnline = false;
    state.health = null;
    renderServerStatusBar();
    return;
  }
  try {
    const res = await fetch(relUrl("./api/health"), { signal: AbortSignal.timeout(4000) });
    const data = res.ok ? await res.json() : null;
    if (data && data.app === "menu-translator") {
      state.serverOnline = true;
      state.ocrReady = Boolean(data.ocr && data.ocr.ready);
      state.ocrMissing = (data.ocr && data.ocr.missing) || [];
      state.health = {
        dbCnt: data.db ? data.db.dishes_count : 0,
        ocrReady: state.ocrReady,
        ocrPresent: data.ocr ? data.ocr.present_count : 0,
        ocrTotal: data.ocr ? data.ocr.total_required : 0,
        ai: Boolean(data.ai && data.ai.configured),
      };
      renderServerStatusBar();
      return;
    }
  } catch (_) {}
  state.serverOnline = false;
  state.health = null;
  renderServerStatusBar();
}

function renderAllergenGrid() {
  const grid = $("allergenGrid");
  const list = (window.MENU_SEED_DATA && window.MENU_SEED_DATA.allergens) || [];
  grid.innerHTML = "";
  list.forEach((al) => {
    const label = document.createElement("label");
    label.className = "allergen-item";
    const checked = state.allergens.includes(al.code) ? "checked" : "";
    const sub = state.lang === "ko" ? "" : `<br><small style="color:#475569">${escapeHtml(allergenName(al.code))}</small>`;
    label.innerHTML = `<input type="checkbox" value="${escapeHtml(al.code)}" ${checked} /> <span>${escapeHtml(al.name_ko)}${sub}</span>`;
    label.querySelector("input").addEventListener("change", (e) => {
      if (e.target.checked) {
        if (!state.allergens.includes(al.code)) state.allergens.push(al.code);
      } else {
        state.allergens = state.allergens.filter((c) => c !== al.code);
      }
      savePreferences();
      renderMenuCards();
    });
    grid.appendChild(label);
  });
}

function showImageError(msg) {
  const el = $("imageError");
  el.textContent = msg || "";
  el.classList.toggle("hidden", !msg);
}

function isHeicFile(file) {
  return /heic|heif/i.test(file.type || "") || /\.(heic|heif)$/i.test(file.name || "");
}

function handleImageFile(file, customHint) {
  if (!file) return;
  showImageError("");
  perf.t_select = performance.now();
  perf.preprocess_ms = perf.warp_ms = perf.ocr_ms = perf.translate_api_ms = null;
  perf.server_elapsed_ms = perf.render_ms = perf.total_ms = null;

  const url = URL.createObjectURL(file);
  const img = new Image();
  img.onload = () => {
    URL.revokeObjectURL(url);
    const t0 = performance.now();
    let w = img.naturalWidth || img.width;
    let h = img.naturalHeight || img.height;
    const ratio = Math.min(1, MAX_IMAGE_SIDE / Math.max(w, h));
    w = Math.max(1, Math.round(w * ratio));
    h = Math.max(1, Math.round(h * ratio));
    const base = document.createElement("canvas");
    base.width = w;
    base.height = h;
    base.getContext("2d").drawImage(img, 0, 0, w, h);
    state.baseCanvas = base;
    state.origBaseCanvas = base;
    state.rotationDeg = 0;
    state.enhancedMode = false;
    exitCropMode();
    $("cropResetBtn").classList.add("hidden");
    updateEnhanceBtn();
    drawCanvasImage();
    $("previewBox").classList.remove("hidden");
    $("ocrHint").textContent = customHint || T("imgCompressed");
    perf.preprocess_ms = r1(performance.now() - t0);
    updatePerfLine();
    if (state.ocrEngine === "onnx") {
      if (state.onnxReady && window.ONNX_OCR) window.ONNX_OCR.preload();
    } else {
      preloadOcrWorker();
    }
  };
  img.onerror = () => {
    URL.revokeObjectURL(url);
    showImageError((isHeicFile(file) ? T("imgHeic") : T("imgFail")) + T("imgAdvice"));
  };
  img.src = url;
}

async function loadSampleMenuImage(sampleRelPath) {
  showImageError("");
  try {
    const res = await fetch(relUrl(sampleRelPath));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const blob = await res.blob();
    handleImageFile(blob, T("sampleImgLoaded"));
  } catch (_) {
    showImageError(T("sampleImgFail"));
  }
}

function updateEnhanceBtn() {
  const b = $("enhanceBtn");
  b.textContent = state.enhancedMode ? T("btnEnhanceOff") : T("btnEnhance");
  b.setAttribute("aria-pressed", String(state.enhancedMode));
}

function drawRotated(target, src, deg) {
  const w = src.width, h = src.height;
  const rotated = deg % 180 !== 0;
  target.width = rotated ? h : w;
  target.height = rotated ? w : h;
  const ctx = target.getContext("2d", { willReadFrequently: true });
  ctx.save();
  ctx.clearRect(0, 0, target.width, target.height);
  ctx.translate(target.width / 2, target.height / 2);
  ctx.rotate((deg * Math.PI) / 180);
  ctx.drawImage(src, -w / 2, -h / 2, w, h);
  ctx.restore();
  return ctx;
}

function drawCanvasImage() {
  if (!state.baseCanvas) return;
  const canvas = $("previewCanvas");
  const ctx = drawRotated(canvas, state.baseCanvas, state.rotationDeg);
  if (state.cropMode) { drawCropOverlay(ctx, canvas); return; }
  if (state.enhancedMode) {
    const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const d = imgData.data;
    const contrast = 1.65;
    for (let i = 0; i < d.length; i += 4) {
      const gray = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      const val = Math.max(0, Math.min(255, (gray - 128) * contrast + 128));
      d[i] = d[i + 1] = d[i + 2] = val;
    }
    ctx.putImageData(imgData, 0, 0);
  }
}

function cssScale(canvas) {
  const rect = canvas.getBoundingClientRect();
  return rect.width ? canvas.width / rect.width : 1;
}

function drawCropOverlay(ctx, canvas) {
  const c = state.corners;
  if (!c) return;
  const s = cssScale(canvas);
  ctx.save();
  ctx.lineWidth = 2 * s;
  ctx.strokeStyle = "#1d4ed8";
  ctx.fillStyle = "rgba(37, 99, 235, 0.12)";
  ctx.beginPath();
  c.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
  ctx.closePath();
  ctx.fill();
  ctx.stroke();
  c.forEach((p) => {
    ctx.beginPath();
    ctx.arc(p.x, p.y, 15 * s, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(29, 78, 216, 0.85)";
    ctx.fill();
    ctx.lineWidth = 3 * s;
    ctx.strokeStyle = "#ffffff";
    ctx.stroke();
  });
  ctx.restore();
}

function enterCropMode() {
  if (!state.baseCanvas) return;
  state.cropMode = true;
  const canvas = $("previewCanvas");
  drawRotated(canvas, state.baseCanvas, state.rotationDeg);
  const w = canvas.width, h = canvas.height, mx = w * 0.08, my = h * 0.08;
  state.corners = [{ x: mx, y: my }, { x: w - mx, y: my }, { x: w - mx, y: h - my }, { x: mx, y: h - my }];
  canvas.classList.add("crop-mode");
  $("cropGuide").classList.remove("hidden");
  $("cropBtn").classList.add("hidden");
  $("cropApplyBtn").classList.remove("hidden");
  $("cropResetBtn").classList.remove("hidden");
  drawCanvasImage();
}

function exitCropMode() {
  state.cropMode = false;
  state.corners = null;
  state.dragIdx = -1;
  $("previewCanvas").classList.remove("crop-mode");
  $("cropGuide").classList.add("hidden");
  $("cropBtn").classList.remove("hidden");
  $("cropApplyBtn").classList.add("hidden");
}

function canvasPoint(ev) {
  const canvas = $("previewCanvas");
  const rect = canvas.getBoundingClientRect();
  const s = rect.width ? canvas.width / rect.width : 1;
  return {
    x: Math.max(0, Math.min(canvas.width, (ev.clientX - rect.left) * s)),
    y: Math.max(0, Math.min(canvas.height, (ev.clientY - rect.top) * s)),
  };
}

function onCropPointerDown(ev) {
  if (!state.cropMode || !state.corners) return;
  const canvas = $("previewCanvas");
  const p = canvasPoint(ev);
  const hit = 28 * cssScale(canvas);
  let best = -1, bestD = Infinity;
  state.corners.forEach((c, i) => {
    const d = Math.hypot(c.x - p.x, c.y - p.y);
    if (d < bestD) { bestD = d; best = i; }
  });
  if (bestD <= hit) {
    state.dragIdx = best;
    canvas.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  }
}

let cropRaf = 0;
function onCropPointerMove(ev) {
  if (state.dragIdx < 0 || !state.corners) return;
  state.corners[state.dragIdx] = canvasPoint(ev);
  ev.preventDefault();
  if (!cropRaf) cropRaf = requestAnimationFrame(() => { cropRaf = 0; drawCanvasImage(); });
}

function onCropPointerUp(ev) {
  if (state.dragIdx < 0) return;
  state.dragIdx = -1;
  try { $("previewCanvas").releasePointerCapture(ev.pointerId); } catch (_) {}
}

function quadIsConvex(c) {
  let sign = 0;
  for (let i = 0; i < 4; i++) {
    const a = c[i], b = c[(i + 1) % 4], d = c[(i + 2) % 4];
    const cross = (b.x - a.x) * (d.y - b.y) - (b.y - a.y) * (d.x - b.x);
    if (Math.abs(cross) < 1e-6) return false;
    const sg = cross > 0 ? 1 : -1;
    if (sign === 0) sign = sg;
    else if (sg !== sign) return false;
  }
  return true;
}

function solveHomography(dst, src) {
  const A = [];
  for (let i = 0; i < 4; i++) {
    const { x, y } = dst[i], { x: u, y: v } = src[i];
    A.push([x, y, 1, 0, 0, 0, -x * u, -y * u, u]);
    A.push([0, 0, 0, x, y, 1, -x * v, -y * v, v]);
  }
  for (let col = 0; col < 8; col++) {
    let piv = col;
    for (let r = col + 1; r < 8; r++) if (Math.abs(A[r][col]) > Math.abs(A[piv][col])) piv = r;
    if (Math.abs(A[piv][col]) < 1e-10) return null;
    [A[col], A[piv]] = [A[piv], A[col]];
    for (let r = 0; r < 8; r++) {
      if (r === col) continue;
      const f = A[r][col] / A[col][col];
      for (let k = col; k < 9; k++) A[r][k] -= f * A[col][k];
    }
  }
  return A.map((row, i) => row[8] / row[i]);
}

function warpPerspective(srcCanvas, corners) {
  const [tl, tr, br, bl] = corners;
  const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
  let W = Math.max(dist(tl, tr), dist(bl, br)), H = Math.max(dist(tl, bl), dist(tr, br));
  const k = Math.min(1, MAX_IMAGE_SIDE / Math.max(W, H));
  W = Math.max(16, Math.round(W * k));
  H = Math.max(16, Math.round(H * k));
  const hm = solveHomography([{ x: 0, y: 0 }, { x: W, y: 0 }, { x: W, y: H }, { x: 0, y: H }], corners);
  if (!hm) return null;
  const sw = srcCanvas.width, sh = srcCanvas.height;
  const sd = srcCanvas.getContext("2d", { willReadFrequently: true }).getImageData(0, 0, sw, sh).data;
  const out = document.createElement("canvas");
  out.width = W; out.height = H;
  const octx = out.getContext("2d");
  const od = octx.createImageData(W, H), o = od.data;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const den = hm[6] * x + hm[7] * y + 1;
      const u = (hm[0] * x + hm[1] * y + hm[2]) / den;
      const v = (hm[3] * x + hm[4] * y + hm[5]) / den;
      const oi = (y * W + x) * 4;
      if (u < 0 || v < 0 || u > sw - 1 || v > sh - 1) { o[oi] = o[oi + 1] = o[oi + 2] = o[oi + 3] = 255; continue; }
      const x0 = Math.floor(u), y0 = Math.floor(v);
      const x1 = Math.min(sw - 1, x0 + 1), y1 = Math.min(sh - 1, y0 + 1);
      const fx = u - x0, fy = v - y0;
      const i00 = (y0 * sw + x0) * 4, i10 = (y0 * sw + x1) * 4, i01 = (y1 * sw + x0) * 4, i11 = (y1 * sw + x1) * 4;
      for (let c = 0; c < 3; c++) {
        o[oi + c] = (sd[i00 + c] * (1 - fx) + sd[i10 + c] * fx) * (1 - fy) + (sd[i01 + c] * (1 - fx) + sd[i11 + c] * fx) * fy;
      }
      o[oi + 3] = 255;
    }
  }
  octx.putImageData(od, 0, 0);
  return out;
}

function applyCrop() {
  if (!state.cropMode || !state.corners) return;
  if (!quadIsConvex(state.corners)) { $("ocrHint").textContent = T("cropOrderBad"); return; }
  const t0 = performance.now();
  const rotatedSrc = document.createElement("canvas");
  drawRotated(rotatedSrc, state.baseCanvas, state.rotationDeg);
  const warped = warpPerspective(rotatedSrc, state.corners);
  if (!warped) { $("ocrHint").textContent = T("cropFail"); return; }
  state.baseCanvas = warped;
  state.rotationDeg = 0;
  exitCropMode();
  drawCanvasImage();
  perf.warp_ms = r1(performance.now() - t0);
  $("ocrHint").textContent = T("cropApplied", { ms: perf.warp_ms });
  updatePerfLine();
}

function resetCrop() {
  if (!state.origBaseCanvas) return;
  state.baseCanvas = state.origBaseCanvas;
  state.rotationDeg = 0;
  exitCropMode();
  $("cropResetBtn").classList.add("hidden");
  drawCanvasImage();
  $("ocrHint").textContent = T("cropRestored");
}

// ==================== OCR 실행 (Tesseract OCR / ONNX OCR 분기) ====================
function loadLocalTesseractScript() {
  return new Promise((resolve, reject) => {
    if (window.Tesseract) { resolve(); return; }
    const script = document.createElement("script");
    script.src = relUrl("./tools/ocr/tesseract.min.js");
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("tools/ocr/tesseract.min.js 파일을 불러올 수 없습니다."));
    document.head.appendChild(script);
  });
}

function getOcrWorker() {
  if (!state.ocrWorkerPromise) {
    state.ocrWorkerPromise = (async () => {
      const t0 = performance.now();
      await loadLocalTesseractScript();
      const worker = await window.Tesseract.createWorker("kor", 1, {
        workerPath: relUrl("./tools/ocr/worker.min.js"),
        corePath: relUrl("./tools/ocr/tesseract-core.wasm.js"),
        langPath: relUrl("./tools/ocr/lang"),
        gzip: false,
        cacheMethod: "none",
        logger: (m) => { if (state.ocrLogger) state.ocrLogger(m); },
      });
      perf.ocr_init_ms = r1(performance.now() - t0);
      return worker;
    })();
    state.ocrWorkerPromise.catch(() => { state.ocrWorkerPromise = null; });
  }
  return state.ocrWorkerPromise;
}

function canUseLocalOcr() { return IS_HTTP; }
function preloadOcrWorker() { if (canUseLocalOcr()) getOcrWorker().catch(() => {}); }

function extractOcrLines(data) {
  let lines = [];
  if (data && Array.isArray(data.lines) && data.lines.length) lines = data.lines;
  else if (data && Array.isArray(data.blocks)) data.blocks.forEach((b) => (b.paragraphs || []).forEach((p) => (p.lines || []).forEach((l) => lines.push(l))));
  const out = lines.map((l) => ({ text: String(l.text || "").trim(), conf: typeof l.confidence === "number" ? l.confidence : null })).filter((l) => l.text);
  if (out.length) return out;
  return String((data && data.text) || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean).map((text) => ({ text, conf: null }));
}

function applyOcrResultLines(lines, elapsedMs) {
  const hint = $("ocrHint");
  const engine = activeEngineLabel();
  if (lines.length) {
    $("menuTextarea").value = lines.map((l) => l.text).join("\n");
    state.ocrLines = lines;
    renderLowConf();
    const low = lines.filter(isLowConf).length;
    hint.textContent = low
      ? T("ocrDoneLow", { engine, ms: elapsedMs, n: low })
      : T("ocrDone", { engine, ms: elapsedMs });
  } else {
    state.ocrLines = [];
    renderLowConf();
    hint.textContent = T("ocrNone", { engine });
  }
}

async function runTesseractOcr() {
  const hint = $("ocrHint");
  const reused = Boolean(state.ocrWorkerPromise) && perf.ocr_init_ms !== null;
  hint.textContent = T("ocrLoading");
  const worker = await getOcrWorker();
  state.ocrLogger = (m) => { if (m.status === "recognizing text") hint.textContent = T("ocrProgress", { p: Math.round((m.progress || 0) * 100) }); };
  const t0 = performance.now();
  const result = await worker.recognize($("previewCanvas"));
  perf.ocr_ms = r1(performance.now() - t0);
  perf.ocr_runs.push({ engine: "tesseract", recognize_ms: perf.ocr_ms, init_ms: reused ? 0 : perf.ocr_init_ms, worker_reused: reused });
  const lines = extractOcrLines(result && result.data);
  applyOcrResultLines(lines, perf.ocr_ms);
}

async function runOnnxOcr() {
  const hint = $("ocrHint");
  const ready = state.onnxReady === true ? true : await checkOnnxAvailability();
  if (!ready) {
    hint.textContent = T("modelStatusOnnxMissing", { files: state.onnxMissing.join(", ") });
    return;
  }
  const res = await window.ONNX_OCR.recognize($("previewCanvas"), (stage, p) => {
    if (stage === "loading") hint.textContent = T("onnxLoading", { p });
    else if (stage === "detecting") hint.textContent = T("onnxDetecting");
    else if (stage === "recognizing") hint.textContent = T("onnxRecognizing", { p });
  });
  perf.ocr_init_ms = res.reused ? perf.ocr_init_ms : res.init_ms;
  perf.ocr_ms = r1(res.det_ms + res.rec_ms);
  perf.ocr_runs.push({ engine: "onnx", det_ms: res.det_ms, rec_ms: res.rec_ms, init_ms: res.init_ms, reused: res.reused });
  const lines = (res.lines || []).map((l) => ({ text: l.text, conf: typeof l.conf === "number" ? l.conf : null }));
  applyOcrResultLines(lines, perf.ocr_ms);
}

async function runLocalOcr() {
  const hint = $("ocrHint");
  if (!state.baseCanvas) { hint.textContent = T("ocrNeedPhoto"); return; }
  if (!canUseLocalOcr()) { hint.textContent = T("ocrNeedHttp"); return; }
  if (state.ocrBusy) return;
  state.ocrBusy = true;
  $("runOcrBtn").disabled = true;
  if (state.cropMode) exitCropMode();
  drawCanvasImage();
  try {
    if (state.ocrEngine === "onnx") {
      await runOnnxOcr();
    } else {
      await runTesseractOcr();
    }
  } catch (err) {
    hint.textContent = T("ocrError", { msg: err && err.message ? err.message : err });
  } finally {
    state.ocrLogger = null;
    state.ocrBusy = false;
    $("runOcrBtn").disabled = false;
    updatePerfLine();
  }
}

function isLowConf(l) { return l.conf !== null && l.conf < LOW_CONF_THRESHOLD; }
function textareaLines() { return $("menuTextarea").value.split(/\r?\n/); }

function renderLowConf() {
  const box = $("lowConfBox"), list = $("lowConfList");
  const present = new Set(textareaLines().map((s) => s.trim()));
  const rows = state.ocrLines.filter((l) => isLowConf(l) && present.has(l.text));
  list.innerHTML = "";
  box.classList.toggle("hidden", rows.length === 0);
  rows.forEach((l) => {
    const row = document.createElement("div");
    row.className = "lowconf-row";
    const input = document.createElement("input");
    input.type = "text";
    input.value = l.text;
    input.setAttribute("aria-label", `${T("lowConfTitle")} (${Math.round(l.conf)}%)`);
    const conf = document.createElement("span");
    conf.className = "conf";
    conf.textContent = `${Math.round(l.conf)}%`;
    input.addEventListener("input", () => {
      const lines = textareaLines();
      const idx = lines.findIndex((s) => s.trim() === l.text);
      if (idx >= 0) { lines[idx] = input.value; $("menuTextarea").value = lines.join("\n"); l.text = input.value.trim(); }
    });
    row.appendChild(input);
    row.appendChild(conf);
    list.appendChild(row);
  });
}

function updatePerfLine() {
  const parts = [];
  const add = (label, v) => { if (v !== null && v !== undefined) parts.push(`${label} ${v}ms`); };
  add("전처리", perf.preprocess_ms);
  add("보정", perf.warp_ms);
  if (perf.ocr_init_ms !== null) add("OCR초기화", perf.ocr_init_ms);
  add(`OCR(${state.ocrEngine})`, perf.ocr_ms);
  add("API", perf.translate_api_ms);
  add("렌더", perf.render_ms);
  $("perfLine").textContent = parts.length ? `[성능] ${parts.join(" · ")}` : "";
}

function normalizeKo(str) { return (str || "").trim().toLowerCase().replace(/[^0-9a-z가-힣]/g, ""); }

function translateLocalFallback(rawText, lang) {
  const parsed = window.parseMenuText(rawText);
  const dict = (window.MENU_SEED_DATA && window.MENU_SEED_DATA.dishes) || [];
  return parsed.map((p, idx) => {
    const norm = normalizeKo(p.raw_text);
    let match = dict.find((d) => normalizeKo(d.name_ko) === norm);
    let isPartial = false;
    if (!match) {
      const partials = dict.filter((d) => norm.includes(normalizeKo(d.name_ko)) && normalizeKo(d.name_ko).length >= 2);
      partials.sort((a, b) => b.name_ko.length - a.name_ko.length);
      if (partials.length > 0) { match = partials[0]; isPartial = true; }
    }
    if (match) {
      const trAll = match.translations || {};
      const tr = trAll[lang] || trAll.ko || trAll.en || {};
      const dietSet = new Set();
      (match.ingredients || []).forEach((i) => (i.diet_flags || []).forEach((f) => dietSet.add(f)));
      return {
        item_index: idx, name_ko: isPartial ? p.raw_text : match.name_ko, romanization: match.romanization,
        category: match.category, spice_level: match.spice_level,
        translated_name: lang === "ko" ? p.raw_text : (tr.name || match.name_ko),
        description: tr.description || "", ingredients: match.ingredients || [],
        diet_flags: Array.from(dietSet), allergens: match.allergens || [], price_text: p.price_text,
        source: isPartial ? "dict_partial" : "dict", is_estimated: isPartial,
        allergen_info: isPartial ? "estimated" : "verified", spice_info: isPartial ? "estimated" : "verified",
        lang_fallback: Boolean(lang !== "ko" && !trAll[lang]),
      };
    }
    return {
      item_index: idx, name_ko: p.raw_text, romanization: p.raw_text, category: T("categoryUnregistered"),
      spice_level: 0, translated_name: p.raw_text, description: T("standaloneUnknownDesc"),
      ingredients: [{ name_ko: "상세 재료 확인 필요", name_en: "Confirm with staff", diet_flags: [] }],
      diet_flags: [], allergens: [], price_text: p.price_text, source: "estimated", is_estimated: true,
      allergen_info: "unknown", spice_info: "unknown", lang_fallback: false,
    };
  });
}

function normalizeItem(raw) {
  const item = Object.assign({}, raw);
  item.name_ko = String(item.name_ko || "");
  item.diet_flags = Array.isArray(item.diet_flags) ? item.diet_flags : [];
  item.allergens = Array.isArray(item.allergens) ? item.allergens : [];
  item.ingredients = Array.isArray(item.ingredients) ? item.ingredients : [];
  if (!["verified", "estimated", "unknown"].includes(item.allergen_info)) item.allergen_info = item.is_estimated === false ? "verified" : "unknown";
  if (!["verified", "estimated", "unknown"].includes(item.spice_info)) item.spice_info = item.allergen_info === "verified" ? "verified" : "unknown";
  item.lang_fallback = item.lang_fallback === true;
  item.translation_lang = typeof item.translation_lang === "string" ? item.translation_lang : "";
  return item;
}

function setTranslateUi(loading, noticeText) {
  const status = $("translateStatus");
  $("translateBtn").disabled = loading;
  $("translateBtn").setAttribute("aria-busy", String(loading));
  if (loading) status.innerHTML = `<span class="spinner" aria-hidden="true"></span>${escapeHtml(T("loading"))}`;
  else status.textContent = noticeText || "";
}

function showTranslateError(msg) {
  const el = $("translateError");
  el.textContent = msg || "";
  el.classList.toggle("hidden", !msg);
}

function isTimeoutError(err) { return err && (err.name === "TimeoutError" || err.name === "AbortError"); }

let translateSeq = 0;
async function translateMenu(opts) {
  const silent = opts && opts.silentHistory === true;
  const seq = ++translateSeq;
  const reqLang = state.lang;
  const rawText = $("menuTextarea").value.trim();
  showTranslateError("");
  if (!rawText) { showTranslateError(T("errEmpty")); return; }

  setTranslateUi(true);
  const tStart = performance.now();
  let items = [], notice = "";
  perf.translate_api_ms = perf.server_elapsed_ms = null;

  if (IS_HTTP) {
    const body = JSON.stringify({ raw_text: rawText, lang: reqLang });
    const tApi = performance.now();
    try {
      const res = await fetch(relUrl("./api/translate"), {
        method: "POST", headers: { "Content-Type": "application/json" }, body,
        signal: AbortSignal.timeout(TRANSLATE_TIMEOUT_MS),
      });
      let data = null;
      try { data = await res.json(); } catch (_) {}
      perf.translate_api_ms = r1(performance.now() - tApi);
      if (seq !== translateSeq) return;
      if (res.ok && data && data.ok === true) {
        state.serverOnline = true;
        items = Array.isArray(data.items) ? data.items : [];
        if (data.meta && typeof data.meta.elapsed_ms === "number") perf.server_elapsed_ms = data.meta.elapsed_ms;
      } else {
        const msg = res.status === 429 ? T("errRate") : res.status === 413 ? T("errTooLarge") : ((data && data.message) || T("errGeneric", { status: res.status }));
        showTranslateError(msg);
        setTranslateUi(false);
        updatePerfLine();
        return;
      }
    } catch (err) {
      perf.translate_api_ms = r1(performance.now() - tApi);
      if (seq !== translateSeq) return;
      notice = isTimeoutError(err) ? T("errTimeout") : T("errNetwork");
      items = translateLocalFallback(rawText, reqLang);
    }
  } else {
    items = translateLocalFallback(rawText, reqLang);
  }
  if (seq !== translateSeq) return;

  state.currentItems = items.map(normalizeItem);
  $("resultSection").classList.remove("hidden");
  const tRender = performance.now();
  renderMenuCards();
  perf.render_ms = r1(performance.now() - tRender);
  perf.total_ms = perf.t_select !== null ? r1(performance.now() - perf.t_select) : r1(performance.now() - tStart);
  setTranslateUi(false, notice || (state.currentItems.length === 0 ? T("noItems") : ""));
  updatePerfLine();

  if (state.currentItems.length > 0 && !silent) {
    const hist = getHistory();
    hist.unshift({
      saved_at: new Date().toLocaleString(), lang: reqLang,
      summary: state.currentItems.slice(0, 3).map((x) => x.name_ko).join(", ") + (state.currentItems.length > 3 ? T("historyMore", { n: state.currentItems.length - 3 }) : ""),
      raw_text: rawText,
    });
    saveHistory(hist);
    renderHistoryAndFavorites();
  }
}

const VEG_MEAT_CODES = ["CHICKEN", "BEEF", "PORK"];
const VEG_SEAFOOD_CODES = ["SHRIMP", "CRAB", "SQUID", "SHELLFISH"];

function evaluateConflicts(item) {
  const warnings = [], flags = item.diet_flags || [], itemAllergens = item.allergens || [];
  if (state.dietType === "halal") {
    if (flags.includes("pork") || itemAllergens.includes("PORK")) warnings.push(T("warnHalalPork"));
    if (flags.includes("alcohol")) warnings.push(T("warnHalalAlcohol"));
  } else if (state.dietType === "vegetarian") {
    if (flags.includes("meat") || flags.includes("pork") || flags.includes("beef") || VEG_MEAT_CODES.some((c) => itemAllergens.includes(c))) warnings.push(T("warnVegMeat"));
    if (flags.includes("seafood") || VEG_SEAFOOD_CODES.some((c) => itemAllergens.includes(c))) warnings.push(T("warnVegSeafood"));
  }
  const matched = state.allergens.filter((code) => itemAllergens.includes(code));
  if (matched.length > 0) warnings.push(T("warnAllergen", { names: matched.map(allergenName).join(", ") }));
  return warnings;
}

function needsUnknownCaution(item) {
  return (state.allergens.length > 0 || state.dietType !== "none") && item.allergen_info === "unknown";
}

function spiceLabel(level, info) {
  if (info === "unknown") return `<span class="badge badge-unknown">${escapeHtml(T("spiceUnknown"))}</span>`;
  if (level <= 0) return `<span class="badge badge-mild">${escapeHtml(T("spiceMild"))}</span>`;
  const n = Math.min(level, 3);
  return `<span class="badge badge-spice"><span aria-hidden="true">${"🌶".repeat(n)}</span> ${escapeHtml(T("spiceLevel", { n }))}</span>`;
}

function descHtml(text) {
  const d = String(text || "");
  if (!d) return "";
  if (d.length <= 160) return `<p class="menu-desc">${escapeHtml(d)}</p>`;
  const m = d.match(/^[\s\S]{25,}?(?:[.!?](?:\s|$)|[。！？])/);
  const first = m && m[0].length < d.length ? m[0].trim() : d.slice(0, 110).trim() + "…";
  const rest = d.slice(first.endsWith("…") ? 110 : m[0].length).trim();
  if (!rest) return `<p class="menu-desc">${escapeHtml(d)}</p>`;
  return `<details class="menu-desc-more"><summary class="menu-desc"><span>${escapeHtml(first)}</span> <span class="more-link">${escapeHtml(T("showMore"))}</span></summary><p class="menu-desc">${escapeHtml(rest)}</p></details>`;
}

function allergenBlockHtml(item) {
  const info = item.allergen_info, alList = item.allergens || [];
  if (info === "unknown" && alList.length === 0) {
    return `<div class="badge-row"><span class="badge badge-unknown">${escapeHtml(T("allergenUnknown"))}</span></div>`;
  }
  const tags = alList.length
    ? alList.map((c) => `<span class="badge badge-al">${escapeHtml(allergenName(c))}</span>`).join("")
    : `<span class="badge badge-note">${escapeHtml(T("allergenNone"))}</span>`;
  const note = info === "verified" ? "" : `<span class="badge badge-note">${escapeHtml(T("allergenConfirmNote"))}</span>`;
  return `<div class="badge-row"><span class="badge badge-info">${escapeHtml(T("allergenLabel"))}</span>${tags}${note}</div>`;
}

const PLACEHOLDER_ING_KO = ["상세 재료 확인 필요", "재료 확인 필요"];

function renderMenuCards() {
  const container = $("menuCardList"), filterInfo = $("activeFilterSummary");
  const frag = document.createDocumentFragment();
  const activeFilters = [];
  if (state.dietType === "halal") activeFilters.push(T("dietHalal"));
  if (state.dietType === "vegetarian") activeFilters.push(T("dietVeg"));
  if (state.allergens.length > 0) activeFilters.push(`${T("allergenLabel")} (${state.allergens.map(allergenName).join(", ")})`);
  filterInfo.textContent = activeFilters.length ? T("filterActive", { list: activeFilters.join(" / ") }) : T("filterNone");
  $("resultTitleText").textContent = `3. ${T("resultTitle")}`;

  const favs = getFavorites();
  let visibleCount = 0;

  state.currentItems.forEach((item) => {
    const conflicts = evaluateConflicts(item);
    if (state.hideConflict && conflicts.length > 0) return;
    visibleCount++;
    const isFav = favs.some((f) => f.name_ko === item.name_ko);
    const card = document.createElement("article");
    card.className = "menu-card" + (conflicts.length ? " conflict" : "");

    const isAi = item.source === "ai" || item.cached_from === "ai";
    const sourceBadge = !item.is_estimated
      ? `<span class="badge badge-dict">${escapeHtml(T("badgeVerified"))}</span>`
      : isAi
        ? `<span class="badge badge-ai">${escapeHtml(T("badgeAiEstimated"))}</span>`
        : `<span class="badge badge-est">${escapeHtml(T("badgeEstimated"))}</span>`;

    const ingHtml = (item.ingredients || []).map((i) => {
      if (PLACEHOLDER_ING_KO.includes(i.name_ko)) return `<span class="badge badge-ing">${escapeHtml(T("ingredientsNeedCheck"))}</span>`;
      if (state.lang === "ko") return `<span class="badge badge-ing">${escapeHtml(i.name_ko)}</span>`;
      return `<span class="badge badge-ing">${escapeHtml(i.name_ko)}${i.name_en ? ` (${escapeHtml(i.name_en)})` : ""}</span>`;
    }).join("");

    const warnHtml = conflicts.length ? `<div class="warning-box" role="alert">${conflicts.map(escapeHtml).join("<br>")}</div>` : "";
    const cautionHtml = needsUnknownCaution(item) ? `<div class="caution-box">${escapeHtml(T("cautionUnknown"))}</div>` : "";
    const fbHtml = item.lang_fallback ? `<p class="info-note">${escapeHtml(T("langFallback"))}</p>` : "";
    const nameAttr = escapeHtml(item.name_ko);
    const showTrLine = state.lang !== "ko" && item.translated_name && item.translated_name !== item.name_ko;
    const romanHtml = state.lang === "ko" ? "" : `<span class="menu-roman">${escapeHtml(item.romanization || "")}</span>`;

    card.innerHTML = `
      <div class="menu-top">
        <div>
          <div class="menu-ko">${escapeHtml(item.name_ko)} ${romanHtml}</div>
          ${showTrLine ? `<div class="menu-tr">${escapeHtml(item.translated_name)}</div>` : ""}
        </div>
        <div class="menu-price">${escapeHtml(item.price_text || "")}</div>
      </div>
      <div class="badge-row">${spiceLabel(item.spice_level || 0, item.spice_info)}${sourceBadge}</div>
      ${fbHtml}
      ${descHtml(item.description)}
      ${allergenBlockHtml(item)}
      <div class="badge-row">${ingHtml}</div>
      ${warnHtml}
      ${cautionHtml}
      <div class="card-footer">
        <button type="button" class="btn btn-ghost btn-small fav-btn" aria-pressed="${isFav}" aria-label="${escapeHtml(T("favAdd"))}: ${nameAttr}">${escapeHtml(isFav ? T("favOn") : T("favAdd"))}</button>
      </div>
    `;
    card.querySelector(".fav-btn").addEventListener("click", () => toggleFavorite(item));
    frag.appendChild(card);
  });

  container.innerHTML = "";
  container.appendChild(frag);
  $("resultCount").textContent = String(visibleCount);
}

function toggleFavorite(item) {
  let favs = getFavorites();
  if (favs.some((f) => f.name_ko === item.name_ko)) favs = favs.filter((f) => f.name_ko !== item.name_ko);
  else favs.unshift({ name_ko: item.name_ko, translated_name: item.translated_name, romanization: item.romanization });
  saveFavorites(favs);
  renderMenuCards();
  renderHistoryAndFavorites();
}

function renderHistoryAndFavorites() {
  const favBox = $("favoriteList"), histBox = $("historyList");
  const favs = getFavorites(), hist = getHistory();
  favBox.innerHTML = favs.length ? "" : `<p class="hint-text">${escapeHtml(T("favEmpty"))}</p>`;
  favs.forEach((f) => {
    const row = document.createElement("div");
    row.className = "simple-row";
    const sub = f.translated_name && f.translated_name !== f.name_ko ? ` · ${escapeHtml(f.translated_name)}` : "";
    row.innerHTML = `<span><strong>${escapeHtml(f.name_ko)}</strong>${sub}</span>
      <div class="simple-row-actions">
        <button type="button" class="btn btn-ghost btn-small fav-revisit">${escapeHtml(T("btnRevisit"))}</button>
        <button type="button" class="btn btn-ghost btn-small fav-del">${escapeHtml(T("btnRemove"))}</button>
      </div>`;
    row.querySelector(".fav-revisit").addEventListener("click", () => { $("menuTextarea").value = f.name_ko; switchTab("scan"); translateMenu(); });
    row.querySelector(".fav-del").addEventListener("click", () => toggleFavorite(f));
    favBox.appendChild(row);
  });

  histBox.innerHTML = hist.length ? "" : `<p class="hint-text">${escapeHtml(T("historyEmpty"))}</p>`;
  hist.forEach((h) => {
    const row = document.createElement("div");
    row.className = "simple-row";
    row.innerHTML = `<div><strong>${escapeHtml(h.summary)}</strong><br><small style="color:#475569">${escapeHtml(h.saved_at)} (${escapeHtml(h.lang)})</small></div>
      <button type="button" class="btn btn-ghost btn-small">${escapeHtml(T("btnRevisit"))}</button>`;
    row.querySelector("button").addEventListener("click", () => { $("menuTextarea").value = h.raw_text; switchTab("scan"); translateMenu(); });
    histBox.appendChild(row);
  });
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    const on = b.dataset.tab === tabName;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", String(on));
  });
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
}

document.addEventListener("DOMContentLoaded", () => {
  loadPreferences();
  applyI18n();
  renderAllergenGrid();
  renderHistoryAndFavorites();
  checkServerHealth();
  checkOnnxAvailability();

  document.querySelectorAll(".tab-btn").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));
  document.querySelectorAll("#langButtons .lang-btn").forEach((btn) => btn.addEventListener("click", () => setLang(btn.dataset.lang)));
  document.querySelectorAll("#ocrModelButtons .model-btn").forEach((btn) => btn.addEventListener("click", () => setOcrEngine(btn.dataset.ocrEngine)));
  document.querySelectorAll('input[name="dietType"]').forEach((r) => r.addEventListener("change", (e) => { state.dietType = e.target.value; savePreferences(); renderMenuCards(); }));
  $("hideConflictToggle").addEventListener("change", (e) => { state.hideConflict = e.target.checked; renderMenuCards(); });

  $("cameraInput").addEventListener("change", (e) => { handleImageFile(e.target.files[0]); e.target.value = ""; });
  $("galleryInput").addEventListener("change", (e) => { handleImageFile(e.target.files[0]); e.target.value = ""; });
  document.querySelectorAll(".sample-img-btn").forEach((btn) => btn.addEventListener("click", () => loadSampleMenuImage(btn.dataset.sample)));

  $("rotateBtn").addEventListener("click", () => { if (state.cropMode) exitCropMode(); state.rotationDeg = (state.rotationDeg + 90) % 360; drawCanvasImage(); });
  $("enhanceBtn").addEventListener("click", () => { state.enhancedMode = !state.enhancedMode; updateEnhanceBtn(); drawCanvasImage(); });
  $("cropBtn").addEventListener("click", enterCropMode);
  $("cropApplyBtn").addEventListener("click", applyCrop);
  $("cropResetBtn").addEventListener("click", resetCrop);
  const pc = $("previewCanvas");
  pc.addEventListener("pointerdown", onCropPointerDown);
  pc.addEventListener("pointermove", onCropPointerMove);
  pc.addEventListener("pointerup", onCropPointerUp);
  pc.addEventListener("pointercancel", onCropPointerUp);
  window.addEventListener("resize", () => { if (state.cropMode) drawCanvasImage(); });
  $("runOcrBtn").addEventListener("click", runLocalOcr);
  $("menuTextarea").addEventListener("input", () => { if (state.ocrLines.length) renderLowConf(); });

  $("loadSampleBtn").addEventListener("click", () => {
    $("menuTextarea").value = "쌀떡볶이 5,000원\n불떡볶이 6,000원\n참치김밥 4,500원\n치즈김밥 4,500원\n김치찌개 9,000원\n순대국 10,000원";
    state.ocrLines = [];
    renderLowConf();
  });
  $("translateBtn").addEventListener("click", () => translateMenu());
  $("clearFavBtn").addEventListener("click", () => { saveFavorites([]); renderHistoryAndFavorites(); renderMenuCards(); });
  $("clearHistoryBtn").addEventListener("click", () => { saveHistory([]); renderHistoryAndFavorites(); });
});
