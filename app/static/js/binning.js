const binningConfig = JSON.parse(document.getElementById("binning-config").textContent);
let binningCharts = {}, binningRequest = 0, appliedBinningFilters = null, binningProductSnapshot = [];
let binningRowsCapped = false;
const binValue = id => document.getElementById(id).value;
const localDay = date => {
  const pad = value => String(value).padStart(2, "0");
  return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
};
function binningFilters() {
  if (!binValue("binFamily")) {
    MTDS.toast("Choose a product line before applying filters.", true);
    return null;
  }
  const mode = binValue("binDateMode");
  const from = mode === "day" ? binValue("binDay") : binValue("binFrom");
  const to = mode === "day" ? from : binValue("binTo");
  if (!from || !to || from > to) {
    MTDS.toast("Choose valid dates, with From on or before To.", true);
    return null;
  }
  return { family: binValue("binFamily"), date_from: from, date_to: to,
    serials: document.getElementById("binSerials").value.trim(), status: binValue("binStatus") };
}
function binningChart(id, type, data, options, plugins = []) {
  if (binningCharts[id]) binningCharts[id].destroy();
  binningCharts[id] = new Chart(document.getElementById(id), {
    type, data, plugins, options: Object.assign({ responsive: true, maintainAspectRatio: false }, options || {})
  });
}
function clearBinningChart(id) {
  if (binningCharts[id]) { binningCharts[id].destroy(); delete binningCharts[id]; }
}
function showBinningRecords(data) {
  const host = document.getElementById("binRecordHost");
  const search = document.getElementById("binTableSearch");
  const rows = data.records || [];
  binningRowsCapped = Boolean(data.capped);
  search.value = "";
  if (!rows.length) {
    search.disabled = true;
    document.getElementById("binRecordMeta").textContent = "";
    host.innerHTML = '<div class="hint">No binning results match these filters.</div>';
    return;
  }
  search.disabled = false;
  const body = rows.map(row => {
    const status = String(row.BINH_STATUS || "").trim().toUpperCase();
    const badge = ["PASS", "P"].includes(status) ? "badge-pass" :
      ["FAIL", "F"].includes(status) ? "badge-fail" : "badge-neutral";
    const label = ({ P: "Pass", F: "Fail", D: "Incomplete data" })[status] || row.BINH_STATUS || "—";
    const searchable = [row.SERIAL_NO, row.JDE_PRODUCT_ID, row.BINH_BIN_DATETIME,
      row.BIN_SEQ_NO, row.BINH_STATUS, row.BIN_RULE].map(value => value == null ? "" : String(value)).join(" ").toLowerCase();
    return '<tr data-search="' + MTDS.esc(searchable) + '"><td>' + MTDS.fmt(row.SERIAL_NO) + '</td><td>' + MTDS.fmt(row.JDE_PRODUCT_ID) +
      '</td><td>' + MTDS.dt(row.BINH_BIN_DATETIME) + '</td><td>' + MTDS.fmt(row.BIN_SEQ_NO) +
      '</td><td><span class="badge ' + badge + '">' + MTDS.esc(label) + '</span></td><td class="rule-col">' +
      MTDS.fmt(row.BIN_RULE) + '</td></tr>';
  }).join("");
  host.innerHTML = '<div class="table-wrap"><table class="data"><thead><tr><th>Serial Number</th><th>JDE Product Type</th>' +
    '<th>Binning Date/Time</th><th>Bin Sequence</th><th>Result</th><th>Rule Detail</th></tr></thead><tbody>' +
    body + '<tr id="binSearchEmpty" style="display:none"><td colspan="6" class="hint">No loaded rows match this search.</td></tr></tbody></table></div>' + (data.capped
      ? '<div class="warn-banner">The table is limited to ' + data.row_cap + ' rows. CSV export includes all matching results.</div>' : '');
  filterBinningTable();
}
function filterBinningTable() {
  const query = document.getElementById("binTableSearch").value.trim().toLowerCase();
  const rows = document.querySelectorAll("#binRecordHost tbody tr[data-search]");
  if (!rows.length) return;
  let visible = 0;
  rows.forEach(row => {
    const match = !query || row.dataset.search.includes(query);
    row.style.display = match ? "" : "none";
    if (match) visible++;
  });
  const empty = document.getElementById("binSearchEmpty");
  if (empty) empty.style.display = visible ? "none" : "";
  let summary = query ? visible + " matching of " + rows.length + " loaded rows" : rows.length + " loaded rows";
  if (binningRowsCapped) summary += " (table capped; CSV includes all matches)";
  document.getElementById("binRecordMeta").textContent = summary;
}
function showBinningCharts(data) {
  const daily = data.daily || [];
  clearBinningChart("binDaily");
  if (daily.length) {
    binningChart("binDaily", "line", { labels: daily.map(row => row.day), datasets: [{
      label: "Yield", data: daily.map(row => row.yield), borderColor: MTDS.blue.p700,
      backgroundColor: MTDS.blue.p700, pointRadius: 3, tension: 0, spanGaps: false
    }] }, { scales: {
      x: { offset: true, title: { display: true, text: "Binning date" } },
      y: { min: 0, max: 100, title: { display: true, text: "Yield (%)" }, ticks: { callback: value => value + "%" } }
    }, plugins: { legend: { display: false }, tooltip: { callbacks: { label: context => {
      const row = daily[context.dataIndex];
      return row.yield == null ? "No completed serials" : row.yield + "% (" + row.passed_serials + "/" + row.completed_serials + " serials)";
    } } } } });
  }
  const products = data.products || [];
  clearBinningChart("binProducts");
  if (products.length) {
    const rateLabels = {
      id: "binningProductRateLabels",
      afterDatasetsDraw(chart) {
        const ctx = chart.ctx;
        const bars = chart.getDatasetMeta(0).data;
        ctx.save();
        ctx.font = "600 11px Segoe UI, Arial, sans-serif";
        bars.forEach((bar, index) => {
          const rate = products[index].pass_rate;
          const label = rate == null ? "N/A" : MTDS.num(rate, 1) + "%";
          ctx.textAlign = "left";
          ctx.textBaseline = "middle";
          ctx.fillStyle = "#26384d";
          const x = rate == null ? chart.chartArea.left + 6 : bar.x + 7;
          ctx.fillText(label, x, bar.y);
        });
        ctx.restore();
      }
    };
    binningChart("binProducts", "bar", { labels: products.map(row => row.jde_product_id || "(no JDE product)"), datasets: [{
      label: "Pass rate", data: products.map(row => row.pass_rate),
      backgroundColor: "#67b36b",
      borderRadius: 3, barPercentage: 0.72, categoryPercentage: 0.8
    }] }, { indexAxis: "y", layout: { padding: { right: 42 } }, scales: {
      x: { min: 0, max: 100, grid: { display: false }, border: { display: false }, ticks: { display: false } },
      y: { ticks: { autoSkip: false }, grid: { display: false }, border: { display: false } }
    }, plugins: { legend: { display: false }, tooltip: { callbacks: { label: context => {
      const row = products[context.dataIndex];
      return row.pass_rate == null ? "No resolved serials" : row.pass_rate + "% (" + row.pass_count + "/" + row.resolved_count + " serials) · " + row.incomplete_count + " incomplete";
    } } } } }, [rateLabels]);
  }
}
async function loadBinning() {
  const filters = binningFilters();
  if (!filters) return;
  appliedBinningFilters = null;
  const request = ++binningRequest;
  document.getElementById("binApply").disabled = true;
  document.getElementById("binState").textContent = "Loading binning data for the selected filters...";
  document.getElementById("binRecordHost").innerHTML = '<div class="loading"><span class="spinner"></span>Loading binning results...</div>';
  document.getElementById("binExport").disabled = true;
  document.getElementById("binProductsCsv").disabled = true;
  document.getElementById("binProductsPng").disabled = true;
  let data;
  try { data = await MTDS.api("/api/binning/dashboard?" + MTDS.qs(filters)); }
  catch (error) {
    if (request === binningRequest) {
      document.getElementById("binRecordHost").innerHTML = '<div class="muted">' + MTDS.esc(error.message) + '</div>';
      document.getElementById("binApply").disabled = !binValue("binFamily");
      document.getElementById("binState").textContent = "The query failed. Check the selected filters or database access, then apply again.";
    }
    return;
  }
  if (request !== binningRequest) return;
  document.getElementById("binApply").disabled = !binValue("binFamily");
  appliedBinningFilters = Object.assign({}, filters);
  document.getElementById("binState").textContent = "Showing results for the applied filters.";
  const summary = data.summary || {};
  document.getElementById("binEvents").textContent = MTDS.num(summary.serials || 0);
  document.getElementById("binPassed").textContent = MTDS.num(summary.passed_serials || 0);
  document.getElementById("binDenominator").textContent = MTDS.num(summary.passed_serials || 0) + " / " + MTDS.num(summary.completed_serials || 0) + " completed serials";
  document.getElementById("binYield").textContent = summary.yield == null ? "—" : MTDS.num(summary.yield, 1) + "%";
  document.getElementById("binIncomplete").textContent = MTDS.num(summary.unresolved_serials || 0) + " unresolved serial(s) excluded from yield denominator.";
  showBinningCharts(data);
  showBinningRecords(data);
  document.getElementById("binExport").disabled = !(data.records || []).length;
  binningProductSnapshot = data.products || [];
  const hasProducts = binningProductSnapshot.length > 0;
  document.getElementById("binProductsCsv").disabled = !hasProducts;
  document.getElementById("binProductsPng").disabled = !hasProducts || !binningCharts.binProducts;
}

MTDS.fillSelect(document.getElementById("binFamily"), binningConfig.families, "Select a product line");
const now = new Date();
const latestDay = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
document.getElementById("binDay").value = localDay(latestDay);
document.getElementById("binTo").value = localDay(latestDay);
const weekStart = new Date(latestDay.getFullYear(), latestDay.getMonth(), latestDay.getDate() - 6);
document.getElementById("binFrom").value = localDay(weekStart);
document.getElementById("binDateMode").addEventListener("change", () => {
  const range = binValue("binDateMode") === "range";
  document.getElementById("binDayField").style.display = range ? "none" : "";
  document.getElementById("binFromField").style.display = range ? "" : "none";
  document.getElementById("binToField").style.display = range ? "" : "none";
  markBinningFiltersDirty();
});
document.getElementById("binApply").addEventListener("click", loadBinning);
function markBinningFiltersDirty() {
  appliedBinningFilters = null;
  binningProductSnapshot = [];
  document.getElementById("binExport").disabled = true;
  document.getElementById("binProductsCsv").disabled = true;
  document.getElementById("binProductsPng").disabled = true;
  document.getElementById("binApply").disabled = !binValue("binFamily");
  document.getElementById("binState").textContent = binValue("binFamily")
    ? "Filters changed. Click Apply to query this product line and date scope."
    : "Choose a product line, set dates and click Apply to query binning data.";
}
document.querySelectorAll("#binFamily, #binStatus, #binDay, #binFrom, #binTo, #binSerials").forEach(control => {
  control.addEventListener("change", markBinningFiltersDirty);
  control.addEventListener("input", markBinningFiltersDirty);
});
document.getElementById("binExport").addEventListener("click", () => {
  if (appliedBinningFilters) MTDS.download("/api/binning/export.csv?" + MTDS.qs(appliedBinningFilters));
});
document.getElementById("binProductsCsv").addEventListener("click", () => {
  if (!appliedBinningFilters || !binningProductSnapshot.length) return;
  const filters = appliedBinningFilters;
  const rows = binningProductSnapshot.map(product => ({
    PRODUCT_LINE: filters.family, DATE_FROM: filters.date_from, DATE_TO: filters.date_to,
    SERIAL_FILTER: filters.serials, JDE_PRODUCT_ID: product.jde_product_id,
    PASS_SERIAL_COUNT: product.pass_count, TOTAL_RESOLVED_SERIAL_COUNT: product.resolved_count,
    PASS_OF_TOTAL: product.pass_count + " of " + product.resolved_count,
    PASS_RATE_PERCENT: product.pass_rate, FAIL_SERIAL_COUNT: product.fail_count,
    INCOMPLETE_SERIAL_COUNT: product.incomplete_count,
  }));
  const columns = ["PRODUCT_LINE", "DATE_FROM", "DATE_TO", "SERIAL_FILTER", "JDE_PRODUCT_ID",
    "PASS_SERIAL_COUNT", "TOTAL_RESOLVED_SERIAL_COUNT", "PASS_OF_TOTAL", "PASS_RATE_PERCENT",
    "FAIL_SERIAL_COUNT", "INCOMPLETE_SERIAL_COUNT"];
  MTDS.downloadRowsCsv(rows, columns, "liteview_binning_jde_product_pass_rate.csv");
});
document.getElementById("binProductsPng").addEventListener("click", () => {
  if (binningCharts.binProducts) MTDS.exportChartPNG(binningCharts.binProducts, "liteview_binning_jde_product_pass_rate");
});
document.getElementById("binTableSearch").addEventListener("input", filterBinningTable);
document.getElementById("binSerials").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); loadBinning(); }
});
document.getElementById("binApply").disabled = true;
