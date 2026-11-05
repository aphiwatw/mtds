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
  pane.innerHTML = '<div class="filterbar"><label class="field grow">X axis<select data-x-array><option value="">Sample index</option></select></label><label class="field grow">Y axis<select data-array></select></label><button class="btn btn-primary" data-plot>Plot arrays</button><button class="btn" data-export>Export raw CSV</button><button class="btn" data-png disabled>Export PNG</button></div><div class="hint" data-meta>Choose X and Y arrays from this step. Values are paired by sample position.</div><div style="height:320px;position:relative"><canvas></canvas></div>';
  const xPicker = pane.querySelector("[data-x-array]"), yPicker = pane.querySelector("[data-array]");
  const label = row => row.PARAMETERNAME + (row.UNITS && row.UNITS !== "NA" ? " (" + row.UNITS + ")" : "");
  data.rows.forEach(row => {
    [xPicker, yPicker].forEach(picker => {
      const option = document.createElement("option"); option.value = row.ARRAYDATAID;
      option.textContent = label(row) + " / position " + row.ARRAYPOSITION;
      picker.appendChild(option);
    });
  });
  xPicker.value = ""; yPicker.value = String(data.rows[0].ARRAYDATAID);
  let chart = null, requestId = 0;
  const selection = () => MTDS.qs({ x_array_id: xPicker.value });
  [xPicker, yPicker].forEach(picker => picker.addEventListener("change", () => {
    requestId++;
    if (chart) { chart.destroy(); chart = null; }
    pane.querySelector("[data-png]").disabled = true;
    pane.querySelector("[data-meta]").textContent = "Click Plot arrays to load the selected axes.";
  }));
  pane.querySelector("[data-plot]").addEventListener("click", async () => {
    const current = ++requestId;
    const meta = pane.querySelector("[data-meta]");
    meta.textContent = "Loading arrays...";
    try {
      const result = await MTDS.api("/api/explorer/steps/" + stepId + "/arrays/" + yPicker.value + "?" + selection(), { noWheel: true });
      if (current !== requestId) return;
      if (!window.Chart) throw new Error("The local chart library could not load. Check that app/static/vendor was included in the deployment, then refresh.");
      if (chart) chart.destroy();
      const xy = Boolean(result.x_array);
      const points = xy ? result.points.filter(point => point.x !== null && point.y !== null) : result.points;
      chart = new Chart(pane.querySelector("canvas"), {
        type: xy ? "scatter" : "line", data: { datasets: [{ label: label(result.array), data: points,
          borderColor: MTDS.blue.p600, backgroundColor: MTDS.blue.p600,
          pointRadius: points.length > 500 ? 1.5 : 2.5, borderWidth: 1.5, spanGaps: false, showLine: !xy }] },
        options: { responsive: true, maintainAspectRatio: false, animation: false,
          scales: { x: { type: "linear", title: { display: true, text: xy ? label(result.x_array) : "Sample index" } },
                    y: { title: { display: true, text: label(result.array) } } } },
      });
      pane.querySelector("[data-png]").disabled = false;
      meta.textContent = result.total_points + " sample positions; " + result.paired_points + " numeric pairs." +
        (result.length_mismatch ? " Different lengths: X=" + result.x_count + ", Y=" + result.y_count + ". Unpaired positions are omitted from the plot and retained in CSV." : "") +
        (result.sampled ? " Plotting an evenly spaced subset of " + result.plotted_points + " positions; CSV includes every raw sample." : " CSV preserves every raw value and sample position.");
    } catch (error) { if (current === requestId) meta.textContent = error.message; }
  });
  pane.querySelector("[data-export]").addEventListener("click", () => {
    MTDS.download("/api/explorer/steps/" + stepId + "/arrays/" + yPicker.value + "/csv?" + selection());
  });
  pane.querySelector("[data-png]").addEventListener("click", () => { if (chart) MTDS.exportChartPNG(chart, "liteview_array_crossplot"); });
}
