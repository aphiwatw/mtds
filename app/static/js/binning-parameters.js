const bpConfig = JSON.parse(document.getElementById("binning-parameter-config").textContent);
let bpRows = [], bpApplied = null, bpChart = null, bpSeries = null;
let bpExcluded = new Map(), bpRequest = 0, bpSeriesRequest = 0;
let bpTableRanges = [];
const bpMetricLabels = {samples:"Samples",mean:"Mean",lsl:"LSL",usl:"USL",cpk:"Cpk",ppk:"Ppk",out_of_spec:"Out of spec"};
const bpEl = id => document.getElementById(id);
const bpVal = id => bpEl(id).value;
const bpDay = date => { const p = n => String(n).padStart(2, "0"); return `${date.getFullYear()}-${p(date.getMonth()+1)}-${p(date.getDate())}`; };
const bpNum = (value, digits = 2) => value == null || !Number.isFinite(Number(value)) ? "—" : Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });

function bpFilters() {
  const family = bpVal("bpFamily"), mode = bpVal("bpDateMode");
  if (!family) { MTDS.toast("Choose a product line before applying filters.", true); return null; }
  const from = mode === "day" ? bpVal("bpDay") : bpVal("bpFrom");
  const to = mode === "day" ? from : bpVal("bpTo");
  if (!from || !to || from > to) { MTDS.toast("Choose valid dates, with From on or before To.", true); return null; }
  return { family, date_from: from, date_to: to, generic_product_id: bpVal("bpGeneric"),
    jde_product_id: bpVal("bpJde"), psm_version: bpVal("bpPsm"),
    serials: [...new Set(bpVal("bpSerial").split(/[,;\s]+/).map(value=>value.trim().toUpperCase()).filter(Boolean))].join(","),
    status: bpVal("bpStatus") };
}
function bpState(text, error = false) {
  const el = bpEl("bpState"); el.textContent = text || ""; el.style.display = text ? "" : "none";
  el.classList.toggle("bp-state-error", error);
}
function bpFill(select, options, allLabel, selected) {
  const vals = [...new Set((options || []).filter(v => v != null).map(String))];
  select.replaceChildren(new Option(allLabel, "")); vals.forEach(v => select.add(new Option(v, v)));
  select.value = vals.includes(String(selected || "")) ? String(selected) : "";
}
function bpRenderOptions(data, selected) {
  const options = data.options || {};
  bpFill(bpEl("bpGeneric"), options.generic_groups, "All groups", selected.generic_product_id);
  bpFill(bpEl("bpJde"), options.jde_products, "All products", selected.jde_product_id);
  const psms = [...new Set((options.psm_versions || []).map(String))], select = bpEl("bpPsm");
  select.replaceChildren(new Option("All versions", "ALL")); psms.forEach(v => select.add(new Option(v, v)));
  const wanted = String(selected.psm_version || "ALL"); select.value = wanted === "ALL" || psms.includes(wanted) ? wanted : "ALL";
}
function bpRenderTable() {
  const body = bpEl("bpRows"), rows = bpRows;
  if (!rows.length) { bpEl("bpTableWrap").style.display = "none"; bpEl("bpEmpty").style.display = ""; bpEl("bpEmpty").textContent = "No parameter results match these filters."; return; }
  bpEl("bpEmpty").style.display = "none"; bpEl("bpTableWrap").style.display = "";
  body.innerHTML = rows.map((r, i) => {
    const cap = r.cpk == null ? "" : Number(r.cpk) >= 1.33 ? "bp-cap-good" : Number(r.cpk) < 1 ? "bp-cap-low" : "";
    return `<tr class="bp-selectable" data-row="${i}" title="Open parameter run chart">
      <td class="bp-parameter">${MTDS.esc(r.parameter)}</td><td>${MTDS.esc(r.jde_product_id)}</td>
      <td>${MTDS.esc(r.generic_product_id || "—")}</td><td>${MTDS.esc(r.psm_version)}</td>
      <td class="num">${MTDS.num(r.samples || 0)}</td><td class="num">${bpNum(r.mean)} ${MTDS.esc(r.units || "")}</td>
      <td class="num">${bpNum(r.lsl, 4)} ${MTDS.esc(r.units || "")}</td><td class="num">${bpNum(r.usl, 4)} ${MTDS.esc(r.units || "")}</td>
      <td class="num ${cap}">${bpNum(r.cpk)}</td><td class="num">${bpNum(r.ppk)}</td><td class="num">${MTDS.num(r.out_of_spec || 0)}</td></tr>`;
  }).join("") + '<tr id="bpFilterEmpty" class="bp-filter-empty" hidden><td colspan="11">No rows match these table filters.</td></tr>';
  body.querySelectorAll("tr.bp-selectable").forEach(tr => tr.addEventListener("click", () => bpOpenSeries(rows[Number(tr.dataset.row)])));
  bpApplyTableFilters();
}
function bpApplyTableFilters() {
  const search=bpVal("bpTableSearch").trim().toLocaleLowerCase();
  let visibleCount=0;
  bpEl("bpRows").querySelectorAll("tr.bp-selectable").forEach(tr=>{
    const row=bpRows[Number(tr.dataset.row)];
    const textContent=[row.parameter,row.jde_product_id,row.generic_product_id,row.psm_version].join(" ").toLocaleLowerCase();
    const textMatch=!search||textContent.includes(search);
    const rangeMatch=bpTableRanges.every(f=>{
      const value=row[f.field]; if(value==null||!Number.isFinite(Number(value)))return false;
      return (f.min===""||Number(value)>=Number(f.min))&&(f.max===""||Number(value)<=Number(f.max));
    });
    tr.hidden=!(textMatch&&rangeMatch); if(!tr.hidden)visibleCount++;
  });
  const noMatch=bpEl("bpFilterEmpty"); if(noMatch)noMatch.hidden=visibleCount>0;
  bpEl("bpTableNote").textContent=visibleCount+" of "+bpRows.length+" rows";
  bpEl("bpClearTableFilters").disabled=!search&&bpTableRanges.length===0;
  bpRenderFilterChips();
}
function bpRenderFilterChips() {
  const host=bpEl("bpFilterChips");
  host.innerHTML=bpTableRanges.map((filter,index)=>{
    const range=[filter.min!==""?"Min "+MTDS.esc(filter.min):"",filter.max!==""?"Max "+MTDS.esc(filter.max):""].filter(Boolean).join(" / ");
    return '<span class="bp-filter-chip">'+MTDS.esc(bpMetricLabels[filter.field])+': '+range+' <button type="button" data-range-index="'+index+'" aria-label="Remove '+MTDS.esc(bpMetricLabels[filter.field])+ ' filter">x</button></span>';
  }).join("");
  host.querySelectorAll("button[data-range-index]").forEach(button=>button.addEventListener("click",()=>{bpTableRanges.splice(Number(button.dataset.rangeIndex),1);bpApplyTableFilters();}));
}
function bpUpdateRangeFilterButton() {
  const min=bpVal("bpMetricMin"),max=bpVal("bpMetricMax");
  bpEl("bpAddTableRange").disabled=(!min&&!max)||(min!==""&&max!==""&&Number(min)>Number(max));
}
function bpAddTableRangeFilter() {
  const min=bpVal("bpMetricMin"),max=bpVal("bpMetricMax");
  if(!min&&!max){MTDS.toast("Enter a minimum, a maximum, or both.",true);return;}
  if(min!==""&&max!==""&&Number(min)>Number(max)){MTDS.toast("Minimum must be less than or equal to maximum.",true);return;}
  bpTableRanges.push({field:bpVal("bpMetric"),min,max});
  bpEl("bpMetricMin").value="";bpEl("bpMetricMax").value="";bpUpdateRangeFilterButton();bpApplyTableFilters();
}
function bpResetTableFilters(apply = true) {
  bpEl("bpTableSearch").value="";bpEl("bpMetricMin").value="";bpEl("bpMetricMax").value="";bpTableRanges=[];bpUpdateRangeFilterButton();
  if(apply)bpApplyTableFilters();
  else {bpEl("bpClearTableFilters").disabled=true;bpRenderFilterChips();}
}
function bpRenderSummary(data) {
  bpRows = data.rows || [];
  bpResetTableFilters(false);
  bpEl("bpUnits").textContent = MTDS.num(data.units || 0);
  bpEl("bpSeriesCount").textContent = MTDS.num(bpRows.length);
  bpEl("bpOos").textContent = MTDS.num(bpRows.reduce((n, r) => n + (Number(r.out_of_spec) || 0), 0));
  bpEl("bpProductVersion").textContent = data.current_product_line_version || "—";
  bpEl("bpTableNote").textContent = "Each row is a parameter, JDE product, and PSM version. Select a row to open its run chart.";
  bpRenderTable();
}
async function bpLoad() {
  const filters = bpFilters(); if (!filters) return;
  const request = ++bpRequest; bpApplied = null; bpEl("bpApply").disabled = true;
  bpEl("bpTableWrap").style.display = "none"; bpEl("bpEmpty").style.display = ""; bpEl("bpEmpty").textContent = "Loading parameter summary…";
  bpState("Loading parameter summary and current product specifications…");
  try {
    const data = await MTDS.api("/api/binning/parameters?" + MTDS.qs(filters));
    if (request !== bpRequest) return;
    bpRenderOptions(data, filters);
    bpApplied = Object.assign({}, filters, { generic_product_id: bpVal("bpGeneric"), jde_product_id: bpVal("bpJde"), psm_version: bpVal("bpPsm") });
    bpRenderSummary(data); bpState("");
    bpEl("bpExport").disabled = !bpRows.length;
  } catch (error) {
    if (request === bpRequest) { bpState(error.message || "Parameter query failed.", true); bpEl("bpEmpty").textContent = "Could not load parameter results."; bpEl("bpExport").disabled = true; }
  } finally { if (request === bpRequest) bpEl("bpApply").disabled = false; }
}
function bpStats(points, lsl, usl) {
  // Both APIs return the points already time-ordered, so exclusion recalculation
  // can scan the reduced set without sorting the full chart on every click.
  const values = points.map(p => Number(p.value)).filter(Number.isFinite);
  if (!values.length) return { n: 0, mean: null, cpk: null, ppk: null };
  const mean = values.reduce((a,b) => a+b, 0) / values.length;
  const sd = values.length > 1 ? Math.sqrt(values.reduce((s,v) => s+(v-mean)**2, 0)/(values.length-1)) : null;
  const mr = values.length > 1 ? values.slice(1).reduce((s,v,i) => s+Math.abs(v-values[i]),0)/(values.length-1)/1.128 : null;
  const index = sigma => {
    if (!(sigma > 0)) return null;
    const sides = [];
    if (usl != null) sides.push((Number(usl)-mean)/(3*sigma));
    if (lsl != null) sides.push((mean-Number(lsl))/(3*sigma));
    return sides.length ? Math.min(...sides) : null;
  };
  return { n: values.length, mean, cpk: index(mr), ppk: index(sd) };
}
function bpCapabilityPlugin() {
  return { id: "bpCapabilityLines", afterDraw(chart) {
    if (!bpSeries || !chart.chartArea) return;
    const { ctx, chartArea, scales } = chart; ctx.save();
    const colors=["#1f4e8c","#1a8f5a","#b06a1b","#7c5aa6"];
    bpSeries.series.forEach((series,index)=>{
      const stats=bpStats(series.points.filter(p=>!bpExcluded.has(p.id)),series.lsl,series.usl);
      const lines=[{v:series.lsl,label:series.parameter+" LSL",color:"#c8323a",dash:true},
        {v:series.usl,label:series.parameter+" USL",color:"#c8323a",dash:true},
        {v:stats.mean,label:series.parameter+" mean",color:colors[index%colors.length],dash:false}].filter(x=>x.v!=null);
      lines.forEach(line=>{const y=scales.y.getPixelForValue(Number(line.v));if(y<chartArea.top||y>chartArea.bottom)return;
        ctx.beginPath();ctx.setLineDash(line.dash?[6,4]:[]);ctx.strokeStyle=line.color;ctx.lineWidth=line.dash?1.1:1.4;
        ctx.moveTo(chartArea.left,y);ctx.lineTo(chartArea.right,y);ctx.stroke();ctx.setLineDash([]);
        ctx.fillStyle=line.color;ctx.font="600 10px Segoe UI,Arial";ctx.textAlign="right";ctx.textBaseline="bottom";
        ctx.fillText(line.label+" "+bpNum(line.v,4),chartArea.right-4,y-2);
      });
    });ctx.restore();
  } };
}
function bpUpdateChart() {
  if (!bpSeries) return;
  bpEl("bpMetrics").innerHTML=bpSeries.series.map(series=>{
    const stats=bpStats(series.points.filter(p=>!bpExcluded.has(p.id)),series.lsl,series.usl),units=series.units||"";
    return `<section class="bp-series-capability"><h4>${MTDS.esc(series.parameter)}</h4><div class="bp-metrics"><div><span>Cpk</span><strong>${bpNum(stats.cpk)}</strong></div><div><span>Ppk</span><strong>${bpNum(stats.ppk)}</strong></div><div><span>Mean</span><strong>${bpNum(stats.mean,4)} ${MTDS.esc(units)}</strong></div><div><span>Samples</span><strong>${MTDS.num(stats.n)}</strong></div><div><span>Specs</span><strong>${series.lsl==null?"—":bpNum(series.lsl,4)} / ${series.usl==null?"—":bpNum(series.usl,4)} ${MTDS.esc(units)}</strong></div></div></section>`;
  }).join("");
  bpEl("bpExcludedCount").textContent=`${bpExcluded.size} point${bpExcluded.size===1 ? "" : "s"} excluded`;
  bpEl("bpUndo").disabled=!bpExcluded.size; bpEl("bpReset").disabled=!bpExcluded.size;
  const hasChartPoints=bpSeries.series.some(series=>series.points.length>0);
  bpEl("bpChartCsv").disabled=!hasChartPoints; bpEl("bpChartPng").disabled=!hasChartPoints;
  bpRenderExcluded(); bpDrawChart();
}
function bpRenderExcluded() {
  const list=bpEl("bpExcludedList"), rows=[...bpExcluded.values()]; bpEl("bpExcluded").style.display=rows.length ? "" : "none";
  list.className="bp-excluded-list";
  list.innerHTML=rows.map(p=>`<span class="bp-excluded-item">${MTDS.esc(p.serial||p.id)} · ${bpNum(p.value,4)} <button type="button" data-id="${MTDS.esc(p.id)}">Restore</button></span>`).join("");
  list.querySelectorAll("button").forEach(b=>b.addEventListener("click",()=>{bpExcluded.delete(b.dataset.id);bpUpdateChart();}));
}
function bpDrawChart() {
  if (bpChart) { bpChart.destroy(); bpChart=null; }
  if (!bpSeries || !(bpSeries.series||[]).some(s=>s.points.length)) return;
  const active=bpSeries.points.filter(p=>!bpExcluded.has(p.id));
  const yValues=active.map(p=>Number(p.value)).concat(bpSeries.series.flatMap(s=>[s.lsl,s.usl])).filter(Number.isFinite);
  const yLow=yValues.length?Math.min(...yValues):0, yHigh=yValues.length?Math.max(...yValues):1;
  const yPad=(yHigh-yLow)*0.08 || Math.max(Math.abs(yHigh)*0.02,1);
  const colors=["#1f4e8c","#1a8f5a","#b06a1b","#7c5aa6"];
  bpChart=new Chart(bpEl("bpChart"),{type:"line",data:{datasets:bpSeries.series.map((series,index)=>{
    const visible=series.points.filter(p=>!bpExcluded.has(p.id)),color=colors[index%colors.length];
    return {label:series.parameter,data:visible.map(p=>({x:Date.parse(p.time),y:Number(p.value),point:p})),
      borderColor:color,backgroundColor:color,borderWidth:2,tension:0,pointRadius:3,pointHoverRadius:6,
      pointBackgroundColor:visible.map(p=>String(p.status||"").toUpperCase()==="FAIL"?"#c8323a":String(p.status||"").toUpperCase()==="LOG"?"#8a96a8":color),pointBorderColor:"#fff",pointBorderWidth:1};
  })},options:{responsive:true,maintainAspectRatio:false,parsing:false,interaction:{mode:"nearest",intersect:true},
    onClick(event,elements){if(!elements.length)return;const el=elements[0],point=bpChart.data.datasets[el.datasetIndex].data[el.index]?.point;if(point){bpExcluded.set(point.id,point);bpUpdateChart();}},
    scales:{x:{type:"time",title:{display:true,text:"Parameter date and time"},time:{unit:"hour",tooltipFormat:"yyyy-MM-dd HH:mm:ss",displayFormats:{millisecond:"yyyy-MM-dd HH:mm",second:"yyyy-MM-dd HH:mm",minute:"yyyy-MM-dd HH:mm",hour:"yyyy-MM-dd HH:mm",day:"yyyy-MM-dd HH:mm",week:"yyyy-MM-dd HH:mm",month:"yyyy-MM-dd HH:mm",quarter:"yyyy-MM-dd HH:mm",year:"yyyy-MM-dd HH:mm"}},ticks:{autoSkip:true,maxTicksLimit:8,maxRotation:45,minRotation:30}},
      y:{min:yLow-yPad,max:yHigh+yPad,title:{display:true,text:`Value${bpSeries.units?` (${bpSeries.units})`:""}`}}},
    plugins:{legend:{display:true,position:"top"},tooltip:{callbacks:{title(items){const p=items[0]?.raw?.point;return p?p.serial+" · "+(p.status||"Unknown result"):"";},label(c){const p=c.raw.point;return c.dataset.label+": "+bpNum(c.parsed.y,5)+" "+(p.units||"");}}}},
  },plugins:[bpCapabilityPlugin()]});
}
async function bpOpenSeries(row) {
  if (!bpApplied) return;
  const parameters=[row.parameter];
  const filters=Object.assign({},bpApplied,{generic_product_id:row.generic_product_id||"",jde_product_id:row.jde_product_id,psm_version:String(row.psm_version),parameters:parameters.join(",")});
  const request=++bpSeriesRequest; bpSeries=null; bpExcluded=new Map(); bpEl("bpChartCsv").disabled=true; bpEl("bpChartPng").disabled=true;
  bpEl("bpModalTitle").textContent=parameters.join(" + ")+" — Run chart";
  bpEl("bpModalMeta").textContent=`JDE ${row.jde_product_id} · PSM v${row.psm_version} · Product Line spec v${bpEl("bpProductVersion").textContent} · Result: ${filters.status}`;
  bpEl("bpChartWarning").style.display="none"; bpEl("bpChartLoading").style.display=""; bpEl("bpModal").classList.add("show");
  try {
    const data=await MTDS.api("/api/binning/parameters/series?"+MTDS.qs(filters)); if(request!==bpSeriesRequest)return;
    bpEl("bpChartLoading").style.display="none"; const series=data.series||[]; bpSeries=Object.assign({},data,{series,points:series.flatMap(s=>s.points),parameter:parameters.join(" + ")});
    if(data.too_many_points){bpEl("bpChartWarning").textContent=`${MTDS.num(data.total_points)} points exceed the interactive limit of ${MTDS.num(data.point_limit)}. Narrow the date range to open an editable run chart.`;bpEl("bpChartWarning").style.display="";bpSeries.points=[];bpUpdateChart();return;}
    bpUpdateChart(); if(!data.total_points){bpEl("bpChartWarning").textContent="No points match these filters.";bpEl("bpChartWarning").style.display="";}
  } catch(error){if(request===bpSeriesRequest){bpEl("bpChartLoading").style.display="none";bpEl("bpChartWarning").textContent=error.message||"Run chart could not be loaded.";bpEl("bpChartWarning").style.display="";}}
}
function bpClose() { ++bpSeriesRequest; bpEl("bpModal").classList.remove("show"); if(bpChart){bpChart.destroy();bpChart=null;} bpSeries=null;bpExcluded=new Map(); bpEl("bpChartCsv").disabled=true; bpEl("bpChartPng").disabled=true; }
function bpDirty() { bpApplied=null; bpEl("bpApply").disabled=!bpVal("bpFamily"); bpEl("bpExport").disabled=true; bpState("Filters changed. Click Apply to refresh parameter capability results."); }

MTDS.fillSelect(bpEl("bpFamily"),bpConfig.families,"Select a product line");
const today=new Date(),yesterday=new Date(today.getFullYear(),today.getMonth(),today.getDate()-1);
bpEl("bpDay").value=bpDay(yesterday); bpEl("bpTo").value=bpDay(yesterday); bpEl("bpFrom").value=bpDay(new Date(yesterday.getFullYear(),yesterday.getMonth(),yesterday.getDate()-6));
bpEl("bpDateMode").addEventListener("change",()=>{const range=bpVal("bpDateMode")==="range";bpEl("bpDayField").style.display=range?"none":"";bpEl("bpFromField").style.display=range?"":"none";bpEl("bpToField").style.display=range?"":"none";bpDirty();});
bpEl("bpApply").addEventListener("click",bpLoad);
bpEl("bpTableSearch").addEventListener("input",bpApplyTableFilters);
bpEl("bpMetric").addEventListener("change",bpUpdateRangeFilterButton);
bpEl("bpMetricMin").addEventListener("input",bpUpdateRangeFilterButton);
bpEl("bpMetricMax").addEventListener("input",bpUpdateRangeFilterButton);
bpEl("bpAddTableRange").addEventListener("click",bpAddTableRangeFilter);
bpEl("bpClearTableFilters").addEventListener("click",bpResetTableFilters);
document.querySelectorAll("#bpFamily,#bpDay,#bpFrom,#bpTo,#bpGeneric,#bpJde,#bpPsm,#bpSerial,#bpStatus").forEach(c=>{c.addEventListener("change",bpDirty);c.addEventListener("input",bpDirty);});
bpEl("bpSerial").addEventListener("keydown",event=>{if(event.key==="Enter"&&(event.ctrlKey||event.metaKey)){event.preventDefault();bpLoad();}});
bpEl("bpExport").addEventListener("click",()=>{if(bpApplied)MTDS.download("/api/binning/parameters/export.csv?"+MTDS.qs(bpApplied));});
bpEl("bpClose").addEventListener("click",bpClose); bpEl("bpModal").addEventListener("click",e=>{if(e.target===bpEl("bpModal"))bpClose();});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&bpEl("bpModal").classList.contains("show"))bpClose();});
bpEl("bpUndo").addEventListener("click",()=>{const id=[...bpExcluded.keys()].pop();if(id!==undefined){bpExcluded.delete(id);bpUpdateChart();}});
bpEl("bpReset").addEventListener("click",()=>{bpExcluded.clear();bpUpdateChart();}); bpEl("bpApply").disabled=true;
bpEl("bpChartCsv").addEventListener("click",()=>{
  if(!bpSeries)return;
  const rows=bpSeries.series.flatMap(series=>series.points.map(point=>({
    PRODUCT_LINE:bpApplied?.family||"",JDE_PRODUCT_ID:point.jde_product_id||bpSeries.jde_product_id||"",
    SERIAL_NO:point.serial||"",PARAMETER_NAME:series.parameter,PSM_VERSION:point.psm_version||bpSeries.psm_version||"",
    PARAMETER_DATETIME:String(point.time||"").replace("T"," "),PARAMETER_VALUE:point.value,UNITS:point.units||series.units||"",
    PARAMETER_RESULT:point.status||"",LSL:point.lsl??series.lsl??"",USL:point.usl??series.usl??"",
    EXCLUDED_FROM_CHART:bpExcluded.has(point.id)?"Y":"N"
  })));
  const columns=["PRODUCT_LINE","JDE_PRODUCT_ID","SERIAL_NO","PARAMETER_NAME","PSM_VERSION","PARAMETER_DATETIME","PARAMETER_VALUE","UNITS","PARAMETER_RESULT","LSL","USL","EXCLUDED_FROM_CHART"];
  MTDS.downloadRowsCsv(rows,columns,(bpSeries.parameter||"parameter_run_chart").replace(/[^A-Za-z0-9_-]+/g,"_")+".csv");
});
bpEl("bpChartPng").addEventListener("click",()=>{if(bpChart)MTDS.exportChartPNG(bpChart,(bpSeries?.parameter||"parameter_run_chart").replace(/[^A-Za-z0-9_-]+/g,"_"));});
