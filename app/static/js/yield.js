const yieldConfig = JSON.parse(document.getElementById("yield-config").textContent);
let charts = {}, group = "day", paretoBy = "operation", appliedYieldFilters = null;
let matrixSnapshot = null, paretoSnapshot = null, fpySnapshot = null;
const yieldRequests = { matrix: 0, pareto: 0, fpy: 0 };
const val = id => document.getElementById(id).value;
const durationFilter = MTDS.durationFilters(loadAll);
function filters() { const period = durationFilter.read(); return period && Object.assign({ family: val("f_family") }, period); }
function mkChart(id, type, data, options) {
  if (charts[id]) charts[id].destroy();
  charts[id] = new Chart(document.getElementById(id), { type, data, options: Object.assign({ responsive: true, maintainAspectRatio: false }, options || {}) });
}
async function loadMatrix(base = appliedYieldFilters || filters()) {
  if (!base) return;
  const request = ++yieldRequests.matrix, selectedGroup = group;
  matrixSnapshot = null; document.getElementById("matrixCsv").disabled = true;
  let data;
  try { data = await MTDS.api("/api/yield/matrix?" + MTDS.qs(Object.assign({}, base, { group: selectedGroup }))); }
  catch (error) { if (request === yieldRequests.matrix) { document.getElementById("heat").textContent = error.message; MTDS.toast(error.message, true); } return; }
  if (request !== yieldRequests.matrix) return;
  matrixSnapshot = { data, filters: Object.assign({}, base), group: selectedGroup };
  document.getElementById("matrixCsv").disabled = !data.matrix.length;
  const host = document.getElementById("heat");
  if (!data.matrix.length) { host.textContent = "No data for these filters."; return; }
  let html = '<table class="heat"><thead><tr><th class="op">Operation</th>';
  data.columns.forEach(column => html += "<th>" + MTDS.esc(selectedGroup === "day" ? column.slice(5) : column) + "</th>");
  html += "</tr></thead><tbody>";
  data.matrix.forEach(row => {
    html += '<tr><th class="op">' + MTDS.esc(row.operation) + "</th>";
    row.cells.forEach(cell => {
      html += !cell.total ? '<td class="empty">-</td>' : '<td style="background:' + MTDS.heatColor(cell.pass_rate) + '" title="' + cell.passed + '/' + cell.total + '">' + cell.pass_rate + '</td>';
    });
    html += "</tr>";
  });
  host.innerHTML = html + "</tbody></table>";
}
async function loadPareto(base = appliedYieldFilters || filters()) {
  if (!base) return;
  const request = ++yieldRequests.pareto, selectedBy = paretoBy;
  paretoSnapshot = null; document.getElementById("paretoCsv").disabled = true;
  let data;
  try { data = await MTDS.api("/api/yield/pareto?" + MTDS.qs(Object.assign({}, base, { by: selectedBy }))); }
  catch (error) { if (request === yieldRequests.pareto) MTDS.toast(error.message, true); return; }
  if (request !== yieldRequests.pareto) return;
  paretoSnapshot = { data, filters: Object.assign({}, base), by: selectedBy };
  document.getElementById("paretoCsv").disabled = !data.items.length;
  const items = data.items.slice(0, 12);
  mkChart("pareto", "bar", { labels: items.map(item => item.key), datasets: [
    { type: "bar", label: "Failures", data: items.map(item => item.failures), backgroundColor: MTDS.blue.fail, borderRadius: 3, yAxisID: "y", order: 2 },
    { type: "line", label: "Cumulative %", data: items.map(item => item.cumulative_pct), borderColor: MTDS.blue.p700, yAxisID: "y1", tension: .2, pointRadius: 2, order: 1 },
  ] }, { scales: { y: { position: "left" }, y1: { position: "right", min: 0, max: 100, grid: { drawOnChartArea: false }, ticks: { callback: value => value + "%" } } } });
}
async function loadFPY(base = appliedYieldFilters || filters()) {
  if (!base) return;
  const request = ++yieldRequests.fpy;
  fpySnapshot = null; document.getElementById("fpyCsv").disabled = true;
  let data;
  try { data = await MTDS.api("/api/dashboard?" + MTDS.qs(base)); }
  catch (error) { if (request === yieldRequests.fpy) MTDS.toast(error.message, true); return; }
  if (request !== yieldRequests.fpy) return;
  const rows = data.first_pass_yield_by_op;
  fpySnapshot = { rows, filters: Object.assign({}, base) };
  document.getElementById("fpyCsv").disabled = !rows.length;
  mkChart("fpy", "bar", { labels: rows.map(row => row.operation), datasets: [
    { label: "First-pass %", data: rows.map(row => row.first_pass), backgroundColor: MTDS.blue.p300, borderRadius: 3 },
    { label: "Final %", data: rows.map(row => row.final_yield), backgroundColor: MTDS.blue.p600, borderRadius: 3 },
  ] }, { indexAxis: "y", scales: { x: { min: 0, max: 100, ticks: { callback: value => value + "%" } } } });
}
function loadAll() {
  const base = filters(); if (!base) return;
  appliedYieldFilters = Object.assign({}, base);
  document.getElementById("yieldRawCsv").disabled = false;
  loadMatrix(base); loadPareto(base); loadFPY(base);
}
function withPeriod(row, selected) { return Object.assign({ PRODUCTFAMILYNAME: selected.family || "All configured families", FROM: selected.date_from, TO: selected.date_to }, row); }
function exportYieldRows(rows, filename) { if (rows.length) MTDS.downloadRowsCsv(rows, Object.keys(rows[0]), filename); }
function bindChips(id, key, setter) {
  document.querySelectorAll("#" + id + " .chip").forEach(chip => chip.addEventListener("click", () => {
    document.querySelectorAll("#" + id + " .chip").forEach(other => other.classList.remove("active"));
    chip.classList.add("active"); setter(chip.dataset[key]);
  }));
}
MTDS.fillSelect(document.getElementById("f_family"), yieldConfig.families, "All configured families");
bindChips("groupChips", "group", value => { group = value; loadMatrix(); });
bindChips("paretoChips", "by", value => { paretoBy = value; loadPareto(); });
document.getElementById("applyBtn").addEventListener("click", loadAll);
document.getElementById("matrixCsv").addEventListener("click", () => {
  if (!matrixSnapshot) return;
  const { data, filters: selected, group: selectedGroup } = matrixSnapshot;
  const rows = [];
  data.matrix.forEach(row => row.cells.forEach((cell, index) => rows.push(withPeriod({ OPERATIONNAME: row.operation, GROUP_BY: selectedGroup, GROUP: data.columns[index], TOTAL: cell.total, PASSED: cell.passed, PASS_RATE_PERCENT: cell.pass_rate }, selected))));
  exportYieldRows(rows, "liteview_yield_matrix.csv");
});
document.getElementById("paretoCsv").addEventListener("click", () => {
  if (!paretoSnapshot) return;
  const { data, filters: selected, by } = paretoSnapshot;
  exportYieldRows(data.items.map(item => withPeriod({ GROUP_BY: by, GROUP: item.key, FAILURES: item.failures, CUMULATIVE_PERCENT: item.cumulative_pct }, selected)), "liteview_failure_pareto.csv");
});
document.getElementById("fpyCsv").addEventListener("click", () => {
  if (!fpySnapshot) return;
  const { rows, filters: selected } = fpySnapshot;
  exportYieldRows(rows.map(row => withPeriod({ OPERATIONNAME: row.operation, UNITS: row.units, FIRST_PASS_PERCENT: row.first_pass, FINAL_YIELD_PERCENT: row.final_yield }, selected)), "liteview_first_final_yield.csv");
});
document.getElementById("yieldRawCsv").addEventListener("click", async () => {
  if (!appliedYieldFilters) return;
  const button = document.getElementById("yieldRawCsv"), note = document.getElementById("yieldExportNote");
  const selected = Object.assign({}, appliedYieldFilters);
  button.disabled = true; note.textContent = "Preparing raw run data...";
  try {
    const response = await fetch("/api/yield/raw.csv?" + MTDS.qs(selected));
    if (!response.ok) { const error = await response.json(); throw new Error(error.error || "Export failed."); }
    const capped = response.headers.get("X-Result-Capped") === "true";
    const url = URL.createObjectURL(await response.blob()), link = document.createElement("a");
    link.href = url; link.download = "liteview_yield_test_runs.csv";
    document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    note.textContent = capped ? "Exported the latest " + yieldConfig.row_cap + " matching runs. More matches exist; narrow the period for a complete export." : "Raw run CSV exported for the applied family and period.";
  } catch (error) { note.textContent = error.message; MTDS.toast(error.message, true); }
  finally { button.disabled = false; }
});
document.querySelectorAll("[data-png]").forEach(button => button.addEventListener("click", () => { if (charts[button.dataset.png]) MTDS.exportChartPNG(charts[button.dataset.png], button.dataset.png); }));
document.getElementById("heat").textContent = "Choose a product family and period, then click Apply or a duration button.";
