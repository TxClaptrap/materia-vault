/* FF-MTG · interfaz local (JS vanilla, sin build) */
"use strict";

const state = {
  tab: "resumen",
  collection: { page: 1, per_page: 60, filters: {} },
  missing: { page: 1, per_page: 100, filters: {}, showIgnored: false },
  ignored: { page: 1, filters: {} },
  filterState: { coleccion: {}, faltantes: {}, ignoradas: {}, listas: {} },
  selectedList: null,
  selectedListName: null,
  listItems: [],
  lists: [],
  pollTimer: null,
  loaded: {},
  currentCard: null,
  openArtcardId: null,
  historyDays: 90,
  chartKey: null,
  alerts: [],
  compareCsv: null,
};

/* ------------------------------ utilidades ------------------------------ */
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function money(value) {
  if (value === null || value === undefined) return '<span class="price nd">N/D</span>';
  return `<span class="price">${Number(value).toFixed(2)} €</span>`;
}

function num(value) { return Number(value || 0).toLocaleString("es-ES"); }

/* Contador corto con singular/plural correcto: plural(1, "carta", "cartas"). */
function plural(n, singular, pluralForm) {
  const value = Number(n || 0);
  return `${num(value)} ${value === 1 ? singular : pluralForm}`;
}

function imgUrl(sid, size = "small") { return `/api/image/${encodeURIComponent(sid)}?size=${size}`; }

/* Dialogo de confirmacion propio.
   El confirm() nativo de Chromium muestra el origen ("127.0.0.1:8765 dice"),
   que en una app de escritorio queda feo y confunde. Este usa el mismo estilo
   que el resto de la interfaz. Devuelve una promesa con true/false. */
function askConfirm(message, options = {}) {
  return new Promise((resolve) => {
    const dlg = document.createElement("dialog");
    dlg.className = "card-modal confirm-modal";
    dlg.innerHTML = `
      <div class="modal-body">
        <h2 class="modal-title">${esc(options.title || "Confirmar")}</h2>
        <p class="modal-sub confirm-text">${esc(message)}</p>
        <div class="toolbar confirm-actions">
          <button type="button" class="btn" data-confirm-cancel>Cancelar</button>
          <button type="button" class="btn ${options.danger === false ? "btn-primary" : "btn-danger"}"
                  data-confirm-ok>${esc(options.okText || "Aceptar")}</button>
        </div>
      </div>`;
    document.body.appendChild(dlg);
    const done = (value) => {
      try { dlg.close(); } catch { /* ya cerrado */ }
      dlg.remove();
      resolve(value);
    };
    dlg.querySelector("[data-confirm-cancel]").addEventListener("click", () => done(false));
    dlg.querySelector("[data-confirm-ok]").addEventListener("click", () => done(true));
    dlg.addEventListener("cancel", (event) => { event.preventDefault(); done(false); });
    dlg.addEventListener("click", (event) => { if (event.target === dlg) done(false); });
    dlg.showModal();
  });
}

function thumb(item) {
  if (!item.scryfall_id) return '<div class="thumb-ph">sin ID</div>';
  return `<img loading="lazy" decoding="async" src="${imgUrl(item.scryfall_id)}" alt=""
            onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'thumb-ph',textContent:'sin imagen'}))">`;
}

function dateText(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return esc(iso);
  return d.toLocaleString("es-ES", { dateStyle: "short", timeStyle: "short" });
}

function formatCollectorNumber(value) {
  const text = String(value ?? "").trim();
  if (!text) return "";
  const match = text.match(/^(\d+)(.*)$/);
  if (!match) return text;
  return match[1].padStart(3, "0") + match[2];
}

function tagFinish(finish) {
  const cls = finish === "foil" ? "tag foil" : finish === "etched" ? "tag etched" : "tag";
  return `<span class="${cls}">${esc(finish)}</span>`;
}
function tagLang(lang) { return `<span class="tag">${esc(lang)}</span>`; }

function toast(message, kind = "ok", action = null) {
  const el = document.createElement("div");
  el.className = `toast toast-${kind}`;
  const text = document.createElement("span");
  text.textContent = message;
  el.appendChild(text);
  if (action && action.activityId) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-action";
    btn.textContent = action.label || "Deshacer";
    btn.dataset.undoActivity = String(action.activityId);
    el.appendChild(btn);
  }
  document.body.appendChild(el);
  setTimeout(() => el.remove(), action && action.activityId ? 8000 : 3200);
}

function toastWithUndo(message, result, fallbackId = null) {
  const id = (result && (result.activity_id || (result.node && result.node.activity_id))) || fallbackId;
  toast(message, "ok", id ? { activityId: id } : null);
}

async function undoActivity(id) {
  const res = await api(`/api/activity/${id}/undo`, { method: "POST", body: "{}" });
  toast(`Deshecho: ${res.summary || "acción"}`);
  refreshCurrent();
  return res;
}

function fail(err) { toast(err.message || String(err), "error"); }

/* Estados vacios con icono y accion sugerida. */
function emptyState(icon, title, hint = "", action = "") {
  return `<div class="empty-state">
    <span class="empty-icon" aria-hidden="true">${icon}</span>
    <p class="empty-title">${esc(title)}</p>
    ${hint ? `<p class="muted">${esc(hint)}</p>` : ""}
    ${action}
  </div>`;
}

/* Esqueletos de carga (shimmer): solo si la peticion tarda, para no parpadear. */
function showSkeletons(containerId, count = 12, kind = "cards") {
  const el = document.getElementById(containerId);
  if (!el) return;
  const card = '<div class="mcard mcard-compact skeleton-card" aria-hidden="true">'
    + '<div class="skeleton skeleton-thumb"></div>'
    + '<div class="skeleton skeleton-line"></div>'
    + '<div class="skeleton skeleton-line short"></div></div>';
  const row = '<div class="skeleton-card alert-skeleton" aria-hidden="true">'
    + '<div class="skeleton skeleton-thumb"></div>'
    + '<div><div class="skeleton skeleton-line"></div>'
    + '<div class="skeleton skeleton-line short"></div></div></div>';
  el.innerHTML = Array.from({ length: count }, () => (kind === "rows" ? row : card)).join("");
}

function withSkeleton(containerId, loader, kind = "cards") {
  const timer = setTimeout(() => showSkeletons(containerId, kind === "rows" ? 4 : 12, kind), 100);
  return Promise.resolve().then(loader).finally(() => clearTimeout(timer));
}

/* --------------------------------- tabs --------------------------------- */
function showTab(name) {
  state.tab = name;
  // Al salir de Avanzado se para el sondeo del estado de sincronizacion: si no,
  // sigue preguntando cada 1,5 s y al terminar repinta el resumen sin motivo.
  if (name !== "avanzado" && state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
  document.querySelectorAll(".tab").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === name)
  );
  const moreToggle = document.getElementById("tabs-more-toggle");
  if (moreToggle) {
    const inMore = name === "alertas" || name === "compartir";
    moreToggle.classList.toggle("active", inMore);
    moreToggle.setAttribute("aria-current", inMore ? "page" : "false");
  }
  // En movil/tablet la pestana activa se muestra en el desplegable.
  const pickerLabel = document.getElementById("tabs-picker-label");
  if (pickerLabel) {
    const item = document.querySelector(`#tabs-picker-panel .tab[data-tab="${name}"]`);
    pickerLabel.textContent = (item && item.dataset.label) || name;
  }
  document.querySelectorAll(".panel").forEach((p) =>
    p.classList.toggle("active", p.id === `tab-${name}`)
  );
  const loaders = {
    resumen: loadSummary,
    coleccion: loadCollection,
    faltantes: loadMissing,
    ignoradas: loadIgnored,
    listas: loadLists,
    alertas: loadAlerts,
    avanzado: loadAdvanced,
  };
  if (loaders[name]) loaders[name]();
}

function refreshCurrent() {
  loadSummary();
  const loaders = {
    coleccion: loadCollection, faltantes: loadMissing, ignoradas: loadIgnored,
    listas: loadLists, alertas: loadAlerts, avanzado: loadAdvanced,
  };
  if (loaders[state.tab]) loaders[state.tab]();
}

/* -------------------------------- resumen ------------------------------- */
function missingFinishHint(missing) {
  const by = (missing && missing.by_finish) || null;
  if (!by) return `${num(missing && missing.english)} en inglés`;
  return `${num(by.nonfoil || 0)} nonfoil · ${num(by.foil || 0)} foil`;
}

async function loadSummary() {
  const data = await api("/api/summary");
  const c = data.collection, v = data.value, cat = data.catalog;

  document.getElementById("summary-cards").innerHTML = `
    <div class="stat"><div class="label">Cartas</div>
      <div class="value">${num(c.units)}</div>
      <div class="hint">${plural(c.cards ?? c.printings ?? c.variants, "tarjeta", "tarjetas")}</div></div>
    <div class="stat"><div class="label">Precio estimado</div>
      <div class="value">${Number(v.total).toFixed(2)} €</div>
      <div class="hint">${v.nd_units ? `${num(v.nd_units)} sin precio` : "todas con precio"}</div></div>
    <div class="stat"><div class="label">Me faltan</div>
      <div class="value">${num(data.missing.total)}</div>
      <div class="hint">${missingFinishHint(data.missing)}</div></div>
    <div class="stat"><div class="label">Listas</div>
      <div class="value">${num((data.lists || {}).count || 0)}</div>
      <div class="hint">${plural((data.lists || {}).items || 0, "carta apuntada", "cartas apuntadas")}</div></div>
    <div class="stat"><div class="label">Artes faltantes</div>
      <div class="value">${num(data.artcards.missing)}</div>
      <div class="hint">${num(data.artcards.owned)} en colección</div></div>
    <div class="stat"><div class="label">Catálogo</div>
      <div class="value">${num(cat.printings)}</div>
      <div class="hint">${plural(cat.variants, "variante", "variantes")}</div></div>
  `;

  const warn = document.getElementById("catalog-warning");
  if (!cat.complete) {
    warn.className = "banner banner-warn";
    const reasons = (cat.unreliable_reasons || []).map((r) => `<li>${esc(r)}</li>`).join("");
    warn.innerHTML = `<strong>Los faltantes pueden estar incompletos.</strong>
      ${reasons ? `<ul style="margin:8px 0 0 18px">${reasons}</ul>` : ""}`;
  } else {
    warn.className = "banner hidden";
  }

  document.querySelector("#summary-sets tbody").innerHTML = data.by_set.map((s) => `
    <tr><td>${esc(s.set_code)}</td><td>${esc(s.set_name || "")}</td>
        <td class="num">${num(s.units)}</td>
        <td class="num">${num(s.cards ?? s.variants ?? 0)}</td>
        <td class="num">${Number(s.value || 0).toFixed(2)} €</td></tr>
  `).join("") || `<tr><td colspan="5" class="muted">Sin datos todavía</td></tr>`;

  renderNewSetsBanner(data.new_sets || {});
  updateAlertsBadge((data.alerts || {}).triggered || 0);
  if (state.tab === "resumen") loadValueHistory();
}

function renderNewSetsBanner(info) {
  const banner = document.getElementById("new-sets-banner");
  if (!banner) return;
  const sets = info.sets || [];
  if (!info.count || !sets.length) {
    banner.className = "banner banner-info hidden";
    banner.innerHTML = "";
    return;
  }
  banner.className = "banner banner-info";
  const names = sets.map((s) => esc(s.name || s.code)).join(", ");
  banner.innerHTML = `<strong>${plural(info.count, "set nuevo detectado", "sets nuevos detectados")}:</strong> ${names}
    <div class="toolbar" style="margin-top:8px">
      <button type="button" class="btn btn-sm btn-primary" id="new-sets-sync">Sincronizar sets nuevos</button>
    </div>`;
  document.getElementById("new-sets-sync").addEventListener("click", async () => {
    const btn = document.getElementById("new-sets-sync");
    btn.disabled = true;
    try {
      const codes = sets.map((s) => s.code).join(",");
      await api("/api/sync/catalog", { method: "POST", body: JSON.stringify({ sets: codes }) });
      toast("Sincronización de sets nuevos lanzada");
    } catch (err) {
      fail(err);
      btn.disabled = false;
    }
  });
}

/* ------------------- formatos de exportacion (apps) --------------------- */
const EXPORT_FORMAT_KEY = "ffmtg.exportFormat";

function currentExportFormat() {
  const sel = document.getElementById("collection-export-format");
  return sel && sel.value ? sel.value : "own";
}

function updateMissingExportLink() {
  const link = document.getElementById("missing-export");
  const sel = document.getElementById("missing-export-format");
  if (!link) return;
  const params = new URLSearchParams(state.missing.filters || {});
  const fmt = sel ? sel.value : "own";
  if (fmt && fmt !== "own") params.set("format", fmt);
  const qs = params.toString();
  link.href = `/api/missing/export.csv${qs ? `?${qs}` : ""}`;
}

function updateExportLinks() {
  const fmt = currentExportFormat();
  const repeated = Boolean((state.filterState.coleccion || {}).repeated);
  const parts = [];
  if (fmt && fmt !== "own") parts.push(`format=${encodeURIComponent(fmt)}`);
  if (repeated) parts.push("repeated=1");
  const qs = parts.length ? `?${parts.join("&")}` : "";
  ["collection-export-link", "quick-export-link"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.href = `/api/export/collection.csv${qs}`;
  });
  updateMissingExportLink();
}

function initExportFormats() {
  let saved = "own";
  try { saved = localStorage.getItem(EXPORT_FORMAT_KEY) || "own"; } catch { saved = "own"; }
  ["collection-export-format", "export-format"].forEach((id) => {
    const sel = document.getElementById(id);
    if (!sel) return;
    sel.value = saved;
    if (!sel.value) sel.value = "own";
    sel.addEventListener("change", () => {
      const value = sel.value;
      ["collection-export-format", "export-format"].forEach((other) => {
        const el = document.getElementById(other);
        if (el) el.value = value;
      });
      try { localStorage.setItem(EXPORT_FORMAT_KEY, value); } catch { /* sin storage */ }
      updateExportLinks();
    });
  });
  const missingSel = document.getElementById("missing-export-format");
  if (missingSel) missingSel.addEventListener("change", updateMissingExportLink);
  updateExportLinks();
}

/* ----------------------- compartir y comparar --------------------------- */
function initShareTab() {
  const scope = document.getElementById("share-scope");
  const link = document.getElementById("share-download");
  if (scope && link) {
    scope.addEventListener("change", () => {
      link.href = `/api/share/collection.html?scope=${encodeURIComponent(scope.value)}`;
    });
  }
  const file = document.getElementById("compare-file");
  if (file) file.addEventListener("change", () => {
    state.compareCsv = null;
    document.getElementById("compare-result").innerHTML = "";
    document.getElementById("compare-status").textContent = "";
  });
  const btn = document.getElementById("compare-btn");
  if (btn) btn.addEventListener("click", () => runCompare());
}

async function runCompare(saveListName = null) {
  const input = document.getElementById("compare-file");
  const status = document.getElementById("compare-status");
  if (!state.compareCsv) {
    const file = input && input.files && input.files[0];
    if (!file) { toast("Elige el CSV del amigo", "error"); return; }
    status.textContent = "Leyendo…";
    state.compareCsv = await file.text();
  }
  status.textContent = "Comparando…";
  try {
    const body = { csv: state.compareCsv };
    if (saveListName) body.save_list = saveListName;
    const data = await api("/api/compare", { method: "POST", body: JSON.stringify(body) });
    renderCompare(data);
    status.textContent = "";
    if (saveListName) {
      if (data.saved_list) {
        toast(`Lista «${data.saved_list.name}» creada con ${data.saved_list.items} carta(s)`);
      } else {
        toast("No hay cartas nuevas que guardar", "error");
      }
    }
  } catch (err) {
    status.textContent = "";
    fail(err);
  }
}

function compareItems(items, emptyText) {
  if (!items.length) return `<p class="muted">${esc(emptyText)}</p>`;
  return `<div class="cmp-list">${items.map((i) => `
    <div class="cmp-row">
      <span class="cmp-name">${esc(i.name || "(sin nombre)")}</span>
      <span class="cmp-meta">${esc(String(i.set_code || "").toUpperCase())} #${esc(formatCollectorNumber(i.collector_number))}
        · ${i.finish === "foil" ? "Foil" : "Nonfoil"} · ×${num(i.qty)}</span>
    </div>`).join("")}</div>`;
}

function renderCompare(d) {
  const box = document.getElementById("compare-result");
  const friendUnits = d.friend_only.reduce((acc, i) => acc + Number(i.qty || 0), 0);
  const mineUnits = d.mine_only.reduce((acc, i) => acc + Number(i.qty || 0), 0);
  const today = new Date().toLocaleDateString("es-ES");
  box.innerHTML = `
    <div class="cards">
      <div class="stat"><div class="label">Coinciden</div><div class="value">${num(d.matched)}</div>
        <div class="hint">${plural(d.matched_units, "unidad en común", "unidades en común")}</div></div>
      <div class="stat"><div class="label">Él tiene y tú no</div><div class="value">${num(d.friend_only.length)}</div>
        <div class="hint">${plural(friendUnits, "unidad", "unidades")}</div></div>
      <div class="stat"><div class="label">Tú tienes y él no</div><div class="value">${num(d.mine_only.length)}</div>
        <div class="hint">${plural(mineUnits, "unidad", "unidades")}</div></div>
    </div>
    ${d.error_count ? `<div class="banner banner-warn">${plural(d.error_count, "fila omitida", "filas omitidas")} del CSV.
      ${esc((d.errors || []).slice(0, 3).join(" · "))}</div>` : ""}
    <div class="grid-2">
      <div class="box">
        <h2>Él tiene y tú no (${num(d.friend_only.length)})</h2>
        ${compareItems(d.friend_only, "Nada: ya tienes todo lo suyo.")}
        ${d.friend_only.length ? `<div class="toolbar" style="margin-top:10px">
          <input type="text" id="compare-list-name" maxlength="80" placeholder="Nombre de la lista" value="Amigo ${esc(today)}">
          <button type="button" class="btn btn-sm btn-primary" id="compare-save-btn">Guardar como lista</button>
        </div>` : ""}
      </div>
      <div class="box">
        <h2>Tú tienes y él no (${num(d.mine_only.length)})</h2>
        ${compareItems(d.mine_only, "Nada: coincidís en todo.")}
      </div>
    </div>`;
  const saveBtn = document.getElementById("compare-save-btn");
  if (saveBtn) saveBtn.addEventListener("click", async () => {
    const name = (document.getElementById("compare-list-name").value || "").trim();
    if (!name) { toast("Pon un nombre a la lista", "error"); return; }
    saveBtn.disabled = true;
    try {
      await runCompare(name);
    } finally {
      saveBtn.disabled = false;
    }
  });
}

/* ---------------------- historial (deshacer / rehacer) ------------------ */
async function loadActivity() {
  const list = document.getElementById("activity-list");
  if (!list) return;
  try {
    const data = await api("/api/activity?limit=50");
    list.innerHTML = data.items.map((a) => `
      <div class="row activity-row ${a.undone ? "undone" : ""}">
        <div class="row-main">
          <strong>${esc(a.summary)}</strong>
          <div class="meta">${esc(a.kind)} · ${dateText(a.ts)}${a.undone ? " · deshecha" : ""}</div>
        </div>
        <div class="row-actions">
          ${a.undoable && !a.undone ? `<button type="button" class="btn btn-sm" data-activity-undo="${a.id}">Deshacer</button>` : ""}
          ${a.undoable && a.undone ? `<button type="button" class="btn btn-sm" data-activity-redo="${a.id}">Rehacer</button>` : ""}
        </div>
      </div>`).join("") || emptyState("🕘", "Sin acciones todavía", "Aquí se guardan los últimos cambios manuales para poder deshacerlos.");
  } catch (err) {
    list.innerHTML = emptyState("⚠️", "No se pudo cargar el historial", err.message || "");
  }
}

async function loadBackupSettings() {
  try {
    const data = await api("/api/settings");
    const input = document.getElementById("backup-extra-dir");
    if (input && !input.value) input.value = data.backup_extra_dir || "";
  } catch { /* sin ajustes */ }
}

/* --------------------------- historico de valor ------------------------- */
function updateAlertsBadge(count) {
  const badges = document.querySelectorAll(".alerts-badge");
  if (!badges.length) return;
  const n = Number(count || 0);
  badges.forEach((badge) => {
    badge.textContent = n > 99 ? "99+" : String(n);
    badge.classList.toggle("hidden", n <= 0);
  });
}

async function loadValueHistory(days = state.historyDays) {
  state.historyDays = days;
  document.querySelectorAll("#value-history-days [data-history-days]").forEach((b) =>
    b.classList.toggle("active", b.dataset.historyDays === String(days))
  );
  const chart = document.getElementById("value-history-chart");
  // Si ya hay una grafica dibujada NO se borra: se pide el dato y se sustituye
  // al llegar. Asi un refresco (sincronizacion, volver a la pestana) no
  // produce el parpadeo de esqueleto -> grafica.
  if (!chart.querySelector("svg")) {
    chart.innerHTML = '<div class="skeleton skeleton-chart" aria-hidden="true"></div>';
  }
  try {
    const data = await api(`/api/value-history?days=${encodeURIComponent(days)}`);
    const points = (data && data.points) || [];
    const key = [
      days,
      points.length,
      points.length ? points[0].day : "",
      points.length ? points[points.length - 1].total_eur : "",
    ].join("|");
    if (key === state.chartKey) return; // mismos datos: no se repinta
    state.chartKey = key;
    renderValueChart(data);
  } catch (err) {
    chart.innerHTML = emptyState("📉", "No se pudo cargar el histórico", err.message || "");
    document.getElementById("value-history-note").textContent = "";
    state.chartKey = null;
  }
}

function renderValueChart(data) {
  const chart = document.getElementById("value-history-chart");
  const note = document.getElementById("value-history-note");
  const points = (data && data.points) || [];
  if (!points.length) {
    chart.innerHTML = emptyState(
      "📈",
      "Todavía no hay datos en este periodo",
      "El histórico empieza el día en que la app guarda la primera foto de precios."
    );
    note.textContent = "Scryfall solo publica el precio del día.";
    return;
  }
  const W = 720, H = 210, padL = 10, padR = 10, padT = 16, padB = 44;
  const values = points.map((p) => Number(p.total_eur || 0));
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || Math.max(1, max * 0.05);
  const x = (i) => (points.length === 1 ? W / 2 : padL + (i * (W - padL - padR)) / (points.length - 1));
  const y = (v) => padT + (1 - (v - min) / span) * (H - padT - padB);
  const coords = points.map((p, i) => `${x(i).toFixed(1)},${y(Number(p.total_eur || 0)).toFixed(1)}`);
  const line = coords.join(" ");
  const area = `${x(0).toFixed(1)},${(H - padB).toFixed(1)} ${line} ${x(points.length - 1).toFixed(1)},${(H - padB).toFixed(1)}`;
  const first = points[0], last = points[points.length - 1];
  const lastY = y(Number(last.total_eur || 0));
  const dots = points.length <= 40
    ? points.map((p, i) => `<circle class="chart-dot" cx="${x(i).toFixed(1)}" cy="${y(Number(p.total_eur || 0)).toFixed(1)}" r="2.2"></circle>`).join("")
    : "";
  chart.innerHTML = `
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img"
         aria-label="Evolución del valor de la colección: de ${Number(first.total_eur || 0).toFixed(2)} a ${Number(last.total_eur || 0).toFixed(2)} euros">
      <line class="chart-grid" x1="${padL}" y1="${y(max).toFixed(1)}" x2="${W - padR}" y2="${y(max).toFixed(1)}"></line>
      <line class="chart-grid" x1="${padL}" y1="${y(min).toFixed(1)}" x2="${W - padR}" y2="${y(min).toFixed(1)}"></line>
      <polygon class="chart-area" points="${area}"></polygon>
      <polyline class="chart-line" points="${line}"></polyline>
      ${dots}
      <text class="chart-label" x="${padL}" y="${Math.max(12, y(max) - 4).toFixed(1)}">${Number(max).toFixed(2)} €</text>
      <text class="chart-label" x="${padL}" y="${(y(min) + 14).toFixed(1)}">${Number(min).toFixed(2)} €</text>
      <text class="chart-label end" x="${W - padR}" y="${Math.max(12, lastY - 6).toFixed(1)}">${Number(last.total_eur || 0).toFixed(2)} €</text>
      <text class="chart-axis" x="${padL}" y="${H - 8}">${esc(first.day.slice(5))}</text>
      <text class="chart-axis end" x="${W - padR}" y="${H - 8}">${esc(last.day.slice(5))}</text>
    </svg>`;
  note.textContent = data.single
    ? "Solo hay un día guardado: el histórico empieza hoy."
    : `${plural(points.length, "día guardado", "días guardados")} · Scryfall solo publica el precio del día.`;
}


/* ---------------------- tarjeta compacta (rediseno) --------------------- */
function finishPills(finishes, mode = "owned") {
  const byFinish = {};
  (finishes || []).forEach((f) => { byFinish[f.finish] = f; });
  const pill = (key, label, cls) => {
    const data = byFinish[key];
    if (!data) return "";
    let lit;
    let title;
    if (mode === "missing") {
      // En faltantes se ilumina lo que FALTA.
      lit = !!data.missing;
      title = data.missing ? "falta" : `${data.owned} en colección`;
    } else if (mode === "ignored") {
      lit = !!data.ignored;
      title = data.ignored ? "descartada" : "";
    } else {
      lit = data.owned > 0;
      title = data.owned > 0 ? `${data.owned} en colección` : "falta";
    }
    return `<span class="pill-finish ${cls} ${lit ? "on" : "off"}"
                  title="${esc(title)}">${label}</span>`;
  };
  return `<div class="finish-pills">${pill("nonfoil", "NF", "nf")}${pill("foil", "F", "f")}</div>`;
}

function deltaLabel(row) {
  // La fila se pinta SIEMPRE (aunque no haya dato) para que todas las tarjetas
  // midan lo mismo; si no, unas llevan revalorizacion y otras no y la rejilla
  // queda a saltos.
  if (row.delta_pct === null || row.delta_pct === undefined) {
    return '<div class="compact-delta empty" aria-hidden="true"></div>';
  }
  const up = row.delta_abs >= 0;
  const arrow = up ? "▲" : "▼";
  const sign = up ? "+" : "";
  return `<div class="compact-delta ${up ? "up" : "down"}" title="desde que la añadiste">`
    + `<span class="delta-abs">${arrow} ${sign}${Number(row.delta_abs).toFixed(2)} €</span>`
    + `<span class="delta-pct"> (${sign}${Number(row.delta_pct).toFixed(1)} %)</span></div>`;
}

/* Icono del set (SVG cacheado) + codigo de respaldo si la imagen falla. */
function setBadge(code) {
  const value = String(code || "").toUpperCase();
  if (!value) return "";
  return `<span class="compact-set" title="${esc(value)}">`
    + `<img class="set-icon" src="/api/seticon/${encodeURIComponent(value.toLowerCase())}" alt="" loading="lazy"`
    + ` onerror="this.style.display='none';this.parentElement.classList.add('no-icon')">`
    + `<span class="set-code">${esc(value)}</span></span>`;
}

/* Precio de la tarjeta: usa price_eur si viene; si no, el del acabado que
   tienes (nonfoil preferido) o el primero disponible. */
function itemPrice(item) {
  if (item.price_eur !== undefined && item.price_eur !== null) return item.price_eur;
  const fins = item.finishes || [];
  if (!fins.length) return null;
  const owned = fins.filter((f) => (f.owned || 0) > 0);
  const pick = owned.find((f) => f.finish === "nonfoil")
    || owned[0]
    || fins.find((f) => f.finish === "nonfoil")
    || fins[0];
  return pick ? pick.price : null;
}

function compactCard(item, extras = "", attrs = "", pillMode = "owned", qty = 0) {
  const unitPrice = itemPrice(item);
  const price = (unitPrice === null || unitPrice === undefined)
    ? '<span class="compact-price nd">N/D</span>'
    : `<span class="compact-price">${Number(unitPrice).toFixed(2)} €</span>`;
  const setTag = setBadge(item.set_code);
  const qtyBadge = qty > 0 ? `<span class="qty-badge">×${num(qty)}</span>` : "";
  return `
    <div class="mcard mcard-compact" data-group-key="${esc(item.group_key)}" ${attrs} tabindex="0" role="button"
         aria-label="${esc(item.name || "")} · #${esc(formatCollectorNumber(item.collector_number))}">
      <img class="card-thumb" loading="lazy" decoding="async" src="${imgUrl(item.scryfall_id, "normal")}" alt=""
           onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'thumb-ph',textContent:'sin imagen'}))">
      <div class="compact-info">
        <div class="compact-top">
          ${setTag}
          <span class="compact-number">#${esc(formatCollectorNumber(item.collector_number))}</span>
          ${price}
        </div>
        <div class="compact-bottom">
          ${finishPills(item.finishes, pillMode)}
          ${qtyBadge}
        </div>
        ${deltaLabel(item)}
        ${extras}
      </div>
    </div>`;
}

/* ------------------------ tarjeta de arte (categoria) ------------------- */
function artVariantPill(variant) {
  const gold = variant === "gold_stamped";
  return `<span class="pill-art ${gold ? "gold" : "normal"}" title="${gold ? "Arte dorada (firmada)" : "Arte normal"}">${gold ? "Dorada" : "Normal"}</span>`;
}

/* Misma tarjeta compacta que el resto, con la imagen del arte y la pildora de
   variante (Normal / Dorada) en lugar de NF / F. */
function artCompactCard(item, extras = "", qty = 0) {
  const price = (item.price_eur === null || item.price_eur === undefined)
    ? '<span class="compact-price nd">N/D</span>'
    : `<span class="compact-price">${Number(item.price_eur).toFixed(2)} €</span>`;
  const thumbClass = item.image_landscape ? "art-landscape" : "art-portrait";
  const cropClass = item.image_crop_bottom ? " art-crop-bottom" : "";
  const variantLabel = item.variant === "gold_stamped" ? "Dorada" : "Normal";
  const qtyBadge = qty > 0 ? `<span class="qty-badge">×${num(qty)}</span>` : "";
  return `
    <div class="mcard mcard-compact mcard-art" data-artcard-id="${item.artcard_id}" tabindex="0" role="button"
         aria-label="${esc(item.name || "")} · #${esc(formatCollectorNumber(item.collector_number))} · ${variantLabel}">
      <img class="card-thumb art-thumb ${thumbClass}${cropClass}" loading="lazy" decoding="async"
           src="/api/artcards/${item.artcard_id}/image?size=normal&v=${esc(item.image_version || "")}" alt=""
           onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'thumb-ph',textContent:'sin imagen'}))">
      <div class="compact-info">
        <div class="compact-top">
          ${setBadge(item.set_code)}
          <span class="compact-number">#${esc(formatCollectorNumber(item.collector_number))}</span>
          ${price}
        </div>
        <div class="compact-bottom">${artVariantPill(item.variant)}${qtyBadge}</div>
        <div class="compact-delta empty" aria-hidden="true"></div>
        ${extras}
      </div>
    </div>`;
}

/* Prefetch opcional: calienta en el servidor las imagenes de la pagina visible.
   Es "fire and forget": no bloquea el render ni descarga el catalogo entero. */
function prefetchImages(ids) {
  const clean = (ids || []).filter(Boolean).slice(0, 120);
  if (!clean.length) return;
  fetch("/api/images/prefetch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scryfall_ids: clean, size: "normal" }),
    keepalive: true,
  }).catch(() => {});
}

/* ------------------------------- coleccion ------------------------------ */
function fillSelect(select, values) {
  if (!select) return;
  const current = select.value;
  const first = select.options[0] ? select.options[0].outerHTML : "";
  select.innerHTML = first + values.map((v) => {
    const value = typeof v === "string" ? v : v.value;
    const label = typeof v === "string" ? v : v.label;
    return `<option value="${esc(value)}">${esc(label)}</option>`;
  }).join("");
  select.value = current;
}

/* --- filtros: panel plegable, chips activos, "Limpiar" y localStorage ---- */
const FILTER_TABS = {
  coleccion: { form: "collection-filters", chips: "collection-filter-chips", count: "collection-filter-count", panel: "collection-filters-panel" },
  faltantes: { form: "missing-filters", chips: "missing-filter-chips", count: "missing-filter-count", panel: "missing-filters-panel" },
  ignoradas: { form: "ignored-filters", chips: "ignored-filter-chips", count: "ignored-filter-count", panel: "ignored-filters-panel" },
  listas: { form: "list-filters", chips: "list-filter-chips", count: "list-filter-count", panel: "list-filters-panel" },
};
const FILTER_LABELS = {
  q: "Buscar", set: "Set", rarity: "Rareza", finish: "Acabado", language: "Idioma",
  color: "Color", type: "Tipo", cmc_min: "Coste ≥", cmc_max: "Coste ≤",
  kind: "Tipo de carta", repeated: "Repetidas", variant: "Variante",
};
const FILTER_ORDER = [
  "q", "set", "rarity", "finish", "language", "color", "type",
  "cmc_min", "cmc_max", "kind", "repeated", "variant",
];
const FILTER_STORAGE = "ffmtg.filters.";

function filterForm(tab) { return document.getElementById(FILTER_TABS[tab].form); }

/* Categoria "Artes" / "Artes doradas": oculta y limpia los filtros que no aplican
   (acabado, idioma, color, tipo, coste, rareza y repetidas). */
const ART_KINDS = ["art", "art_gold"];
const ART_IGNORED_FILTERS = [
  "rarity", "finish", "language", "color", "type", "cmc_min", "cmc_max", "repeated",
];

function syncKindFields(tab) {
  const form = filterForm(tab);
  if (!form) return;
  const kindSel = form.querySelector('select[name="kind"]');
  const isArt = Boolean(kindSel && ART_KINDS.includes(kindSel.value));
  form.querySelectorAll("[name]").forEach((el) => {
    if (!ART_IGNORED_FILTERS.includes(el.name)) return;
    const wrap = el.closest(".range") || el.closest(".check-chip") || el;
    wrap.classList.toggle("hidden", isArt);
    if (!isArt) return;
    if (el.type === "checkbox") el.checked = false;
    else if (el.tagName === "SELECT") el.selectedIndex = 0;
    else el.value = "";
  });
}

function readFilters(tab) {
  const form = filterForm(tab);
  if (!form) return {};
  // Se guarda todo (incluido "sort"): el orden viaja en la peticion, pero no
  // cuenta como filtro activo ni sale en los chips (FILTER_ORDER no lo incluye).
  return formValues(form);
}

function activeFilterKeys(tab) {
  const filters = state.filterState[tab] || {};
  return FILTER_ORDER.filter((k) => filters[k] !== undefined && filters[k] !== "");
}

function filterLabel(tab, key, value) {
  if (key === "repeated") return "Repetidas";
  if (key === "finish") return value === "foil" ? "Foil" : "Nonfoil";
  if (key === "kind") {
    return {
      none: "Sin ninguna copia",
      card: "Solo cartas", token: "Solo tokens", emblem: "Solo emblemas",
      art: "Artes", art_gold: "Artes doradas",
    }[value] || value;
  }
  const form = filterForm(tab);
  const el = form ? form.querySelector(`[name="${key}"]`) : null;
  if (el && el.tagName === "SELECT" && el.selectedOptions && el.selectedOptions[0]) {
    return el.selectedOptions[0].textContent.trim();
  }
  const base = FILTER_LABELS[key] || key;
  return key === "q" ? `«${value}»` : `${base} ${value}`;
}

function updateFilterUI(tab) {
  const ids = FILTER_TABS[tab];
  const filters = state.filterState[tab] || {};
  const chips = document.getElementById(ids.chips);
  const active = activeFilterKeys(tab);
  if (chips) {
    chips.innerHTML = active.map((k) => {
      const label = filterLabel(tab, k, filters[k]);
      return `<button type="button" class="filter-chip" data-filter-remove="${k}" data-filter-tab="${tab}"
                title="Quitar ${esc(label)}" aria-label="Quitar filtro ${esc(label)}">${esc(label)}<span aria-hidden="true">×</span></button>`;
    }).join("");
  }
  const count = document.getElementById(ids.count);
  if (count) {
    count.textContent = String(active.length);
    count.classList.toggle("on", active.length > 0);
  }
  if (tab === "coleccion") updateExportLinks();
}

function persistFilters(tab) {
  try {
    localStorage.setItem(FILTER_STORAGE + tab, JSON.stringify(state.filterState[tab] || {}));
  } catch { /* sin localStorage */ }
}

function setFilterField(tab, key, value) {
  const form = filterForm(tab);
  if (!form) return;
  const el = form.querySelector(`[name="${key}"]`);
  if (!el) return;
  if (el.type === "checkbox") el.checked = Boolean(value);
  else el.value = value === undefined || value === null ? "" : String(value);
}

function restoreFilters(tab) {
  let data = null;
  try { data = JSON.parse(localStorage.getItem(FILTER_STORAGE + tab) || "null"); } catch { data = null; }
  if (!data || typeof data !== "object") return;
  Object.keys(data).forEach((key) => setFilterField(tab, key, data[key]));
}

function filtersChanged(tab) {
  syncKindFields(tab);
  state.filterState[tab] = readFilters(tab);
  persistFilters(tab);
  updateFilterUI(tab);
  if (tab === "coleccion") {
    state.collection.filters = state.filterState[tab];
    state.collection.page = 1;
    loadCollection();
  } else if (tab === "faltantes") {
    state.missing.filters = state.filterState[tab];
    state.missing.page = 1;
    loadMissing();
  } else if (tab === "ignoradas") {
    state.ignored.filters = state.filterState[tab];
    state.ignored.page = 1;
    loadIgnored();
  } else if (tab === "listas") {
    renderListItems();
  }
}

function clearFilters(tab) {
  const form = filterForm(tab);
  if (!form) return;
  form.querySelectorAll("input, select").forEach((el) => {
    if (el.type === "checkbox") el.checked = false;
    else if (el.tagName === "SELECT") el.selectedIndex = 0;
    else el.value = "";
  });
  const sort = form.querySelector('select[name="sort"]');
  if (sort) sort.value = "";
  filtersChanged(tab);
}

/* --- tarjetas por fila (global, localStorage) --------------------------- */
const GRID_COLS_KEY = "ffmtg.gridCols";
const GRID_COLS = ["", "1", "2", "3", "4", "5", "6"];
// El ajuste de columnas es cosa de movil/tablet: en escritorio la rejilla se
// coloca sola y el valor guardado se ignora (el selector ni se muestra).
const GRID_COLS_MQ = window.matchMedia("(max-width: 1024px)");
let gridColsValue = "";

function applyGridCols(value) {
  const clean = GRID_COLS.includes(String(value)) ? String(value) : "";
  gridColsValue = clean;
  document.body.classList.remove("cols-1", "cols-2", "cols-3", "cols-4", "cols-5", "cols-6");
  if (clean && GRID_COLS_MQ.matches) document.body.classList.add(`cols-${clean}`);
}

function syncGridColsSelects(value) {
  document.querySelectorAll(".grid-cols-select").forEach((sel) => { sel.value = value; });
}

function initGridCols() {
  let saved = "";
  try { saved = localStorage.getItem(GRID_COLS_KEY) || ""; } catch { saved = ""; }
  if (!GRID_COLS.includes(saved)) saved = "";
  applyGridCols(saved);
  syncGridColsSelects(saved);
  const onMqChange = () => applyGridCols(gridColsValue);
  if (GRID_COLS_MQ.addEventListener) GRID_COLS_MQ.addEventListener("change", onMqChange);
  else if (GRID_COLS_MQ.addListener) GRID_COLS_MQ.addListener(onMqChange);
  document.querySelectorAll(".grid-cols-select").forEach((sel) => {
    sel.addEventListener("change", () => {
      const value = GRID_COLS.includes(sel.value) ? sel.value : "";
      applyGridCols(value);
      syncGridColsSelects(value);
      try {
        if (value) localStorage.setItem(GRID_COLS_KEY, value);
        else localStorage.removeItem(GRID_COLS_KEY);
      } catch { /* sin almacenamiento */ }
    });
  });
}

/* --- tarjetas por pagina (global, localStorage) ------------------------- */
const PER_PAGE_KEY = "ffmtg.perPage";
const PER_PAGE_DEFAULT = 48;
const PER_PAGE_OPTIONS = [24, 48, 96, 192, 384];

function perPage() {
  let saved = null;
  try { saved = Number(localStorage.getItem(PER_PAGE_KEY)); } catch { saved = null; }
  return PER_PAGE_OPTIONS.includes(saved) ? saved : PER_PAGE_DEFAULT;
}

function initPerPage() {
  const value = perPage();
  document.querySelectorAll(".per-page-select").forEach((sel) => {
    sel.value = String(value);
    sel.addEventListener("change", () => {
      const clean = PER_PAGE_OPTIONS.includes(Number(sel.value))
        ? Number(sel.value) : PER_PAGE_DEFAULT;
      try { localStorage.setItem(PER_PAGE_KEY, String(clean)); } catch { /* sin almacenamiento */ }
      document.querySelectorAll(".per-page-select").forEach((other) => {
        other.value = String(clean);
      });
      state.collection.page = 1;
      state.missing.page = 1;
      state.ignored.page = 1;
      refreshCurrent();
    });
  });
}

/* --- menus desplegables reutilizables (.menu): Filtros y Opciones ------- */
function setMenuOpen(menu, open) {
  if (!menu) return;
  const btn = menu.querySelector("[data-menu-btn]");
  const panel = menu.querySelector(".menu-panel");
  menu.classList.toggle("open", Boolean(open));
  if (btn) btn.setAttribute("aria-expanded", String(Boolean(open)));
  if (panel) panel.hidden = !open;
  // Los menus de pestanas (Mas y el desplegable movil) se colocan fijos bajo
  // el boton para que no los recorte el contenedor.
  if (panel && (menu.classList.contains("tabs-more") || menu.classList.contains("tabs-picker"))) {
    if (open && btn) {
      const rect = btn.getBoundingClientRect();
      panel.style.top = `${Math.round(rect.bottom + 6)}px`;
      if (menu.classList.contains("tabs-picker")) {
        panel.style.left = "12px";
        panel.style.right = "12px";
      } else {
        panel.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
        panel.style.left = "";
      }
    } else {
      panel.style.top = "";
      panel.style.right = "";
      panel.style.left = "";
    }
  }
}

function closeAllMenus(except = null) {
  document.querySelectorAll(".menu.open").forEach((menu) => {
    if (menu !== except) setMenuOpen(menu, false);
  });
}

function toggleMenu(menu) {
  const open = !menu.classList.contains("open");
  closeAllMenus(menu);
  setMenuOpen(menu, open);
  return open;
}

function initMenus() {
  document.querySelectorAll(".menu").forEach((menu) => {
    setMenuOpen(menu, false);
    const btn = menu.querySelector("[data-menu-btn]");
    if (!btn || btn.dataset.menuBound === "1") return;
    btn.dataset.menuBound = "1";
    btn.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      toggleMenu(menu);
    });
  });
}

function setFilterPanelOpen(tab, open) {
  const panel = document.getElementById(FILTER_TABS[tab].panel);
  if (!panel) return;
  setMenuOpen(panel.closest(".menu"), Boolean(open));
}

function initFilterPanels() {
  // Los filtros arrancan SIEMPRE cerrados (escritorio y movil): el boton los despliega.
  Object.keys(FILTER_TABS).forEach((tab) => setFilterPanelOpen(tab, false));
}

/* Clic fuera cierra los menus; un boton/enlace dentro del panel tambien. */
document.addEventListener("click", (event) => {
  const openMenu = event.target.closest(".menu.open");
  if (!openMenu) { closeAllMenus(); return; }
  const action = event.target.closest(".menu-panel button, .menu-panel a");
  if (action) setMenuOpen(openMenu, false);
});

/* Escape cierra el menu abierto y devuelve el foco al boton. */
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const openMenu = document.querySelector(".menu.open");
  if (!openMenu) return;
  setMenuOpen(openMenu, false);
  const btn = openMenu.querySelector("[data-menu-btn]");
  if (btn) btn.focus();
});

async function loadFilters() {
  if (state.loaded.filters) return;
  const data = await api("/api/filters");
  const sets = data.sets.map((s) => ({ value: s.set_code, label: `${s.set_code} · ${s.name || ""}` }));
  const langs = data.languages.map((l) => ({ value: l, label: l }));
  const ownedLangs = (data.owned_languages || data.languages).map((l) => ({ value: l, label: l }));
  const rar = data.rarities.map((r) => ({ value: r, label: r }));
  const colors = (data.colors || []).map((c) => ({ value: c.value, label: c.label }));
  const types = (data.types || []).map((c) => ({ value: c.value, label: c.label }));
  const tabs = Object.keys(FILTER_TABS);
  tabs.forEach((tab) => {
    const form = filterForm(tab);
    if (!form) return;
    fillSelect(form.querySelector('select[name="set"]'), sets);
    fillSelect(form.querySelector('select[name="rarity"]'), rar);
    fillSelect(form.querySelector('select[name="language"]'), tab === "coleccion" ? ownedLangs : langs);
    fillSelect(form.querySelector('select[name="color"]'), colors);
    fillSelect(form.querySelector('select[name="type"]'), types);
  });
  tabs.forEach((tab) => {
    restoreFilters(tab);
    syncKindFields(tab);
    state.filterState[tab] = readFilters(tab);
    updateFilterUI(tab);
  });
  state.collection.filters = state.filterState.coleccion;
  state.missing.filters = state.filterState.faltantes;
  state.ignored.filters = state.filterState.ignoradas;
  state.loaded.filters = true;
}

function formValues(form) {
  const out = {};
  new FormData(form).forEach((value, key) => { if (value) out[key] = value; });
  return out;
}

async function loadCollection() {
  await loadFilters();
  const p = new URLSearchParams({ ...state.collection.filters, page: state.collection.page,
    per_page: perPage() });
  const data = await withSkeleton("collection-list", () => api(`/api/collection?${p}`));
  if (clampPage("collection", data)) return loadCollection();
  const isArt = ART_KINDS.includes(state.collection.filters.kind || "");
  document.getElementById("collection-count").textContent = isArt
    ? plural(data.total, "arte", "artes")
    : plural(data.total, "carta", "cartas");

  const activeKeys = activeFilterKeys("coleccion").filter((k) => k !== "kind");
  const clearBtn = '<button type="button" class="btn btn-sm" data-filter-clear="coleccion">Limpiar filtros</button>';
  document.getElementById("collection-list").innerHTML = data.items.map((it) => (
    it.kind === "art"
      ? artCompactCard(it, `<div class="card-actions">
          <button class="btn btn-sm btn-soft" data-artcard-toggle="${it.artcard_id}" data-owned="1"
                  title="Retirar de la colección" aria-label="Retirar de la colección">Retirar</button>
        </div>`, it.quantity)
      : compactCard(it, `
      <div class="card-actions">
        <button class="btn btn-sm btn-soft" data-group-action="remove" data-group-key="${esc(it.group_key)}"
                data-finish="" title="Retirar de la colección" aria-label="Retirar de la colección">Retirar</button>
      </div>
    `, "", "owned", it.quantity)
  )).join("") || (isArt
    ? (activeKeys.length
      ? emptyState("🔍", "Sin artes con estos filtros", "Prueba a quitar alguno.", clearBtn)
      : emptyState("🖼️", "No tienes artes en colección", "Añádelas desde Faltantes con la categoría «Artes»."))
    : emptyState("🔍", "Nada que mostrar con estos filtros", "Prueba a quitar algún filtro.", clearBtn));

  prefetchImages(data.items.map((it) => it.scryfall_id));

  renderPager("collection-pager", data, (page) => {
    state.collection.page = page; loadCollection();
  });
}

async function loadMissing() {
  await loadFilters();
  const p = new URLSearchParams({ ...state.missing.filters, page: state.missing.page,
    per_page: perPage() });
  if (state.missing.showIgnored) p.set("include_ignored", "1");
  const data = await withSkeleton("missing-list", () => api(`/api/missing?${p}`));
  if (clampPage("missing", data)) return loadMissing();
  const isArt = ART_KINDS.includes(state.missing.filters.kind || "");
  document.getElementById("missing-count").textContent = isArt
    ? plural(data.total, "arte", "artes")
    : plural(data.total, "falta", "faltan");
  updateMissingExportLink();

  const hasFilters = activeFilterKeys("faltantes").filter((k) => k !== "kind").length > 0;
  const clearBtn = '<button type="button" class="btn btn-sm" data-filter-clear="faltantes">Limpiar filtros</button>';
  document.getElementById("missing-list").innerHTML = data.items.map((it) => (
    it.kind === "art"
      ? artCompactCard(it, `<div class="card-actions">
          <button class="btn btn-sm btn-soft" data-artcard-ignore="${it.artcard_id}"
                  data-variant="${esc(it.variant)}" title="Descartar" aria-label="Descartar">Descartar</button>
        </div>`)
      : compactCard(it, `
      <div class="card-actions">
        <button class="btn btn-sm btn-soft" data-group-action="ignore" data-group-key="${esc(it.group_key)}"
                data-finish="" title="Descartar" aria-label="Descartar">Descartar</button>
      </div>
    `, "", "missing")
  )).join("") || (isArt
    ? (hasFilters
      ? emptyState("🔍", "Sin artes con estos filtros", "Prueba a quitar alguno.", clearBtn)
      : emptyState("🎨", "No falta ninguna arte", "Están todas las artes del catálogo"))
    : (hasFilters
      ? emptyState("🔍", "Sin faltantes con estos filtros", "Prueba a quitar alguno.", clearBtn)
      : emptyState("🏆", "¡No falta nada!", "Está todo el catálogo Final Fantasy que entra en la app")));

  prefetchImages(data.items.map((it) => it.scryfall_id));

  renderPager("missing-pager", data, (page) => {
    state.missing.page = page; loadMissing();
  });
}

function renderPager(id, data, go) {
  const totalPages = Math.max(1, Math.ceil(data.total / data.per_page));
  const page = Math.min(Math.max(1, Number(data.page) || 1), totalPages);
  const el = document.getElementById(id);
  if (!el) return;

  const button = (label, target, options = {}) => {
    const cls = `btn btn-sm pager-btn${options.active ? " active" : ""}`;
    const dis = options.disabled ? " disabled" : "";
    const title = options.title ? ` title="${esc(options.title)}"` : "";
    return `<button type="button" class="${cls}"${dis}${title} data-go="${target}">${label}</button>`;
  };

  const parts = [];
  parts.push(button("‹", page - 1, { disabled: page <= 1, title: "Página anterior" }));

  // Siempre la primera y la ultima, mas una ventana alrededor de la actual.
  const numbers = new Set([1, totalPages]);
  for (let i = page - 2; i <= page + 2; i++) {
    if (i >= 1 && i <= totalPages) numbers.add(i);
  }
  const sorted = [...numbers].sort((a, b) => a - b);
  let previous = 0;
  for (const n of sorted) {
    if (previous && n - previous > 1) {
      // Hueco: se puede saltar 10 paginas hacia atras o hacia delante.
      const forward = n > page;
      const target = forward
        ? Math.min(totalPages, previous + 10)
        : Math.max(1, n - 10);
      const hint = `Ir a la página ${target}`;
      parts.push(`<button type="button" class="pager-gap" data-go="${target}"
                        title="${esc(hint)}" aria-label="${esc(hint)}">…</button>`);
    }
    parts.push(button(String(n), n, { active: n === page }));
    previous = n;
  }

  parts.push(button("›", page + 1, { disabled: page >= totalPages, title: "Página siguiente" }));

  el.innerHTML = parts.join("")
    + `<span class="muted pager-info">Página ${page} de ${totalPages}</span>`;
  el.querySelectorAll("button[data-go]").forEach((b) =>
    b.addEventListener("click", () => go(Number(b.dataset.go)))
  );
}

/* Si los datos cambian (importar, resetear, cargar datos de prueba) la pagina
   en la que estabas puede dejar de existir y la lista sale vacia. Devuelve true
   si hay que recolocar la pagina y repetir la carga. */
function clampPage(section, data) {
  const perPage = Number(data.per_page) || 1;
  const totalPages = Math.max(1, Math.ceil(Number(data.total || 0) / perPage));
  if (Number(data.page) > totalPages) {
    state[section].page = totalPages;
    return true;
  }
  return false;
}

/* --------------------------------- listas ------------------------------- */
async function loadLists() {
  await loadFilters();
  const data = await api("/api/lists");
  state.lists = data.items;
  const chips = document.getElementById("lists-list");
  chips.innerHTML = data.items.map((l) => `
    <button type="button" class="chip ${state.selectedList === l.id ? "active" : ""}"
            data-list-open="${l.id}" title="${esc(l.description || l.name)}">
      ${esc(l.name)}<span class="count">${num(l.units)}</span>
    </button>
  `).join("") || emptyState("🗂️", "Todavía no tienes listas", "Crea una con el botón «Nueva lista».");

  document.querySelectorAll("[data-list-open]").forEach((b) =>
    b.addEventListener("click", () => openList(Number(b.dataset.listOpen)))
  );

  if (state.selectedList) openList(state.selectedList, true);
}

async function openList(listId, silent = false) {
  state.selectedList = listId;
  const data = await api(`/api/lists/${listId}/items`);
  state.selectedListName = data.list.name;
  state.listItems = data.items || [];
  document.getElementById("list-title").textContent = data.list.name;
  document.getElementById("list-export").href = `/api/lists/${listId}/export.csv`;
  document.getElementById("list-export").removeAttribute("aria-disabled");
  document.getElementById("list-delete").disabled = false;
  document.getElementById("list-import-detail-btn").disabled = false;
  const renameBtn = document.getElementById("list-rename-btn");
  if (renameBtn) renameBtn.disabled = false;

  state.listItemsById = Object.fromEntries(state.listItems.map((i) => [i.item_id, i]));
  renderListItems();

  if (!silent) loadLists();
}

/* Color por identidad (color_identity es JSON: ["U","W"], ["B"] o []). */
function matchesColor(raw, color) {
  let ids = [];
  try { ids = JSON.parse(raw || "[]"); } catch { ids = []; }
  if (!Array.isArray(ids)) ids = [];
  if (color === "colorless") return ids.length === 0;
  if (color === "multicolor") return ids.length > 1;
  return ids.includes(String(color).toUpperCase());
}

function matchesListFilters(item, filters) {
  const q = (filters.q || "").trim().toLowerCase();
  if (q && !(item.name || "").toLowerCase().includes(q)) return false;
  if (filters.set && (item.set_code || "").toLowerCase() !== filters.set.toLowerCase()) return false;
  if (filters.rarity && (item.rarity || "") !== filters.rarity) return false;
  if (filters.finish && (item.finish || "") !== filters.finish) return false;
  if (filters.language && (item.language || "") !== filters.language) return false;
  if (filters.type && !(item.type_line || "").toUpperCase().includes(String(filters.type).toUpperCase())) return false;
  if (filters.color && !matchesColor(item.color_identity, filters.color)) return false;
  return true;
}

/* Pinta los elementos de la lista aplicando los filtros de la pestana Listas
   (en cliente: la lista ya esta cargada entera). */
function renderListItems() {
  const container = document.getElementById("list-items");
  if (!container) return;
  const items = state.listItems || [];
  const filters = state.filterState.listas || {};
  const hasFilters = activeFilterKeys("listas").length > 0;
  const filtered = items.filter((it) => matchesListFilters(it, filters));
  const count = document.getElementById("list-count");
  if (count) {
    if (!items.length) count.textContent = "";
    else if (hasFilters) count.textContent = `${num(filtered.length)} de ${num(items.length)}`;
    else count.textContent = plural(items.length, "carta", "cartas");
  }
  if (!items.length) {
    container.innerHTML = emptyState("➕", "Esta lista está vacía", "Añade cartas desde la ficha de cualquier carta.");
    return;
  }
  if (!filtered.length) {
    container.innerHTML = emptyState("🔍", "Sin resultados en esta lista", "Prueba a quitar algún filtro.",
      '<button type="button" class="btn btn-sm" data-filter-clear="listas">Limpiar filtros</button>');
    return;
  }
  container.innerHTML = filtered.map((it) => {
    const finishes = [{ finish: it.finish, owned: it.quantity, ignored: false }];
    return compactCard(
      { ...it, finishes },
      "",
      `data-list-item-id="${it.item_id}"`,
      "owned",
      it.quantity
    );
  }).join("");
}

async function refreshAfterListOp(listId) {
  await openList(listId, true);
  loadLists();
  loadSummary();
  loadMissing();
}

async function loadIgnored() {
  await loadFilters();
  const filters = state.filterState.ignoradas || state.ignored.filters || {};
  const page = state.ignored.page || 1;
  const p = new URLSearchParams({ ...filters, page, per_page: perPage() });
  const data = await withSkeleton("ignored-list", () => api(`/api/missing/ignored?${p}`));
  if (clampPage("ignored", data)) return loadIgnored();
  document.getElementById("ignored-count").textContent =
    plural(data.total, "descartada", "descartadas");

  document.getElementById("ignored-list").innerHTML = data.items.map((it) => {
    const restoreBtn = `
      <div class="card-actions">
        <button class="btn btn-sm btn-soft" data-ignored-restore="${esc(it.group_key)}"
                title="Restaurar en faltantes" aria-label="Restaurar en faltantes">Restaurar</button>
      </div>`;
    if (it.kind === "art") {
      return artCompactCard(it, restoreBtn);
    }
    const finishes = (it.finishes || []).map((f) => ({ finish: f, owned: 0, ignored: true }));
    return compactCard({ ...it, finishes }, restoreBtn, "", "ignored");
  }).join("") || emptyState("📦", "No has descartado ninguna carta",
    "Cuando pulses «Descartar» en una carta, aparecerá aquí.");

  prefetchImages(data.items.map((it) => it.scryfall_id));

  renderPager("ignored-pager", data, (pageNumber) => {
    state.ignored.page = pageNumber;
    loadIgnored();
  });
}

/* --------------------------------- alertas ------------------------------ */
function alertStateLabel(status) {
  if (status === "triggered") return "¡Saltada!";
  if (status === "ack") return "Vista";
  return "Esperando";
}

function alarmPrice(value) {
  return value === null || value === undefined
    ? '<span class="price nd">N/D</span>'
    : `<span class="price">${Number(value).toFixed(2)} €</span>`;
}

function alertRow(a) {
  const cls = a.status === "triggered" ? "alert-triggered" : a.status === "ack" ? "alert-ack" : "alert-waiting";
  const thumb = a.scryfall_id
    ? `<img class="alert-thumb" loading="lazy" decoding="async" src="${imgUrl(a.scryfall_id, "small")}" alt=""
            onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'alert-thumb thumb-ph',textContent:'sin imagen'}))">`
    : '<div class="alert-thumb thumb-ph">sin imagen</div>';
  return `
    <div class="alert-row ${cls}" data-group-key="${esc(a.group_key)}" tabindex="0" role="button"
         aria-label="${esc(a.name || "")} · ${esc(formatCollectorNumber(a.collector_number))} · ${a.finish}">
      ${thumb}
      <div class="alert-main">
        <div class="alert-name">${esc(a.name || "(sin nombre)")}</div>
        <div class="alert-meta">${esc(String(a.set_code || "").toUpperCase())} #${esc(formatCollectorNumber(a.collector_number))}
          · ${a.finish === "foil" ? "Foil" : "Nonfoil"}</div>
        <div class="alert-prices">
          <span class="muted">Actual</span> ${alarmPrice(a.current_price)}
          <span class="muted">· Objetivo</span> <strong>${Number(a.max_price).toFixed(2)} €</strong>
        </div>
      </div>
      <div class="alert-side">
        <span class="tag ${cls}">${alertStateLabel(a.status)}</span>
        <div class="alert-actions">
          ${a.status === "triggered" ? `<button type="button" class="btn btn-sm btn-ok" data-alert-ack="${a.id}">Marcar vista</button>` : ""}
          <button type="button" class="btn btn-sm btn-danger" data-alert-delete="${a.id}">Quitar</button>
        </div>
      </div>
    </div>`;
}

async function loadAlerts() {
  const list = document.getElementById("alerts-list");
  const data = await withSkeleton("alerts-list", () => api("/api/alerts"), "rows");
  state.alerts = data.items || [];
  const summary = data.summary || { total: data.total || 0, triggered: 0, active: 0 };
  updateAlertsBadge(summary.triggered || 0);
  document.getElementById("alerts-count").textContent =
    `${plural(summary.total, "alerta", "alertas")} · ${plural(summary.triggered, "saltada", "saltadas")} · ${num(summary.active)} vigilando`;
  list.innerHTML = state.alerts.map(alertRow).join("") || emptyState(
    "🔔", "No tienes alertas de precio",
    "Abre cualquier carta, elige un acabado y escribe el precio objetivo en «Avisarme si baja de».");
}

/* ------------------------------- artes ---------------------------------- */
async function toggleArtcard(id, owned) {
  try {
    const res = await api(`/api/artcards/${id}/owned`, {
      method: "POST",
      body: JSON.stringify({ owned }),
    });
    toastWithUndo(owned ? "Arte añadida a colección" : "Arte retirada de la colección", res);
    const dialog = document.getElementById("card-modal");
    if (dialog && dialog.open && state.openArtcardId === Number(id)) {
      const data = await api(`/api/artcards/${id}`);
      renderArtcard(data);
    }
    refreshCurrent();
  } catch (err) { fail(err); }
}

async function openArtcard(id, trigger) {
  const dialog = document.getElementById("card-modal");
  if (!dialog || !id) return;
  const art = document.getElementById("card-modal-art");
  const info = document.getElementById("card-modal-info");
  lastFocused = trigger || document.activeElement;
  state.openArtcardId = Number(id);
  art.innerHTML = '<div class="modal-loading">Cargando arte…</div>';
  info.innerHTML = "";
  if (!dialog.open) dialog.showModal();
  document.getElementById("card-modal-close").focus();
  try {
    const data = await api(`/api/artcards/${id}`);
    renderArtcard(data);
  } catch (err) {
    art.innerHTML = `<div class="modal-error">No se pudo cargar el arte.<br>
      <span class="muted">${esc(err.message)}</span></div>`;
  }
}

function renderArtcard(a) {
  const art = document.getElementById("card-modal-art");
  const info = document.getElementById("card-modal-info");
  const sinFirma = a.image_source === "art_crop";
  const cropClass = a.image_crop_bottom ? " art-crop-bottom" : "";
  art.innerHTML = `
    <figure class="modal-face">
      <img class="modal-img art-modal-img${cropClass}" alt="${esc(a.name || "art card")}"
           src="/api/artcards/${a.id}/image?size=large&v=${esc(a.image_version || "")}"
           data-fallback="/api/artcards/${a.id}/image?size=normal&v=${esc(a.image_version || "")}">
    </figure>`;

  info.innerHTML = `
    <h2 class="modal-title" id="card-modal-title">${esc(a.name || "Art card")}</h2>
    <div class="modal-sub">${esc(a.set_code || "")} · #${esc(formatCollectorNumber(a.collector_number))}</div>
    <div class="modal-tags">
      ${artVariantPill(a.variant)}
      <span class="tag ${a.owned ? "token" : "nd"}">${a.owned ? "en la colección" : "falta"}</span>
    </div>
    <div class="modal-kv">
      <span class="k">Precio estimado</span>
      <span class="v">${a.price_eur === null || a.price_eur === undefined ? '<span class="price nd">N/D</span>' : `<span class="price">${Number(a.price_eur).toFixed(2)} €</span>`}</span>
    </div>
    <div class="modal-actions">
      <button class="btn ${a.owned ? "" : "btn-primary"}" id="artcard-modal-toggle">
        ${a.owned ? "Retirar de la colección" : "Añadir a la colección"}
      </button>
    </div>
    ${sinFirma ? `<p class="muted art-note">Imagen sin firma: arte de la carta original (Scryfall solo tiene la versión firmada de la art card).</p>` : ""}
    <p class="muted">Las artes son una categoría aparte: no cuentan como cartas jugables ni afectan a los faltantes de cartas</p>
  `;

  document.getElementById("artcard-modal-toggle").addEventListener("click", async () => {
    await toggleArtcard(a.id, !a.owned);
  });
}

/* -------------------------------- avanzado ------------------------------ */
async function loadAdvanced() {
  loadCoverage();
  loadCatalogCandidates();
  loadCuration();
  loadInclusion();
  loadSync();
  loadActivity();
  loadBackupSettings();
  loadPwaSettings();
  loadArtcardCandidates();
  loadImagesCache();
}

/* ---------------------- imagenes offline (cache) ------------------------ */
function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (value < 1024 * 1024) return `${Math.round(value / 1024)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function renderImagesCache(info) {
  const box = document.getElementById("images-cache-summary");
  if (!box) return;
  const files = Number((info && info.files) || 0);
  const bytes = Number((info && info.bytes) || 0);
  box.innerHTML = `
    <span class="k">En el proyecto</span>
    <span class="v">${num(files)} imágenes · ${formatBytes(bytes)}</span>`;
}

let imagesDownloadTimer = null;

function renderImagesDownloadStatus(state) {
  const label = document.getElementById("images-download-status");
  const btn = document.getElementById("images-download-all");
  if (!label) return;
  if (!state || !state.running) {
    if (btn) btn.disabled = false;
    if (state && state.total) {
      label.textContent = state.failed
        ? `Listo: ${num(state.done - state.failed)} de ${num(state.total)} (${num(state.failed)} fallos)`
        : `Listo: ${num(state.total)} imágenes guardadas`;
    }
    if (imagesDownloadTimer) {
      clearInterval(imagesDownloadTimer);
      imagesDownloadTimer = null;
    }
    return;
  }
  if (btn) btn.disabled = true;
  const pct = state.total ? Math.round((state.done / state.total) * 100) : 0;
  label.textContent = `Descargando ${num(state.done)} de ${num(state.total)} (${pct} %)…`;
}

async function pollImagesDownload() {
  try {
    const state = await api("/api/images/download-all");
    renderImagesDownloadStatus(state);
    if (!state.running) {
      loadImagesCache();
      loadSummary();
    }
  } catch (err) {
    renderImagesDownloadStatus(null);
  }
}

async function loadImagesCache() {
  try {
    const data = await api("/api/summary");
    renderImagesCache(data.images_cache);
  } catch { /* sin resumen */ }
  pollImagesDownload();
}

/* "Cargar todas" solo se muestra si quedan artes candidatas; con numero. */
async function loadArtcardCandidates() {
  const btn = document.getElementById("artcard-populate");
  if (!btn) return;
  try {
    const data = await api("/api/artcards/candidates");
    const n = Number(data.total || 0);
    btn.classList.toggle("hidden", n <= 0);
    btn.textContent = n > 0 ? `Cargar todas (${num(n)})` : "Cargar todas";
  } catch {
    btn.classList.add("hidden");
  }
}

async function loadCoverage() {
  const cov = await api("/api/coverage");
  const banner = document.getElementById("coverage-banner");
  if (cov.reliable) {
    banner.className = "banner banner-info";
    banner.innerHTML = "Catálogo fiable: sincronizado, sin candidatas pendientes y sin diferencias.";
  } else {
    banner.className = "banner banner-warn";
    banner.innerHTML = "Catálogo no fiable:" +
      `<ul style="margin:8px 0 0 18px">${cov.unreliable_reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`;
  }
  const t = cov.totals, c = cov.collection;
  document.getElementById("coverage-summary").innerHTML = `
    <div class="k">Impresiones</div><div class="v">${num(t.printings)}</div>
    <div class="k">Variantes</div><div class="v">${num(t.variants)}</div>
    <div class="k">Art cards</div><div class="v">${num(t.art_cards)}</div>
    <div class="k">Tokens / emblemas</div><div class="v">${num(t.tokens)} / ${num(t.emblems)}</div>
    <div class="k">Sets sincronizados</div><div class="v">${cov.synced_sets.length} / ${cov.included_sets.length}</div>
    <div class="k">Candidatas pendientes</div><div class="v">${num(cov.candidates_pending)}</div>
    <div class="k">IDs del CSV resueltos</div><div class="v">${num(c.resolved)} / ${num(c.total_ids)}</div>
    <div class="k">Auditoría all_cards</div><div class="v">${
      cov.audit && cov.audit.present
        ? `${num(cov.audit.expected)} esperadas · ${num(cov.audit.pending_ids)} pendientes`
        : "no ejecutada"
    }</div>
    <div class="k">Variantes pendientes (auditoría)</div><div class="v">${num((cov.audit && cov.audit.pending_variants) || 0)}</div>
    <div class="k">Generado</div><div class="v">${dateText(cov.generated_at)}</div>
  `;
}

async function loadCatalogCandidates() {
  const status = document.getElementById("candidate-status").value;
  const data = await api(`/api/candidates?status=${encodeURIComponent(status)}&limit=300`);
  document.getElementById("candidate-list").innerHTML = data.items.map((c) => `
    <div class="row" data-id="${c.id}">
      <div class="row-main">
        <strong>${esc(c.name || "(sin nombre)")}</strong>
        <span class="tag">${esc(c.set_code)} ${esc(formatCollectorNumber(c.collector_number))}</span>
        <span class="tag">${esc(c.status)}</span>
        ${c.flavor_name ? `<span class="tag foil">${esc(c.flavor_name)}</span>` : ""}
        <div class="meta">${esc(c.reason || "")}</div>
        <div class="meta">Fuente: ${esc(c.source || "")}</div>
      </div>
      <div class="row-actions">
        <button class="btn btn-sm" data-card-id="${esc(c.scryfall_id)}">Ver arte</button>
        <button class="btn btn-sm btn-ok" data-action="promote">Promover</button>
        <button class="btn btn-sm btn-danger" data-action="dismiss">Descartar</button>
      </div>
    </div>
  `).join("") || '<p class="muted">Sin candidatas en este estado.</p>';

  document.querySelectorAll("#candidate-list .row").forEach((row) => {
    row.querySelectorAll("[data-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await api(`/api/candidates/${row.dataset.id}/${btn.dataset.action}`, { method: "POST", body: "{}" });
          await loadCatalogCandidates();
          await loadCoverage();
        } catch (err) { fail(err); } finally { btn.disabled = false; }
      });
    });
  });
}

async function loadCuration() {
  const decision = document.getElementById("curation-decision").value;
  const data = await api(`/api/curation?limit=300${decision ? `&decision=${decision}` : ""}`);
  const totals = data.totals || {};
  document.getElementById("curation-summary").innerHTML = `
    <div class="k">Incluidas con evidencia</div><div class="v">${num(totals.included || 0)}</div>
    <div class="k">Descartadas con motivo</div><div class="v">${num(totals.dismissed || 0)}</div>
    <div class="k">Pendientes de revisar</div><div class="v">${num(totals.pending || 0)}</div>
  `;
  document.getElementById("curation-list").innerHTML = data.items.map((row) => `
    <div class="row">
      <div class="row-main">
        <strong>${esc(row.name || "(sin nombre)")}</strong>
        <span class="tag">${esc(row.set_code)} ${esc(formatCollectorNumber(row.collector_number))}</span>
        <span class="tag ${row.decision === "included" ? "token" : row.decision === "pending" ? "foil" : ""}">${esc(row.decision)}</span>
        ${row.rule_id ? `<span class="tag">${esc(row.rule_id)}</span>` : ""}
        <div class="meta">${esc(row.evidence || "")}</div>
        <div class="meta">Fuente: ${esc(row.source || "")}</div>
      </div>
      <div class="row-actions">
        <button class="btn btn-sm" data-card-id="${esc(row.scryfall_id)}">Ver arte</button>
      </div>
    </div>
  `).join("") || '<p class="muted">Sin decisiones registradas.</p>';
}

async function loadInclusion() {
  const scope = document.getElementById("inclusion-scope").value;
  const data = await api(`/api/inclusion${scope ? `?scope=${scope}` : ""}`);
  document.getElementById("inclusion-list").innerHTML = data.items.map((row) => `
    <div class="row" data-id="${row.id}" data-scope="${esc(row.scope)}"
         data-key="${esc(row.set_code || row.scryfall_id)}">
      <div class="row-main">
        <strong>${esc(row.set_code || row.scryfall_id)}</strong>
        <span class="tag">${esc(row.scope)}</span>
        <span class="tag ${row.status === "included" ? "token" : row.status === "pending" ? "foil" : ""}">${esc(row.status)}</span>
        ${row.auto ? '<span class="tag">auto</span>' : '<span class="tag">manual</span>'}
        <div class="meta">${esc(row.reason || "")}</div>
        <div class="meta">Fuente: ${esc(row.source || "")} · ${dateText(row.decided_at)}</div>
      </div>
      <div class="row-actions">
        ${row.scope === "card" ? `<button class="btn btn-sm" data-card-id="${esc(row.scryfall_id)}">Ver arte</button>` : ""}
        <select data-status>
          <option value="included" ${row.status === "included" ? "selected" : ""}>incluido</option>
          <option value="pending" ${row.status === "pending" ? "selected" : ""}>pendiente</option>
          <option value="excluded" ${row.status === "excluded" ? "selected" : ""}>excluido</option>
        </select>
      </div>
    </div>
  `).join("") || '<p class="muted">Sin reglas de inclusión.</p>';

  document.querySelectorAll("#inclusion-list .row").forEach((row) => {
    const select = row.querySelector("[data-status]");
    select.addEventListener("change", async () => {
      const payload = { scope: row.dataset.scope, status: select.value };
      if (payload.scope === "set") payload.set_code = row.dataset.key;
      else payload.scryfall_id = row.dataset.key;
      try {
        await api("/api/inclusion", { method: "POST", body: JSON.stringify(payload) });
        await loadInclusion();
      } catch (err) { fail(err); }
    });
  });
}

/* ---------------------------------- sync -------------------------------- */
async function loadSync() {
  const [status, log] = await Promise.all([api("/api/sync/status"), api("/api/sync/log?limit=15")]);
  document.getElementById("sync-state").innerHTML = `
    <div class="k">Estado</div><div class="v">${status.running ? "en marcha" : "parado"}</div>
    <div class="k">Tipo</div><div class="v">${esc(status.kind || "—")}</div>
    <div class="k">Mensaje</div><div class="v">${esc(status.message || "—")}</div>
  `;
  document.querySelector("#sync-log tbody").innerHTML = log.items.map((row) => `
    <tr><td>${esc(row.kind)}</td><td>${esc(row.status)}</td>
        <td>${dateText(row.started_at)}</td><td>${dateText(row.finished_at)}</td>
        <td>${esc(row.message || "")}</td></tr>
  `).join("") || `<tr><td colspan="5" class="muted">Sin registros</td></tr>`;

  loadBackups().catch(() => {});

  if (status.running && !state.pollTimer) {
    state.pollTimer = setInterval(async () => {
      const s = await api("/api/sync/status");
      if (!s.running) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        loadSync();
        loadSummary();
        state.loaded.filters = false;
      }
    }, 1500);
  }
}

async function loadBackups() {
  const data = await api("/api/backups");
  document.querySelector("#backup-list tbody").innerHTML = data.items.map((b) => `
    <tr><td>${esc(b.name)}</td><td class="num">${(b.bytes / 1024 / 1024).toFixed(2)} MB</td>
        <td>${dateText(b.modified_at)}</td></tr>
  `).join("") || `<tr><td colspan="3" class="muted">Sin copias todavía</td></tr>`;
  const input = document.getElementById("backup-extra-dir");
  const status = document.getElementById("backup-extra-status");
  if (input && !input.value) input.value = data.extra_dir || "";
  if (status && data.last_extra && data.last_extra.error) status.textContent = data.last_extra.error;
}

async function startSync(kind) {
  const body = {};
  if (kind === "catalog") {
    const sets = document.getElementById("sync-sets").value.trim();
    const limit = document.getElementById("sync-limit").value.trim();
    if (sets) body.sets = sets;
    if (limit) body.limit_per_set = Number(limit);
    body.include_groups = document.getElementById("sync-groups").checked;
    body.include_watched = document.getElementById("sync-watched").checked;
  }
  try {
    await api(`/api/sync/${kind}`, { method: "POST", body: JSON.stringify(body) });
    loadSync();
  } catch (err) { fail(err); }
}

/* ------------------------------ ficha de carta -------------------------- */
let lastFocused = null;

function imgTag(sid, face, alt) {
  const suffix = face === "back" ? "&face=back" : "";
  const large = `/api/image/${encodeURIComponent(sid)}?size=large${suffix}`;
  const normal = `/api/image/${encodeURIComponent(sid)}?size=normal${suffix}`;
  return `<img class="modal-img" alt="${esc(alt)}" src="${large}" data-fallback="${normal}">`;
}

function placeholder(text) {
  const div = document.createElement("div");
  div.className = "modal-error";
  div.textContent = text;
  return div;
}

async function openCard(sid, trigger) {
  const dialog = document.getElementById("card-modal");
  if (!dialog || !sid) return;
  const art = document.getElementById("card-modal-art");
  const info = document.getElementById("card-modal-info");
  lastFocused = trigger || document.activeElement;
  art.innerHTML = '<div class="modal-loading">Cargando ficha…</div>';
  info.innerHTML = "";
  if (!dialog.open) dialog.showModal();
  document.getElementById("card-modal-close").focus();
  try {
    const data = await api(`/api/card/${encodeURIComponent(sid)}`);
    state.currentCard = data;
    renderCard(data);
  } catch (err) {
    art.innerHTML = `<div class="modal-error">No se pudo cargar la ficha.<br>
      <span class="muted">${esc(err.message)}</span></div>`;
  }
}

function renderCard(d) {
  const art = document.getElementById("card-modal-art");
  const info = document.getElementById("card-modal-info");
  const faces = (d.faces && d.faces.length) ? d.faces : [{ index: 0, name: d.name }];

  art.innerHTML = faces.map((f) => `
    <figure class="modal-face">
      ${imgTag(d.scryfall_id, f.index === 1 ? "back" : null, f.name || d.name)}
      ${faces.length > 1 ? `<figcaption>${esc(f.name || "")}</figcaption>` : ""}
    </figure>
  `).join("");

  const variants = d.variants || [];
  const options = variants.map((v) => `
    <option value="${v.variant_id}" data-owned="${v.owned}">
      ${esc(v.finish)} · ${esc(v.language)} · ${v.price_nd ? "N/D" : Number(v.price_eur).toFixed(2) + " €"} · tengo ${v.owned}
    </option>`).join("");

  const rows = variants.map((v) => `
    <tr>
      <td>${esc(v.finish)}</td><td>${esc(v.language)}</td>
      <td class="num">${v.price_nd ? "N/D" : Number(v.price_eur).toFixed(2) + " €"}</td>
      <td class="num">${num(v.owned || 0)}</td>
    </tr>`).join("");

  info.innerHTML = `
    <h2 class="modal-title" id="card-modal-title">${esc(d.printed_name || d.name)}</h2>
    <div class="modal-sub">${esc(d.set_name || d.set_code)} · #${esc(formatCollectorNumber(d.collector_number) || "?")} · ${esc(d.lang || "")}</div>
    <div class="modal-tags">
      ${d.rarity ? `<span class="tag">${esc(d.rarity)}</span>` : ""}
      ${(d.finishes || []).map((f) => `<span class="tag ${f === "foil" ? "foil" : f === "etched" ? "etched" : ""}">${esc(f)}</span>`).join("")}
      ${d.is_token ? '<span class="tag token">token</span>' : ""}
      ${d.is_emblem ? '<span class="tag token">emblema</span>' : ""}
      ${d.is_art_series ? '<span class="tag">art card</span>' : ""}
    </div>
    <div class="modal-kv">
      <div class="k">Tipo</div><div class="v">${esc(d.type_line || "—")}</div>
      <div class="k">En la colección</div><div class="v">${num(d.owned_units || 0)}</div>
      <div class="k">Precio estimado</div><div class="v">${d.price_nd ? "N/D" : Number(d.value_eur || 0).toFixed(2) + " €"}</div>
    </div>
    <div class="modal-actions">
      <label class="field">Variante
        <select id="modal-variant">${options}</select>
      </label>
      <label class="field">Cantidad
        <input type="number" id="modal-qty" min="1" value="1">
      </label>
      <div class="toolbar">
        <button class="btn btn-primary" id="modal-add">Añadir a colección</button>
        <button class="btn" id="modal-remove">Retirar de la colección</button>
        <button class="btn" id="modal-ignore">Descartar</button>
        <button class="btn" id="modal-restore">Restaurar en faltantes</button>
      </div>
      <div class="toolbar">
        <select id="modal-list"><option value="">Añadir a lista…</option></select>
        <button class="btn" id="modal-list-add">Añadir a lista</button>
      </div>
    </div>
    ${rows ? `<table class="modal-variants"><thead><tr>
        <th>Acabado</th><th>Idioma</th><th class="num">Precio</th><th class="num">Tengo</th>
      </tr></thead><tbody>${rows}</tbody></table>` : ""}
    ${d.scryfall_uri ? `<a class="modal-link" href="${esc(d.scryfall_uri)}" target="_blank" rel="noopener">Ver en Scryfall ↗</a>` : ""}
  `;

  bindModalActions(d);
}

async function bindModalActions(d) {
  const variantSelect = document.getElementById("modal-variant");
  const qty = document.getElementById("modal-qty");
  const listSelect = document.getElementById("modal-list");

  try {
    const listsData = await api("/api/lists");
    state.lists = listsData.items;
    listSelect.innerHTML = '<option value="">Añadir a lista…</option>' +
      listsData.items.map((l) => `<option value="${l.id}">${esc(l.name)}</option>`).join("");
  } catch { /* sin listas */ }

  const variantId = () => Number(variantSelect.value);

  document.getElementById("modal-add").addEventListener("click", async () => {
    try {
      const res = await api("/api/collection/add", {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), quantity: Number(qty.value) || 1 }),
      });
      toastWithUndo("Añadida a la colección", res);
      await openCard(d.scryfall_id);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("modal-remove").addEventListener("click", async () => {
    if (!(await askConfirm("¿Quitar esta variante de la colección?", { okText: "Quitar" }))) return;
    try {
      const res = await api("/api/collection/remove", {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), quantity: Number(qty.value) || 1 }),
      });
      toastWithUndo("Retirada de la colección", res);
      await openCard(d.scryfall_id);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("modal-ignore").addEventListener("click", async () => {
    try {
      const res = await api("/api/missing/ignore", {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), reason: "descartada" }),
      });
      toastWithUndo("Ya no aparecerá en faltantes", res);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("modal-restore").addEventListener("click", async () => {
    try {
      const res = await api("/api/missing/restore", {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId() }),
      });
      toastWithUndo("Vuelve a aparecer en faltantes", res);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("modal-list-add").addEventListener("click", async () => {
    if (!listSelect.value) { toast("Elige una lista", "error"); return; }
    try {
      const res = await api(`/api/lists/${listSelect.value}/items`, {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), quantity: Number(qty.value) || 1 }),
      });
      toastWithUndo("Añadida a la lista", res);
      loadLists();
    } catch (err) { fail(err); }
  });
}

/* ------------------------------ ficha de grupo -------------------------- */
async function openGroup(gk, trigger, options = {}) {
  const dialog = document.getElementById("card-modal");
  if (!dialog || !gk) return;
  const art = document.getElementById("card-modal-art");
  const info = document.getElementById("card-modal-info");
  lastFocused = trigger || document.activeElement;
  state.groupList = options.listItemId
    ? { listItemId: Number(options.listItemId), listId: state.selectedList }
    : null;
  const listItem = state.groupList && state.listItemsById
    ? state.listItemsById[state.groupList.listItemId]
    : null;
  state.groupMaxQty = listItem ? Number(listItem.quantity) : 99;
  art.innerHTML = '<div class="modal-loading">Cargando ficha…</div>';
  info.innerHTML = "";
  if (!dialog.open) dialog.showModal();
  document.getElementById("card-modal-close").focus();
  try {
    const data = await api(`/api/group/${encodeURIComponent(gk)}`);
    state.currentGroup = data;
    renderGroup(data);
  } catch (err) {
    art.innerHTML = `<div class="modal-error">No se pudo cargar la ficha.<br>
      <span class="muted">${esc(err.message)}</span></div>`;
  }
}

function renderGroup(g) {
  const art = document.getElementById("card-modal-art");
  const info = document.getElementById("card-modal-info");
  art.innerHTML = `<figure class="modal-face">${imgTag(g.scryfall_id, null, g.name)}</figure>`;

  const finishes = g.finishes || [];
  const finishOptions = finishes
    .map((f) => `<option value="${esc(f.finish)}">${esc(f.finish)}</option>`)
    .join("");

  const rows = (g.variants || []).map((v) => `
    <tr>
      <td>${esc(v.finish)}</td><td>${esc(v.language)}</td>
      <td class="num">${v.price_eur === null ? "N/D" : Number(v.price_eur).toFixed(2) + " €"}</td>
      <td class="num">${num(v.owned)}</td>
    </tr>`).join("");

  const alertsByFinish = {};
  (g.alerts || []).forEach((a) => { alertsByFinish[a.finish] = a; });
  const alertRows = finishes.map((f) => {
    const existing = alertsByFinish[f.finish];
    const price = f.price === null || f.price === undefined ? "N/D" : Number(f.price).toFixed(2) + " €";
    const stateCls = existing
      ? (existing.status === "triggered" ? "alert-triggered" : existing.status === "ack" ? "alert-ack" : "alert-waiting")
      : "";
    return `
      <div class="alert-edit" data-alert-finish="${esc(f.finish)}">
        <div class="alert-edit-head">
          <span class="tag ${f.finish === "foil" ? "foil" : ""}">${f.finish === "foil" ? "Foil" : "Nonfoil"}</span>
          <span class="muted">precio actual: ${price}</span>
          ${existing ? `<span class="tag ${stateCls}">${alertStateLabel(existing.status)}</span>` : ""}
        </div>
        <div class="alert-edit-row">
          <input type="number" min="0" step="0.01" inputmode="decimal"
                 id="alert-price-${esc(f.finish)}" data-alert-input="${esc(f.finish)}"
                 placeholder="Avisarme si baja de X €" aria-label="Avisarme si baja de, en euros, para ${esc(f.finish)}"
                 value="${existing ? existing.max_price : ""}">
          <button type="button" class="btn btn-sm btn-primary" data-alert-save="${esc(f.finish)}">Guardar</button>
          ${existing ? `<button type="button" class="btn btn-sm btn-danger" data-alert-remove="${esc(f.finish)}" data-alert-id="${existing.id}">Quitar alerta</button>` : ""}
        </div>
      </div>`;
  }).join("");

  const maxQty = state.groupMaxQty || 99;
  const listActions = state.groupList ? `
      <div class="toolbar">
        <button class="btn btn-primary" id="group-add-keep">Añadir a colección y mantener en lista</button>
        <button class="btn" id="group-move-out">Mover a colección y quitar de lista</button>
      </div>
      <div class="toolbar">
        <select id="group-move-list"><option value="">Mover a otra lista…</option></select>
        <button class="btn" id="group-move-list-btn">Mover</button>
        <button class="btn btn-danger" id="group-remove-from-list">Quitar de la lista</button>
      </div>
      <label class="field">Nota
        <input type="text" id="group-note" maxlength="200" placeholder="Nota de la lista">
      </label>` : "";

  const unitPrice = (g.price_eur === null || g.price_eur === undefined) ? null : Number(g.price_eur);
  const deltaHtml = (g.delta_pct === null || g.delta_pct === undefined) ? "" : (() => {
    const up = g.delta_abs >= 0;
    const arrow = up ? "▲" : "▼";
    const sign = up ? "+" : "";
    return `<span class="modal-delta ${up ? "up" : "down"}">${arrow} ${sign}${Number(g.delta_abs).toFixed(2)} € (${sign}${Number(g.delta_pct).toFixed(1)} %)</span>`;
  })();
  const priceLine = `
    <div class="modal-price-line">
      <span class="muted">Precio actual</span>
      <strong>${unitPrice === null ? "N/D" : unitPrice.toFixed(2) + " €"}</strong>
      ${deltaHtml ? `<span class="muted">· desde que la añadiste</span> ${deltaHtml}` : ""}
    </div>`;

  info.innerHTML = `
    <h2 class="modal-title" id="card-modal-title">${esc(g.name)}</h2>
    <div class="modal-sub">${esc(g.set_name || g.set_code)} · #${esc(formatCollectorNumber(g.collector_number) || "?")}</div>
    <div class="modal-tags">
      ${g.rarity ? `<span class="tag">${esc(g.rarity)}</span>` : ""}
      <span class="tag">${num(g.owned_units)} en la colección</span>
    </div>
    ${priceLine}
    <div class="modal-actions">
      <label class="field">Acabado
        <select id="group-finish">${finishOptions}</select>
      </label>
      <div class="field">Cantidad
        <div class="stepper" id="group-stepper" data-max="${maxQty}">
          <button type="button" class="btn" data-step="-1" aria-label="Menos">−</button>
          <span class="stepper-value" id="group-qty">1</span>
          <button type="button" class="btn" data-step="1" aria-label="Más">+</button>
        </div>
      </div>
      <label class="field">Idioma
        <select id="group-language"></select>
      </label>
      <div class="toolbar">
        <button class="btn btn-primary" id="group-add">Añadir a colección</button>
        <button class="btn" id="group-remove">Retirar de la colección</button>
        <button class="btn" id="group-ignore">Descartar</button>
        <button class="btn" id="group-restore">Restaurar en faltantes</button>
      </div>
      <div class="toolbar">
        <select id="group-list"><option value="">Añadir a lista…</option></select>
        <button class="btn" id="group-list-add">Añadir a lista</button>
      </div>
      ${listActions}
    </div>
    <div class="modal-alerts">
      <h3 class="modal-section-title">Alertas de precio</h3>
      <p class="muted modal-alerts-hint">Avisa cuando ese acabado baje del precio objetivo</p>
      ${alertRows || '<p class="muted">Sin acabados disponibles para alertas.</p>'}
    </div>
    ${rows ? `<table class="modal-variants"><thead><tr>
        <th>Acabado</th><th>Idioma</th><th class="num">Precio</th><th class="num">Tengo</th>
      </tr></thead><tbody>${rows}</tbody></table>` : ""}
  `;
  bindGroupActions(g);
}

async function bindGroupActions(g) {
  const finishSel = document.getElementById("group-finish");
  const langSel = document.getElementById("group-language");
  const qtyEl = document.getElementById("group-qty");
  const stepper = document.getElementById("group-stepper");
  const listSel = document.getElementById("group-list");

  state.groupQty = 1;
  const maxQty = Number(stepper.dataset.max) || 99;
  const setQty = (value) => {
    state.groupQty = Math.max(1, Math.min(maxQty, Number(value) || 1));
    qtyEl.textContent = String(state.groupQty);
    stepper.querySelectorAll("[data-step]").forEach((b) => {
      const step = Number(b.dataset.step);
      b.disabled = (step < 0 && state.groupQty <= 1) || (step > 0 && state.groupQty >= maxQty);
    });
  };
  setQty(1);
  stepper.querySelectorAll("[data-step]").forEach((b) =>
    b.addEventListener("click", () => setQty(state.groupQty + Number(b.dataset.step)))
  );

  const fillLanguages = () => {
    const finish = finishSel.value;
    const target = (g.finishes || []).find((f) => f.finish === finish);
    const langs = (target ? target.languages : []) || [];
    langSel.innerHTML = langs
      .map((l) => `<option value="${l.variant_id}">${esc(l.language)}${l.owned ? ` · tienes ${l.owned}` : ""}</option>`)
      .join("");
  };
  fillLanguages();
  finishSel.addEventListener("change", fillLanguages);

  const variantId = () => Number(langSel.value);
  const qty = () => state.groupQty;

  try {
    const listsData = await api("/api/lists");
    state.lists = listsData.items;
    listSel.innerHTML = '<option value="">Añadir a lista…</option>' +
      listsData.items.map((l) => `<option value="${l.id}">${esc(l.name)}</option>`).join("");
    if (state.groupList) {
      const moveSel = document.getElementById("group-move-list");
      moveSel.innerHTML = '<option value="">Mover a otra lista…</option>' +
        listsData.items
          .filter((l) => l.id !== state.groupList.listId)
          .map((l) => `<option value="${l.id}">${esc(l.name)}</option>`).join("");
    }
  } catch { /* sin listas */ }

  document.getElementById("group-add").addEventListener("click", async () => {
    try {
      const res = await api("/api/collection/add", {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), quantity: qty() }),
      });
      toastWithUndo("Añadida a la colección", res);
      await openGroup(g.group_key);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("group-remove").addEventListener("click", async () => {
    if (!(await askConfirm("¿Quitar esta copia de la colección?", { okText: "Quitar" }))) return;
    try {
      const res = await api("/api/collection/remove", {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), quantity: qty() }),
      });
      toastWithUndo("Retirada de la colección", res);
      await openGroup(g.group_key);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("group-ignore").addEventListener("click", async () => {
    try {
      const res = await api("/api/missing/ignore", {
        method: "POST",
        body: JSON.stringify({ group_key: g.group_key, finish: finishSel.value, reason: "descartada" }),
      });
      toastWithUndo("Ya no aparecerá en faltantes", res);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("group-restore").addEventListener("click", async () => {
    try {
      const res = await api("/api/missing/restore", {
        method: "POST",
        body: JSON.stringify({ group_key: g.group_key, finish: finishSel.value }),
      });
      toastWithUndo("Vuelve a aparecer en faltantes", res);
      refreshCurrent();
    } catch (err) { fail(err); }
  });

  document.getElementById("group-list-add").addEventListener("click", async () => {
    if (!listSel.value) { toast("Elige una lista", "error"); return; }
    try {
      const res = await api(`/api/lists/${listSel.value}/items`, {
        method: "POST",
        body: JSON.stringify({ variant_id: variantId(), quantity: qty() }),
      });
      toastWithUndo("Añadida a la lista", res);
      loadLists();
    } catch (err) { fail(err); }
  });

  document.querySelectorAll("#card-modal-info [data-alert-save]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const finish = btn.dataset.alertSave;
      const input = document.querySelector(`#card-modal-info [data-alert-input="${finish}"]`);
      const value = input ? input.value.trim() : "";
      if (!value || Number(value) <= 0) {
        toast("Escribe un precio objetivo mayor que 0", "error");
        return;
      }
      try {
        await api("/api/alerts", {
          method: "POST",
          body: JSON.stringify({ group_key: g.group_key, finish, max_price: Number(value) }),
        });
        toast("Alerta guardada");
        await openGroup(g.group_key);
        loadSummary();
        if (state.tab === "alertas") loadAlerts();
      } catch (err) { fail(err); }
    });
  });
  document.querySelectorAll("#card-modal-info [data-alert-remove]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/alerts/${btn.dataset.alertId}`, { method: "DELETE" });
        toastWithUndo("Alerta quitada", res);
        await openGroup(g.group_key);
        loadSummary();
        if (state.tab === "alertas") loadAlerts();
      } catch (err) { fail(err); }
    });
  });

  if (state.groupList) {
    const itemId = state.groupList.listItemId;

    document.getElementById("group-add-keep").addEventListener("click", async () => {
      try {
        const res = await api("/api/collection/add", {
          method: "POST",
          body: JSON.stringify({ variant_id: variantId(), quantity: qty() }),
        });
        toastWithUndo("Añadida a colección (sigue en la lista)", res);
        await openGroup(g.group_key, null, { listItemId: itemId });
        if (state.groupList.listId) refreshAfterListOp(state.groupList.listId);
      } catch (err) { fail(err); }
    });

    document.getElementById("group-move-out").addEventListener("click", async () => {
      try {
        const res = await api(`/api/lists/items/${itemId}/move-to-collection`, {
          method: "POST",
          body: JSON.stringify({ quantity: qty() }),
        });
        toastWithUndo(`Movidas ${res.moved} a colección · quedan ${res.remaining} en la lista`, res);
        document.getElementById("card-modal").close();
        if (state.groupList.listId) refreshAfterListOp(state.groupList.listId);
      } catch (err) { fail(err); }
    });

    document.getElementById("group-move-list-btn").addEventListener("click", async () => {
      const target = document.getElementById("group-move-list").value;
      if (!target) { toast("Elige una lista de destino", "error"); return; }
      try {
        const res = await api(`/api/lists/items/${itemId}/move`, {
          method: "POST",
          body: JSON.stringify({ to_list_id: Number(target), quantity: qty() }),
        });
        toastWithUndo("Movida a otra lista", res);
        document.getElementById("card-modal").close();
        if (state.groupList.listId) refreshAfterListOp(state.groupList.listId);
      } catch (err) { fail(err); }
    });

    document.getElementById("group-remove-from-list").addEventListener("click", async () => {
      if (!(await askConfirm("¿Quitar esta carta de la lista? No se borra de la colección.", { okText: "Quitar" }))) return;
      try {
        const res = await api(`/api/lists/items/${itemId}`, { method: "DELETE" });
        toastWithUndo("Quitada de la lista", res);
        document.getElementById("card-modal").close();
        if (state.groupList.listId) refreshAfterListOp(state.groupList.listId);
      } catch (err) { fail(err); }
    });

    const noteInput = document.getElementById("group-note");
    const current = state.listItemsById && state.listItemsById[itemId];
    if (current) noteInput.value = current.notes || "";
    noteInput.addEventListener("change", async () => {
      try {
        const res = await api(`/api/lists/items/${itemId}`, {
          method: "POST",
          body: JSON.stringify({ notes: noteInput.value }),
        });
        toastWithUndo("Nota guardada", res);
      } catch (err) { fail(err); }
    });
  }
}

/* --------------------------- importador contextual ---------------------- */
const importDialog = { kind: null, listName: null, fixedList: false };

function openImportDialog(kind, options = {}) {
  const dialog = document.getElementById("import-modal");
  importDialog.kind = kind;
  importDialog.fixedList = Boolean(options.listName);
  importDialog.listName = options.listName || null;

  const titles = {
    collection: "Importar colección",
    list: "Importar lista",
    artcards: "Importar artes",
  };
  const descs = {
    collection: "Se guardará en la colección. No toca listas ni artes.",
    list: "Se guardará en una lista. NO modifica la colección.",
    artcards: "Se guardará en las artes. No toca la colección de cartas.",
  };
  document.getElementById("import-modal-title").textContent = titles[kind] || "Importar";
  document.getElementById("import-modal-desc").textContent = descs[kind] || "";
  document.getElementById("import-modal-result").innerHTML = "";

  let fields = `<label class="field">Fichero
      <input type="file" id="import-modal-file" accept=".csv">
    </label>`;

  if (kind === "list" && !importDialog.fixedList) {
    fields += `<label class="field">¿Dónde?
      <select id="import-modal-list-mode">
        <option value="new">Lista nueva</option>
        <option value="existing">Lista existente</option>
      </select>
    </label>
    <div id="import-modal-new-wrap">
      <label class="field">Nombre de la lista
        <input type="text" id="import-modal-new-name" maxlength="80" placeholder="Vender, Repetidas…">
      </label>
    </div>
    <div id="import-modal-existing-wrap" class="hidden">
      <label class="field">Lista
        <select id="import-modal-existing"></select>
      </label>
    </div>`;
  } else if (kind === "list" && importDialog.fixedList) {
    fields += `<p class="muted">Destino: <strong>${esc(importDialog.listName)}</strong></p>`;
  }

  fields += `<label class="field">Modo
      <select id="import-modal-mode">
        <option value="merge">Combinar (solo añade lo nuevo)</option>
        <option value="replace">Reemplazar (sustituye el destino)</option>
      </select>
    </label>`;
  document.getElementById("import-modal-fields").innerHTML = fields;

  if (kind === "list" && !importDialog.fixedList) {
    const existing = document.getElementById("import-modal-existing");
    existing.innerHTML = '<option value="">Selecciona una lista…</option>' +
      state.lists.map((l) => `<option value="${esc(l.name)}">${esc(l.name)}</option>`).join("");
    document.getElementById("import-modal-list-mode").addEventListener("change", (e) => {
      const isNew = e.target.value === "new";
      document.getElementById("import-modal-new-wrap").classList.toggle("hidden", !isNew);
      document.getElementById("import-modal-existing-wrap").classList.toggle("hidden", isNew);
      updateImportDialogButton();
    });
    document.getElementById("import-modal-new-name").addEventListener("input", updateImportDialogButton);
    document.getElementById("import-modal-existing").addEventListener("change", updateImportDialogButton);
  }

  document.getElementById("import-modal-file").addEventListener("change", updateImportDialogButton);
  updateImportDialogButton();
  if (!dialog.open) dialog.showModal();
  document.getElementById("import-modal-close").focus();
}

function importDialogTarget() {
  if (importDialog.kind !== "list") return null;
  if (importDialog.fixedList) return importDialog.listName;
  const mode = document.getElementById("import-modal-list-mode").value;
  if (mode === "new") return document.getElementById("import-modal-new-name").value.trim();
  return document.getElementById("import-modal-existing").value;
}

function updateImportDialogButton() {
  const file = document.getElementById("import-modal-file").files[0];
  const button = document.getElementById("import-modal-run");
  let ok = Boolean(file);
  if (importDialog.kind === "list") ok = ok && Boolean(importDialogTarget());
  button.disabled = !ok;
}

async function runImportDialog() {
  const file = document.getElementById("import-modal-file").files[0];
  const mode = document.getElementById("import-modal-mode").value;
  const button = document.getElementById("import-modal-run");
  const result = document.getElementById("import-modal-result");
  if (!file) { toast("Elige un fichero", "error"); return; }

  let target = null;
  if (importDialog.kind === "list") {
    target = importDialogTarget();
    if (!target) { toast("Indica la lista de destino", "error"); return; }
  }
  if (mode === "replace" &&
      !(await askConfirm("¿Reemplazar el contenido del destino con este fichero? Se hará una copia de seguridad antes.", { okText: "Reemplazar" }))) {
    return;
  }

  button.disabled = true;
  result.innerHTML = '<div class="k">Importando…</div><div class="v"></div>';
  try {
    const text = await file.text();
    let endpoint;
    let body;
    if (importDialog.kind === "collection") {
      endpoint = "/api/import/collection";
      body = { csv: text, mode };
    } else if (importDialog.kind === "list") {
      endpoint = "/api/import/list";
      body = { csv: text, mode, override_list: target };
    } else {
      endpoint = "/api/import/artcards";
      body = { csv: text, mode };
    }
    const data = await api(endpoint, { method: "POST", body: JSON.stringify(body) });
    const errorCount = data.error_count ?? (data.errors || []).length;
    const rejected = data.rejected_not_ff || 0;
    const hasProblems = errorCount > 0 || data.skipped > 0 || rejected > 0;
    const headline = (data.imported === 0 && rejected > 0 && errorCount === 0)
      ? "No se importó nada: no hay cartas Final Fantasy admitidas"
      : (data.imported === 0 && hasProblems)
        ? "No se importó nada"
        : hasProblems ? "Importación con avisos" : "Importación completada";
    const errorItems = (data.errors || []).slice(0, 15)
      .map((e) => `<li>${esc(e)}</li>`).join("");
    result.innerHTML = `
      <div class="k">Resultado</div><div class="v">${esc(headline)}</div>
      <div class="k">Destino</div><div class="v">${esc(data.destination || (target ? `lista:${target}` : importDialog.kind))}</div>
      <div class="k">Importados</div><div class="v">${num(data.imported)}</div>
      <div class="k">Duplicados</div><div class="v">${num(data.duplicates || 0)}</div>
      <div class="k">No FF (omitidas)</div><div class="v">${num(rejected)}</div>
      <div class="k">Omitidos</div><div class="v">${num(data.skipped)}</div>
      <div class="k">Errores</div><div class="v">${num(errorCount)}</div>
      <div class="k">Copia previa</div><div class="v">${esc((data.backup || "").split("\\").pop())}</div>
      ${errorItems ? `<div class="k">Detalle</div><div class="v"><ul class="import-errors">${errorItems}</ul></div>` : ""}`;
    toast(headline, hasProblems ? "error" : "ok");
    state.loaded.filters = false;
    if (importDialog.kind === "list") await loadLists();
    refreshCurrent();
  } catch (err) {
    fail(err);
    result.innerHTML = `<div class="k">Error</div><div class="v">${esc(err.message)}</div>`;
  } finally {
    button.disabled = false;
    updateImportDialogButton();
  }
}

async function runZipImport() {
  const input = document.getElementById("zip-file");
  const mode = document.getElementById("zip-mode").value;
  const file = input.files && input.files[0];
  const button = document.getElementById("zip-import-btn");
  const result = document.getElementById("zip-result");
  if (!file) { toast("Elige un ZIP", "error"); return; }
  if (mode === "replace" &&
      !(await askConfirm("¿Reemplazar colección, listas, ignoradas y artes con este ZIP? Se hará una copia de seguridad antes.", { okText: "Reemplazar" }))) {
    return;
  }

  button.disabled = true;
  result.innerHTML = '<div class="k">Restaurando…</div><div class="v"></div>';
  try {
    const buffer = await file.arrayBuffer();
    const base64 = btoa(String.fromCharCode(...new Uint8Array(buffer)));
    const data = await api("/api/import/zip", {
      method: "POST",
      body: JSON.stringify({ zip_base64: base64, mode }),
    });
    result.innerHTML = `
      <div class="k">Destino</div><div class="v">Copia completa (ZIP)</div>
      <div class="k">Colección</div><div class="v">${plural(data.collection.imported, "fila", "filas")}</div>
      <div class="k">Listas</div><div class="v">${plural(data.list_items.imported, "elemento", "elementos")}</div>
      <div class="k">Ignoradas</div><div class="v">${num(data.ignored.imported)}</div>
      <div class="k">Artes</div><div class="v">${num(data.artcards.imported)}</div>
      <div class="k">Copia previa</div><div class="v">${esc((data.backup || "").split("\\").pop())}</div>`;
    toast("Copia restaurada");
    state.loaded.filters = false;
    refreshCurrent();
  } catch (err) {
    fail(err);
    result.innerHTML = `<div class="k">Error</div><div class="v">${esc(err.message)}</div>`;
  } finally {
    button.disabled = false;
  }
}

/* ---------------------------- PWA: instalar y LAN ----------------------- */
let deferredInstallPrompt = null;

function setInstallButtons(visible) {
  document.querySelectorAll("[data-install]").forEach((btn) =>
    btn.classList.toggle("hidden", !visible)
  );
}

async function promptInstall() {
  if (!deferredInstallPrompt) {
    toast("El navegador no ofrece instalar la app ahora", "error");
    return;
  }
  try {
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice;
  } catch { /* el usuario cancelo o el navegador no respondio */ }
  deferredInstallPrompt = null;
  setInstallButtons(false);
}

function initPwa() {
  const ua = navigator.userAgent || "";
  const ios = /iphone|ipad|ipod/i.test(ua);
  const standalone = (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches)
    || window.navigator.standalone === true;
  const hint = document.getElementById("ios-install-hint");
  if (hint) hint.classList.toggle("hidden", !(ios && !standalone));
  const status = document.getElementById("pwa-status");
  if (status) {
    status.textContent = standalone
      ? "Ya estás viendo la app instalada (modo aplicación)."
      : (ios
        ? "En iOS añádela desde Compartir → Añadir a pantalla de inicio."
        : "Si el navegador lo permite, aparecerá el botón «Instalar app».");
  }
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    setInstallButtons(true);
  });
  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    setInstallButtons(false);
    if (status) status.textContent = "App instalada en este dispositivo.";
  });
  document.querySelectorAll("[data-install]").forEach((btn) => {
    btn.addEventListener("click", promptInstall);
  });
}

/* Service worker: solo si el navegador lo ofrece (https o localhost). En LAN por
   HTTP el registro falla y se ignora en silencio. */
function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  const doRegister = () => {
    try {
      navigator.serviceWorker.register("/sw.js").catch(() => {
        /* En LAN por http:// el navegador no lo permite: silencio. */
      });
    } catch { /* silencio */ }
  };
  if (document.readyState === "complete") doRegister();
  else window.addEventListener("load", doRegister);
}

async function loadPwaSettings() {
  try {
    const data = await api("/api/settings");
    const check = document.getElementById("allow-lan");
    if (check) check.checked = Boolean(data.allow_lan);
    const url = document.getElementById("lan-url");
    if (url) url.textContent = data.lan_url || "No se pudo detectar la IP local";
    const status = document.getElementById("allow-lan-status");
    if (status) {
      status.textContent = data.lan_active
        ? "Escuchando en la red local (0.0.0.0)"
        : (data.allow_lan
          ? "Guardado: pulsa «Reiniciar servidor» para aplicarlo"
          : "Solo local (127.0.0.1)");
    }
  } catch { /* sin ajustes */ }
}

async function saveLanSetting() {
  const check = document.getElementById("allow-lan");
  try {
    const res = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ allow_lan: Boolean(check && check.checked) }),
    });
    toast(res.restart_required
      ? "Guardado: reinicia el servidor para cambiar el acceso"
      : "Ajuste guardado");
  } catch (err) { fail(err); return; }
  loadPwaSettings();
}

async function restartServer() {
  if (!(await askConfirm("¿Reiniciar el servidor? La página se recargará en unos segundos.", { okText: "Reiniciar" }))) return;
  const btn = document.getElementById("server-restart-btn");
  if (btn) btn.disabled = true;
  toast("Reiniciando el servidor…");
  try {
    await api("/api/server/restart", { method: "POST", body: "{}" });
  } catch (err) {
    fail(err);
    if (btn) btn.disabled = false;
    return;
  }
  await new Promise((resolve) => setTimeout(resolve, 1600));
  let tries = 0;
  const timer = setInterval(async () => {
    tries += 1;
    try {
      const res = await fetch("/api/health", { cache: "no-store" });
      if (res.ok) {
        clearInterval(timer);
        window.location.reload();
        return;
      }
    } catch { /* aun arrancando */ }
    if (tries > 30) {
      clearInterval(timer);
      if (btn) btn.disabled = false;
    }
  }, 800);
}

/* --------------------------------- eventos ------------------------------ */
document.getElementById("tabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab");
  if (btn && btn.dataset.tab) {
    showTab(btn.dataset.tab);
    // Enlace directo a la pestaña (#coleccion, #faltantes...).
    try { history.replaceState(null, "", "#" + btn.dataset.tab); } catch { /* sin history */ }
  }
});

/* Filtros: cambios, chips activos, panel plegable y "Limpiar" */
Object.keys(FILTER_TABS).forEach((tab) => {
  const form = filterForm(tab);
  if (!form) return;
  form.addEventListener("change", () => filtersChanged(tab));
  form.addEventListener("submit", (e) => e.preventDefault());
});

/* Historico de valor: selector de periodo */
document.getElementById("value-history-days").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-history-days]");
  if (!btn) return;
  const raw = btn.dataset.historyDays;
  loadValueHistory(raw === "all" ? "all" : Number(raw));
});

/* Alertas, filtros: delegacion de clics */
document.addEventListener("click", async (event) => {
  const ack = event.target.closest("[data-alert-ack]");
  if (ack) {
    event.preventDefault();
    event.stopPropagation();
    ack.disabled = true;
    try {
      await api(`/api/alerts/${ack.dataset.alertAck}/ack`, { method: "POST", body: "{}" });
      toast("Alerta marcada como vista");
      loadAlerts();
      loadSummary();
    } catch (err) { fail(err); } finally { ack.disabled = false; }
    return;
  }
  const del = event.target.closest("[data-alert-delete]");
  if (del) {
    event.preventDefault();
    event.stopPropagation();
    if (!(await askConfirm("¿Quitar esta alerta de precio?", { okText: "Quitar" }))) return;
    del.disabled = true;
    try {
      const res = await api(`/api/alerts/${del.dataset.alertDelete}`, { method: "DELETE" });
      toastWithUndo("Alerta quitada", res);
      loadAlerts();
      loadSummary();
    } catch (err) { fail(err); } finally { del.disabled = false; }
    return;
  }
  const clear = event.target.closest("[data-filter-clear]");
  if (clear) {
    clearFilters(clear.dataset.filterClear);
    return;
  }
  const remove = event.target.closest("[data-filter-remove]");
  if (remove) {
    const tab = remove.dataset.filterTab;
    const key = remove.dataset.filterRemove;
    const form = filterForm(tab);
    const el = form ? form.querySelector(`[name="${key}"]`) : null;
    if (el) {
      if (el.type === "checkbox") el.checked = false;
      else if (el.tagName === "SELECT") el.selectedIndex = 0;
      else el.value = "";
    }
    filtersChanged(tab);
  }
});

document.getElementById("new-list-btn").addEventListener("click", async () => {
  const input = document.getElementById("new-list-name");
  const name = input.value.trim();
  if (!name) { toast("Pon un nombre a la lista", "error"); return; }
  try {
    const created = await api("/api/lists", { method: "POST", body: JSON.stringify({ name }) });
    input.value = "";
    toastWithUndo("Lista creada", created);
    state.selectedList = created.id;
    await loadLists();
  } catch (err) { fail(err); }
});
document.getElementById("new-list-name").addEventListener("keydown", (e) => {
  if (e.key === "Enter") document.getElementById("new-list-btn").click();
});

document.getElementById("list-rename-btn").addEventListener("click", async () => {
  if (!state.selectedList) return;
  const current = state.selectedListName || document.getElementById("list-title").textContent;
  const name = prompt("Nuevo nombre de la lista:", current);
  if (name === null) return;
  const trimmed = name.trim();
  if (!trimmed || trimmed === current) return;
  try {
    const updated = await api(`/api/lists/${state.selectedList}`, {
      method: "POST",
      body: JSON.stringify({ name: trimmed }),
    });
    toastWithUndo("Lista renombrada", updated);
    await loadLists();
  } catch (err) { fail(err); }
});

document.getElementById("list-delete").addEventListener("click", async () => {
  if (!state.selectedList) return;
  if (!(await askConfirm("¿Borrar esta lista? Las cartas seguirán en la colección.", { okText: "Borrar" }))) return;
  try {
    const deleted = await api(`/api/lists/${state.selectedList}`, { method: "DELETE" });
    state.selectedList = null;
    state.selectedListName = null;
    state.listItems = [];
    state.listItemsById = {};
    document.getElementById("list-title").textContent = "Selecciona una lista";
    document.getElementById("list-count").textContent = "";
    document.getElementById("list-items").innerHTML = "";
    document.getElementById("list-delete").disabled = true;
    document.getElementById("list-import-detail-btn").disabled = true;
    const renameBtn = document.getElementById("list-rename-btn");
    if (renameBtn) renameBtn.disabled = true;
    document.getElementById("list-export").setAttribute("aria-disabled", "true");
    toastWithUndo("Lista borrada", deleted);
    await loadLists();
  } catch (err) { fail(err); }
});

document.getElementById("coverage-reload").addEventListener("click", loadCoverage);
document.getElementById("coverage-write").addEventListener("click", async () => {
  try {
    const res = await api("/api/coverage/report", { method: "POST", body: "{}" });
    toast(`Informe escrito en ${res.path}`);
  } catch (err) { fail(err); }
});
document.getElementById("candidates-reload").addEventListener("click", loadCatalogCandidates);
document.getElementById("candidate-status").addEventListener("change", loadCatalogCandidates);
document.getElementById("curation-reload").addEventListener("click", loadCuration);
document.getElementById("curation-decision").addEventListener("change", loadCuration);
document.getElementById("curation-run").addEventListener("click", async () => {
  if (!(await askConfirm("Se aplicarán las reglas curadas y se decidirá sobre las candidatas. ¿Seguir?", { okText: "Continuar", danger: false }))) return;
  const btn = document.getElementById("curation-run");
  btn.disabled = true;
  try {
    const res = await api("/api/curate", { method: "POST", body: "{}" });
    toast(`Curación: ${res.candidates.included} incluidas, ${res.candidates.dismissed} descartadas`);
    await loadCuration();
    await loadCoverage();
    await loadCatalogCandidates();
  } catch (err) { fail(err); } finally { btn.disabled = false; }
});
document.getElementById("inclusion-scope").addEventListener("change", loadInclusion);
document.getElementById("inclusion-reload").addEventListener("click", loadInclusion);
document.getElementById("sync-catalog-btn").addEventListener("click", () => startSync("catalog"));
document.getElementById("sync-prices-btn").addEventListener("click", () => startSync("prices"));
document.getElementById("import-btn").addEventListener("click", async () => {
  try {
    const res = await api("/api/import", { method: "POST", body: JSON.stringify({}) });
    toast(`Importadas ${res.stats.rows} filas (${res.stats.units} unidades)`);
    state.loaded.filters = false;
    loadSummary();
  } catch (err) { fail(err); }
});
/* Reset de colección (solo collection_items) */
document.getElementById("collection-reset-btn").addEventListener("click", () => {
  document.getElementById("collection-reset-panel").classList.remove("hidden");
  document.getElementById("collection-reset-input").focus();
});
document.getElementById("collection-reset-input").addEventListener("input", (e) => {
  document.getElementById("collection-reset-confirm").disabled = e.target.value.trim() !== "RESET";
});
document.getElementById("collection-reset-cancel").addEventListener("click", () => {
  document.getElementById("collection-reset-panel").classList.add("hidden");
  document.getElementById("collection-reset-input").value = "";
  document.getElementById("collection-reset-confirm").disabled = true;
  document.getElementById("collection-reset-result").innerHTML = "";
});
document.getElementById("collection-reset-confirm").addEventListener("click", async () => {
  const input = document.getElementById("collection-reset-input");
  if (input.value.trim() !== "RESET") {
    toast("Escribe RESET para confirmar", "error");
    return;
  }
  const btn = document.getElementById("collection-reset-confirm");
  btn.disabled = true;
  try {
    const res = await api("/api/collection/reset", {
      method: "POST",
      body: JSON.stringify({ confirm: "RESET" }),
    });
    const backupName = (res.backup || "").split("\\").pop();
    // Se cierra solo: no dejar el panel abierto esperando a Cancelar.
    document.getElementById("collection-reset-panel").classList.add("hidden");
    document.getElementById("collection-reset-result").innerHTML = "";
    toast(
      `Colección vaciada: ${plural(res.deleted_items, "ejemplar", "ejemplares")} (${plural(res.deleted_units, "unidad", "unidades")})`
      + (backupName ? ` · copia: ${backupName}` : "")
    );
    input.value = "";
    document.getElementById("collection-reset-confirm").disabled = true;
    loadSummary();
    loadCollection();
    loadMissing();
    loadLists();
  } catch (err) {
    fail(err);
  } finally {
    btn.disabled = false;
  }
});

/* Importadores contextuales */
document.getElementById("collection-import-btn").addEventListener("click", () => openImportDialog("collection"));
document.getElementById("list-import-btn").addEventListener("click", async () => {
  await loadLists();
  openImportDialog("list");
});
document.getElementById("list-import-detail-btn").addEventListener("click", () => {
  if (!state.selectedList) return;
  const name = state.selectedListName || document.getElementById("list-title").textContent;
  openImportDialog("list", { listName: name });
});
document.getElementById("list-export").addEventListener("click", (event) => {
  if (event.currentTarget.getAttribute("aria-disabled") === "true") event.preventDefault();
});
document.getElementById("artcards-import-btn").addEventListener("click", () => openImportDialog("artcards"));
document.getElementById("artcard-populate").addEventListener("click", async () => {
  try {
    const res = await api("/api/artcards/populate", { method: "POST", body: "{}" });
    toast(`Artes cargadas: ${plural(res.created || 0, "nueva", "nuevas")} · ${num(res.skipped || 0)} ya estaban`);
    refreshCurrent();
  } catch (err) { fail(err); }
});

document.getElementById("import-modal-close").addEventListener("click", () =>
  document.getElementById("import-modal").close()
);
document.getElementById("import-modal-cancel").addEventListener("click", () =>
  document.getElementById("import-modal").close()
);
document.getElementById("import-modal-run").addEventListener("click", runImportDialog);

/* Copia completa ZIP (solo en Avanzado) */
document.getElementById("zip-file").addEventListener("change", () => {
  document.getElementById("zip-import-btn").disabled = !document.getElementById("zip-file").files[0];
});
document.getElementById("zip-import-btn").addEventListener("click", runZipImport);

document.getElementById("quick-import-btn").addEventListener("click", () => openImportDialog("collection"));

/* Acciones rápidas de las tarjetas (añadir, quitar, ignorar, restaurar) */
document.addEventListener("click", async (event) => {
  const btn = event.target.closest("[data-action]");
  if (!btn || !btn.dataset.variantId) return;
  event.preventDefault();
  event.stopPropagation();
  const variantId = Number(btn.dataset.variantId);
  const action = btn.dataset.action;
  btn.disabled = true;
  try {
    if (action === "add") {
      const res = await api("/api/collection/add", {
        method: "POST", body: JSON.stringify({ variant_id: variantId, quantity: 1 }),
      });
      toastWithUndo("Añadida a la colección", res);
    } else if (action === "remove") {
      const res = await api("/api/collection/remove", {
        method: "POST", body: JSON.stringify({ variant_id: variantId, quantity: 1 }),
      });
      toastWithUndo("Retirada de la colección", res);
    } else if (action === "ignore") {
      const res = await api("/api/missing/ignore", {
        method: "POST", body: JSON.stringify({ variant_id: variantId, reason: "descartada" }),
      });
      toastWithUndo("Ya no aparecerá en faltantes", res);
    } else if (action === "restore") {
      const res = await api("/api/missing/restore", {
        method: "POST", body: JSON.stringify({ variant_id: variantId }),
      });
      toastWithUndo("Vuelve a aparecer en faltantes", res);
    }
    refreshCurrent();
  } catch (err) {
    fail(err);
  } finally {
    btn.disabled = false;
  }
});

/* Historial: deshacer / rehacer desde toast o desde el panel */
document.addEventListener("click", async (event) => {
  const toastBtn = event.target.closest("[data-undo-activity]");
  const undoBtn = event.target.closest("[data-activity-undo]");
  const redoBtn = event.target.closest("[data-activity-redo]");
  if (!toastBtn && !undoBtn && !redoBtn) return;
  event.preventDefault();
  event.stopPropagation();
  const btn = toastBtn || undoBtn || redoBtn;
  btn.disabled = true;
  try {
    if (redoBtn) {
      const res = await api(`/api/activity/${redoBtn.dataset.activityRedo}/redo`, {
        method: "POST", body: "{}",
      });
      toast(`Rehecho: ${res.summary || "acción"}`);
    } else {
      const id = toastBtn ? toastBtn.dataset.undoActivity : undoBtn.dataset.activityUndo;
      await undoActivity(id);
      if (toastBtn) toastBtn.closest(".toast")?.remove();
    }
    if (state.tab === "avanzado") loadActivity();
  } catch (err) {
    fail(err);
    btn.disabled = false;
  }
});

/* Backups: carpeta extra y sets nuevos */
document.getElementById("backup-extra-save").addEventListener("click", async () => {
  const input = document.getElementById("backup-extra-dir");
  const status = document.getElementById("backup-extra-status");
  try {
    const res = await api("/api/settings", {
      method: "POST", body: JSON.stringify({ backup_extra_dir: input.value.trim() }),
    });
    input.value = res.backup_extra_dir || "";
    status.textContent = res.backup_extra_dir
      ? "Guardada: las copias se duplicarán en esa carpeta"
      : "Carpeta extra desactivada";
    toast("Ajuste guardado");
  } catch (err) { status.textContent = ""; fail(err); }
});
document.getElementById("backup-extra-test").addEventListener("click", async () => {
  const input = document.getElementById("backup-extra-dir");
  const status = document.getElementById("backup-extra-status");
  status.textContent = "Probando…";
  try {
    const res = await api("/api/backups/extra/test", {
      method: "POST", body: JSON.stringify({ dir: input.value.trim() }),
    });
    status.textContent = res.ok
      ? `Se puede escribir en ${res.dir}`
      : `Error: ${res.error}`;
  } catch (err) { status.textContent = ""; fail(err); }
});
document.getElementById("new-sets-check-btn").addEventListener("click", async () => {
  const btn = document.getElementById("new-sets-check-btn");
  btn.disabled = true;
  try {
    const res = await api("/api/sets/check", { method: "POST", body: "{}" });
    if (!res.ok) { toast("Sin conexión con Scryfall", "error"); return; }
    toast(res.count ? `${res.count} set(s) nuevo(s) detectado(s)` : "No hay sets nuevos");
    loadSummary();
  } catch (err) { fail(err); } finally { btn.disabled = false; }
});
document.getElementById("activity-reload").addEventListener("click", loadActivity);

/* Imagenes offline: descargar todo de una vez */
const imagesDownloadBtn = document.getElementById("images-download-all");
if (imagesDownloadBtn) {
  imagesDownloadBtn.addEventListener("click", async () => {
    imagesDownloadBtn.disabled = true;
    try {
      await api("/api/images/download-all", { method: "POST", body: "{}" });
      const label = document.getElementById("images-download-status");
      if (label) label.textContent = "Preparando la lista de imágenes…";
      if (!imagesDownloadTimer) {
        imagesDownloadTimer = setInterval(pollImagesDownload, 1500);
      }
      pollImagesDownload();
    } catch (err) {
      imagesDownloadBtn.disabled = false;
      fail(err);
    }
  });
}
document.getElementById("allow-lan-save").addEventListener("click", saveLanSetting);
document.getElementById("server-restart-btn").addEventListener("click", restartServer);

/* Datos de prueba: coleccion de ejemplo para ver la app sin CSV propio */
const demoDataBtn = document.getElementById("demo-data-btn");
if (demoDataBtn) {
  demoDataBtn.addEventListener("click", async () => {
    const ok = await askConfirm(
      "Se sustituirá la colección actual por una de ejemplo " +
      "(cartas, precios, histórico, listas y alertas).\n\n" +
      "Antes se guarda una copia de seguridad. ¿Seguir?",
      { title: "Cargar datos de prueba", okText: "Cargar" }
    );
    if (!ok) return;
    const status = document.getElementById("demo-data-status");
    demoDataBtn.disabled = true;
    if (status) status.textContent = "Generando datos de prueba…";
    try {
      const res = await api("/api/demo-data", {
        method: "POST",
        body: JSON.stringify({ confirm: "DEMO" }),
      });
      const backupName = (res.backup || "").split("\\").pop();
      if (status) {
        status.textContent =
          `${plural(res.cards, "carta", "cartas")} · ${plural(res.units, "unidad", "unidades")} · ` +
          `${money(res.value_eur)}` + (backupName ? ` · copia: ${backupName}` : "");
      }
      toast(`Datos de prueba cargados: ${plural(res.cards, "carta", "cartas")}`);
      state.loaded = {};
      state.chartKey = null; // los datos han cambiado: hay que repintar
      refreshCurrent();
    } catch (err) {
      if (status) status.textContent = "";
      fail(err);
    } finally {
      demoDataBtn.disabled = false;
    }
  });
}

/* Acciones de grupo (coleccion, faltantes e ignoradas) */
document.addEventListener("click", async (event) => {
  const toggle = event.target.closest("[data-artcard-toggle]");
  if (toggle) {
    event.preventDefault();
    event.stopPropagation();
    await toggleArtcard(toggle.dataset.artcardToggle, toggle.dataset.owned !== "1");
    return;
  }

  const discardArt = event.target.closest("[data-artcard-ignore]");
  if (discardArt) {
    event.preventDefault();
    event.stopPropagation();
    discardArt.disabled = true;
    try {
      const res = await api("/api/missing/ignore", {
        method: "POST",
        body: JSON.stringify({
          group_key: `art:${discardArt.dataset.artcardIgnore}`,
          finish: discardArt.dataset.variant || "normal",
          reason: "descartada",
        }),
      });
      toastWithUndo("Arte descartada", res);
      refreshCurrent();
    } catch (err) { fail(err); } finally { discardArt.disabled = false; }
    return;
  }

  const restore = event.target.closest("[data-ignored-restore]");
  if (restore) {
    event.preventDefault();
    event.stopPropagation();
    restore.disabled = true;
    try {
      const res = await api("/api/missing/restore-group", {
        method: "POST",
        body: JSON.stringify({ group_key: restore.dataset.ignoredRestore }),
      });
      toastWithUndo("Restaurada en faltantes", res);
      refreshCurrent();
    } catch (err) { fail(err); } finally { restore.disabled = false; }
    return;
  }

  const btn = event.target.closest("[data-group-action]");
  if (!btn) return;
  event.preventDefault();
  event.stopPropagation();
  const gk = btn.dataset.groupKey;
  const action = btn.dataset.groupAction;
  btn.disabled = true;
  try {
    const detail = await api(`/api/group/${encodeURIComponent(gk)}`);
    const finishes = detail.finishes || [];

    if (action === "add") {
      const target = finishes.find((f) => f.finish === btn.dataset.finish)
        || finishes.find((f) => f.owned > 0)
        || finishes[0];
      const langs = (target && target.languages) || [];
      const preferred = langs.find((l) => l.language === "en") || langs[0];
      if (!preferred) throw new Error("No hay idioma disponible para ese acabado");
      const res = await api("/api/collection/add", {
        method: "POST",
        body: JSON.stringify({ variant_id: preferred.variant_id, quantity: 1 }),
      });
      toastWithUndo("Añadida a la colección", res);
    } else if (action === "remove") {
      const owned = finishes.filter((f) => f.owned > 0);
      const target = owned.find((f) => f.finish === "nonfoil") || owned[0];
      if (!target) throw new Error("No tienes copias de esa carta");
      const langs = (target.languages || []).filter((l) => l.owned > 0);
      const preferred = langs.find((l) => l.language === "en") || langs[0];
      if (!preferred) throw new Error("No tienes copias de esa variante");
      const res = await api("/api/collection/remove", {
        method: "POST",
        body: JSON.stringify({ variant_id: preferred.variant_id, quantity: 1 }),
      });
      toastWithUndo("Retirada de la colección", res);
    } else if (action === "ignore") {
      const missing = finishes.filter((f) => f.owned < 1 && !f.ignored).map((f) => f.finish);
      if (!missing.length) throw new Error("No queda ningún acabado por ignorar");
      let lastRes = null;
      for (const finish of missing) {
        lastRes = await api("/api/missing/ignore", {
          method: "POST",
          body: JSON.stringify({ group_key: gk, finish, reason: "descartada" }),
        });
      }
      toastWithUndo("Ya no aparecerá en faltantes", lastRes);
    } else if (action === "restore") {
      const res = await api("/api/missing/restore-group", {
        method: "POST",
        body: JSON.stringify({ group_key: gk }),
      });
      toastWithUndo("Vuelve a aparecer en faltantes", res);
    }
    refreshCurrent();
  } catch (err) {
    fail(err);
  } finally {
    btn.disabled = false;
  }
});

/* Clic en una tarjeta agrupada abre la ficha del grupo. */
document.addEventListener("click", (event) => {
  const trigger = event.target.closest("[data-group-key]");
  if (!trigger) return;
  if (event.target.closest("button, a, input, select, textarea")) return;
  event.preventDefault();
  const listItemId = trigger.dataset.listItemId;
  openGroup(trigger.dataset.groupKey, trigger, listItemId ? { listItemId: Number(listItemId) } : {});
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const target = event.target;
  if (!target || !target.closest) return;
  const trigger = target.closest("[data-group-key]");
  if (!trigger) return;
  if (target.closest("button, a, input, select, textarea")) return;
  event.preventDefault();
  const listItemId = trigger.dataset.listItemId;
  openGroup(trigger.dataset.groupKey, trigger, listItemId ? { listItemId: Number(listItemId) } : {});
});

/* Clic en una tarjeta de arte abre su visor propio. */
document.addEventListener("click", (event) => {
  const trigger = event.target.closest("[data-artcard-id]");
  if (!trigger) return;
  if (event.target.closest("button, a, input, select, textarea")) return;
  event.preventDefault();
  openArtcard(Number(trigger.dataset.artcardId), trigger);
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const target = event.target;
  if (!target || !target.closest) return;
  const trigger = target.closest("[data-artcard-id]");
  if (!trigger) return;
  if (target.closest("button, a, input, select, textarea")) return;
  event.preventDefault();
  openArtcard(Number(trigger.dataset.artcardId), trigger);
});

/* Delegación: cualquier elemento con data-card-id abre la ficha. */
document.addEventListener("click", (event) => {
  const trigger = event.target.closest("[data-card-id]");
  if (!trigger) return;
  const interactive = event.target.closest("button, a, input, select, textarea");
  if (interactive && !interactive.hasAttribute("data-card-id")) return;
  event.preventDefault();
  openCard(trigger.dataset.cardId, trigger);
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const target = event.target;
  if (!target || !target.closest) return;
  const trigger = target.closest("[data-card-id]");
  if (!trigger) return;
  if (target.closest("button, a, input, select, textarea") && !target.hasAttribute("data-card-id")) return;
  event.preventDefault();
  openCard(trigger.dataset.cardId, trigger);
});

/* Si la imagen grande falla, se prueba la normal y luego un aviso amable. */
document.addEventListener("error", (event) => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !img.classList.contains("modal-img")) return;
  const fallback = img.dataset.fallback;
  if (fallback) {
    img.dataset.fallback = "";
    img.src = fallback;
  } else {
    img.replaceWith(placeholder("Imagen no disponible"));
  }
}, true);

/* Cierre del visor: botón, fondo y Escape (nativo del dialog). */
(function initCardModal() {
  const dialog = document.getElementById("card-modal");
  if (!dialog) return;
  document.getElementById("card-modal-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    // Solo cierra si el clic es en el propio <dialog> (backdrop real) y fuera
    // del recuadro. Los clics en selects, inputs, botones o contenido interno
    // NUNCA cierran: eso rompia los desplegables de acabado/idioma.
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      event.clientX >= rect.left && event.clientX <= rect.right &&
      event.clientY >= rect.top && event.clientY <= rect.bottom;
    if (!inside) dialog.close();
  });
  dialog.addEventListener("close", () => {
    if (lastFocused && typeof lastFocused.focus === "function") lastFocused.focus();
  });
})();

/* --------------------------------- arranque ----------------------------- */
initMenus();
initGridCols();
initPerPage();
initFilterPanels();
initExportFormats();
initShareTab();
initPwa();
registerServiceWorker();
// Pestaña inicial desde el hash (#coleccion, #faltantes...).
const initialTab = (location.hash || "").replace("#", "");
if (initialTab && document.querySelector(`.tab[data-tab="${initialTab}"]`)) {
  showTab(initialTab);
}

loadSummary().catch((err) => {
  document.getElementById("summary-cards").innerHTML =
    `<div class="banner banner-error">No se pudo cargar el resumen: ${esc(err.message)}</div>`;
});
