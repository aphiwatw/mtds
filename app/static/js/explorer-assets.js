/* Step-owned attachments and arrays; no global lookup scans. */
async function loadAttachments(stepId, pane) {
  const data = await MTDS.api("/api/explorer/steps/" + stepId + "/attachments", { noWheel: true });
  if (!data.rows.length) { pane.textContent = "No attachments recorded for this step."; return; }
  pane.innerHTML = data.rows.map((row, index) => '<div class="card" style="margin-bottom:10px"><div class="card-body">' +
    '<b>' + MTDS.fmt(row.ATTACHMENTNAME) + '</b><div class="hint">' + MTDS.fmt(row.CONDITIONS) + '</div>' +
    '<div class="hint" style="overflow-wrap:anywhere">' + MTDS.fmt(row.ARCHIVEFILENAME || row.ATTACHMENTFLENAME) + '</div>' +
    '<button class="btn" data-attachment="' + index + '">Download attachment</button><span class="hint" data-status="' + index + '"></span></div></div>').join("");
  pane.querySelectorAll("[data-attachment]").forEach(button => button.addEventListener("click", async () => {
    const row = data.rows[Number(button.dataset.attachment)];
    const status = pane.querySelector('[data-status="' + button.dataset.attachment + '"]');
    button.disabled = true; status.textContent = " Downloading...";
    try {
      const response = await fetch("/api/explorer/steps/" + stepId + "/attachments/" + row.ATTACHMENTID + "/download");
      if (!response.ok) { const error = await response.json(); throw new Error(error.error || "Download failed."); }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a"); link.href = url;
      link.download = String(row.ATTACHMENTNAME || "attachment").split(/[\\/]/).pop();
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      status.textContent = " Downloaded.";
    } catch (error) { status.textContent = " " + error.message; }
    finally { button.disabled = false; }
  }));
}

async function loadArrays(stepId, pane) {
  const data = await MTDS.api("/api/explorer/steps/" + stepId + "/arrays", { noWheel: true });
  if (!data.rows.length) { pane.textContent = "No array data recorded for this step."; return; }
  pane.innerHTML = '<div class="filterbar"><label class="field grow">Array<select data-array></select></label><button class="btn btn-primary" data-plot>Plot array</button><button class="btn" data-export>Export raw CSV</button></div><div class="hint" data-meta>Choose an array and click Plot array. The horizontal axis is the sample index.</div><div style="height:320px;position:relative"><canvas></canvas></div>';
  const picker = pane.querySelector("[data-array]");
  data.rows.forEach(row => {
    const option = document.createElement("option"); option.value = row.ARRAYDATAID;
    option.textContent = row.PARAMETERNAME + " / position " + row.ARRAYPOSITION + (row.UNITS ? " (" + row.UNITS + ")" : "");
    picker.appendChild(option);
  });
  let chart = null, requestId = 0;
  picker.addEventListener("change", () => {
    requestId++;
    if (chart) { chart.destroy(); chart = null; }
    pane.querySelector("[data-meta]").textContent = "Click Plot array to load this array.";
  });
  pane.querySelector("[data-plot]").addEventListener("click", async () => {
    const current = ++requestId;
    const meta = pane.querySelector("[data-meta]");
    meta.textContent = "Loading array...";
    try {
      const result = await MTDS.api("/api/explorer/steps/" + stepId + "/arrays/" + picker.value, { noWheel: true });
      if (current !== requestId) return;
      if (!window.Chart) throw new Error("The chart library could not load. Check access to cdn.jsdelivr.net.");
      if (chart) chart.destroy();
      chart = new Chart(pane.querySelector("canvas"), {
        type: "line", data: { datasets: [{ label: result.array.PARAMETERNAME, data: result.points,
          parsing: false, borderColor: MTDS.blue.p600, pointRadius: result.points.length > 500 ? 0 : 2,
          borderWidth: 1.5, spanGaps: false }] },
        options: { responsive: true, maintainAspectRatio: false, animation: false,
          scales: { x: { type: "linear", title: { display: true, text: "Sample index" } },
                    y: { title: { display: true, text: result.array.UNITS || "Value" } } } },
      });
      meta.textContent = result.total_points + " raw samples" + (result.sampled ? "; plotting " + result.plotted_points + " evenly spaced samples. CSV contains all raw samples." : ". CSV preserves original values and sample positions.");
    } catch (error) { if (current === requestId) meta.textContent = error.message; }
  });
  pane.querySelector("[data-export]").addEventListener("click", () => {
    MTDS.download("/api/explorer/steps/" + stepId + "/arrays/" + picker.value + "/csv");
  });
}
