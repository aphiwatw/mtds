const fs=require('fs'),vm=require('vm'),assert=require('assert');
const created=[];
function element(){return {value:'',textContent:'',innerHTML:'',disabled:false,events:{},children:[],style:{},appendChild(child){this.children.push(child);},addEventListener(name,fn){this.events[name]=fn;}};}
(async()=>{
 const controls=new Map(),requests=[],downloads=[],charts=[];
 const pane={innerHTML:'',querySelector(selector){if(!controls.has(selector))controls.set(selector,element());return controls.get(selector);}};
 class Chart{constructor(canvas,options){charts.push(options);}destroy(){}}
 const ctx={console,URLSearchParams,Chart,window:{Chart},document:{createElement:()=>element()},MTDS:{api:async url=>{requests.push(url);return url.endsWith('/arrays')?{rows:[{ARRAYDATAID:1,PARAMETERNAME:'Current',UNITS:'mA',ARRAYPOSITION:1},{ARRAYDATAID:2,PARAMETERNAME:'Power',UNITS:'mW',ARRAYPOSITION:1}]}:{array:{PARAMETERNAME:'Power',UNITS:'mW'},x_array:{PARAMETERNAME:'Current',UNITS:'mA'},points:[{x:0,y:10},{x:1,y:20}],total_points:2,paired_points:2,plotted_points:2};},qs:p=>new URLSearchParams(p).toString(),blue:{p600:'#123'},download:url=>downloads.push(url),exportChartPNG(){}}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('app/static/js/explorer-assets.js','utf8'),ctx);
 ctx.pane=pane;await vm.runInContext('loadArrays(123,pane)',ctx);
 pane.querySelector('[data-x-array]').value='1';pane.querySelector('[data-array]').value='2';
 await pane.querySelector('[data-plot]').events.click();
 assert.equal(charts.at(-1).type,'scatter');assert.equal(charts.at(-1).options.scales.x.title.text,'Current (mA)');assert.equal(charts.at(-1).options.scales.y.title.text,'Power (mW)');
 pane.querySelector('[data-export]').events.click();assert(downloads[0].includes('/arrays/2/csv?x_array_id=1'));
 const elements=new Map(),exports=[],yieldDownloads=[];
 const el=id=>{if(!elements.has(id))elements.set(id,element());return elements.get(id);};
 el('yield-config').textContent=JSON.stringify({families:['S32'],row_cap:5000});
 const dataFilters={date_from:'2026-10-30T08:00:00',date_to:'2026-10-30T09:00:00'};
 const yctx={console,Chart,document:{getElementById:el,querySelectorAll:()=>[]},MTDS:{durationFilters:()=>({read:()=>dataFilters}),fillSelect(){},qs:p=>new URLSearchParams(p).toString(),api:async url=>url.includes('/matrix?')?{columns:['2026-10-30'],matrix:[{operation:'OP',cells:[{total:10,passed:9,pass_rate:90}]}]}:url.includes('/pareto?')?{items:[{key:'OP',failures:1,cumulative_pct:100}]}:{first_pass_yield_by_op:[{operation:'OP',units:10,first_pass:80,final_yield:90}]},esc:String,heatColor:()=>'',blue:{fail:'#f00',p700:'#123',p300:'#123',p600:'#123'},downloadRowsCsv:(rows,columns,name)=>exports.push({rows,columns,name}),download:url=>yieldDownloads.push(url),toast(){}}};
 vm.createContext(yctx);vm.runInContext(fs.readFileSync('app/static/js/yield.js','utf8'),yctx);
 el('f_family').value='S32';el('f_part').value=' 22155421 ';vm.runInContext('loadAll()',yctx);await new Promise(resolve=>setImmediate(resolve));
 el('matrixCsv').events.click();el('paretoCsv').events.click();el('fpyCsv').events.click();
 assert.equal(exports.length,3);assert.equal(exports[0].rows[0].PASSED,9);assert.equal(exports[1].rows[0].FAILURES,1);assert.equal(exports[2].rows[0].FINAL_YIELD_PERCENT,90);
 assert(exports.every(item=>item.rows[0].PRODUCTFAMILYNAME==='S32'&&item.rows[0].PARTNUMBER==='22155421'&&item.rows[0].FROM===dataFilters.date_from));
 el('f_part').value='DIFFERENT_UNAPPLIED';
 el('yieldRawCsv').events.click();
 const rawQuery=new URLSearchParams(yieldDownloads[0].split('?')[1]);
 assert.equal(rawQuery.get('part'),'22155421');assert.equal(rawQuery.get('family'),'S32');
 assert.equal(rawQuery.get('date_from'),dataFilters.date_from);
 assert(!rawQuery.has('limit'));assert(element!==undefined);
 yctx.MTDS.api=async()=>{throw new Error('Refresh failed');};
 vm.runInContext('loadAll()',yctx);await new Promise(resolve=>setImmediate(resolve));
 assert.equal(vm.runInContext('Object.keys(charts).length',yctx),0,'Failed Yield refresh must clear old charts');
 assert.equal(el('matrixCsv').disabled,true);assert.equal(el('paretoCsv').disabled,true);assert.equal(el('fpyCsv').disabled,true);
 assert.equal(el('heat').textContent,'Refresh failed');
 console.log('Array X/Y scatter selection and paired CSV, Yield matrix/pareto/final-yield CSV snapshots passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
