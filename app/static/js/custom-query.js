/* Custom Query: explicit execution, typed binds, bounded result rendering. */
const CANON = JSON.parse(document.getElementById("canonical-data").textContent);
const QUERY_SCHEMA = JSON.parse(document.getElementById("query-schema").textContent);
const SAVED_KEY = "mtds_saved_queries";
let queryRows = [], queryColumns = [], queryPage = 1, querySort = null, querySortDir = "asc", queryRunning = false;
const queryEl = id => document.getElementById(id);

function queryStatus(text, error) {
  queryEl("validity").textContent = text;
  queryEl("validity").style.color = error ? "var(--fail)" : "var(--pass)";
}
function setSql(sql, binds) {
  queryEl("sql").value = sql;
  if (binds !== undefined) queryEl("binds").value = JSON.stringify(binds, null, 2);
  queryStatus("", false);
}
function queryPayload() {
  const sql = queryEl("sql").value.trim();
  if (!sql) throw new Error("Enter a SELECT statement.");
  let binds;
  try { binds = JSON.parse(queryEl("binds").value || "{}"); }
  catch (error) { throw new Error("Bind parameters must be valid JSON."); }
  if (!binds || Array.isArray(binds) || typeof binds !== "object") throw new Error("Bind parameters must be a JSON object.");
  const limit = Number(queryEl("queryLimit").value), timeout = Number(queryEl("queryTimeout").value);
  if (!Number.isInteger(limit) || limit < 1 || limit > Number(queryEl("queryLimit").max)) throw new Error("Choose a row limit between 1 and " + queryEl("queryLimit").max + ".");
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > Number(queryEl("queryTimeout").max)) throw new Error("Choose a timeout between 1 and " + queryEl("queryTimeout").max + " seconds.");
  return { sql, binds, limit, timeout_secs: timeout };
}
async function validate() {
  try {
    const data = await MTDS.post("/api/query/validate", queryPayload());
    queryStatus(data.missing_binds.length ? "Read-only checks passed. Missing values: " + data.missing_binds.map(name => ":" + name).join(", ") : "Read-only checks passed" + (data.bind_names.length ? ". Parameters: " + data.bind_names.map(name => ":" + name).join(", ") : ". No bind parameters."), data.missing_binds.length > 0);
  } catch (error) { queryStatus(error.message, true); }
}
function resetQueryResults(message) {
  queryRows = []; queryColumns = []; queryPage = 1; querySort = null;
  queryEl("result").textContent = message;
  queryEl("resultMeta").textContent = "";
  queryEl("warn").textContent = "";
  queryEl("resultFilter").value = "";
  queryEl("resultFilter").disabled = true;
  queryEl("exportCsv").disabled = true;
  queryEl("resultPrev").disabled = true;
  queryEl("resultNext").disabled = true;
  queryEl("resultPageInfo").textContent = "";
}
async function run() {
  if (queryRunning) return;
  let payload;
  try { payload = queryPayload(); } catch (error) { queryStatus(error.message, true); return; }
  queryRunning = true;
  queryEl("runBtn").disabled = true; queryEl("validateBtn").disabled = true;
  queryEl("runBtn").textContent = "Running...";
  resetQueryResults("Running query...");
  queryStatus("Running with a " + payload.timeout_secs + "-second statement timeout...", false);
  try {
    const data = await MTDS.post("/api/query/run", payload);
    queryRows = data.rows; queryColumns = data.columns;
    queryEl("resultFilter").disabled = !queryRows.length;
    const seconds = (data.elapsed_ms / 1000).toFixed(2);
    queryStatus("Executed in " + seconds + " seconds.", false);
    queryEl("resultMeta").textContent = queryRows.length + " rows loaded; " + queryColumns.length + " columns; " + seconds + " seconds.";
    const warnings = [];
    if (data.capped) warnings.push("Result limited to " + data.row_cap + " rows. More matches exist; refine the query or increase the row limit.");
    if (data.unused_binds && data.unused_binds.length) warnings.push("Unused bind values ignored: " + data.unused_binds.join(", ") + ".");
    queryEl("warn").textContent = warnings.join(" ");
    drawQueryResults();
  } catch (error) {
    resetQueryResults("The query did not return results. " + error.message);
    queryStatus(error.message, true);
  } finally {
    queryRunning = false; queryEl("runBtn").disabled = false; queryEl("validateBtn").disabled = false;
    queryEl("runBtn").textContent = "Run query";
  }
}
function filteredQueryRows() {
  const needle = queryEl("resultFilter").value.toLowerCase().trim();
  const rows = queryRows.filter(row => !needle || queryColumns.some(column => String(row[column] == null ? "" : row[column]).toLowerCase().includes(needle)));
  if (querySort) rows.sort((left, right) => {
    const a = left[querySort], b = right[querySort];
    if (a == null) return b == null ? 0 : 1;
    if (b == null) return -1;
    const result = typeof a === "number" && typeof b === "number" ? a - b : String(a).localeCompare(String(b), undefined, { numeric: true });
    return result * (querySortDir === "desc" ? -1 : 1);
  });
  return rows;
}
function drawQueryResults() {
  const rows = filteredQueryRows(), pageSize = Number(queryEl("resultPageSize").value);
  const pages = Math.max(1, Math.ceil(rows.length / pageSize));
  queryPage = Math.max(1, Math.min(queryPage, pages));
  MTDS.renderGrid(queryEl("result"), {
    columns: queryColumns, rows: rows.slice((queryPage - 1) * pageSize, queryPage * pageSize),
    numericCols: queryColumns.filter(column => queryRows.some(row => typeof row[column] === "number")),
    sortBy: querySort, sortDir: querySortDir,
    onSort: column => { querySortDir = querySort === column && querySortDir === "asc" ? "desc" : "asc"; querySort = column; queryPage = 1; drawQueryResults(); },
  });
  queryEl("resultPageInfo").textContent = "Page " + queryPage + " of " + pages + "; " + rows.length + " of " + queryRows.length + " loaded rows";
  queryEl("resultPrev").disabled = queryPage <= 1;
  queryEl("resultNext").disabled = queryPage >= pages;
  queryEl("exportCsv").disabled = !rows.length;
}
function csvText(rows, columns) {
  const escape = value => value == null ? "" : '"' + String(value).replace(/"/g, '""') + '"';
  return "\ufeff" + [columns.map(escape).join(","), ...rows.map(row => columns.map(column => escape(row[column])).join(","))].join("\r\n");
}
function exportCsv() {
  const rows = filteredQueryRows();
  if (!rows.length) return;
  const url = URL.createObjectURL(new Blob([csvText(rows, queryColumns)], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a"); link.href = url; link.download = "liteview_query_result.csv";
  document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function savedQueries() {
  try {
    const saved = JSON.parse(localStorage.getItem(SAVED_KEY) || "[]");
    return Array.isArray(saved) ? saved.filter(item => item && typeof item.name === "string" && typeof item.sql === "string") : [];
  } catch (error) { return []; }
}
function loadSaved() {
  const saved = savedQueries(), host = queryEl("savedList");
  host.innerHTML = "";
  if (!saved.length) { host.textContent = "No saved queries yet."; return; }
  saved.forEach((item, index) => {
    const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px;margin-bottom:6px";
    const open = document.createElement("button"); open.className = "btn"; open.style.cssText = "flex:1;white-space:normal;text-align:left"; open.textContent = item.name;
    open.addEventListener("click", () => {
      setSql(item.sql, item.binds || (item.sn ? { sn: item.sn } : {}));
      if (item.limit) queryEl("queryLimit").value = Math.min(item.limit, Number(queryEl("queryLimit").max));
      if (item.timeout) queryEl("queryTimeout").value = Math.min(item.timeout, Number(queryEl("queryTimeout").max));
    });
    const remove = document.createElement("button"); remove.className = "btn btn-ghost"; remove.textContent = "Delete"; remove.title = "Delete " + item.name;
    remove.addEventListener("click", () => {
      try { saved.splice(index, 1); localStorage.setItem(SAVED_KEY, JSON.stringify(saved)); loadSaved(); }
      catch (error) { MTDS.toast("This browser could not update saved queries.", true); }
    });
    row.appendChild(open); row.appendChild(remove); host.appendChild(row);
  });
}
function saveQuery() {
  let payload;
  try { payload = queryPayload(); } catch (error) { MTDS.toast(error.message, true); return; }
  const name = prompt("Query name:"); if (!name || !name.trim()) return;
  const saved = savedQueries(), item = { name: name.trim(), sql: payload.sql, binds: payload.binds, limit: payload.limit, timeout: payload.timeout_secs };
  const index = saved.findIndex(query => query.name === item.name);
  if (index >= 0) saved[index] = item; else saved.push(item);
  try { localStorage.setItem(SAVED_KEY, JSON.stringify(saved)); loadSaved(); MTDS.toast("Saved " + item.name + "."); }
  catch (error) { MTDS.toast("This browser could not save the query.", true); }
}
function insertQueryText(text) {
  const editor = queryEl("sql"), start = editor.selectionStart, end = editor.selectionEnd;
  editor.value = editor.value.slice(0, start) + text + editor.value.slice(end);
  editor.focus(); editor.selectionStart = editor.selectionEnd = start + text.length;
  queryStatus("", false);
}
function drawSchema() {
  const meta = QUERY_SCHEMA[queryEl("schemaTable").value], host = queryEl("schemaColumns");
  host.innerHTML = "";
  if (!meta) return;
  meta.columns.forEach(column => {
    const button = document.createElement("button"); button.className = "btn btn-ghost"; button.style.cssText = "display:block;width:100%;text-align:left;font-size:11px";
    button.textContent = column; button.addEventListener("click", () => insertQueryText(column)); host.appendChild(button);
  });
}
(function init() {
  document.querySelectorAll("[data-tmpl]").forEach(button => button.addEventListener("click", () => {
    const template = CANON[button.dataset.tmpl]; setSql(template.sql, template.binds || {});
  }));
  queryEl("validateBtn").addEventListener("click", validate); queryEl("runBtn").addEventListener("click", run);
  queryEl("saveBtn").addEventListener("click", saveQuery); queryEl("exportCsv").addEventListener("click", exportCsv);
  queryEl("resultFilter").addEventListener("input", () => { queryPage = 1; drawQueryResults(); });
  queryEl("resultPageSize").addEventListener("change", () => { queryPage = 1; drawQueryResults(); });
  queryEl("resultPrev").addEventListener("click", () => { queryPage--; drawQueryResults(); });
  queryEl("resultNext").addEventListener("click", () => { queryPage++; drawQueryResults(); });
  queryEl("sql").addEventListener("input", () => queryStatus("", false));
  queryEl("sql").addEventListener("keydown", event => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); run(); } });
  Object.keys(QUERY_SCHEMA).forEach(key => { const option = document.createElement("option"); option.value = key; option.textContent = QUERY_SCHEMA[key].view; queryEl("schemaTable").appendChild(option); });
  queryEl("schemaTable").value = Object.keys(QUERY_SCHEMA)[0]; queryEl("schemaTable").addEventListener("change", drawSchema);
  queryEl("schemaInsert").addEventListener("click", () => insertQueryText(QUERY_SCHEMA[queryEl("schemaTable").value].view));
  drawSchema(); const first = Object.values(CANON)[0]; if (first) setSql(first.sql, first.binds || {});
  loadSaved();
})();
