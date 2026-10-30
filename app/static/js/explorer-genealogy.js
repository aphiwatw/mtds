/* Exact module/chip lookups; optional operation attributes load on expansion. */
let moduleLookupRequest = 0, chipLookupRequest = 0;
function explorerRecordFields(row, columns) {
  return '<table class="data explorer-info explorer-fields"><thead><tr><th>Field</th><th>Value</th></tr></thead><tbody>' +
    columns.map(column => '<tr><th scope="row">' + MTDS.esc(column) + '</th><td style="overflow-wrap:anywhere">' +
      (/DATE$|TIME$/.test(column) ? MTDS.dt(row[column]) : MTDS.fmt(row[column])) + '</td></tr>').join("") + '</tbody></table>';
}
async function loadModuleGenealogy(serial) {
  const current = ++moduleLookupRequest;
  ++chipLookupRequest;
  const section = document.getElementById("componentGenealogy"), links = document.getElementById("componentLinks");
  const detail = document.getElementById("componentDetail");
  section.style.display = ""; links.textContent = "Loading module / chip genealogy..."; detail.innerHTML = "";
  try {
    const data = await MTDS.api("/api/explorer/components?" + MTDS.qs({ serial }), { noWheel: true });
    if (current !== moduleLookupRequest) return;
    const chips = new Map();
    data.rows.forEach(row => { if (row.SERIAL_NUMBER && !chips.has(row.SERIAL_NUMBER)) chips.set(row.SERIAL_NUMBER, row); });
    if (!chips.size) { links.textContent = "No chip mapping recorded for module " + serial + "."; return; }
    links.innerHTML = '<div class="hint" style="margin-bottom:8px">Module <b>' + MTDS.esc(serial) + '</b>. Select a CHIP SN to view its sub-component test data.</div>' +
      '<div style="overflow-x:auto"><table class="data explorer-info"><thead><tr><th>Module SN</th><th>CHIP SN</th><th>Component part number</th><th>Wafer</th><th>Ship date</th></tr></thead><tbody>' +
      Array.from(chips.values()).map((row, index) => '<tr><td>' + MTDS.fmt(row.LOT_NO) + '</td><td><button type="button" class="btn btn-ghost" data-chip-index="' + index + '" aria-pressed="false">' + MTDS.esc(row.SERIAL_NUMBER) + '</button></td><td>' + MTDS.fmt(row.COC_PARTNUMBER) + '</td><td>' + MTDS.fmt(row.WAFERID) + '</td><td>' + MTDS.dt(row.SHIP_DATE) + '</td></tr>').join("") + '</tbody></table></div>' +
      (data.capped ? '<div class="warn-banner">Genealogy is limited to ' + data.row_cap + ' matching records.</div>' : '');
    const chipRows = Array.from(chips.values());
    links.querySelectorAll("[data-chip-index]").forEach(button => button.addEventListener("click", async () => {
      const selected = ++chipLookupRequest, row = chipRows[Number(button.dataset.chipIndex)];
      links.querySelectorAll("[data-chip-index]").forEach(other => other.setAttribute("aria-pressed", String(other === button)));
      detail.textContent = "Loading test data for CHIP SN " + row.SERIAL_NUMBER + "...";
      try {
        const result = await MTDS.api("/api/explorer/components?" + MTDS.qs({ serial, chip: row.SERIAL_NUMBER }), { noWheel: true });
        if (current !== moduleLookupRequest || selected !== chipLookupRequest) return;
        if (!result.rows.length) { detail.textContent = "No sub-component test records found for this module and chip."; return; }
        detail.innerHTML = '<h4>CHIP SN ' + MTDS.esc(row.SERIAL_NUMBER) + ' - sub-component test data</h4><div class="hint" style="margin-bottom:8px">Source: TDSMES.d_staging_diode_data. ' + result.rows.length + ' matching record(s).</div>' +
          (result.capped ? '<div class="warn-banner">Showing up to ' + result.row_cap + ' matching records.</div>' : '') +
          result.rows.map((record, index) => '<details' + (index === 0 ? ' open' : '') + '><summary>Record ' + (index + 1) + ' / Ship date: ' + MTDS.dt(record.SHIP_DATE) + '</summary><div style="overflow-x:auto">' + explorerRecordFields(record, result.columns) + '</div></details>').join("");
      } catch (error) { if (current === moduleLookupRequest && selected === chipLookupRequest) detail.textContent = "Could not load chip data: " + error.message + ". Select the chip to retry."; }
    }));
  } catch (error) { if (current === moduleLookupRequest) links.textContent = "Could not load module / chip genealogy: " + error.message + ". Search again to retry."; }
}
async function loadOperationMisc(headerId, host) {
  host.textContent = "Loading operation information...";
  try {
    const data = await MTDS.api("/api/explorer/runs/" + headerId + "/misc", { noWheel: true });
    if (!data.rows.length) { host.innerHTML = ""; return; }
    host.innerHTML = '<div style="margin-bottom:16px"><h4>Operation information</h4>' +
      '<div style="overflow-x:auto"><table class="data explorer-info"><thead><tr><th>Description</th><th>Value</th><th>Additional fields</th></tr></thead><tbody>' +
      data.rows.map(row => '<tr><td>' + MTDS.fmt(row.MISCDESC) + '</td><td>' + MTDS.fmt(row.MISCVALUE) + '</td><td><details><summary>View all fields</summary>' + explorerRecordFields(row, data.columns) + '</details></td></tr>').join("") + '</tbody></table></div>' +
      (data.capped ? '<div class="warn-banner">Operation information is limited to ' + data.row_cap + ' records.</div>' : '') + '</div>';
  } catch (error) {
    host.innerHTML = '<div class="muted">Could not load operation information: ' + MTDS.esc(error.message) + '</div><button class="btn" type="button">Retry operation information</button>';
    host.querySelector("button").addEventListener("click", () => loadOperationMisc(headerId, host));
  }
}
