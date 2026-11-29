/* Transcriptor — lógica de la interfaz.
   Habla con Python mediante window.pywebview.api.* y recibe eventos en window.__bridge.*
   Si se abre en un navegador normal (sin Python) usa una API simulada para poder diseñar. */
"use strict";

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];

const SPEAKER_COLORS = ["#22d3ee", "#a78bfa", "#fbbf24", "#f472b6", "#4ade80", "#fb923c", "#60a5fa", "#f87171"];
const STAGES = ["Audio", "Transcribir", "Alinear", "Hablantes"];
// Peso de cada etapa en el porcentaje total (estimación)
const WEIGHTS_WITH_SPK = [4, 50, 10, 36];
const WEIGHTS_NO_SPK = [5, 80, 15, 0];

const state = {
  init: null,
  cfg: null,
  file: null,
  selected: new Map(), // path -> {path,name,size_mb,kind}
  system: null,
  running: false,
  lastStage: -1,
  hasToken: false,
  speakerColors: {},
  resultGroups: [],
  update: null,       // info de check_for_update
  updating: false,
  batch: null,        // {index,total,name,...}
  estimate: null,     // último estimate_batch
  stagePlan: null,    // stages del archivo en curso
};

let api = null;

/* ─────────────────────────── utilidades ─────────────────────────── */
function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), ms);
}
const clock = (s) => {
  s = Math.max(0, Math.floor(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  const mm = String(m).padStart(2, "0"), ss = String(x).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
};
function showView(id) {
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === id));
  const tabs = $("#mainTabs");
  if (!tabs) return;
  const main = id === "viewHome" || id === "viewHistory";
  tabs.hidden = !main;
  if (id === "viewHome") {
    $("#tabTranscribe")?.classList.add("active");
    $("#tabHistory")?.classList.remove("active");
  } else if (id === "viewHistory") {
    $("#tabHistory")?.classList.add("active");
    $("#tabTranscribe")?.classList.remove("active");
  }
}

function setMainTab(name) {
  if (state.running || state.setupRunning) {
    toast("Espera a que termine la tarea actual");
    return;
  }
  if (name === "history") {
    showView("viewHistory");
    loadHistory();
  } else {
    const p = $("#mediaPlayer");
    try { p.pause(); } catch { /* ignore */ }
    showView("viewHome");
  }
}
function openUrl(url) { api.open_url(url); }
document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-url]");
  if (el) { e.preventDefault(); openUrl(el.dataset.url); }
});

const ICON_VIDEO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="13" height="14" rx="2.5"/><path d="M16 10l5-3v10l-5-3z"/></svg>';
const ICON_AUDIO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/></svg>';
const ICON_CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
const ICON_LINK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 01-1 1H5a1 1 0 01-1-1V7a1 1 0 011-1h5"/></svg>';

const MODEL_TIPS = {
  tiny: "Úsalo solo para pruebas rápidas o audios muy cortos y claros.\n\nVentajas: el más rápido; poca RAM (~1 GB).\nDesventajas: muchos errores con ruido, acentos o varios hablantes.\n\nNo lo elijas para trabajo serio.",
  base: "Úsalo cuando priorizas velocidad y el audio es relativamente limpio (notas, mensajes cortos).\n\nVentajas: claramente mejor que tiny y sigue siendo rápido; ~1 GB RAM.\nDesventajas: aún falla en reuniones largas, jerga o mala calidad.\n\nPaso intermedio si small te parece lento.",
  small: "Recomendado para el uso diario: reuniones, entrevistas, clases y podcasts.\n\nVentajas: muy buena precisión con tiempo razonable; ~2 GB RAM.\nDesventajas: más lento que tiny/base; en CPU puede tardar.\n\nSi no sabes cuál elegir, quédate con small.",
  medium: "Úsalo cuando small se equivoca demasiado: ruido de fondo, acentos fuertes o vocabulario técnico.\n\nVentajas: excelente precisión.\nDesventajas: lento y pide ~5 GB RAM/VRAM; en portátiles sin buena GPU se nota.\n\nSube a medium solo si el resultado de small no te convence.",
  "large-v2": "Para material que debe quedar casi perfecto (subtítulos finales, actas importantes) y tienes GPU potente.\n\nVentajas: precisión muy alta.\nDesventajas: muy lento y ~10 GB de memoria; en CPU es poco práctico.\n\nEvítalo si solo quieres un borrador usable.",
  "large-v3": "La opción más precisa (versión mejorada de large). Misma idea que large-v2, con mejor calidad de texto en muchos casos.\n\nVentajas: máxima precisión disponible.\nDesventajas: el más pesado y lento; ~10 GB.\n\nResérvalo para trabajos críticos cuando el tiempo no importa tanto.",
};

/* ─────────────────────────── ajustes ─────────────────────────── */
function renderSettings() {
  const { models, languages, formats } = state.init;
  const cfg = state.cfg;

  // Modelos
  const grid = $("#models");
  grid.innerHTML = "";
  models.forEach((m) => {
    const parts = m.desc.split("|").map((x) => x.trim());
    const ram = (parts[2] || "").replace("← recomendado", "").replace("RAM", "").trim();
    const el = document.createElement("div");
    el.className = "model" + (m.id === cfg.model ? " sel" : "");
    el.dataset.id = m.id;
    el.setAttribute("data-tip", MODEL_TIPS[m.id] || `${m.id}: ${m.desc}`);
    el.innerHTML = `${m.id === "small" ? '<span class="star" title="Recomendado">★</span>' : ""}<div class="n">${m.id}</div><div class="r">${ram}</div>`;
    el.onclick = () => { cfg.model = m.id; renderSettings(); persist(); };
    grid.appendChild(el);
  });
  const cur = models.find((m) => m.id === cfg.model);
  if (cur) {
    const p = cur.desc.split("|").map((x) => x.trim());
    $("#modelDesc").textContent = `${p[0]} · ${p[1]}`;
  }

  // Idioma
  const sel = $("#lang");
  if (!sel.options.length) {
    languages.forEach((l) => sel.add(new Option(l.id === "auto" ? "Detectar automáticamente" : `${l.name}  (${l.id})`, l.id)));
    sel.onchange = () => { cfg.language = sel.value; persist(); updateHint(); };
  }
  sel.value = cfg.language || "auto";

  // Formato
  const seg = $("#formatSeg");
  seg.innerHTML = "";
  formats.forEach((f) => {
    const b = document.createElement("button");
    b.textContent = f.id.toUpperCase();
    b.title = f.desc;
    if (f.id === cfg.format) b.className = "sel";
    b.onclick = () => { cfg.format = f.id; renderSettings(); persist(); };
    seg.appendChild(b);
  });

  $("#minSp").value = cfg.min_speakers || "";
  $("#maxSp").value = cfg.max_speakers || "";
  renderToken();
  updateHint();
}

function renderToken() {
  const has = state.cfg.has_token;
  state.hasToken = has;
  const card = $("#tokenCard");
  card.className = "token-card " + (has ? "ok" : "warn");
  $("#tokenTitle").textContent = has ? "Hablantes activados" : "Sin token — un solo hablante";
  $("#tokenSub").textContent = has ? state.cfg.token_masked : "Toca para configurar";
}

function updateHint() {
  const c = state.cfg;
  const lang = $("#lang").selectedOptions[0]?.textContent.replace(/\s*\(.*\)/, "") || "Auto";
  const spk = c.max_speakers ? `hasta ${c.max_speakers} hablantes` : "hablantes auto";
  $("#startHint").innerHTML = `<b>${c.model}</b> · ${lang} · ${c.format.toUpperCase()} · ${state.hasToken ? spk : "sin identificar hablantes"}`;
}

function currentSettings() {
  const c = state.cfg;
  return {
    model: c.model, language: c.language || "auto", format: c.format,
    min_speakers: $("#minSp").value || null, max_speakers: $("#maxSp").value || null,
  };
}
async function persist() {
  const s = currentSettings();
  state.cfg.min_speakers = s.min_speakers ? +s.min_speakers : null;
  state.cfg.max_speakers = s.max_speakers ? +s.max_speakers : null;
  try { await api.save_settings(s); } catch (e) { /* ignorar */ }
  updateHint();
  refreshEtaHint();
}

/* ─────────────────────────── selección (uno o varios) ─────────────────────────── */
function selectedList() {
  return [...state.selected.values()];
}
function setSelection(infos) {
  state.selected.clear();
  (infos || []).forEach((info) => {
    if (!info || info.error) return;
    state.selected.set(info.path, {
      path: info.path, name: info.name, size_mb: info.size_mb, kind: info.kind,
    });
  });
  state.file = selectedList()[0] || null;
  renderSelection();
  markSelected();
  refreshEtaHint();
}
function toggleSelect(info, { exclusive = false } = {}) {
  if (!info || info.error) {
    if (info && info.error) toast(info.error, 4000);
    return;
  }
  if (exclusive) {
    state.selected.clear();
    state.selected.set(info.path, info);
  } else if (state.selected.has(info.path)) {
    state.selected.delete(info.path);
  } else {
    state.selected.set(info.path, {
      path: info.path, name: info.name, size_mb: info.size_mb, kind: info.kind,
    });
  }
  state.file = selectedList()[0] || null;
  renderSelection();
  markSelected();
  refreshEtaHint();
}
function renderSelection() {
  const n = state.selected.size;
  const btn = $("#btnStart");
  const label = $("#btnStartLabel");
  btn.disabled = n === 0;
  label.textContent = n <= 1 ? "Iniciar transcripción" : `Transcribir ${n} archivos`;
  const sel = $("#selHint");
  sel.innerHTML = "";
  if (n === 0) {
    sel.textContent = "Marca uno o varios archivos de la lista para empezar";
    return;
  }
  if (n === 1) {
    const f = selectedList()[0];
    const b = document.createElement("b");
    b.textContent = f.name;
    sel.append("Seleccionado: ", b, ` · ${f.size_mb} MB`);
    return;
  }
  const b = document.createElement("b");
  b.textContent = `${n} archivos`;
  const mb = selectedList().reduce((a, x) => a + (x.size_mb || 0), 0);
  sel.append("Seleccionados: ", b, ` · ${mb.toFixed(1)} MB · se procesarán uno tras otro`);
}
let _etaTimer = null;
async function refreshEtaHint() {
  clearTimeout(_etaTimer);
  const el = $("#etaHint");
  const paths = selectedList().map((x) => x.path);
  if (!paths.length) {
    el.textContent = "";
    state.estimate = null;
    return;
  }
  el.textContent = "Calculando tiempo estimado…";
  _etaTimer = setTimeout(async () => {
    try {
      const est = await api.estimate_batch(paths);
      if (!est.ok) { el.textContent = ""; return; }
      state.estimate = est;
      const parts = (est.items || []).map((it) =>
        (est.count > 1 ? `${it.name}: ` : "") + `~${fmtEta(it.total_seconds)}`
      );
      const hist = (est.items || []).some((i) => i.from_history)
        ? " · ajustado con tus trabajos anteriores"
        : " · estimación inicial (mejora tras cada transcripción)";
      el.textContent = est.count === 1
        ? `Tiempo estimado: ~${fmtEta(est.total_seconds)} (${stageEtaSummary(est.items[0])})${hist}`
        : `Lote (~${fmtEta(est.total_seconds)} total): ${parts.slice(0, 4).join(" · ")}${parts.length > 4 ? "…" : ""}${hist}`;
    } catch {
      el.textContent = "";
    }
  }, 280);
}
function stageEtaSummary(item) {
  if (!item || !item.stages) return "";
  return item.stages.map((s) => `${s.label} ~${fmtEta(s.seconds)}`).join(" · ");
}
function fmtEta(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  seconds = Math.max(0, Math.round(seconds));
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, "0")} s`;
  return `${Math.floor(seconds / 3600)} h ${String(Math.floor((seconds % 3600) / 60)).padStart(2, "0")} min`;
}
async function pickFile() {
  const info = await api.pick_file();
  if (!info) return;
  if (info.error) { toast(info.error, 4000); return; }
  // Archivo suelto: selección exclusiva
  setSelection([info]);
}

/* ─────────────────────────── carpetas y biblioteca ─────────────────────────── */
function renderFolders() {
  const c = state.cfg;
  const inp = $("#inPath"), out = $("#outPath");
  inp.textContent = c.input_folder || "(sin elegir)";
  inp.title = c.input_folder || "";
  if (c.output_folder) {
    out.textContent = c.output_folder; out.title = c.output_folder; out.classList.remove("empty");
  } else {
    out.textContent = "Junto a cada archivo original"; out.title = ""; out.classList.add("empty");
  }
  $("#lnkSameFolder").style.display = c.output_folder ? "" : "none";
  $("#btnOutOpen").style.display = c.output_folder ? "" : "none";
}

const fmtDate = (ts) => new Date(ts * 1000).toLocaleDateString("es", { day: "2-digit", month: "short", year: "numeric" });
let libItems = [];
const previewCache = {}; // path -> {duration_label, thumb_url, ...}

async function loadLibrary() {
  const res = await api.list_media();
  libItems = res.items || [];
  state.libError = res.error;
  // Quitar de la selección archivos que ya no están en la carpeta
  const alive = new Set(libItems.map((i) => i.path));
  for (const p of [...state.selected.keys()]) {
    if (!alive.has(p)) state.selected.delete(p);
  }
  // Limpiar previews de rutas que ya no existen
  Object.keys(previewCache).forEach((p) => { if (!alive.has(p)) delete previewCache[p]; });
  state.file = selectedList()[0] || null;
  renderLibrary();
  renderSelection();
  if ($("#viewHistory")?.classList.contains("active")) renderHistory();
  refreshEtaHint();
  requestPreviews(libItems.map((i) => i.path));
}
function requestPreviews(paths) {
  const need = (paths || []).filter((p) => p && !previewCache[p]);
  if (!need.length || !api.get_media_previews) return;
  api.get_media_previews(need);
}
function applyPreviewToRow(path, prev) {
  const rows = [
    ...$$("#libList .item").filter((r) => r.dataset.path === path),
    ...$$("#histList .item").filter((r) => r.dataset.path === path),
  ];
  rows.forEach((row) => {
    const thumb = $(".thumb", row);
    const dur = thumb && $(".dur", thumb);
    const meta = $("small", row);
    if (dur && prev.duration_label) dur.textContent = prev.duration_label;
    fillThumb(thumb, prev.thumb_url);
    if (meta) {
      const it = libItems.find((x) => x.path === path);
      if (it) {
        const bits = [
          it.kind === "video" ? "VIDEO" : "AUDIO",
          prev.duration_label || null,
          `${it.size_mb} MB`,
          fmtDate(it.mtime),
        ].filter(Boolean);
        meta.textContent = bits.join(" · ");
      }
    }
  });
}
function renderLibrary() {
  const list = $("#libList");
  const q = $("#libSearch").value.trim().toLowerCase();
  const items = libItems.filter((i) => !q || i.name.toLowerCase().includes(q));
  $("#libCount").textContent = libItems.length ? `${items.length}${q ? " de " + libItems.length : ""}` : "";
  list.innerHTML = "";
  if (!items.length) {
    const e = document.createElement("div");
    e.className = "empty";
    if (state.libError) {
      e.innerHTML = `<b>No se puede leer la carpeta</b>${state.libError}<br><button class="btn sm">Elegir otra carpeta</button>`;
    } else if (q) {
      e.innerHTML = `<b>Sin resultados</b>Ningún archivo coincide con “${q.replace(/</g, "&lt;")}”.`;
    } else {
      e.innerHTML = `<b>No hay audios ni videos en esta carpeta</b>Copia tus grabaciones ahí, o elige otra carpeta.<br><button class="btn sm">Elegir otra carpeta</button>`;
    }
    const b = $("button", e);
    if (b) b.onclick = () => pickFolder("input");
    list.appendChild(e);
    return;
  }
  items.forEach((it) => {
    const row = document.createElement("div");
    const on = state.selected.has(it.path);
    const prev = previewCache[it.path] || {};
    row.className = "item" + (on ? " sel" : "");
    row.dataset.path = it.path;
    const bits = [
      it.kind === "video" ? "VIDEO" : "AUDIO",
      prev.duration_label || null,
      `${it.size_mb} MB`,
      fmtDate(it.mtime),
    ].filter(Boolean);
    row.innerHTML = `<div class="chk">${ICON_CHECK}</div>
      <div class="thumb">${it.kind === "video" ? ICON_VIDEO : ICON_AUDIO}<span class="dur"></span></div>
      <div class="nm"><b></b><small></small></div>
      ${it.done ? '<span class="badge done" title="Ya transcrito — ábrelo en Mis transcripciones">✓</span>' : ""}`;
    $("b", row).textContent = it.name;
    $("small", row).textContent = bits.join(" · ");
    if (prev.duration_label) $(".dur", row).textContent = prev.duration_label;
    fillThumb($(".thumb", row), prev.thumb_url);
    const info = { path: it.path, name: it.name, size_mb: it.size_mb, kind: it.kind };
    const doneBadge = $(".badge.done", row);
    if (doneBadge) {
      doneBadge.onclick = (e) => {
        e.stopPropagation();
        openResultFromLibrary(it.path);
      };
    }
    row.onclick = (e) => {
      if (e.target.closest(".badge.done")) return;
      toggleSelect(info, { exclusive: e.shiftKey });
    };
    row.ondblclick = () => { setSelection([info]); startJob(); };
    list.appendChild(row);
  });
  requestPreviews(items.map((i) => i.path));
}

function fillThumb(thumb, url) {
  if (!thumb || !url) return;
  const svg = $("svg", thumb);
  let img = $("img", thumb);
  if (!img) {
    img = document.createElement("img");
    img.alt = "";
    thumb.insertBefore(img, thumb.firstChild);
  }
  img.onerror = () => { img.remove(); if (svg) svg.style.display = ""; };
  img.src = url;
  if (svg) svg.style.display = "none";
}

function renderHistory() {
  const list = $("#histList");
  if (!list) return;
  const q = ($("#histSearch")?.value || "").trim().toLowerCase();
  const items = libItems.filter((i) => i.done && (!q || i.name.toLowerCase().includes(q)));
  $("#histCount").textContent = items.length ? String(items.length) : "";
  list.innerHTML = "";
  if (!items.length) {
    const e = document.createElement("div");
    e.className = "empty";
    e.innerHTML = q
      ? `<b>Sin resultados</b>Ninguna transcripción coincide con la búsqueda.`
      : `<b>Aún no hay transcripciones</b>Ve a la pestaña Transcribir, elige archivos y pulsa Iniciar.`;
    list.appendChild(e);
    return;
  }
  const activePath = state.result?.path;
  items.forEach((it) => {
    const prev = previewCache[it.path] || {};
    const row = document.createElement("div");
    row.className = "item" + (activePath === it.path ? " hist-active" : "");
    row.dataset.path = it.path;
    const bits = [
      it.kind === "video" ? "VIDEO" : "AUDIO",
      prev.duration_label || null,
      `${it.size_mb} MB`,
      fmtDate(it.mtime),
    ].filter(Boolean);
    row.innerHTML = `<div class="thumb">${it.kind === "video" ? ICON_VIDEO : ICON_AUDIO}<span class="dur"></span></div>
      <div class="nm"><b></b><small></small></div>`;
    $("b", row).textContent = it.name;
    $("small", row).textContent = bits.join(" · ");
    if (prev.duration_label) $(".dur", row).textContent = prev.duration_label;
    fillThumb($(".thumb", row), prev.thumb_url);
    row.onclick = () => openResultFromLibrary(it.path);
    list.appendChild(row);
  });
  requestPreviews(items.map((i) => i.path));
}

async function loadHistory() {
  // Reutiliza libItems; si está vacío, recarga la biblioteca
  if (!libItems.length) await loadLibrary();
  else renderHistory();
}
function markSelected() {
  $$("#libList .item").forEach((r) => r.classList.toggle("sel", state.selected.has(r.dataset.path)));
}
function selectAllVisible() {
  const q = $("#libSearch").value.trim().toLowerCase();
  const items = libItems.filter((i) => !q || i.name.toLowerCase().includes(q));
  items.forEach((it) => state.selected.set(it.path, {
    path: it.path, name: it.name, size_mb: it.size_mb, kind: it.kind,
  }));
  state.file = selectedList()[0] || null;
  renderSelection();
  markSelected();
  refreshEtaHint();
}
function selectNone() {
  state.selected.clear();
  state.file = null;
  renderSelection();
  markSelected();
  refreshEtaHint();
}
async function pickFolder(kind) {
  const cfg = await api.pick_folder(kind);
  if (!cfg) return;
  state.cfg = { ...state.cfg, ...cfg };
  renderFolders();
  loadLibrary();
  toast(kind === "input" ? "Carpeta de videos actualizada" : "Las transcripciones se guardarán ahí");
}

/* ─────────────────────────── token / modal ─────────────────────────── */
function renderGatedLinks(status = {}) {
  const box = $("#gatedLinks");
  box.innerHTML = "";
  state.init.gated_models.forEach((m) => {
    const b = document.createElement("button");
    b.className = "link-row";
    b.dataset.url = `https://huggingface.co/${m}`;
    const st = status[m];
    b.innerHTML = `${ICON_LINK}<span>${m}</span><span class="st ${st === true ? "ok" : st === false ? "bad" : ""}">${st === true ? "✓ acceso" : st === false ? "✗ sin acceso" : ""}</span>`;
    box.appendChild(b);
  });
}
function openTokenModal() {
  $("#modalToken").classList.add("show");
  $("#tokenInput").value = "";
  $("#verifyBox").textContent = "";
  $("#verifyBox").className = "verify-box";
  $("#btnDelTok").style.visibility = state.cfg.has_token ? "visible" : "hidden";
  renderGatedLinks();
  if (state.cfg.has_token) {
    $("#tokenInput").placeholder = `${state.cfg.token_masked} (guardado) — pega uno nuevo para cambiarlo`;
    runVerify(); // comprueba el token ya guardado
  } else {
    $("#tokenInput").placeholder = "hf_xxxxxxxxxxxxxxxxxxxx";
  }
}
function closeTokenModal() { $("#modalToken").classList.remove("show"); }

async function runVerify(token) {
  const box = $("#verifyBox");
  box.className = "verify-box";
  box.textContent = "Verificando acceso a los modelos…";
  const res = await api.verify_token(token || null);
  renderGatedLinks(res.models || {});
  if (!res.valid) {
    box.className = "verify-box bad";
    box.textContent = "✗ " + (res.error || "Token inválido.");
    return false;
  }
  const all = Object.values(res.models || {});
  const okAll = all.length && all.every(Boolean);
  const anyOk = all.some(Boolean);
  if (okAll) {
    box.className = "verify-box ok";
    box.textContent = `✓ Token válido (${res.user}). Acceso a los 3 modelos confirmado.`;
  } else if (anyOk) {
    box.className = "verify-box bad";
    box.textContent = `Token válido (${res.user}), pero falta aceptar los términos de algún modelo (marcados en rojo). Ábrelos y pulsa “Agree and access repository”.`;
  } else {
    box.className = "verify-box bad";
    box.textContent = `Token válido (${res.user}), pero tu cuenta aún no aceptó los términos de los modelos del paso 2.`;
  }
  return okAll;
}

async function saveToken() {
  const typed = $("#tokenInput").value.trim();
  if (typed) {
    const r = await api.save_token(typed);
    if (!r.ok) { const b = $("#verifyBox"); b.className = "verify-box bad"; b.textContent = "✗ " + r.error; return; }
    state.cfg = { ...state.cfg, ...r.config };
    renderToken(); updateHint(); refreshEtaHint();
  } else if (!state.cfg.has_token) {
    toast("Pega tu token primero");
    return;
  }
  const ok = await runVerify();
  if (ok) { toast("Token guardado: hablantes activados ✓"); setTimeout(closeTokenModal, 900); }
}

/* ─────────────────────────── transcripción ─────────────────────────── */
function buildStepper(plan) {
  const el = $("#stepper");
  el.innerHTML = "";
  state.stagePlan = (plan && plan.stages) || null;
  STAGES.forEach((name, i) => {
    const d = document.createElement("div");
    d.className = "step";
    d.id = "step" + i;
    const budget = state.stagePlan && state.stagePlan[i] ? ` · ~${fmtEta(state.stagePlan[i].seconds)}` : "";
    d.innerHTML = `<div class="b">${i + 1}</div><div><div class="t">${name}</div><div class="s">pendiente${budget}</div></div>`;
    el.appendChild(d);
  });
}
function setStepStates(idx) {
  STAGES.forEach((_, i) => {
    const d = $("#step" + i);
    const skipped = i === 3 && !state.hasToken;
    d.className = "step" + (skipped ? " skipped" : i < idx ? " done" : i === idx ? " active" : "");
    $(".b", d).innerHTML = i < idx && !skipped ? ICON_CHECK : String(i + 1);
    const budget = state.stagePlan && state.stagePlan[i] ? ` · ~${fmtEta(state.stagePlan[i].seconds)}` : "";
    $(".s", d).textContent = skipped ? "omitido (sin token)"
      : i < idx ? "completado"
      : i === idx ? `en curso${budget}`
      : `pendiente${budget}`;
  });
}

const CIRC = 2 * Math.PI * 88;
function setRing(pct, indeterminate) {
  const ring = $("#ring"), bar = $("#ringBar");
  bar.style.strokeDasharray = CIRC;
  ring.classList.toggle("indeterminate", !!indeterminate);
  bar.style.strokeDashoffset = CIRC * (1 - Math.max(0, Math.min(100, pct)) / 100);
  $("#pctNum").textContent = Math.round(pct);
}

function logLine(msg, cls = "") {
  const log = $("#log");
  const row = document.createElement("div");
  const auto = /^⚠|Advertencia/.test(msg) ? "warn" : /^✗/.test(msg) ? "err" : /^✓/.test(msg) ? "ok" : "";
  row.className = "l " + (cls || auto);
  const stamp = clock(state.t0 ? (Date.now() - state.t0) / 1000 : 0);
  row.innerHTML = `<span class="t">${stamp}</span>`;
  row.appendChild(document.createTextNode(msg));
  // Solo se autodesplaza si el usuario está al final (así puede leer hacia arriba)
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 40;
  log.appendChild(row);
  while (log.childElementCount > 800) log.firstChild.remove();
  if (atBottom) log.scrollTop = log.scrollHeight;
}

async function startJob() {
  const files = selectedList();
  if (!files.length) return;
  await persist();
  state.running = true;
  state.t0 = Date.now();
  state.batchT0 = Date.now();
  state.lastStage = -1;
  state.lastStageName = null;
  state.lastTick = 0;
  state.batch = { index: 0, total: files.length, name: files[0].name };
  state.batchResults = [];
  $("#log").innerHTML = "";
  $("#errBox").classList.remove("show");
  $("#btnCancel").style.display = "";
  $("#btnCancel").textContent = files.length > 1 ? "Cancelar lote" : "Cancelar transcripción";
  $("#liveDot").style.display = "";
  $("#elapsed").textContent = "00:00";
  $("#etaStage").textContent = "—";
  $("#etaJob").textContent = "—";
  $("#etaBatch").textContent = "—";
  $("#etaBatchStat").hidden = files.length <= 1;
  $("#batchLine").hidden = files.length <= 1;
  if (files.length > 1) {
    $("#batchLine").textContent = `Cola: archivo 1 de ${files.length} · ${files[0].name}`;
  }
  $("#stageTitle").textContent = "Preparando…";
  $("#stageSub").textContent = files[0].name;
  setRing(0, true);
  const est0 = state.estimate && state.estimate.items && state.estimate.items[0];
  buildStepper(est0);
  setStepStates(0);
  showView("viewProgress");

  const r = await api.start_batch(files.map((f) => f.path), currentSettings());
  if (!r.ok) {
    state.running = false;
    showView("viewHome");
    toast(r.error, 5000);
  }
}

/* ─────────────────────────── primera configuración ─────────────────────────── */
const SETUP_STEPS = ["Revisar tu equipo", "Descargar PyTorch (motor de IA)", "Instalar el motor de transcripción", "Descargar FFmpeg (audio y video)", "Comprobar que todo funciona"];

function setupLog(msg, cls = "") {
  const log = $("#setupLog");
  const row = document.createElement("div");
  row.className = "l " + (cls || (/^✗/.test(msg) ? "err" : /^✓|Todo listo/.test(msg) ? "ok" : ""));
  row.innerHTML = `<span class="t">${clock((Date.now() - (state.setupT0 || Date.now())) / 1000)}</span>`;
  row.appendChild(document.createTextNode(msg));
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 40;
  log.appendChild(row);
  while (log.childElementCount > 600) log.firstChild.remove();
  if (atBottom) log.scrollTop = log.scrollHeight;
}

function renderSetupSteps(active, doneUpTo) {
  const rt = state.init.runtime || {};
  const skip = [false, !!rt.torch, !!rt.whisperx, !!rt.ffmpeg, false];
  const ol = $("#setupSteps");
  ol.innerHTML = "";
  SETUP_STEPS.forEach((name, i) => {
    const li = document.createElement("li");
    const finished = i < doneUpTo;
    li.className = (finished ? "done " : "") + (i === active ? "active " : "") + (skip[i] && !finished && i !== active ? "skip" : "");
    li.innerHTML = `<span class="dot">${finished ? ICON_CHECK : i + 1}</span><span>${name}${skip[i] ? " · ya instalado" : ""}</span>`;
    ol.appendChild(li);
  });
}

function openSetup() {
  const rt = state.init.runtime || {};
  const gpu = state.init.gpu_name;
  const missingTorch = !rt.torch;
  $("#sfSize").textContent = missingTorch ? (gpu ? "~4 GB" : "~1 GB") : "< 500 MB";
  $("#sfTime").textContent = missingTorch ? (gpu ? "10–25 min" : "5–10 min") : "2–5 min";
  $("#sfGpu").textContent = gpu ? gpu : "Sin GPU NVIDIA (modo CPU)";
  $("#setupSteps").classList.remove("show");
  $("#gpuChip").className = "chip warn";
  $("#gpuText").textContent = "Instalación pendiente";
  showView("viewSetup");
}

async function startSetup() {
  state.setupT0 = Date.now();
  state.setupRunning = true;
  $("#setupFacts").style.display = "none";
  $("#setupErr").classList.remove("show");
  $("#setupLog").innerHTML = "";
  $("#setupSteps").classList.add("show");
  ["#setupBar", "#setupDetail", "#setupLogWrap"].forEach((s) => $(s).classList.add("show"));
  $("#setupBar").classList.add("idle");
  $("#btnSetupStart").style.display = "none";
  $("#btnSetupCancel").style.display = "";
  $("#btnSetupCancel").disabled = false;
  $("#setupLive").style.display = "";
  $("#setupTitle").textContent = "Instalando componentes…";
  $("#setupLead").innerHTML = "No cierres la aplicación. Esto solo se hace <b>una vez</b>.";
  renderSetupSteps(0, 0);
  const r = await api.install_runtime();
  if (!r.ok) { bridge.onSetupError(r.error); }
}

const bridge = {
  onSetup(info) {
    if (!state.setupRunning) return;
    renderSetupSteps(info.step, info.step);
    const bar = $("#setupBar");
    bar.classList.toggle("idle", info.pct == null);
    $("div", bar).style.width = (info.pct || 0) + "%";
    $("#setupDetail").textContent = (info.detail ? info.detail + "  " : "") + (info.pct != null ? Math.round(info.pct) + "%" : "");
    $("#setupTitle").textContent = info.label + "…";
    if (info.line) setupLog(info.line);
  },
  onSetupDone(res) {
    state.setupRunning = false;
    renderSetupSteps(-1, SETUP_STEPS.length);
    $("#setupBar").classList.remove("idle");
    $("div", $("#setupBar")).style.width = "100%";
    $("#setupDetail").textContent = "";
    $("#setupLive").style.display = "none";
    $("#setupTitle").textContent = "¡Todo listo!";
    $("#setupLead").innerHTML = res.cuda ? "Se activó la aceleración por <b>GPU</b>. Pulsa el botón para empezar."
      : "Funcionará con el procesador (CPU). Pulsa el botón para empezar.";
    $("#btnSetupCancel").style.display = "none";
    $("#btnSetupFinish").style.display = "";
  },
  onSetupCancelled() {
    state.setupRunning = false;
    $("#setupLive").style.display = "none";
    $("#setupTitle").textContent = "Instalación cancelada";
    $("#setupLead").textContent = "Puedes reanudarla cuando quieras: lo ya descargado se conserva.";
    setupLog("Instalación cancelada por el usuario.", "warn");
    $("#btnSetupCancel").style.display = "none";
    $("#btnSetupStart").style.display = "";
    $("#btnSetupStart").textContent = "Reanudar instalación";
  },
  onSetupError(msg) {
    state.setupRunning = false;
    $("#setupLive").style.display = "none";
    $("#setupTitle").textContent = "Algo salió mal";
    $("#setupLead").textContent = "Revisa tu conexión a internet y vuelve a intentarlo.";
    $("#setupErrText").textContent = msg;
    $("#setupErr").classList.add("show");
    setupLog("✗ " + String(msg).split("\n")[0], "err");
    $("#btnSetupCancel").style.display = "none";
    $("#btnSetupStart").style.display = "";
    $("#btnSetupStart").textContent = "Reintentar";
  },
  onBatchFile(info) {
    if (!state.running) return;
    state.batch = info;
    state.lastStage = -1;
    state.lastStageName = null;
    state.file = { path: info.path, name: info.name, size_mb: info.size_mb };
    buildStepper(info.estimate);
    setStepStates(0);
    setRing(0, true);
    $("#stageTitle").textContent = "Preparando…";
    $("#stageSub").textContent = info.name;
    $("#etaStage").textContent = info.estimate ? `~${fmtEta(info.estimate.stages?.[0]?.seconds)}` : "—";
    $("#etaJob").textContent = info.estimate ? `~${fmtEta(info.estimate.total_seconds)}` : "—";
    if (info.total > 1) {
      $("#batchLine").hidden = false;
      $("#etaBatchStat").hidden = false;
      $("#batchLine").textContent =
        `Cola: archivo ${info.index + 1} de ${info.total} · ${info.name}` +
        (info.batch_eta != null ? ` · lote restante ~${fmtEta(info.batch_eta)}` : "");
      $("#etaBatch").textContent = info.batch_eta != null ? `~${fmtEta(info.batch_eta)}` : "—";
    }
    logLine(`━━━ Archivo ${info.index + 1}/${info.total}: ${info.name} ━━━`, "stage");
  },
  onProgress(info) {
    if (!state.running) return;
    const idx = info.stage_index || 0;
    const w = state.hasToken ? WEIGHTS_WITH_SPK : WEIGHTS_NO_SPK;
    const before = w.slice(0, idx).reduce((a, b) => a + b, 0);
    const stagePct = info.pct == null ? 0 : info.pct;
    let filePct = Math.min(99, before + (w[idx] || 0) * (stagePct / 100));
    // En lote, combinar progreso del archivo con posición en la cola
    const bTotal = info.batch_total || state.batch?.total || 1;
    const bIdx = info.batch_index ?? state.batch?.index ?? 0;
    const totalPct = bTotal > 1
      ? Math.min(99, ((bIdx + filePct / 100) / bTotal) * 100)
      : filePct;

    setRing(totalPct, false);
    $("#stageTitle").textContent = info.stage || "Preparando…";
    const fname = state.file?.name || "";
    $("#stageSub").textContent = `Etapa ${idx + 1} de ${state.hasToken ? 4 : 3}` +
      (info.pct != null ? ` · ${Math.round(info.pct)}%` : "") +
      (fname ? ` · ${fname}` : "");
    $("#elapsed").textContent = clock(info.elapsed);
    $("#etaStage").textContent = info.eta_stage != null ? `~${fmtEta(info.eta_stage)}` : "…";
    $("#etaJob").textContent = info.eta_job != null ? `~${fmtEta(info.eta_job)}` : "…";
    if (bTotal > 1) {
      $("#etaBatchStat").hidden = false;
      $("#etaBatch").textContent = info.eta_batch != null ? `~${fmtEta(info.eta_batch)}` : "…";
    }
    const sb = $("#stageBar");
    sb.classList.toggle("idle", info.pct == null);
    $("div", sb).style.width = (info.pct || 0) + "%";

    if (idx !== state.lastStage) {
      state.lastStage = idx;
      setStepStates(idx);
    }
    if (info.stage !== state.lastStageName) {
      state.lastStageName = info.stage;
      state.lastTick = Date.now();
      logLine(`▸ ${info.stage}`, "stage");
    } else if (Date.now() - (state.lastTick || 0) >= 5000) {
      state.lastTick = Date.now();
      logLine(info.text || `${info.stage}…`, "tick");
    }
  },
  onLog(msg) { logLine(String(msg)); },
  onFileDone(res) {
    state.batchResults = state.batchResults || [];
    state.batchResults.push(res);
    logLine(`✓ Listo: ${res.name || ""} → ${res.output_path}`, "ok");
  },
  onFileError(info) {
    logLine(`✗ ${info.name}: ${String(info.error).split("\n")[0]}`, "err");
  },
  onDone(res) {
    state.running = false;
    setRing(100, false);
    loadLibrary().then(() => {
      showView("viewHistory");
      renderResult(res);
    });
  },
  onBatchDone(res) {
    state.running = false;
    setRing(100, false);
    loadLibrary();
    const ok = (res.results || []).filter((r) => r.ok);
    const fail = (res.results || []).filter((r) => !r.ok);
    if (res.total === 1 && ok.length === 1) {
      showView("viewHistory");
      renderResult(ok[0]);
      return;
    }
    renderBatchResult(res);
    showView("viewBatch");
    if (fail.length) toast(`Lote: ${ok.length} ok, ${fail.length} con error`, 4500);
    else toast(`Lote de ${ok.length} archivos listo`, 3000);
  },
  onCancelled(info) {
    state.running = false;
    const n = info && info.done != null ? info.done : 0;
    toast(n > 0 ? `Lote cancelado (${n} completado${n === 1 ? "" : "s"})` : "Transcripción cancelada");
    if (n > 0 && state.batchResults && state.batchResults.length) {
      renderBatchResult({
        results: state.batchResults,
        elapsed: (Date.now() - (state.batchT0 || Date.now())) / 1000,
        ok_count: state.batchResults.length,
        fail_count: 0,
        total: info.total || state.batchResults.length,
      });
      showView("viewBatch");
    } else {
      showView("viewHome");
    }
    loadLibrary();
  },
  onError(msg) {
    state.running = false;
    $("#errText").textContent = msg;
    $("#errBox").classList.add("show");
    $("#btnCancel").style.display = "none";
    $("#liveDot").style.display = "none";
    $("#ring").classList.remove("indeterminate");
    logLine("✗ " + msg.split("\n")[0], "err");
  },
  onFileDropped(info) {
    if (!info) return;
    if (info.error) { toast(info.error, 4000); return; }
    setSelection([info]);
    showView("viewHome");
  },
  onMediaPreview(info) {
    if (!info || !info.path) return;
    previewCache[info.path] = info;
    applyPreviewToRow(info.path, info);
  },
  onUpdateCheck(info) {
    $("#btnCheckUpd").classList.remove("busy");
    if (!state.update) $("#updBtnText").textContent = "Buscar actualizaciones";
    if (info.available) {
      showUpdateBanner(info);
      if (info.manual) toast(`Hay una nueva versión: v${info.latest}`);
      return;
    }
    if (info.manual) {
      if (info.error) toast(info.error, 4500);
      else toast(`Ya tienes la última versión (v${info.current || state.init.version})`);
    }
  },
  onUpdateProgress(info) {
    if (!state.updating) return;
    const bar = $("#updBar");
    bar.classList.toggle("idle", info.pct == null);
    $("div", bar).style.width = (info.pct || 0) + "%";
    $("#updProgText").textContent = info.detail || (info.pct != null ? Math.round(info.pct) + "%" : "…");
  },
  onUpdateReady() {
    state.updating = false;
    $("#updTitle").textContent = "Instalando actualización…";
    $("#updSub").textContent = "La ventana se cerrará y la app se reabrirá sola al terminar (unos segundos).";
    $("#updProgText").textContent = "100%";
    $("#updBar").classList.remove("idle");
    $("div", $("#updBar")).style.width = "100%";
    toast("Actualización lista — cerrando…", 4000);
  },
  onUpdateCancelled() {
    state.updating = false;
    $("#updateBanner").classList.remove("downloading");
    $("#btnCheckUpd").classList.remove("busy");
    if (state.update) showUpdateBanner(state.update);
    toast("Actualización cancelada");
  },
  onUpdateError(msg) {
    state.updating = false;
    $("#updateBanner").classList.remove("downloading");
    $("#btnCheckUpd").classList.remove("busy");
    if (state.update) showUpdateBanner(state.update);
    toast("Error al actualizar: " + String(msg).split("\n")[0], 6000);
  },
};
window.__bridge = bridge;

/* ─────────────────────────── resultado / visor ─────────────────────────── */
function speakerColor(spk) {
  if (!spk) return "#8b97ad";
  if (!state.speakerColors[spk]) {
    state.speakerColors[spk] = SPEAKER_COLORS[Object.keys(state.speakerColors).length % SPEAKER_COLORS.length];
  }
  return state.speakerColors[spk];
}
function hexToRgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
}

function displayName(spk) {
  if (!spk) return "HABLANTE";
  return (state.speakerNames && state.speakerNames[spk]) || spk;
}

function setMediaPlayer(res) {
  const player = $("#mediaPlayer");
  const fallback = $("#mediaFallback");
  try { player.pause(); } catch { /* ignore */ }
  player.removeAttribute("src");
  while (player.firstChild) player.removeChild(player.firstChild);
  player.load();
  const url = res.media_url || "";
  if (!url) {
    player.hidden = true;
    fallback.hidden = false;
    fallback.textContent = "No hay ruta de video/audio para este resultado.";
    return;
  }
  player.hidden = false;
  fallback.hidden = true;
  // <source> ayuda a Chromium/WebView2 a elegir el demuxer
  const src = document.createElement("source");
  src.src = url;
  const kind = (res.kind || "").toLowerCase();
  const name = (res.name || res.path || "").toLowerCase();
  if (name.endsWith(".mp4") || name.endsWith(".m4v")) src.type = "video/mp4";
  else if (name.endsWith(".webm")) src.type = "video/webm";
  else if (name.endsWith(".mp3")) src.type = "audio/mpeg";
  else if (name.endsWith(".wav")) src.type = "audio/wav";
  else if (name.endsWith(".m4a") || name.endsWith(".aac")) src.type = "audio/mp4";
  else if (name.endsWith(".ogg") || name.endsWith(".oga")) src.type = "audio/ogg";
  // sin type genérico (video/* / audio/*) — Chromium a veces lo rechaza
  player.appendChild(src);
  player.load();
  player.onerror = () => {
    player.hidden = true;
    fallback.hidden = false;
    const ext = (name.split(".").pop() || "").toUpperCase();
    fallback.textContent = ext && !["MP4", "WEBM", "MP3", "WAV", "M4A", "OGG"].includes(ext)
      ? `Este formato (${ext}) puede no reproducirse en el visor. Usa «Abrir archivo» o convierte a MP4.`
      : "No se pudo cargar el medio en el visor. Usa «Abrir archivo».";
  };
  // Si carga bien, asegúrate de mostrar el player
  player.onloadeddata = () => { player.hidden = false; fallback.hidden = true; };
}

function renderSpeakerEditor(speakers) {
  const legend = $("#legend");
  const saveBtn = $("#btnSaveNames");
  legend.innerHTML = "";
  state.speakerNames = state.speakerNames || {};
  if (!(speakers || []).length) {
    saveBtn.style.display = "none";
    const p = document.createElement("div");
    p.className = "chip warn";
    p.style.alignSelf = "flex-start";
    p.innerHTML = '<span class="dot"></span>Sin hablantes identificados — configura el token en el inicio';
    p.onclick = () => { showView("viewHome"); openTokenModal(); };
    legend.appendChild(p);
    return;
  }
  saveBtn.style.display = "";
  speakers.forEach((s) => {
    if (!state.speakerNames[s]) state.speakerNames[s] = s;
    const c = speakerColor(s);
    const row = document.createElement("div");
    row.className = "spk-row";
    row.innerHTML = `<span class="dot" style="background:${c};box-shadow:0 0 8px ${c}"></span>
      <div class="meta"><div class="id"></div><input type="text" spellcheck="false" autocomplete="off"></div>`;
    $(".id", row).textContent = s.startsWith("SPEAKER_") ? `ID original: ${s}` : "Hablante";
    const inp = $("input", row);
    inp.value = state.speakerNames[s];
    inp.placeholder = s;
    inp.oninput = () => {
      state.speakerNames[s] = inp.value;
      state.namesDirty = true;
      // Actualiza etiquetas en el texto al vuelo
      $$("#transcript .seg-row").forEach((el) => {
        if (el.dataset.speaker === s) $(".who", el).textContent = displayName(s) || s;
      });
    };
    legend.appendChild(row);
  });
}

function renderTranscriptBody() {
  const box = $("#transcript");
  box.innerHTML = "";
  state.resultGroups.forEach((g) => {
    const spk = g.speaker;
    const c = speakerColor(spk || "HABLANTE");
    const row = document.createElement("div");
    row.className = "seg-row";
    row.dataset.speaker = spk || "";
    row.dataset.start = String(g.start || 0);
    row.style.setProperty("--c", c);
    row.innerHTML = '<div class="seg-time"></div><div class="seg-body"><div class="who"></div><div class="txt"></div></div>';
    $(".seg-time", row).textContent = clock(g.start);
    $(".who", row).textContent = displayName(spk);
    $(".txt", row).textContent = g.text;
    row.onclick = () => {
      $$("#transcript .seg-row").forEach((el) => el.classList.remove("active"));
      row.classList.add("active");
      const player = $("#mediaPlayer");
      if (!player.hidden && player.src) {
        try {
          player.currentTime = Math.max(0, Number(g.start) || 0);
          player.play().catch(() => {});
        } catch { /* ignore */ }
      }
    };
    box.appendChild(row);
  });
  if (!state.resultGroups.length) {
    box.innerHTML = '<div class="seg-row"><div></div><div class="seg-body"><div class="txt">(sin transcripción)</div></div></div>';
  }
  box.scrollTop = 0;
}

function showHistoryViewer(show) {
  const empty = $("#histEmpty");
  const pane = $("#histResult");
  if (empty) empty.hidden = !!show;
  if (pane) pane.hidden = !show;
}

function renderResult(res) {
  state.result = res;
  state.resultGroups = res.groups || [];
  state.resultSegments = res.segments || null;
  state.speakerColors = {};
  state.speakerNames = {};
  state.namesDirty = false;
  (res.speakers || []).forEach((s) => {
    speakerColor(s);
    state.speakerNames[s] = s;
  });

  const title = res.from_library
    ? (res.name || "Transcripción")
    : (res.elapsed != null ? `Completada en ${clock(res.elapsed)}` : (res.name || "Transcripción"));
  $("#resTitle").textContent = title;
  $("#resPath").textContent = res.output_path || "";

  showHistoryViewer(true);
  setMediaPlayer(res);
  renderSpeakerEditor(res.speakers || []);
  renderTranscriptBody();
  renderHistory(); // marcar activo en la lista
}

async function openResultFromLibrary(mediaPath) {
  const res = await api.load_result(mediaPath);
  if (!res.ok) {
    toast(res.error || "No se pudo abrir", 4000);
    return;
  }
  showView("viewHistory");
  renderResult(res);
}

async function saveSpeakerNames() {
  const res = state.result;
  if (!res || !res.output_path) return;
  const mapping = {};
  Object.keys(state.speakerNames || {}).forEach((k) => {
    const v = (state.speakerNames[k] || "").trim();
    if (v && v !== k) mapping[k] = v;
  });
  if (!Object.keys(mapping).length) {
    toast("No hay nombres nuevos que guardar");
    return;
  }
  const r = await api.rename_speakers(
    res.output_path, mapping, state.resultSegments || null, res.format || null,
  );
  if (!r.ok) {
    toast(r.error || "No se pudo guardar", 4500);
    return;
  }
  // Reconstruir estado con los nuevos nombres (ya aplicados en segmentos)
  state.result = {
    ...res,
    segments: r.segments,
    groups: r.groups,
    speakers: r.speakers,
    output_path: r.output_path,
    format: r.format,
  };
  state.resultSegments = r.segments;
  state.resultGroups = r.groups;
  state.speakerColors = {};
  state.speakerNames = {};
  (r.speakers || []).forEach((s) => {
    speakerColor(s);
    state.speakerNames[s] = s;
  });
  state.namesDirty = false;
  renderSpeakerEditor(r.speakers || []);
  renderTranscriptBody();
  toast("Nombres guardados en el archivo ✓");
  loadLibrary();
}

async function copyText() {
  const text = state.resultGroups.map((g) =>
    `[${clock(g.start)}] ${displayName(g.speaker)}: ${g.text}`).join("\n\n");
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
  }
  toast("Texto copiado ✓");
}

function renderBatchResult(res) {
  state.batchSummary = res;
  const ok = res.ok_count ?? (res.results || []).filter((r) => r.ok).length;
  const fail = res.fail_count ?? (res.results || []).filter((r) => !r.ok).length;
  $("#batchResTitle").textContent = fail
    ? `Lote terminado: ${ok} ok, ${fail} con error`
    : `Lote completado · ${ok} archivo${ok === 1 ? "" : "s"}`;
  $("#batchResSub").textContent = `Tiempo total ${clock(res.elapsed || 0)}`;
  const box = $("#batchList");
  box.innerHTML = "";
  (res.results || []).forEach((r) => {
    const row = document.createElement("div");
    row.className = "batch-row";
    row.innerHTML = `<div class="st ${r.ok ? "ok" : "bad"}">${r.ok ? "✓ OK" : "✗ Error"}</div>
      <div class="nm"><b></b><small></small></div>
      <button class="btn sm ghost" ${r.ok ? "" : "disabled"}>Ver</button>`;
    $("b", row).textContent = r.name || "";
    $("small", row).textContent = r.ok ? (r.output_path || "") : (r.error || "").split("\n")[0];
    const b = $("button", row);
    if (r.ok) {
      b.onclick = () => {
        showView("viewHistory");
        renderResult(r);
      };
    }
    box.appendChild(row);
  });
}

/* ─────────────────────────── actualizaciones ─────────────────────────── */
function fmtMb(bytes) {
  if (!bytes) return "";
  return (bytes / 1_048_576) >= 10
    ? `${Math.round(bytes / 1_048_576)} MB`
    : `${(bytes / 1_048_576).toFixed(1)} MB`;
}

function showUpdateBanner(info) {
  state.update = info;
  const ban = $("#updateBanner");
  ban.hidden = false;
  ban.classList.remove("downloading");
  $("#updTitle").textContent = `Nueva actualización disponible · v${info.latest}`;
  const size = info.size ? ` · ${fmtMb(info.size)}` : "";
  $("#updSub").textContent = `Tienes la v${info.current}. Se instalará sola, sin descargar nada a mano.${size}`;
  $("#updProg").hidden = true;
  $("#btnUpdateNow").style.display = "";
  $("#btnUpdateNow").disabled = false;
  $("#btnUpdateNow").textContent = info.download_url ? "Actualizar ahora" : "Ver en GitHub";
  $("#btnUpdateLater").style.display = "";
  const chip = $("#btnCheckUpd");
  chip.classList.add("has-update");
  $("#updBtnText").textContent = `v${info.latest} disponible`;
}

function hideUpdateBanner() {
  $("#updateBanner").hidden = true;
  $("#btnCheckUpd").classList.remove("has-update");
  $("#updBtnText").textContent = "Buscar actualizaciones";
}

async function checkUpdates(manual) {
  const chip = $("#btnCheckUpd");
  chip.classList.add("busy");
  if (manual) $("#updBtnText").textContent = "Comprobando…";
  try {
    await api.check_updates(!!manual);
  } catch (e) {
    chip.classList.remove("busy");
    if (manual) toast("No se pudo comprobar: " + e, 4000);
  }
}

async function startUpdate() {
  if (state.updating || state.running) {
    toast("Espera a que termine la tarea actual");
    return;
  }
  const info = state.update;
  if (!info) return;
  if (!info.download_url) {
    openUrl(info.html_url || state.init.releases_url);
    return;
  }
  const r = await api.install_update();
  if (!r.ok) {
    toast(r.error || "No se pudo iniciar la actualización", 4500);
    return;
  }
  state.updating = true;
  const ban = $("#updateBanner");
  ban.hidden = false;
  ban.classList.add("downloading");
  $("#updTitle").textContent = `Descargando v${r.latest || info.latest}…`;
  $("#updSub").textContent = "No cierres la aplicación. Al terminar se instalará sola y se reiniciará.";
  $("#updProg").hidden = false;
  $("#updBar").classList.add("idle");
  $("div", $("#updBar")).style.width = "0%";
  $("#updProgText").textContent = "Preparando…";
  $("#btnUpdateNow").disabled = true;
  $("#btnUpdateNow").textContent = "Descargando…";
  $("#btnUpdateLater").style.display = "none";
  $("#btnCheckUpd").classList.add("busy");
  $("#updBtnText").textContent = "Actualizando…";
}

/* ─────────────────────────── sistema / avisos ─────────────────────────── */
function banner(kind, html) {
  const b = document.createElement("div");
  b.className = "banner " + kind;
  b.innerHTML = `<div class="grow">${html}</div><button class="x" title="Cerrar">✕</button>`;
  $(".x", b).onclick = () => b.remove();
  $("#banners").appendChild(b);
  return b;
}
async function loadSystem() {
  const chip = $("#gpuChip"), text = $("#gpuText");
  const s = await api.get_system_info();
  state.system = s;
  if (s.cuda) {
    chip.className = "chip ok";
    text.textContent = `GPU · ${s.gpu_name || "CUDA"}`;
  } else if (s.gpu_name) {
    chip.className = "chip warn";
    text.textContent = "GPU sin CUDA · modo CPU (lento)";
    chip.onclick = () => showGpuBanner(s);
    showGpuBanner(s);
  } else {
    chip.className = "chip";
    text.textContent = "Modo CPU";
  }
  if (!s.ffmpeg) {
    banner("bad", "<b>FFmpeg no está instalado.</b> Es necesario para leer audio y video. Instálalo con <code>winget install --id Gyan.FFmpeg -e</code> y reinicia la aplicación.");
  }
  if (!s.whisperx) {
    banner("bad", "<b>Falta whisperx en este Python.</b> Ejecuta <code>.\\setup.ps1</code> para instalar las dependencias.");
  }
}
function showGpuBanner(s) {
  if ($("#gpuBanner")) return;
  const b = banner("warn", `Se detectó <b>${s.gpu_name}</b>, pero PyTorch está instalado solo para CPU, así que todo será mucho más lento.<br>Para usar la GPU, cierra la app y ejecuta: <code>${s.cuda_fix_cmd}</code>`);
  b.id = "gpuBanner";
}

/* ─────────────────────────── tooltips (?) ─────────────────────────── */
function wireTips() {
  const bubble = $("#tipBubble");
  if (!bubble) return;
  let active = null;
  let hideTimer = null;

  const hide = () => {
    bubble.classList.remove("show", "above", "below");
    bubble.hidden = true;
    if (active && active.classList) active.classList.remove("active");
    active = null;
  };

  const place = (el) => {
    const text = el.getAttribute("data-tip");
    if (!text) return;
    clearTimeout(hideTimer);
    if (active && active !== el && active.classList) active.classList.remove("active");
    active = el;
    if (el.classList.contains("tip")) el.classList.add("active");
    bubble.textContent = text;
    bubble.hidden = false;
    bubble.classList.remove("show", "above", "below");
    // Posicionar tras medir (modelos: burbuja un poco más ancha)
    const r = el.getBoundingClientRect();
    const pad = 10;
    const wide = el.classList.contains("model");
    bubble.style.maxWidth = wide ? "320px" : "";
    const bw = bubble.offsetWidth || (wide ? 300 : 260);
    const bh = bubble.offsetHeight || 60;
    let left = r.left + r.width / 2 - bw / 2;
    left = Math.max(pad, Math.min(left, window.innerWidth - bw - pad));
    const spaceBelow = window.innerHeight - r.bottom;
    const below = spaceBelow >= bh + 14 || r.top < bh + 14;
    let top = below ? r.bottom + 10 : r.top - bh - 10;
    top = Math.max(pad, Math.min(top, window.innerHeight - bh - pad));
    bubble.style.left = `${Math.round(left)}px`;
    bubble.style.top = `${Math.round(top)}px`;
    const anchorX = r.left + r.width / 2 - left;
    bubble.style.setProperty("--arrow-x", `${Math.round(Math.max(12, Math.min(bw - 12, anchorX)))}px`);
    bubble.classList.add(below ? "below" : "above", "show");
  };

  document.addEventListener("pointerover", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (!el) return;
    place(el);
  });
  document.addEventListener("pointerout", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (!el) return;
    const to = e.relatedTarget;
    if (to && el.contains(to)) return;
    hideTimer = setTimeout(hide, 100);
  });
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (el) place(el);
  });
  document.addEventListener("focusout", () => { hideTimer = setTimeout(hide, 100); });
  document.addEventListener("scroll", hide, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
  // El ? no debe disparar el clic del padre (token, botones, etc.)
  document.addEventListener("click", (e) => {
    if (e.target.closest && e.target.closest(".tip")) e.stopPropagation();
  }, true);
}

/* ─────────────────────────── ventana ─────────────────────────── */
function wireWindow() {
  $("#wMin").onclick = () => api.win_minimize();
  $("#wMax").onclick = () => api.win_toggle_maximize();
  $("#wClose").onclick = () => api.win_close();
  $("#titlebar").addEventListener("dblclick", (e) => { if (e.target.id === "titlebar") api.win_toggle_maximize(); });
}

function wireEvents() {
  const drop = $("#drop");
  drop.setAttribute("data-tip", "Arrastra aquí un video o audio que no esté en la carpeta, o haz clic para buscarlo en el disco.");
  drop.onclick = pickFile;
  drop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") pickFile(); };
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
  // Evita que el navegador abra el archivo si se suelta fuera de la zona
  ["dragover", "drop"].forEach((ev) => document.addEventListener(ev, (e) => e.preventDefault()));

  $("#btnInPick").onclick = () => pickFolder("input");
  $("#btnOutPick").onclick = () => pickFolder("output");
  $("#btnInOpen").onclick = () => api.open_folder("input");
  $("#btnOutOpen").onclick = () => api.open_folder("output");
  $("#lnkSameFolder").onclick = async () => {
    state.cfg = { ...state.cfg, ...(await api.set_output_next_to_source()) };
    renderFolders(); loadLibrary(); toast("Se guardará junto a cada archivo original");
  };
  $("#btnRefresh").onclick = () => { loadLibrary(); toast("Lista actualizada", 1200); };
  $("#btnSelAll").onclick = selectAllVisible;
  $("#btnSelNone").onclick = selectNone;
  $("#libSearch").oninput = renderLibrary;
  $("#histSearch") && ($("#histSearch").oninput = renderHistory);
  $("#btnHistRefresh") && ($("#btnHistRefresh").onclick = async () => {
    await loadLibrary(); renderHistory(); toast("Lista actualizada", 1200);
  });
  $("#btnHistGoTranscribe") && ($("#btnHistGoTranscribe").onclick = () => setMainTab("transcribe"));
  $("#tabTranscribe") && ($("#tabTranscribe").onclick = () => setMainTab("transcribe"));
  $("#tabHistory") && ($("#tabHistory").onclick = () => setMainTab("history"));
  $("#btnStart").onclick = startJob;
  $("#btnBatchNew").onclick = () => showView("viewHome");
  $("#btnBatchGoHist") && ($("#btnBatchGoHist").onclick = () => setMainTab("history"));
  $("#btnBatchOpenOut").onclick = () => api.open_folder("output");
  $("#tokenCard").onclick = openTokenModal;
  $("#minSp").onchange = persist;
  $("#maxSp").onchange = persist;

  $("#modalClose").onclick = closeTokenModal;
  $("#btnTokCancel").onclick = closeTokenModal;
  $("#modalToken").addEventListener("mousedown", (e) => { if (e.target.id === "modalToken") closeTokenModal(); });
  $("#btnTokSave").onclick = saveToken;
  $("#tokenInput").addEventListener("keydown", (e) => { if (e.key === "Enter") saveToken(); });
  $("#btnShowTok").onclick = () => { const i = $("#tokenInput"); i.type = i.type === "password" ? "text" : "password"; };
  $("#btnDelTok").onclick = async () => {
    state.cfg = { ...state.cfg, ...(await api.clear_token()) };
    renderToken(); updateHint(); refreshEtaHint(); closeTokenModal(); toast("Token eliminado");
  };

  $("#btnCancel").onclick = () => { api.cancel(); $("#btnCancel").style.display = "none"; logLine("Cancelando… (se detendrá en cuanto termine el paso actual)", "warn"); };
  $("#btnErrBack").onclick = () => showView("viewHome");

  $("#btnOpen").onclick = () => api.open_path(state.result.output_path);
  $("#btnReveal").onclick = () => api.reveal_path(state.result.output_path);
  $("#btnCopy").onclick = copyText;
  $("#btnSaveNames").onclick = saveSpeakerNames;

  $("#btnSetupStart").onclick = startSetup;
  $("#btnSetupCancel").onclick = () => { api.cancel_setup(); $("#btnSetupCancel").disabled = true; setupLog("Cancelando…", "warn"); };
  $("#btnSetupFinish").onclick = () => api.restart_app();

  $("#btnCheckUpd").onclick = (e) => { e.stopPropagation(); checkUpdates(true); };
  $("#btnUpdateNow").onclick = startUpdate;
  $("#btnUpdateLater").onclick = hideUpdateBanner;

  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeTokenModal(); });
}

/* ─────────────────────────── arranque ─────────────────────────── */
async function boot() {
  api = window.pywebview.api;
  state.init = await api.get_init();
  state.cfg = state.init.config;
  document.body.classList.toggle("native", !state.init.frameless);
  $("#ver").textContent = "v" + state.init.version;
  wireWindow();
  wireEvents();
  wireTips();
  renderSettings();
  renderFolders();
  renderSelection();
  loadLibrary();
  buildStepper();
  if (!state.init.runtime || !state.init.runtime.ready) {
    // Faltan los componentes pesados (primer uso tras instalar): pantalla de instalación
    openSetup();
    // Aun así miramos si hay una app más nueva (el setup puede venir de un .exe viejo)
    setTimeout(() => checkUpdates(false), 1500);
    return;
  }
  loadSystem();
  setTimeout(() => checkUpdates(false), 1200);
  if (!state.cfg.has_token) setTimeout(() => toast("Tip: configura el token para separar hablantes", 3500), 800);
}

/* API simulada: permite abrir ui/index.html en un navegador para diseñar la interfaz */
function installMock() {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const cfg = { model: "small", language: "es", format: "txt", min_speakers: null, max_speakers: 2, has_token: true, token_masked: "hf_ovC...ZkSu", input_folder: "C:\\Users\\Diego\\Videos\\Reuniones", output_folder: "C:\\Users\\Diego\\Documents\\Transcripciones" };
  const now = Date.now() / 1000;
  const mockItems = [
    ["reunion-prowl-13-mayo.mp4", "video", 412.7, 0, false], ["entrevista-cliente.m4a", "audio", 38.2, 3, true],
    ["daily-standup.mp4", "video", 128.4, 8, true], ["clase-blockchain-parte-2.mkv", "video", 1204.9, 20, false],
    ["nota-de-voz.mp3", "audio", 2.1, 31, false], ["podcast-ep12.wav", "audio", 215.0, 45, true],
  ].map(([name, kind, size_mb, d, done]) => ({ path: "C:/Videos/" + name, name, kind, size_mb, mtime: now - d * 86400, done }));
  window.pywebview = { api: {
    list_media: async () => ({ folder: cfg.input_folder, items: mockItems, error: null }),
    get_media_previews: async (paths) => {
      (async () => {
        for (const p of paths || []) {
          await sleep(120);
          const name = String(p).split(/[/\\]/).pop() || "";
          const isVid = /\.(mp4|mkv|mov|webm)$/i.test(name);
          window.__bridge.onMediaPreview({
            path: p, kind: isVid ? "video" : "audio",
            duration: 180 + Math.random() * 600,
            duration_label: isVid ? "12:34" : "3:05",
            thumb_url: null, error: null,
          });
        }
      })();
      return { ok: true, count: (paths || []).length };
    },
    pick_folder: async () => ({ ...cfg }), open_folder: async () => true,
    set_output_next_to_source: async () => { cfg.output_folder = ""; return { ...cfg }; },
    get_init: async () => ({
      version: "0.2.0-mock", frameless: true, config: { ...cfg }, installed: true, gpu_name: "NVIDIA GeForce RTX 4060",
      runtime: location.search.includes("setup") ? { ready: false, torch: false, whisperx: false, ffmpeg: false } : { ready: true, torch: true, whisperx: true, ffmpeg: true },
      models: [["tiny", "Muy rápido  | Precisión básica    | ~1 GB RAM"], ["base", "Rápido      | Precisión buena     | ~1 GB RAM"], ["small", "Moderado    | Precisión muy buena | ~2 GB RAM  ← recomendado"], ["medium", "Lento       | Precisión excelente | ~5 GB RAM"], ["large-v2", "Muy lento   | Precisión máxima    | ~10 GB RAM"], ["large-v3", "Muy lento   | Precisión máxima+   | ~10 GB RAM"]].map(([id, desc]) => ({ id, desc })),
      languages: [["auto", "Detectar"], ["es", "Español"], ["en", "Inglés"], ["pt", "Portugués"], ["fr", "Francés"]].map(([id, name]) => ({ id, name })),
      formats: [{ id: "txt", desc: "TXT" }, { id: "json", desc: "JSON" }, { id: "srt", desc: "SRT" }],
      gated_models: ["pyannote/speaker-diarization-community-1", "pyannote/speaker-diarization-3.1", "pyannote/segmentation-3.0"],
      media_exts: [".mp3", ".wav", ".flac", ".m4a", ".mp4", ".mkv", ".mov", ".webm"],
      releases_url: "https://github.com/diegovergarabustamante-boop/Transcript/releases",
    }),
    get_system_info: async () => ({ ffmpeg: true, whisperx: true, gpu_name: "NVIDIA GeForce RTX 4060", cuda: false, cuda_fix_cmd: "pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128" }),
    pick_file: async () => ({ path: "D:/videos/reunion-prowl.mp4", name: "reunion-prowl.mp4", size_mb: 412.7, kind: "video" }),
    save_settings: async () => ({}), save_token: async () => ({ ok: true, config: { ...cfg } }), clear_token: async () => ({ ...cfg, has_token: false }),
    verify_token: async () => { await sleep(700); return { valid: true, user: "Diego1329", models: { "pyannote/speaker-diarization-community-1": true, "pyannote/speaker-diarization-3.1": true, "pyannote/segmentation-3.0": false } }; },
    open_url: () => {}, open_path: () => {}, reveal_path: () => {}, cancel: () => {},
    cancel_setup: () => {}, restart_app: () => { location.search = ""; },
    load_result: async (mediaPath) => ({
      ok: true, path: mediaPath, name: String(mediaPath).split(/[/\\]/).pop(),
      kind: "video", media_url: "", from_library: true, format: "txt",
      output_path: "D:/out/demo.txt",
      speakers: ["SPEAKER_00", "SPEAKER_01"],
      segments: [
        { speaker: "SPEAKER_00", start: 0, end: 8, text: "Buenas, ¿se escucha?" },
        { speaker: "SPEAKER_01", start: 9, end: 20, text: "Sí, adelante." },
      ],
      groups: [
        { speaker: "SPEAKER_00", start: 0, text: "Buenas, ¿se escucha?" },
        { speaker: "SPEAKER_01", start: 9, text: "Sí, adelante." },
      ],
    }),
    rename_speakers: async (_path, mapping, segments) => {
      const segs = (segments || []).map((s) => ({
        ...s, speaker: mapping[s.speaker] || s.speaker,
      }));
      const speakers = [...new Set(segs.map((s) => s.speaker).filter(Boolean))];
      return {
        ok: true, output_path: _path, format: "txt", segments: segs,
        groups: segs.map((s) => ({ speaker: s.speaker, start: s.start, text: s.text })),
        speakers,
      };
    },
    estimate_batch: async (paths) => {
      await sleep(200);
      const items = (paths || []).map((p, i) => ({
        path: p, name: String(p).split(/[/\\]/).pop(),
        audio_seconds: 180 + i * 60, total_seconds: 90 + i * 40,
        stages: [
          { index: 0, label: "Audio", seconds: 5 },
          { index: 1, label: "Transcribir", seconds: 50 + i * 20 },
          { index: 2, label: "Alinear", seconds: 12 },
          { index: 3, label: "Hablantes", seconds: 23 + i * 10 },
        ],
        device: "cuda", has_speakers: true, from_history: false, model: "small",
      }));
      return { ok: true, items, total_seconds: items.reduce((a, x) => a + x.total_seconds, 0), count: items.length, device: "cuda" };
    },
    check_updates: async (manual) => {
      await sleep(600);
      const force = location.search.includes("update") || manual;
      window.__bridge.onUpdateCheck(force ? {
        available: true, current: "0.2.0-mock", latest: "0.3.0", notes: "Mejoras",
        download_url: "https://example.com/Transcriptor-Setup-0.3.0.exe",
        asset_name: "Transcriptor-Setup-0.3.0.exe", html_url: "#", size: 13_000_000,
        error: null, manual: !!manual,
      } : { available: false, current: "0.2.0-mock", latest: "0.2.0-mock", error: null, manual: !!manual });
      return { ok: true };
    },
    install_update: async () => {
      (async () => {
        for (let p = 0; p <= 100; p += 5) {
          window.__bridge.onUpdateProgress({ pct: p, detail: `${(p * 0.13).toFixed(0)} de 13 MB`, downloaded: p, total: 100 });
          await sleep(80);
        }
        window.__bridge.onUpdateReady(true);
      })();
      return { ok: true, latest: "0.3.0", size: 13_000_000 };
    },
    cancel_update: () => {},
    install_runtime: async () => {
      (async () => {
        const B = window.__bridge, tot = 5;
        const emit = (step, label, pct, detail, line) => B.onSetup({ step, steps_total: tot, label, pct, detail, line });
        emit(0, "Revisando tu equipo", null, "", "GPU NVIDIA detectada: NVIDIA GeForce RTX 4060. Se instalará PyTorch con CUDA.");
        await sleep(800);
        emit(1, "Descargando PyTorch", null, "", "Collecting torch==2.8.0");
        for (let p = 0; p <= 100; p += 2) { emit(1, "Descargando PyTorch", p, "torch-2.8.0+cu128-cp312-win_amd64.whl (3.2 GB)", p === 0 ? "Downloading torch-2.8.0+cu128-cp312-win_amd64.whl (3.2 GB)" : null); await sleep(60); }
        emit(2, "Instalando el motor", null, "", "Installing collected packages: whisperx, pyannote-audio…");
        await sleep(1500);
        emit(3, "Descargando FFmpeg", 40, "ffmpeg (40 de 100 MB)", "Descargando FFmpeg…");
        await sleep(1200);
        emit(4, "Comprobando", null, "", "Comprobando la instalación…");
        await sleep(1200);
        B.onSetupDone({ cuda: true });
      })();
      return { ok: true };
    },
    win_minimize: () => {}, win_toggle_maximize: () => {}, win_close: () => {},
    start: async (path) => window.pywebview.api.start_batch([path], {}),
    start_batch: async (paths) => {
      (async () => {
        const B = window.__bridge;
        const list = paths || [];
        const results = [];
        const batchT0 = Date.now();
        for (let fi = 0; fi < list.length; fi++) {
          const name = String(list[fi]).split(/[/\\]/).pop();
          const est = {
            total_seconds: 80, audio_seconds: 200,
            stages: [
              { index: 0, label: "Audio", seconds: 4 },
              { index: 1, label: "Transcribir", seconds: 40 },
              { index: 2, label: "Alinear", seconds: 10 },
              { index: 3, label: "Hablantes", seconds: 26 },
            ],
          };
          const rest = (list.length - fi - 1) * 80;
          B.onBatchFile({
            index: fi, total: list.length, path: list[fi], name, size_mb: 100,
            estimate: est, batch_eta: est.total_seconds + rest, batch_elapsed: (Date.now() - batchT0) / 1000,
          });
          B.onLog(`Archivo: ${name}`);
          const stages = [[0, "Extrayendo audio", 800], [1, "Transcribiendo", 2500], [2, "Alineando", 1200], [3, "Identificando hablantes", 1500]];
          const t0 = Date.now();
          for (const [i, sname, dur] of stages) {
            const s0 = Date.now();
            while (Date.now() - s0 < dur) {
              const pct = i === 0 ? null : Math.min(100, ((Date.now() - s0) / dur) * 100);
              const se = (Date.now() - s0) / 1000;
              const eta_stage = pct && pct >= 3 ? se * (100 - pct) / pct : Math.max(0, (est.stages[i]?.seconds || 10) - se);
              const eta_job = eta_stage + est.stages.slice(i + 1).reduce((a, x) => a + x.seconds, 0);
              B.onProgress({
                stage: sname, stage_index: i, stage_total: 3, pct,
                elapsed: (Date.now() - t0) / 1000, stage_elapsed: se,
                eta_stage, eta_job, eta_batch: eta_job + rest,
                batch_index: fi, batch_total: list.length,
                text: `${sname} · faltan ~${Math.round(eta_stage)} s`,
              });
              await sleep(350);
            }
          }
          const item = {
            ok: true, path: list[fi], name,
            output_path: `D:/out/${name}.txt`, elapsed: (Date.now() - t0) / 1000,
            speakers: ["SPEAKER_00", "SPEAKER_01"],
            groups: [
              { speaker: "SPEAKER_00", start: 0, text: "Buenas, ¿se escucha?" },
              { speaker: "SPEAKER_01", start: 9, text: "Sí, adelante con las pruebas." },
            ],
          };
          results.push(item);
          B.onFileDone(item);
        }
        B.onBatchDone({
          results, elapsed: (Date.now() - batchT0) / 1000,
          ok_count: results.length, fail_count: 0, total: list.length,
        });
      })();
      return { ok: true, count: (paths || []).length };
    },
  } };
}

function whenApiReady() {
  let done = false;
  const go = () => { if (!done) { done = true; boot(); } };
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.get_init === "function") return go();
  window.addEventListener("pywebviewready", go);
  // Sin pywebview (abierto en un navegador normal): usar la API simulada
  setTimeout(() => { if (!done && !window.pywebview) { installMock(); go(); } }, 900);
}
whenApiReady();
