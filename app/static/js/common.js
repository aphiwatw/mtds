/* MTDS shared front-end utilities (vanilla JS, no framework). */
(function () {
  "use strict";

  const MTDS = {};

  // ---- fetch wrapper -------------------------------------------------------
  // Every request automatically shows the global loading wheel while in flight.
  // A counter handles overlapping requests; a short delay avoids flashing the
  // wheel for very fast calls. Pass opts.noWheel=true to suppress (rare).
  let _inflight = 0;
  let _wheelTimer = null;
  MTDS._explicitMsg = null;  // set by callers that want a custom wheel message

  function _wheelStart() {
    _inflight++;
    if (_inflight === 1 && !_wheelTimer) {
      _wheelTimer = setTimeout(() => {
        MTDS.loading(true, MTDS._explicitMsg || "Working…",
                     MTDS._explicitMsg ? "" : "Fetching data");
      }, 180);
    }
  }
  function _wheelEnd() {
    _inflight = Math.max(0, _inflight - 1);
    if (_inflight === 0) {
      clearTimeout(_wheelTimer); _wheelTimer = null;
      MTDS._explicitMsg = null;
      MTDS.loading(false);
    }
  }

  MTDS.api = async function (path, opts) {
    opts = opts || {};
    const useWheel = !opts.noWheel;
    if (useWheel) _wheelStart();
    try {
      const res = await fetch(path, opts);
      let body = null;
      try { body = await res.json(); } catch (e) { /* non-json */ }
      if (!res.ok) {
        const msg = (body && body.error) || ("HTTP " + res.status);
        throw new Error(msg);
      }
      return body;
    } finally {
      if (useWheel) _wheelEnd();
    }
  };

  MTDS.post = function (path, payload) {
    return MTDS.api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  };

  // ---- query-string helper -------------------------------------------------
  MTDS.qs = function (params) {
    const u = new URLSearchParams();
    Object.keys(params || {}).forEach((k) => {
      const v = params[k];
      if (v === null || v === undefined || v === "") return;
      if (Array.isArray(v)) v.forEach((x) => u.append(k, x));
      else u.append(k, v);
    });
    return u.toString();
  };

  // ---- toast ---------------------------------------------------------------
  let toastTimer = null;
  MTDS.toast = function (msg, isErr) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.className = "toast show" + (isErr ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = "toast"; }, 3200);
  };

  // ---- formatting ----------------------------------------------------------
  MTDS.fmt = function (v) {
    if (v === null || v === undefined || v === "") return '<span class="null">—</span>';
    return MTDS.esc(String(v));
  };
  MTDS.esc = function (s) {
    return String(s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  };
  MTDS.num = function (v, digits) {
    if (v === null || v === undefined || v === "" || isNaN(Number(v))) return MTDS.fmt(v);
    const n = Number(v);
    return Number.isInteger(n) ? n.toLocaleString()
      : n.toLocaleString(undefined, { maximumFractionDigits: digits == null ? 4 : digits });
  };
  MTDS.cycleTime = function (minutes) {
    if (minutes === null || minutes === undefined || minutes === "" ||
        !Number.isFinite(Number(minutes)) || Number(minutes) < 0) return MTDS.fmt(null);
    const value = Number(minutes);
    return MTDS.num(value < 1 ? value * 60 : value, 2) + (value < 1 ? " sec" : " min");
  };
  MTDS.dt = function (v) {
    if (!v) return '<span class="null">—</span>';
    const d = new Date(v);
    if (isNaN(d)) return MTDS.esc(String(v));
    return d.toISOString().slice(0, 19).replace("T", " ");
  };
  MTDS.resultBadge = function (r) {
    if (["PASSED", "PASS", "DONE"].includes(String(r || "").trim().toUpperCase())) return '<span class="badge badge-pass">Passed</span>';
    if (["FAILED", "FAIL"].includes(String(r || "").trim().toUpperCase())) return '<span class="badge badge-fail">Failed</span>';
    return '<span class="badge badge-neutral">' + MTDS.fmt(r) + "</span>";
  };

  // ---- dashboard/yield duration controls ---------------------------------
  MTDS.durationFilters = function (onApply) {
    let duration = "1";
    const from = document.getElementById("f_from");
    const to = document.getElementById("f_to");
    function localValue(date) {
      const pad = n => String(n).padStart(2, "0");
      return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate()) +
        "T" + pad(date.getHours()) + ":" + pad(date.getMinutes()) + ":" + pad(date.getSeconds());
    }
    const now = new Date();
    from.value = localValue(new Date(now.getTime() - 86400000));
    to.value = localValue(now);
    document.querySelectorAll("[data-duration]").forEach(button => {
      button.addEventListener("click", () => {
        duration = button.dataset.duration;
        document.querySelectorAll("[data-duration]").forEach(other => {
          const active = other === button;
          other.classList.toggle("btn-primary", active);
          other.setAttribute("aria-pressed", String(active));
        });
        ["customFromField", "customToField"].forEach(id => {
          document.getElementById(id).style.display = duration === "custom" ? "" : "none";
        });
        if (duration !== "custom") onApply();
      });
    });
    return {
      read() {
        if (duration === "custom") {
          const start = new Date(from.value), end = new Date(to.value);
          if (!from.value || !to.value || isNaN(start.getTime()) || isNaN(end.getTime()) || start > end) {
            MTDS.toast("Choose Datetime FROM and TO, with FROM before TO.", true);
            return null;
          }
          return { date_from: from.value, date_to: to.value };
        }
        const end = new Date();
        const start = new Date(end.getTime() - Number(duration) * 86400000);
        return { date_from: localValue(start), date_to: localValue(end) };
      },
    };
  };

  // ---- debounce ------------------------------------------------------------
  MTDS.debounce = function (fn, ms) {
    let t = null;
    return function () {
      const args = arguments, ctx = this;
      clearTimeout(t);
      t = setTimeout(() => fn.apply(ctx, args), ms || 300);
    };
  };

  // ---- loading overlay -----------------------------------------------------
  MTDS.loading = function (show, msg, sub) {
    const el = document.getElementById("loadOverlay");
    if (!el) return;
    if (show) {
      document.getElementById("loadMsg").textContent = msg || "Working…";
      document.getElementById("loadSub").textContent = sub || "";
      el.classList.add("show");
    } else {
      el.classList.remove("show");
    }
  };

  MTDS.fillSelect = function (sel, items, placeholder) {
    if (!sel) return;
    sel.innerHTML = "";
    const opt0 = document.createElement("option");
    opt0.value = ""; opt0.textContent = placeholder || "All";
    sel.appendChild(opt0);
    (items || []).forEach((it) => {
      const o = document.createElement("option");
      o.value = it; o.textContent = it;
      sel.appendChild(o);
    });
  };

  // Populate a <select> from items; if the list is empty (e.g. the parameter
  // lookup was disabled or timed out on a huge table), replace it with a
  // free-text <input> of the same id so the user can still type a value.
  // When the situation reverses — an empty list later gets populated by the
  // cascade — swap the <input> BACK to a <select> so the options actually
  // render (input elements ignore <option> children).
  MTDS.fillSelectOrText = function (sel, items, placeholder) {
    if (!sel) return sel;
    if (items && items.length) {
      // If the element is currently an <input> (because we previously had an
      // empty list and switched it), swap it back to a <select> so the
      // options will be rendered. Without this, fillSelect would append
      // <option>s into an <input>, where they're invisible — which is exactly
      // why the Parameter dropdown on the Trend page showed nothing even
      // after the cascade fetched the narrowed parameter list.
      if (sel.tagName === "INPUT") {
        const select = document.createElement("select");
        select.id = sel.id;
        select.className = sel.className;
        sel.parentNode.replaceChild(select, sel);
        MTDS.fillSelect(select, items, placeholder);
        return select;
      }
      MTDS.fillSelect(sel, items, placeholder);
      return sel;
    }
    if (sel.tagName === "INPUT") { sel.placeholder = placeholder || ""; return sel; }
    const input = document.createElement("input");
    input.type = "text";
    input.id = sel.id;
    input.placeholder = (placeholder || "Type a value") + " (type to filter)";
    input.className = sel.className;
    sel.parentNode.replaceChild(input, sel);
    return input;
  };

  // ---- column metadata cache ----------------------------------------------
  let _cols = null;
  MTDS.columns = async function () {
    if (_cols) return _cols;
    _cols = await MTDS.api("/api/meta/columns");
    return _cols;
  };

  // ---- generic sortable / column-aware data grid ---------------------------
  // opts: { table, columns, rows, numericCols, datetimeCols, oosPredicate,
  //         sortBy, sortDir, onSort }
  MTDS.renderGrid = function (mount, opts) {
    const cols = opts.columns;
    const numeric = new Set(opts.numericCols || []);
    const datetime = new Set(opts.datetimeCols || []);
    const linkCols = new Set(opts.linkCols || []);
    let html = '<div class="table-wrap"><table class="data"><thead><tr>';
    cols.forEach((c) => {
      let arr = "";
      if (opts.sortBy === c) arr = '<span class="arr">' + (opts.sortDir === "desc" ? "▼" : "▲") + "</span>";
      html += '<th data-col="' + MTDS.esc(c) + '">' + MTDS.esc(c) + arr + "</th>";
    });
    html += "</tr></thead><tbody>";
    if (!opts.rows.length) {
      html += '<tr><td colspan="' + cols.length + '" class="muted" style="text-align:center;padding:28px">No rows.</td></tr>';
    }
    opts.rows.forEach((r, ri) => {
      const oos = opts.oosPredicate && opts.oosPredicate(r);
      html += '<tr class="' + (oos ? "oos" : "") + '">';
      cols.forEach((c) => {
        const v = r[c];
        let cell, cls = "";
        if (opts.cellFormatters && typeof opts.cellFormatters[c] === "function") {
          cell = opts.cellFormatters[c](v, r);
          if (numeric.has(c)) cls = "num";
        }
        else if (c === "RESULT" || c === "STATUS") cell = MTDS.resultBadge(v);
        else if (datetime.has(c)) { cell = MTDS.dt(v); }
        else if (numeric.has(c)) { cell = MTDS.num(v); cls = "num"; }
        else cell = MTDS.fmt(v);
        if (linkCols.has(c) && v != null && v !== "") {
          cls += (cls ? " " : "") + "cell-link";
          cell = '<a class="grid-link" data-col="' + MTDS.esc(c) + '" data-row="' + ri +
                 '" href="#" title="Open run chart">' + cell + "</a>";
        }
        html += '<td class="' + cls + '">' + cell + "</td>";
      });
      html += "</tr>";
    });
    html += "</tbody></table></div>";
    mount.innerHTML = html;
    if (opts.onSort) {
      mount.querySelectorAll("th[data-col]").forEach((th) => {
        th.addEventListener("click", () => opts.onSort(th.getAttribute("data-col")));
      });
    }
    if (opts.onCellClick) {
      mount.querySelectorAll("a.grid-link").forEach((a) => {
        a.addEventListener("click", (e) => {
          e.preventDefault();
          const ri = parseInt(a.getAttribute("data-row"), 10);
          opts.onCellClick(a.getAttribute("data-col"), opts.rows[ri]);
        });
      });
    }
  };

  // ---- column picker -------------------------------------------------------
  MTDS.columnPicker = function (btn, allCols, selected, onChange) {
    const wrap = document.createElement("div");
    wrap.className = "colpick";
    btn.parentNode.insertBefore(wrap, btn);
    wrap.appendChild(btn);
    const menu = document.createElement("div");
    menu.className = "colpick-menu";
    wrap.appendChild(menu);
    function build() {
      menu.innerHTML = "";
      allCols.forEach((c) => {
        const lab = document.createElement("label");
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = selected.includes(c);
        cb.addEventListener("change", () => {
          if (cb.checked) { if (!selected.includes(c)) selected.push(c); }
          else { const i = selected.indexOf(c); if (i >= 0) selected.splice(i, 1); }
          onChange(selected.slice());
        });
        lab.appendChild(cb);
        lab.appendChild(document.createTextNode(c));
        menu.appendChild(lab);
      });
    }
    build();
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      menu.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
      if (!wrap.contains(e.target)) menu.classList.remove("open");
    });
    return { rebuild: build };
  };

  // ---- export triggers -----------------------------------------------------
  MTDS.exportUrl = function (params, fmt) {
    const p = Object.assign({}, params, { format: fmt });
    return "/api/export?" + MTDS.qs(p);
  };
  MTDS.download = function (url) { window.location.href = url; };
  MTDS.downloadRowsCsv = function (rows, columns, filename) {
    const escape = value => value === null || value === undefined ? "" : '"' + String(value).replace(/"/g, '""') + '"';
    const text = "\ufeff" + [columns.map(escape).join(","), ...rows.map(row => columns.map(column => escape(row[column])).join(","))].join("\r\n");
    const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a"); link.href = url; link.download = filename;
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };


  // ---- chart helpers -------------------------------------------------------
  MTDS.blue = {
    p900: "#0d2444", p700: "#1b3a6b", p600: "#1f4e8c", p500: "#2563b0",
    p400: "#3d82d6", p300: "#7bb0ec", p100: "#dbe9fb",
    pass: "#1a8f5a", fail: "#c8323a", warn: "#b5791a",
  };
  MTDS.chartDefaults = function () {
    if (!window.Chart) return;
    Chart.defaults.font.family = "'IBM Plex Sans', system-ui, sans-serif";
    Chart.defaults.font.size = 11.5;
    Chart.defaults.color = "#3a4a60";
    Chart.defaults.plugins.legend.labels.boxWidth = 12;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
  };
  MTDS.exportChartPNG = function (chart, name) {
    const a = document.createElement("a");
    a.href = chart.toBase64Image();
    a.download = (name || "chart") + ".png";
    a.click();
  };

  // heat color: pass% -> red(0) .. amber(90) .. green(100)
  MTDS.heatColor = function (pct) {
    if (pct === null || pct === undefined) return "var(--paper-2)";
    const p = Math.max(0, Math.min(100, pct));
    // interpolate red->amber->green
    let r, g, b;
    if (p < 85) { // red to amber across 0..85
      const t = p / 85; r = 200; g = Math.round(50 + 121 * t); b = 58;
    } else { // amber to green across 85..100
      const t = (p - 85) / 15; r = Math.round(200 - 174 * t); g = Math.round(171 - 28 * t); b = Math.round(58 + 32 * t);
    }
    return "rgb(" + r + "," + g + "," + b + ")";
  };

  // backend badge
  MTDS.initBadge = async function () {
    try {
      const h = await MTDS.api("/api/health");
      MTDS._backend = h.backend;
      const el = document.getElementById("backendBadge");
      if (el) el.textContent = h.backend === "oracle" ? "Live TDS" : "fixture · Mockup TDS";
    } catch (e) { /* ignore */ }
  };

  window.MTDS = MTDS;
  document.addEventListener("DOMContentLoaded", function () {
    MTDS.chartDefaults();
    MTDS.initBadge();
  });
})();
