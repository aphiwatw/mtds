const binningConfig = JSON.parse(document.getElementById("binning-config").textContent);
let binningCharts = {}, binningRequest = 0, appliedBinningFilters = null, binningProductSnapshot = [], binningAllProducts = [];
const binValue = id => document.getElementById(id).value;
function setBinningState(message) {
  const state = document.getElementById("binState");
  state.textContent = message;
  state.style.display = message ? "" : "none";
}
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
  binningAllProducts = data.products || [];
  const groupSelect = document.getElementById("binGenericFilter");
  const previousGroup = groupSelect.value;
  const groups = [...new Set(binningAllProducts.map(row => row.generic_product_id || "__none__"))]
    .sort((left, right) => left.localeCompare(right));
  groupSelect.replaceChildren(new Option("All groups", ""));
  groups.forEach(group => groupSelect.add(new Option(group === "__none__" ? "(no generic ID)" : group, group)));
  groupSelect.value = groups.includes(previousGroup) ? previousGroup : "";
  groupSelect.disabled = !groups.length;
  renderBinningProductChart();
}
function renderBinningProductChart() {
  const group = document.getElementById("binGenericFilter").value;
  const products = binningAllProducts.filter(row => {
    const rowGroup = row.generic_product_id || "__none__";
    return !group || rowGroup === group;
  });
  binningProductSnapshot = products;
  clearBinningChart("binProducts");
  document.getElementById("binProductsCanvasWrap").style.height = Math.max(260, products.length * 30) + "px";
  const xrefVersions = [...new Set(binningAllProducts.map(row => row.current_version).filter(value => value != null))];
  document.getElementById("binXrefVersion").textContent = xrefVersions.length
    ? "Current Product Line version: " + xrefVersions.join(", ") : "No current Product Line version data";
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
      return row.pass_rate == null ? "No serials in this generic group" : row.pass_rate + "% (" + row.pass_count + "/" + row.total_count + " serials) · " + row.incomplete_count + " incomplete";
    } } } } }, [rateLabels]);
  }
  document.getElementById("binProductsCsv").disabled = !products.length || !appliedBinningFilters;
  document.getElementById("binProductsPng").disabled = !products.length || !binningCharts.binProducts || !appliedBinningFilters;
}
async function loadBinning() {
  const filters = binningFilters();
  if (!filters) return;
  appliedBinningFilters = null;
  const request = ++binningRequest;
  document.getElementById("binApply").disabled = true;
  setBinningState("Loading binning data for the selected filters...");
  document.getElementById("binExport").disabled = true;
  document.getElementById("binProductsCsv").disabled = true;
  document.getElementById("binProductsPng").disabled = true;
  let data;
  try { data = await MTDS.api("/api/binning/dashboard?" + MTDS.qs(filters)); }
  catch (error) {
    if (request === binningRequest) {
      document.getElementById("binApply").disabled = !binValue("binFamily");
      setBinningState("The query failed. Check the selected filters or database access, then apply again.");
    }
    return;
  }
  if (request !== binningRequest) return;
  document.getElementById("binApply").disabled = !binValue("binFamily");
  appliedBinningFilters = Object.assign({}, filters);
  setBinningState("");
  const summary = data.summary || {};
  document.getElementById("binEvents").textContent = MTDS.num(summary.serials || 0);
  document.getElementById("binPassed").textContent = MTDS.num(summary.passed_serials || 0);
  document.getElementById("binDenominator").textContent = MTDS.num(summary.passed_serials || 0) + " / " + MTDS.num(summary.completed_serials || 0) + " completed serials";
  document.getElementById("binYield").textContent = summary.yield == null ? "—" : MTDS.num(summary.yield, 1) + "%";
  document.getElementById("binIncomplete").textContent = MTDS.num(summary.unresolved_serials || 0) + " unresolved serial(s) excluded from yield denominator.";
  showBinningCharts(data);
  document.getElementById("binExport").disabled = !(summary.serials > 0);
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
document.getElementById("binGenericFilter").addEventListener("change", renderBinningProductChart);
function markBinningFiltersDirty() {
  appliedBinningFilters = null;
  binningProductSnapshot = [];
  document.getElementById("binExport").disabled = true;
  document.getElementById("binProductsCsv").disabled = true;
  document.getElementById("binProductsPng").disabled = true;
  document.getElementById("binApply").disabled = !binValue("binFamily");
  setBinningState(binValue("binFamily")
    ? "Filters changed. Click Apply to query this product line and date scope."
    : "Choose a product line, set dates and click Apply to query binning data.");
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
    XREF_VERSION: product.current_version, SERIAL_FILTER: filters.serials,
    JDE_PRODUCT_ID: product.jde_product_id, GENERIC_PRODUCT_ID: product.generic_product_id,
    PASS_SERIAL_COUNT: product.pass_count, TOTAL_GROUP_SERIAL_COUNT: product.total_count,
    PASS_OF_TOTAL: product.pass_count + " of " + product.total_count,
    PASS_RATE_PERCENT: product.pass_rate, FAIL_SERIAL_COUNT: product.fail_count,
    INCOMPLETE_SERIAL_COUNT: product.incomplete_count,
  }));
  const columns = ["PRODUCT_LINE", "DATE_FROM", "DATE_TO", "XREF_VERSION", "SERIAL_FILTER", "JDE_PRODUCT_ID", "GENERIC_PRODUCT_ID",
    "PASS_SERIAL_COUNT", "TOTAL_GROUP_SERIAL_COUNT", "PASS_OF_TOTAL", "PASS_RATE_PERCENT",
    "FAIL_SERIAL_COUNT", "INCOMPLETE_SERIAL_COUNT"];
  MTDS.downloadRowsCsv(rows, columns, "liteview_binning_jde_product_pass_rate.csv");
});
document.getElementById("binProductsPng").addEventListener("click", () => {
  if (binningCharts.binProducts) MTDS.exportChartPNG(binningCharts.binProducts, "liteview_binning_jde_product_pass_rate");
});
document.getElementById("binSerials").addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); loadBinning(); }
});
document.getElementById("binApply").disabled = true;
